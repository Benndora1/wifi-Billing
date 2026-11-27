from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.integrations.radius.coa import SessionControlAdapter
from app.modules.audit.models import AuditLog
from app.modules.identity.service import AuthError
from app.modules.payments.models import OutboxEvent, Payment, PaymentAllocation, PaymentRefund
from app.modules.subscriptions.models import PaymentRefundAllocation, SubscriptionAllocation
from app.modules.subscriptions.service import (
    apply_refund_consequences_in_tx,
    enqueue_scheduler_tenant,
    execute_provisioning_job,
)


@dataclass(frozen=True, slots=True)
class AllocatedRefundResult:
    refund: PaymentRefund
    affected_subscription_ids: list[UUID]


def record_allocated_refund(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    coa_adapter: SessionControlAdapter,
    tenant_ctx: VerifiedTenantContext,
    payment_id: UUID,
    refund_type: str,
    reason: str,
    provider_reference: str | None,
    allocations: list[tuple[UUID, Decimal]],
    request_id: str | None = None,
) -> AllocatedRefundResult:
    """Atomically record an immutable refund mapped to exact payment_allocations.

    - Locks target `payment_allocations` in deterministic UUID order (`ORDER BY id FOR UPDATE`)
      to serialize concurrent refunds without deadlocks.
    - Ensures cumulative non-failed refunds per allocation never exceed `allocation.amount`.
    - Failed refunds (`status == 'FAILED'`) do not consume refundable capacity.
    - Overpayment-credit refunds never affect active subscriptions.
    - Package-purchase refunds trigger approved REVOKED / SUSPENDED + RADIUS revocation + CoA.
    """
    if not allocations:
        raise AuthError("At least one refund allocation is required.", status_code=422)

    # Collapse duplicate allocation IDs in request payload deterministically
    req_by_alloc: dict[UUID, Decimal] = {}
    for alloc_id, amt in allocations:
        q_amt = amt.quantize(Decimal("0.01"))
        if q_amt <= Decimal("0.00"):
            raise AuthError("Refund allocation amount must be positive.", status_code=422)
        req_by_alloc[alloc_id] = req_by_alloc.get(alloc_id, Decimal("0.00")) + q_amt

    sorted_alloc_ids = sorted(req_by_alloc.keys())
    total_refund_amount = sum(req_by_alloc.values(), Decimal("0.00"))
    disc_job_ids: list[UUID] = []
    affected_sub_ids: list[UUID] = []

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        payment = session.scalar(select(Payment).where(Payment.id == payment_id))
        if payment is None:
            raise AuthError("Payment not found.", status_code=404)

        # Payment-level + deterministic per-allocation transaction-scoped advisory locks
        # serialize concurrent refunds without requiring an UPDATE RLS policy on immutable tables.
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": f"refund_pay:{tenant_ctx.tenant_id}:{payment.id}"},
        )
        for alloc_id in sorted_alloc_ids:
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
                {"lock_key": f"refund_alloc:{tenant_ctx.tenant_id}:{alloc_id}"},
            )

        payment_already_refunded = session.scalar(
            select(func.coalesce(func.sum(PaymentRefund.amount), Decimal("0.00"))).where(
                PaymentRefund.tenant_id == tenant_ctx.tenant_id,
                PaymentRefund.payment_id == payment.id,
                PaymentRefund.status != "FAILED",
            )
        ) or Decimal("0.00")
        if payment_already_refunded + total_refund_amount > payment.amount:
            raise AuthError(
                "Total refunded amount cannot exceed original payment amount.",
                status_code=422,
                code="refund_exceeds_payment",
            )

        locked_allocs = list(
            session.scalars(
                select(PaymentAllocation)
                .where(
                    PaymentAllocation.tenant_id == tenant_ctx.tenant_id,
                    PaymentAllocation.payment_id == payment.id,
                    PaymentAllocation.id.in_(sorted_alloc_ids),
                )
                .order_by(PaymentAllocation.id.asc())
            ).all()
        )
        if len(locked_allocs) != len(sorted_alloc_ids):
            raise AuthError(
                "One or more payment allocations were not found on this payment.",
                status_code=404,
            )

        for alloc in locked_allocs:
            requested = req_by_alloc[alloc.id]
            already_refunded = session.scalar(
                select(func.coalesce(func.sum(PaymentRefundAllocation.amount), Decimal("0.00")))
                .join(
                    PaymentRefund,
                    PaymentRefund.id == PaymentRefundAllocation.payment_refund_id,
                )
                .where(
                    PaymentRefundAllocation.tenant_id == tenant_ctx.tenant_id,
                    PaymentRefundAllocation.payment_allocation_id == alloc.id,
                    PaymentRefund.status != "FAILED",
                )
            ) or Decimal("0.00")

            if already_refunded + requested > alloc.amount:
                raise AuthError(
                    f"Cumulative refunds ({already_refunded + requested}) exceed allocation "
                    f"amount ({alloc.amount}).",
                    status_code=422,
                    code="refund_exceeds_allocation",
                )

        refund = PaymentRefund(
            tenant_id=tenant_ctx.tenant_id,
            payment_id=payment.id,
            refund_type=refund_type,
            amount=total_refund_amount,
            currency_code=payment.currency_code,
            reason=reason.strip(),
            status="RECORDED",
            provider_reference=provider_reference.strip() if provider_reference else None,
            approved_by_user_id=tenant_ctx.user_id,
        )
        session.add(refund)
        session.flush()

        for alloc in locked_allocs:
            session.add(
                PaymentRefundAllocation(
                    tenant_id=tenant_ctx.tenant_id,
                    payment_refund_id=refund.id,
                    payment_allocation_id=alloc.id,
                    amount=req_by_alloc[alloc.id],
                    currency_code=payment.currency_code,
                )
            )
            if alloc.allocation_type == "PACKAGE_PURCHASE":
                link = session.scalar(
                    select(SubscriptionAllocation).where(
                        SubscriptionAllocation.tenant_id == tenant_ctx.tenant_id,
                        SubscriptionAllocation.payment_allocation_id == alloc.id,
                    )
                )
                if link is not None:
                    affected_sub_ids.append(link.subscription_id)

        session.add(
            OutboxEvent(
                tenant_id=tenant_ctx.tenant_id,
                event_type="payment.refund_recorded",
                aggregate_type="payment_refund",
                aggregate_id=str(refund.id),
                payload_json={
                    "refund_id": str(refund.id),
                    "payment_id": str(payment.id),
                    "refund_type": refund.refund_type,
                    "amount": str(refund.amount),
                    "currency_code": refund.currency_code,
                    "allocations": [
                        {"payment_allocation_id": str(a.id), "amount": str(req_by_alloc[a.id])}
                        for a in locked_allocs
                    ],
                },
                status="PENDING",
            )
        )
        enqueue_scheduler_tenant(
            session, tenant_id=tenant_ctx.tenant_id, queue_kind="OUTBOX_PENDING"
        )
        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="payment.allocated_refund_recorded",
                resource_type="payment_refund",
                resource_id=str(refund.id),
                request_id=request_id,
                metadata_json={
                    "payment_id": str(payment.id),
                    "refund_type": refund.refund_type,
                    "total_amount": str(total_refund_amount),
                },
            )
        )
        session.flush()

        # Immediately apply synchronous RADIUS revocation & enqueue CoA disconnect jobs.
        disc_jobs = apply_refund_consequences_in_tx(
            session,
            tenant_id=tenant_ctx.tenant_id,
            refund_id=refund.id,
            actor_user_id=tenant_ctx.user_id,
            request_id=request_id,
        )
        disc_job_ids = [j.id for j in disc_jobs]
        session.refresh(refund)

    for jid in disc_job_ids:
        execute_provisioning_job(
            session_factory,
            settings=settings,
            coa_adapter=coa_adapter,
            tenant_ctx=tenant_ctx,
            job_id=jid,
            request_id=request_id,
        )

    return AllocatedRefundResult(refund=refund, affected_subscription_ids=affected_sub_ids)
