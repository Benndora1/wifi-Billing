"""Tenant-scoped, read-only financial & subscription reconciliation engine (M11.4).

Architecture guarantees:
- Strictly read-only against all financial, payment, refund, subscription, and provisioning tables.
- Findings and run telemetry are persisted separately in `reconciliation_runs` and
  `reconciliation_findings` under PostgreSQL RLS + FORCE ROW LEVEL SECURITY.
- Zero routine BYPASSRLS; zero external network calls inside DB transactions.
- Bounded keyset-paginated batches inside short transactions avoid long-running locks.
- Partial unique index on `reconciliation_runs (tenant_id) WHERE status = 'RUNNING'`
  safely prevents duplicate concurrent runs per tenant.
- Idempotent finding persistence keyed by `(tenant_id, dedup_key)`.
- Never mutates source financial records, never auto-allocates, auto-refunds, or requeues jobs.
"""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.modules.audit.models import AuditLog
from app.modules.identity.service import AuthError, ConflictError
from app.modules.monitoring.models import ReconciliationFinding, ReconciliationRun
from app.modules.packages.models import PackageSnapshot
from app.modules.payments.models import (
    Payment,
    PaymentAllocation,
    PaymentIntent,
    PaymentRefund,
)
from app.modules.subscriptions.models import (
    AccountingAnomaly,
    PaymentRefundAllocation,
    ProvisioningJob,
    Subscription,
    SubscriptionAllocation,
)

logger = logging.getLogger(__name__)
ALL_RULE_GROUPS: tuple[str, ...] = ("payments", "refunds", "subscriptions", "provisioning")
ZERO = Decimal("0.00")


class RunLeaseLostError(RuntimeError):
    """Raised when a reconciliation worker loses RUNNING lease ownership of its run."""


@dataclass(frozen=True, slots=True)
class FindingDraft:
    rule_code: str
    classification: str  # DETERMINISTIC | POTENTIAL | INFORMATIONAL | REQUIRES_MANUAL_REVIEW
    severity: str  # LOW | MEDIUM | HIGH | CRITICAL
    resource_type: str
    resource_id: str
    summary: str
    evidence_json: dict[str, Any]
    expected_value: str | None = None
    actual_value: str | None = None
    currency_code: str | None = None

    @property
    def dedup_key(self) -> str:
        return f"{self.rule_code}:{self.resource_type}:{self.resource_id}"


@dataclass(slots=True)
class GroupEvalStats:
    records_inspected: int = 0
    findings_created: int = 0
    findings_updated: int = 0
    findings_reopened: int = 0


def _q(val: Decimal | None) -> Decimal:
    return (val or ZERO).quantize(Decimal("0.01"))


def _acquire_run_lease_lock_in_tx(
    session: Session,
    *,
    tenant_id: UUID,
    run_id: UUID,
    lease_token: UUID,
) -> None:
    """Lock the RUNNING reconciliation_runs row FOR UPDATE and verify lease ownership.

    Holding this row lock throughout the batch transaction prevents stale-run recovery
    (`FOR UPDATE SKIP LOCKED`) from reclaiming an actively executing batch, and ensures a
    zombie task that already lost ownership fails immediately before any writes.
    """
    locked_id = session.scalar(
        select(ReconciliationRun.id)
        .where(
            ReconciliationRun.tenant_id == tenant_id,
            ReconciliationRun.id == run_id,
            ReconciliationRun.status == "RUNNING",
            ReconciliationRun.lease_token == lease_token,
        )
        .with_for_update()
    )
    if locked_id is None:
        raise RunLeaseLostError(
            f"Reconciliation run {run_id} lost RUNNING lease ownership; aborting batch."
        )


def _refresh_run_lease_in_tx(
    session: Session,
    *,
    tenant_id: UUID,
    run_id: UUID,
    lease_token: UUID,
) -> None:
    """Update `last_progress_at` at the end of a completed batch before commit."""
    result = session.execute(
        update(ReconciliationRun)
        .where(
            ReconciliationRun.tenant_id == tenant_id,
            ReconciliationRun.id == run_id,
            ReconciliationRun.status == "RUNNING",
            ReconciliationRun.lease_token == lease_token,
        )
        .values(last_progress_at=datetime.now(UTC))
    )
    if result.rowcount != 1:
        raise RunLeaseLostError(
            f"Reconciliation run {run_id} lost RUNNING lease ownership before commit."
        )


@contextmanager
def _fenced_batch_transaction(
    session_factory: sessionmaker[Session],
    tenant_ctx: VerifiedTenantContext,
    *,
    run_id: UUID,
    lease_token: UUID,
) -> Iterator[Session]:
    """Run one tenant-scoped batch with active lease locking and end-of-batch progress update."""
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        _acquire_run_lease_lock_in_tx(
            session,
            tenant_id=tenant_ctx.tenant_id,
            run_id=run_id,
            lease_token=lease_token,
        )
        yield session
        # Record completed batch progress immediately before transaction commit.
        _refresh_run_lease_in_tx(
            session,
            tenant_id=tenant_ctx.tenant_id,
            run_id=run_id,
            lease_token=lease_token,
        )


def _upsert_findings_in_tx(
    session: Session,
    *,
    tenant_id: UUID,
    run_id: UUID,
    lease_token: UUID,
    drafts: list[FindingDraft],
    now: datetime,
) -> tuple[int, int, int]:
    """Verify run lease ownership and idempotently persist findings."""
    _acquire_run_lease_lock_in_tx(
        session,
        tenant_id=tenant_id,
        run_id=run_id,
        lease_token=lease_token,
    )
    if not drafts:
        return 0, 0, 0

    created = 0
    updated = 0
    reopened = 0

    # Collapse any duplicates within the same batch deterministically
    unique_by_key: dict[str, FindingDraft] = {d.dedup_key: d for d in drafts}
    keys = list(unique_by_key.keys())

    existing_rows = session.scalars(
        select(ReconciliationFinding)
        .where(
            ReconciliationFinding.tenant_id == tenant_id,
            ReconciliationFinding.dedup_key.in_(keys),
        )
        .with_for_update()
    ).all()
    existing_map = {row.dedup_key: row for row in existing_rows}

    for key, draft in unique_by_key.items():
        existing = existing_map.get(key)
        if existing is None:
            session.add(
                ReconciliationFinding(
                    tenant_id=tenant_id,
                    dedup_key=key,
                    rule_code=draft.rule_code,
                    classification=draft.classification,
                    severity=draft.severity,
                    resource_type=draft.resource_type,
                    resource_id=draft.resource_id,
                    summary=draft.summary[:500],
                    evidence_json=draft.evidence_json,
                    expected_value=draft.expected_value,
                    actual_value=draft.actual_value,
                    currency_code=draft.currency_code,
                    resolution_status="OPEN",
                    first_detected_at=now,
                    last_detected_at=now,
                    last_run_id=run_id,
                    occurrence_count=1,
                )
            )
            created += 1
        else:
            existing.classification = draft.classification
            existing.severity = draft.severity
            existing.summary = draft.summary[:500]
            existing.evidence_json = draft.evidence_json
            existing.expected_value = draft.expected_value
            existing.actual_value = draft.actual_value
            existing.currency_code = draft.currency_code
            existing.last_detected_at = now
            existing.last_run_id = run_id
            existing.occurrence_count += 1
            if existing.resolution_status in ("RESOLVED", "DISMISSED"):
                existing.resolution_status = "OPEN"
                existing.resolved_at = None
                existing.resolved_by_user_id = None
                reopened += 1
            else:
                updated += 1

    session.flush()
    return created, updated, reopened


# ---------------------------------------------------------------------------
# Rule Group A: Payment & PaymentIntent Reconciliation
# ---------------------------------------------------------------------------
def _evaluate_payment_rules(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    run_id: UUID,
    lease_token: UUID,
    batch_size: int,
    settings: Settings,
    now: datetime,
) -> GroupEvalStats:
    del settings
    stats = GroupEvalStats()

    # 1. Inspect confirmed PaymentIntents (keyset pagination by id)
    last_intent_id: UUID | None = None
    while True:
        with _fenced_batch_transaction(
            session_factory, tenant_ctx, run_id=run_id, lease_token=lease_token
        ) as session:
            stmt = (
                select(PaymentIntent)
                .where(PaymentIntent.tenant_id == tenant_ctx.tenant_id)
                .order_by(PaymentIntent.id.asc())
                .limit(batch_size)
            )
            if last_intent_id is not None:
                stmt = stmt.where(PaymentIntent.id > last_intent_id)
            intents = list(session.scalars(stmt).all())
            if not intents:
                break
            last_intent_id = intents[-1].id
            stats.records_inspected += len(intents)

            intent_ids = [i.id for i in intents]
            payments_by_intent: dict[UUID, list[Payment]] = {}
            for p in session.scalars(
                select(Payment).where(
                    Payment.tenant_id == tenant_ctx.tenant_id,
                    Payment.payment_intent_id.in_(intent_ids),
                )
            ).all():
                if p.payment_intent_id is not None:
                    payments_by_intent.setdefault(p.payment_intent_id, []).append(p)

            drafts: list[FindingDraft] = []
            for intent in intents:
                linked = payments_by_intent.get(intent.id, [])
                if intent.status == "CONFIRMED" and not linked:
                    drafts.append(
                        FindingDraft(
                            rule_code="PAY_INTENT_CONFIRMED_MISSING_PAYMENT",
                            classification="DETERMINISTIC",
                            severity="CRITICAL",
                            resource_type="payment_intent",
                            resource_id=str(intent.id),
                            summary="Payment intent is CONFIRMED but has no payment ledger record.",
                            evidence_json={
                                "payment_intent_id": str(intent.id),
                                "internal_reference": intent.internal_reference,
                                "intent_status": intent.status,
                                "expected_amount": str(_q(intent.expected_amount)),
                            },
                            expected_value="1 payment record",
                            actual_value="0 payment records",
                            currency_code=intent.currency_code,
                        )
                    )
            c, u, r = _upsert_findings_in_tx(
                session,
                tenant_id=tenant_ctx.tenant_id,
                run_id=run_id,
                lease_token=lease_token,
                drafts=drafts,
                now=now,
            )
            stats.findings_created += c
            stats.findings_updated += u
            stats.findings_reopened += r
            if len(intents) < batch_size:
                break

    # 2. Inspect Payments, PaymentAllocations, Overpayments & Refunds vs Payment
    last_payment_id: UUID | None = None
    while True:
        with _fenced_batch_transaction(
            session_factory, tenant_ctx, run_id=run_id, lease_token=lease_token
        ) as session:
            stmt_p = (
                select(Payment)
                .where(Payment.tenant_id == tenant_ctx.tenant_id)
                .order_by(Payment.id.asc())
                .limit(batch_size)
            )
            if last_payment_id is not None:
                stmt_p = stmt_p.where(Payment.id > last_payment_id)
            payments = list(session.scalars(stmt_p).all())
            if not payments:
                break
            last_payment_id = payments[-1].id
            stats.records_inspected += len(payments)

            pay_ids = [p.id for p in payments]
            intent_ids = [p.payment_intent_id for p in payments if p.payment_intent_id is not None]

            intents_map: dict[UUID, PaymentIntent] = {}
            if intent_ids:
                for i in session.scalars(
                    select(PaymentIntent).where(
                        PaymentIntent.tenant_id == tenant_ctx.tenant_id,
                        PaymentIntent.id.in_(intent_ids),
                    )
                ).all():
                    intents_map[i.id] = i

            allocs_by_pay: dict[UUID, list[PaymentAllocation]] = {}
            for a in session.scalars(
                select(PaymentAllocation).where(
                    PaymentAllocation.tenant_id == tenant_ctx.tenant_id,
                    PaymentAllocation.payment_id.in_(pay_ids),
                )
            ).all():
                allocs_by_pay.setdefault(a.payment_id, []).append(a)

            refund_totals_by_pay: dict[UUID, Decimal] = {}
            for pid, r_sum in session.execute(
                select(
                    PaymentRefund.payment_id,
                    func.coalesce(func.sum(PaymentRefund.amount), ZERO),
                )
                .where(
                    PaymentRefund.tenant_id == tenant_ctx.tenant_id,
                    PaymentRefund.payment_id.in_(pay_ids),
                    PaymentRefund.status != "FAILED",
                )
                .group_by(PaymentRefund.payment_id)
            ).all():
                refund_totals_by_pay[pid] = _q(r_sum)

            drafts = []
            for pay in payments:
                pay_amt = _q(pay.amount)
                allocs = allocs_by_pay.get(pay.id, [])
                intent_opt = (
                    intents_map.get(pay.payment_intent_id) if pay.payment_intent_id else None
                )

                # A1: Confirmed/Overpaid payment missing allocations (skip late recon callbacks)
                is_late_recon = (
                    intent_opt is not None and intent_opt.status == "RECONCILIATION_REQUIRED"
                )
                if pay.settlement_status in ("CONFIRMED", "OVERPAID") and not is_late_recon:
                    if not allocs:
                        drafts.append(
                            FindingDraft(
                                rule_code="PAY_CONFIRMED_MISSING_ALLOCATION",
                                classification="DETERMINISTIC",
                                severity="HIGH",
                                resource_type="payment",
                                resource_id=str(pay.id),
                                summary="Confirmed payment has no payment allocations.",
                                evidence_json={
                                    "payment_id": str(pay.id),
                                    "payment_intent_id": (
                                        str(pay.payment_intent_id)
                                        if pay.payment_intent_id
                                        else None
                                    ),
                                    "settlement_status": pay.settlement_status,
                                    "payment_amount": str(pay_amt),
                                },
                                expected_value=str(pay_amt),
                                actual_value="0.00",
                                currency_code=pay.currency_code,
                            )
                        )
                    else:
                        # A2: Allocation sum mismatch vs confirmed payment amount
                        alloc_sum = _q(
                            sum(
                                (
                                    a.amount
                                    for a in allocs
                                    if a.allocation_type
                                    in ("PACKAGE_PURCHASE", "OVERPAYMENT_CREDIT")
                                ),
                                ZERO,
                            )
                        )
                        if alloc_sum != pay_amt:
                            drafts.append(
                                FindingDraft(
                                    rule_code="PAY_ALLOCATION_TOTAL_MISMATCH",
                                    classification="DETERMINISTIC",
                                    severity="CRITICAL",
                                    resource_type="payment",
                                    resource_id=str(pay.id),
                                    summary=(
                                        "Sum of payment allocations does not match confirmed "
                                        "payment amount."
                                    ),
                                    evidence_json={
                                        "payment_id": str(pay.id),
                                        "settlement_status": pay.settlement_status,
                                        "payment_amount": str(pay_amt),
                                        "allocated_total": str(alloc_sum),
                                        "allocation_ids": [str(a.id) for a in allocs],
                                    },
                                    expected_value=str(pay_amt),
                                    actual_value=str(alloc_sum),
                                    currency_code=pay.currency_code,
                                )
                            )

                # A3: Payment vs originating PaymentIntent consistency
                if intent_opt is not None:
                    exp_amt = _q(intent_opt.expected_amount)
                    mismatch_reasons: list[str] = []
                    if pay.currency_code != intent_opt.currency_code:
                        mismatch_reasons.append("currency_mismatch")
                    if pay.settlement_status == "CONFIRMED" and pay_amt != exp_amt:
                        mismatch_reasons.append("confirmed_amount_mismatch")
                    if pay.settlement_status == "OVERPAID" and pay_amt <= exp_amt:
                        mismatch_reasons.append("overpaid_not_greater_than_expected")
                    if pay.settlement_status == "UNDERPAID" and pay_amt >= exp_amt:
                        mismatch_reasons.append("underpaid_not_less_than_expected")
                    if pay.settlement_status in ("CONFIRMED", "OVERPAID") and (
                        intent_opt.status not in ("CONFIRMED", "RECONCILIATION_REQUIRED")
                    ):
                        mismatch_reasons.append("intent_status_inconsistent")

                    if mismatch_reasons:
                        drafts.append(
                            FindingDraft(
                                rule_code="PAY_INTENT_CONSISTENCY_MISMATCH",
                                classification="DETERMINISTIC",
                                severity="HIGH",
                                resource_type="payment",
                                resource_id=str(pay.id),
                                summary=(
                                    "Payment record is inconsistent with originating "
                                    "payment intent."
                                ),
                                evidence_json={
                                    "payment_id": str(pay.id),
                                    "payment_intent_id": str(intent_opt.id),
                                    "reasons": mismatch_reasons,
                                    "settlement_status": pay.settlement_status,
                                    "intent_status": intent_opt.status,
                                    "payment_amount": str(pay_amt),
                                    "expected_amount": str(exp_amt),
                                },
                                expected_value=f"{exp_amt} {intent_opt.currency_code}",
                                actual_value=(
                                    f"{pay_amt} {pay.currency_code} ({pay.settlement_status})"
                                ),
                                currency_code=pay.currency_code,
                            )
                        )

                    # A4: M9 Overpayment policy validation (valid overpayments -> 0 findings)
                    if pay.settlement_status == "OVERPAID" and not is_late_recon and allocs:
                        pkg_sum = _q(
                            sum(
                                (
                                    a.amount
                                    for a in allocs
                                    if a.allocation_type == "PACKAGE_PURCHASE"
                                ),
                                ZERO,
                            )
                        )
                        credit_sum = _q(
                            sum(
                                (
                                    a.amount
                                    for a in allocs
                                    if a.allocation_type == "OVERPAYMENT_CREDIT"
                                ),
                                ZERO,
                            )
                        )
                        expected_excess = _q(pay_amt - exp_amt)
                        if pkg_sum != exp_amt or credit_sum != expected_excess:
                            drafts.append(
                                FindingDraft(
                                    rule_code="PAY_OVERPAYMENT_ALLOCATION_INVALID",
                                    classification="DETERMINISTIC",
                                    severity="HIGH",
                                    resource_type="payment",
                                    resource_id=str(pay.id),
                                    summary=(
                                        "Overpaid payment allocations violate M9 split "
                                        "(expected -> PACKAGE_PURCHASE, "
                                        "excess -> OVERPAYMENT_CREDIT)."
                                    ),
                                    evidence_json={
                                        "payment_id": str(pay.id),
                                        "payment_intent_id": str(intent_opt.id),
                                        "expected_purchase": str(exp_amt),
                                        "actual_purchase": str(pkg_sum),
                                        "expected_overpayment_credit": str(expected_excess),
                                        "actual_overpayment_credit": str(credit_sum),
                                    },
                                    expected_value=(
                                        f"purchase={exp_amt}, credit={expected_excess}"
                                    ),
                                    actual_value=f"purchase={pkg_sum}, credit={credit_sum}",
                                    currency_code=pay.currency_code,
                                )
                            )

                # A5: Unexpected OVERPAYMENT_CREDIT on non-OVERPAID payment
                credit_allocs = [a for a in allocs if a.allocation_type == "OVERPAYMENT_CREDIT"]
                if credit_allocs and pay.settlement_status != "OVERPAID":
                    drafts.append(
                        FindingDraft(
                            rule_code="PAY_UNEXPECTED_OVERPAYMENT_CREDIT",
                            classification="DETERMINISTIC",
                            severity="MEDIUM",
                            resource_type="payment",
                            resource_id=str(pay.id),
                            summary="OVERPAYMENT_CREDIT allocation exists on non-OVERPAID payment.",
                            evidence_json={
                                "payment_id": str(pay.id),
                                "settlement_status": pay.settlement_status,
                                "credit_allocation_ids": [str(a.id) for a in credit_allocs],
                            },
                            expected_value="0 OVERPAYMENT_CREDIT allocations",
                            actual_value=f"{len(credit_allocs)} OVERPAYMENT_CREDIT allocations",
                            currency_code=pay.currency_code,
                        )
                    )

                # A6: Duplicate PACKAGE_PURCHASE allocations on the same payment + target
                purchase_targets: dict[str, list[UUID]] = {}
                for a in allocs:
                    if a.allocation_type == "PACKAGE_PURCHASE":
                        tkey = f"{a.target_resource_type}:{a.target_resource_id}"
                        purchase_targets.setdefault(tkey, []).append(a.id)
                dup_targets = {k: v for k, v in purchase_targets.items() if len(v) > 1}
                if dup_targets:
                    drafts.append(
                        FindingDraft(
                            rule_code="PAY_DUPLICATE_PURCHASE_ALLOCATION",
                            classification="POTENTIAL",
                            severity="HIGH",
                            resource_type="payment",
                            resource_id=str(pay.id),
                            summary=(
                                "Multiple PACKAGE_PURCHASE allocations target the same resource."
                            ),
                            evidence_json={
                                "payment_id": str(pay.id),
                                "duplicate_targets": {
                                    k: [str(i) for i in v] for k, v in dup_targets.items()
                                },
                            },
                            expected_value="1 PACKAGE_PURCHASE allocation per target",
                            actual_value=f"{len(dup_targets)} duplicated target(s)",
                            currency_code=pay.currency_code,
                        )
                    )

                # A7: Cumulative non-failed refunds exceed payment amount
                total_refunded = refund_totals_by_pay.get(pay.id, ZERO)
                if total_refunded > pay_amt:
                    drafts.append(
                        FindingDraft(
                            rule_code="PAY_REFUND_EXCEEDS_PAYMENT",
                            classification="DETERMINISTIC",
                            severity="CRITICAL",
                            resource_type="payment",
                            resource_id=str(pay.id),
                            summary=(
                                "Cumulative non-failed refunds exceed confirmed payment amount."
                            ),
                            evidence_json={
                                "payment_id": str(pay.id),
                                "payment_amount": str(pay_amt),
                                "total_refunded": str(total_refunded),
                            },
                            expected_value=f"<= {pay_amt}",
                            actual_value=str(total_refunded),
                            currency_code=pay.currency_code,
                        )
                    )

            c, u, r = _upsert_findings_in_tx(
                session,
                tenant_id=tenant_ctx.tenant_id,
                run_id=run_id,
                lease_token=lease_token,
                drafts=drafts,
                now=now,
            )
            stats.findings_created += c
            stats.findings_updated += u
            stats.findings_reopened += r
            if len(payments) < batch_size:
                break

    return stats


# ---------------------------------------------------------------------------
# Rule Group B: Refund & Refund Allocation Reconciliation
# ---------------------------------------------------------------------------
def _evaluate_refund_rules(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    run_id: UUID,
    lease_token: UUID,
    batch_size: int,
    settings: Settings,
    now: datetime,
) -> GroupEvalStats:
    del settings
    stats = GroupEvalStats()

    # 1. Inspect PaymentRefunds vs PaymentRefundAllocations
    last_refund_id: UUID | None = None
    while True:
        with _fenced_batch_transaction(
            session_factory, tenant_ctx, run_id=run_id, lease_token=lease_token
        ) as session:
            stmt = (
                select(PaymentRefund)
                .where(PaymentRefund.tenant_id == tenant_ctx.tenant_id)
                .order_by(PaymentRefund.id.asc())
                .limit(batch_size)
            )
            if last_refund_id is not None:
                stmt = stmt.where(PaymentRefund.id > last_refund_id)
            refunds = list(session.scalars(stmt).all())
            if not refunds:
                break
            last_refund_id = refunds[-1].id
            stats.records_inspected += len(refunds)

            refund_ids = [r.id for r in refunds]
            r_allocs_by_refund: dict[UUID, list[PaymentRefundAllocation]] = {}
            source_alloc_ids: set[UUID] = set()
            for ra in session.scalars(
                select(PaymentRefundAllocation).where(
                    PaymentRefundAllocation.tenant_id == tenant_ctx.tenant_id,
                    PaymentRefundAllocation.payment_refund_id.in_(refund_ids),
                )
            ).all():
                r_allocs_by_refund.setdefault(ra.payment_refund_id, []).append(ra)
                source_alloc_ids.add(ra.payment_allocation_id)

            source_allocs: dict[UUID, PaymentAllocation] = {}
            if source_alloc_ids:
                for pa in session.scalars(
                    select(PaymentAllocation).where(
                        PaymentAllocation.tenant_id == tenant_ctx.tenant_id,
                        PaymentAllocation.id.in_(source_alloc_ids),
                    )
                ).all():
                    source_allocs[pa.id] = pa

            drafts: list[FindingDraft] = []
            for refund in refunds:
                if refund.status == "FAILED":
                    continue
                r_allocs = r_allocs_by_refund.get(refund.id, [])
                r_amt = _q(refund.amount)
                alloc_sum = _q(sum((ra.amount for ra in r_allocs), ZERO))

                # B1: Refund amount inconsistent with sum of refund allocations
                if alloc_sum != r_amt:
                    drafts.append(
                        FindingDraft(
                            rule_code="REFUND_ALLOCATION_TOTAL_MISMATCH",
                            classification="DETERMINISTIC",
                            severity="CRITICAL",
                            resource_type="payment_refund",
                            resource_id=str(refund.id),
                            summary="Refund amount does not equal sum of its refund allocations.",
                            evidence_json={
                                "payment_refund_id": str(refund.id),
                                "payment_id": str(refund.payment_id),
                                "refund_status": refund.status,
                                "refund_amount": str(r_amt),
                                "refund_allocation_total": str(alloc_sum),
                                "refund_allocation_count": len(r_allocs),
                            },
                            expected_value=str(r_amt),
                            actual_value=str(alloc_sum),
                            currency_code=refund.currency_code,
                        )
                    )

                # B2: Refund allocation references an allocation belonging to a different payment
                # B3: Duplicate refund allocation links for (refund_id, payment_allocation_id)
                seen_alloc_counts: dict[UUID, int] = {}
                for ra in r_allocs:
                    seen_alloc_counts[ra.payment_allocation_id] = (
                        seen_alloc_counts.get(ra.payment_allocation_id, 0) + 1
                    )
                    src = source_allocs.get(ra.payment_allocation_id)
                    if src is None or src.payment_id != refund.payment_id:
                        drafts.append(
                            FindingDraft(
                                rule_code="REFUND_ALLOCATION_PAYMENT_MISMATCH",
                                classification="DETERMINISTIC",
                                severity="CRITICAL",
                                resource_type="payment_refund_allocation",
                                resource_id=str(ra.id),
                                summary=(
                                    "Refund allocation references a payment allocation from "
                                    "a different payment."
                                ),
                                evidence_json={
                                    "payment_refund_allocation_id": str(ra.id),
                                    "payment_refund_id": str(refund.id),
                                    "refund_payment_id": str(refund.payment_id),
                                    "payment_allocation_id": str(ra.payment_allocation_id),
                                    "source_allocation_payment_id": (
                                        str(src.payment_id) if src else None
                                    ),
                                },
                                expected_value=str(refund.payment_id),
                                actual_value=str(src.payment_id) if src else "missing",
                                currency_code=refund.currency_code,
                            )
                        )

                dups = [str(aid) for aid, cnt in seen_alloc_counts.items() if cnt > 1]
                if dups:
                    drafts.append(
                        FindingDraft(
                            rule_code="REFUND_DUPLICATE_ALLOCATION_LINK",
                            classification="POTENTIAL",
                            severity="MEDIUM",
                            resource_type="payment_refund",
                            resource_id=str(refund.id),
                            summary="Duplicate refund allocation rows target the same allocation.",
                            evidence_json={
                                "payment_refund_id": str(refund.id),
                                "duplicated_payment_allocation_ids": dups,
                            },
                            expected_value="1 refund allocation per source allocation",
                            actual_value=f"{len(dups)} duplicated source allocation(s)",
                            currency_code=refund.currency_code,
                        )
                    )

            c, u, r = _upsert_findings_in_tx(
                session,
                tenant_id=tenant_ctx.tenant_id,
                run_id=run_id,
                lease_token=lease_token,
                drafts=drafts,
                now=now,
            )
            stats.findings_created += c
            stats.findings_updated += u
            stats.findings_reopened += r
            if len(refunds) < batch_size:
                break

    # 2. Inspect cumulative non-failed refund allocations per PaymentAllocation
    last_alloc_id: UUID | None = None
    while True:
        with _fenced_batch_transaction(
            session_factory, tenant_ctx, run_id=run_id, lease_token=lease_token
        ) as session:
            stmt_a = (
                select(PaymentAllocation)
                .where(PaymentAllocation.tenant_id == tenant_ctx.tenant_id)
                .order_by(PaymentAllocation.id.asc())
                .limit(batch_size)
            )
            if last_alloc_id is not None:
                stmt_a = stmt_a.where(PaymentAllocation.id > last_alloc_id)
            allocs = list(session.scalars(stmt_a).all())
            if not allocs:
                break
            last_alloc_id = allocs[-1].id
            stats.records_inspected += len(allocs)

            a_ids = [a.id for a in allocs]
            refunded_by_alloc: dict[UUID, Decimal] = {}
            for aid, r_sum in session.execute(
                select(
                    PaymentRefundAllocation.payment_allocation_id,
                    func.coalesce(func.sum(PaymentRefundAllocation.amount), ZERO),
                )
                .join(
                    PaymentRefund,
                    PaymentRefund.id == PaymentRefundAllocation.payment_refund_id,
                )
                .where(
                    PaymentRefundAllocation.tenant_id == tenant_ctx.tenant_id,
                    PaymentRefundAllocation.payment_allocation_id.in_(a_ids),
                    PaymentRefund.status != "FAILED",
                )
                .group_by(PaymentRefundAllocation.payment_allocation_id)
            ).all():
                refunded_by_alloc[aid] = _q(r_sum)

            drafts = []
            for alloc in allocs:
                alloc_amt = _q(alloc.amount)
                refunded_amt = refunded_by_alloc.get(alloc.id, ZERO)
                if refunded_amt > alloc_amt:
                    drafts.append(
                        FindingDraft(
                            rule_code="REFUND_EXCEEDS_SOURCE_ALLOCATION",
                            classification="DETERMINISTIC",
                            severity="CRITICAL",
                            resource_type="payment_allocation",
                            resource_id=str(alloc.id),
                            summary=(
                                "Cumulative non-failed refund allocations exceed eligible "
                                "source allocation amount."
                            ),
                            evidence_json={
                                "payment_allocation_id": str(alloc.id),
                                "payment_id": str(alloc.payment_id),
                                "allocation_type": alloc.allocation_type,
                                "allocation_amount": str(alloc_amt),
                                "cumulative_refunded": str(refunded_amt),
                            },
                            expected_value=f"<= {alloc_amt}",
                            actual_value=str(refunded_amt),
                            currency_code=alloc.currency_code,
                        )
                    )

            c, u, r = _upsert_findings_in_tx(
                session,
                tenant_id=tenant_ctx.tenant_id,
                run_id=run_id,
                lease_token=lease_token,
                drafts=drafts,
                now=now,
            )
            stats.findings_created += c
            stats.findings_updated += u
            stats.findings_reopened += r
            if len(allocs) < batch_size:
                break

    return stats


# ---------------------------------------------------------------------------
# Rule Group C: Subscription & Lifecycle Policy Reconciliation
# ---------------------------------------------------------------------------
def _evaluate_subscription_rules(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    run_id: UUID,
    lease_token: UUID,
    batch_size: int,
    settings: Settings,
    now: datetime,
) -> GroupEvalStats:
    stats = GroupEvalStats()
    entitled_statuses = ("PENDING_ACTIVATION", "READY_FOR_FIRST_USE", "SCHEDULED", "ACTIVE")
    stuck_cutoff = now - timedelta(seconds=settings.stuck_job_threshold_seconds)

    # 1. Inspect subscriptions in bounded batches
    last_sub_id: UUID | None = None
    while True:
        with _fenced_batch_transaction(
            session_factory, tenant_ctx, run_id=run_id, lease_token=lease_token
        ) as session:
            stmt = (
                select(Subscription)
                .where(Subscription.tenant_id == tenant_ctx.tenant_id)
                .order_by(Subscription.id.asc())
                .limit(batch_size)
            )
            if last_sub_id is not None:
                stmt = stmt.where(Subscription.id > last_sub_id)
            subs = list(session.scalars(stmt).all())
            if not subs:
                break
            last_sub_id = subs[-1].id
            stats.records_inspected += len(subs)

            sub_ids = [s.id for s in subs]
            snap_ids = list({s.package_snapshot_id for s in subs})

            snapshots_map: dict[UUID, PackageSnapshot] = {
                sn.id: sn
                for sn in session.scalars(
                    select(PackageSnapshot).where(
                        PackageSnapshot.tenant_id == tenant_ctx.tenant_id,
                        PackageSnapshot.id.in_(snap_ids),
                    )
                ).all()
            }

            sub_allocs_by_sub: dict[UUID, list[SubscriptionAllocation]] = {}
            pay_alloc_ids: set[UUID] = set()
            for sa in session.scalars(
                select(SubscriptionAllocation).where(
                    SubscriptionAllocation.tenant_id == tenant_ctx.tenant_id,
                    SubscriptionAllocation.subscription_id.in_(sub_ids),
                )
            ).all():
                sub_allocs_by_sub.setdefault(sa.subscription_id, []).append(sa)
                pay_alloc_ids.add(sa.payment_allocation_id)

            pay_allocs_map: dict[UUID, PaymentAllocation] = {}
            refunded_by_pa: dict[UUID, Decimal] = {}
            if pay_alloc_ids:
                for pa_row in session.scalars(
                    select(PaymentAllocation).where(
                        PaymentAllocation.tenant_id == tenant_ctx.tenant_id,
                        PaymentAllocation.id.in_(pay_alloc_ids),
                    )
                ).all():
                    pay_allocs_map[pa_row.id] = pa_row

                for paid, r_sum in session.execute(
                    select(
                        PaymentRefundAllocation.payment_allocation_id,
                        func.coalesce(func.sum(PaymentRefundAllocation.amount), ZERO),
                    )
                    .join(
                        PaymentRefund,
                        PaymentRefund.id == PaymentRefundAllocation.payment_refund_id,
                    )
                    .where(
                        PaymentRefundAllocation.tenant_id == tenant_ctx.tenant_id,
                        PaymentRefundAllocation.payment_allocation_id.in_(pay_alloc_ids),
                        PaymentRefund.status != "FAILED",
                    )
                    .group_by(PaymentRefundAllocation.payment_allocation_id)
                ).all():
                    refunded_by_pa[paid] = _q(r_sum)

            drafts: list[FindingDraft] = []
            for sub in subs:
                snap = snapshots_map.get(sub.package_snapshot_id)
                sub_allocs = sub_allocs_by_sub.get(sub.id, [])

                # C1: Active / entitled subscription without a valid originating purchase allocation
                if sub.status in entitled_statuses and not sub_allocs:
                    drafts.append(
                        FindingDraft(
                            rule_code="SUB_ACTIVE_MISSING_PURCHASE_ALLOCATION",
                            classification="DETERMINISTIC",
                            severity="HIGH",
                            resource_type="subscription",
                            resource_id=str(sub.id),
                            summary=(
                                "Entitled/active subscription has no originating "
                                "subscription allocation."
                            ),
                            evidence_json={
                                "subscription_id": str(sub.id),
                                "status": sub.status,
                                "package_snapshot_id": str(sub.package_snapshot_id),
                            },
                            expected_value=">= 1 PACKAGE_PURCHASE allocation link",
                            actual_value="0 subscription allocations",
                            currency_code=snap.currency_code if snap else None,
                        )
                    )

                # C2 & C3: Validate each SubscriptionAllocation link
                for sa in sub_allocs:
                    pa = pay_allocs_map.get(sa.payment_allocation_id)
                    if pa is None or pa.allocation_type != "PACKAGE_PURCHASE":
                        drafts.append(
                            FindingDraft(
                                rule_code="SUB_ALLOCATION_INVALID_TYPE",
                                classification="DETERMINISTIC",
                                severity="CRITICAL",
                                resource_type="subscription_allocation",
                                resource_id=str(sa.id),
                                summary=(
                                    "Subscription allocation does not reference a valid "
                                    "PACKAGE_PURCHASE payment allocation."
                                ),
                                evidence_json={
                                    "subscription_allocation_id": str(sa.id),
                                    "subscription_id": str(sub.id),
                                    "payment_allocation_id": str(sa.payment_allocation_id),
                                    "actual_allocation_type": pa.allocation_type if pa else None,
                                },
                                expected_value="PACKAGE_PURCHASE",
                                actual_value=pa.allocation_type if pa else "missing",
                                currency_code=sa.currency_code,
                            )
                        )
                        continue

                    sa_amt = _q(sa.allocated_amount)
                    pa_amt = _q(pa.amount)
                    mismatch = False
                    mismatch_details: dict[str, Any] = {
                        "subscription_allocation_id": str(sa.id),
                        "subscription_id": str(sub.id),
                        "payment_allocation_id": str(pa.id),
                        "allocated_amount": str(sa_amt),
                        "payment_allocation_amount": str(pa_amt),
                    }
                    if sa_amt != pa_amt:
                        mismatch = True
                    if snap is not None and sa_amt != _q(snap.price):
                        mismatch = True
                        mismatch_details["snapshot_price"] = str(_q(snap.price))
                    if (
                        pa.target_resource_type == "package_snapshot"
                        and pa.target_resource_id is not None
                        and pa.target_resource_id != str(sub.package_snapshot_id)
                    ):
                        mismatch = True
                        mismatch_details["allocation_snapshot_id"] = pa.target_resource_id
                        mismatch_details["subscription_snapshot_id"] = str(sub.package_snapshot_id)

                    if mismatch:
                        drafts.append(
                            FindingDraft(
                                rule_code="SUB_ALLOCATION_AMOUNT_OR_SNAPSHOT_MISMATCH",
                                classification="DETERMINISTIC",
                                severity="HIGH",
                                resource_type="subscription",
                                resource_id=str(sub.id),
                                summary=(
                                    "Subscription amount or package snapshot is inconsistent "
                                    "with its originating purchase allocation."
                                ),
                                evidence_json=mismatch_details,
                                expected_value=(
                                    f"price={_q(snap.price)}, snapshot={sub.package_snapshot_id}"
                                    if snap
                                    else str(pa_amt)
                                ),
                                actual_value=(
                                    f"allocated={sa_amt}, target={pa.target_resource_id}"
                                ),
                                currency_code=sa.currency_code,
                            )
                        )

                    # C4: Fully refunded purchase allocation yet subscription still entitled
                    refunded = refunded_by_pa.get(pa.id, ZERO)
                    if sub.status in entitled_statuses and refunded >= pa_amt:
                        drafts.append(
                            FindingDraft(
                                rule_code="SUB_REFUNDED_STILL_ACTIVE",
                                classification="DETERMINISTIC",
                                severity="CRITICAL",
                                resource_type="subscription",
                                resource_id=str(sub.id),
                                summary=(
                                    "Subscription remains entitled/active despite its "
                                    "originating purchase allocation being fully refunded."
                                ),
                                evidence_json={
                                    "subscription_id": str(sub.id),
                                    "subscription_status": sub.status,
                                    "payment_allocation_id": str(pa.id),
                                    "allocation_amount": str(pa_amt),
                                    "refunded_amount": str(refunded),
                                },
                                expected_value="REVOKED or SUSPENDED",
                                actual_value=sub.status,
                                currency_code=pa.currency_code,
                            )
                        )

                # C5: Expired subscription still represented as ACTIVE (time or data exhaustion)
                if sub.status == "ACTIVE":
                    time_expired = sub.expires_at is not None and sub.expires_at < now
                    data_exhausted = (
                        sub.data_allowance_bytes is not None
                        and sub.data_used_bytes >= sub.data_allowance_bytes
                    )
                    if time_expired or data_exhausted:
                        drafts.append(
                            FindingDraft(
                                rule_code="SUB_EXPIRED_STILL_ACTIVE",
                                classification="DETERMINISTIC",
                                severity="HIGH",
                                resource_type="subscription",
                                resource_id=str(sub.id),
                                summary="Expired subscription is still marked ACTIVE.",
                                evidence_json={
                                    "subscription_id": str(sub.id),
                                    "time_expired": time_expired,
                                    "data_exhausted": data_exhausted,
                                    "expires_at": (
                                        sub.expires_at.isoformat() if sub.expires_at else None
                                    ),
                                    "data_used_bytes": sub.data_used_bytes,
                                    "data_allowance_bytes": sub.data_allowance_bytes,
                                },
                                expected_value="EXPIRED",
                                actual_value="ACTIVE",
                            )
                        )

                # C6: Policy vs lifecycle state consistency (respects PAYMENT_CONFIRMATION,
                #     FIRST_AUTHENTICATION, and legitimately future SCHEDULED_START!)
                if sub.validity_start_policy == "SCHEDULED_START" and sub.status == "SCHEDULED":
                    if sub.scheduled_start_at is None:
                        drafts.append(
                            FindingDraft(
                                rule_code="SUB_POLICY_STATE_INCONSISTENT",
                                classification="DETERMINISTIC",
                                severity="MEDIUM",
                                resource_type="subscription",
                                resource_id=str(sub.id),
                                summary=(
                                    "SCHEDULED subscription has no scheduled_start_at timestamp."
                                ),
                                evidence_json={
                                    "subscription_id": str(sub.id),
                                    "policy": sub.validity_start_policy,
                                    "status": sub.status,
                                },
                                expected_value="non-null scheduled_start_at",
                                actual_value="null",
                            )
                        )
                    elif sub.scheduled_start_at < stuck_cutoff:
                        drafts.append(
                            FindingDraft(
                                rule_code="SUB_POLICY_STATE_INCONSISTENT",
                                classification="POTENTIAL",
                                severity="MEDIUM",
                                resource_type="subscription",
                                resource_id=str(sub.id),
                                summary=(
                                    "Scheduled subscription is past its scheduled_start_at "
                                    "threshold without activating."
                                ),
                                evidence_json={
                                    "subscription_id": str(sub.id),
                                    "policy": sub.validity_start_policy,
                                    "status": sub.status,
                                    "scheduled_start_at": sub.scheduled_start_at.isoformat(),
                                },
                                expected_value="ACTIVE or PENDING_ACTIVATION",
                                actual_value="SCHEDULED",
                            )
                        )
                elif (
                    sub.validity_start_policy == "PAYMENT_CONFIRMATION"
                    and sub.status == "PENDING_ACTIVATION"
                    and sub.updated_at < stuck_cutoff
                ):
                    drafts.append(
                        FindingDraft(
                            rule_code="SUB_POLICY_STATE_INCONSISTENT",
                            classification="POTENTIAL",
                            severity="HIGH",
                            resource_type="subscription",
                            resource_id=str(sub.id),
                            summary=(
                                "Payment-confirmed subscription stuck in PENDING_ACTIVATION "
                                "beyond threshold."
                            ),
                            evidence_json={
                                "subscription_id": str(sub.id),
                                "policy": sub.validity_start_policy,
                                "status": sub.status,
                                "updated_at": sub.updated_at.isoformat(),
                            },
                            expected_value="ACTIVE",
                            actual_value="PENDING_ACTIVATION",
                        )
                    )
                elif (
                    sub.validity_start_policy == "FIRST_AUTHENTICATION"
                    and sub.status == "READY_FOR_FIRST_USE"
                    and sub.activation_deadline_at is not None
                    and sub.activation_deadline_at < now
                ):
                    drafts.append(
                        FindingDraft(
                            rule_code="SUB_POLICY_STATE_INCONSISTENT",
                            classification="DETERMINISTIC",
                            severity="MEDIUM",
                            resource_type="subscription",
                            resource_id=str(sub.id),
                            summary=(
                                "FIRST_AUTHENTICATION subscription passed activation_deadline_at "
                                "without expiring."
                            ),
                            evidence_json={
                                "subscription_id": str(sub.id),
                                "policy": sub.validity_start_policy,
                                "status": sub.status,
                                "activation_deadline_at": sub.activation_deadline_at.isoformat(),
                            },
                            expected_value="EXPIRED",
                            actual_value="READY_FOR_FIRST_USE",
                        )
                    )

            c, u, r = _upsert_findings_in_tx(
                session,
                tenant_id=tenant_ctx.tenant_id,
                run_id=run_id,
                lease_token=lease_token,
                drafts=drafts,
                now=now,
            )
            stats.findings_created += c
            stats.findings_updated += u
            stats.findings_reopened += r
            if len(subs) < batch_size:
                break

    # 2. Multiple simultaneously ACTIVE subscriptions for the same network_account_id
    with _fenced_batch_transaction(
        session_factory, tenant_ctx, run_id=run_id, lease_token=lease_token
    ) as session:
        multi_rows = session.execute(
            select(
                Subscription.network_account_id,
                func.count(Subscription.id),
            )
            .where(
                Subscription.tenant_id == tenant_ctx.tenant_id,
                Subscription.status == "ACTIVE",
            )
            .group_by(Subscription.network_account_id)
            .having(func.count(Subscription.id) > 1)
            .limit(batch_size)
        ).all()
        drafts = []
        for acct_id, cnt in multi_rows:
            drafts.append(
                FindingDraft(
                    rule_code="SUB_MULTIPLE_ACTIVE_FOR_ACCOUNT",
                    classification="REQUIRES_MANUAL_REVIEW",
                    severity="MEDIUM",
                    resource_type="network_account",
                    resource_id=str(acct_id),
                    summary="Multiple simultaneously ACTIVE subscriptions on one network account.",
                    evidence_json={
                        "network_account_id": str(acct_id),
                        "active_subscription_count": int(cnt),
                    },
                    expected_value="<= 1 ACTIVE subscription",
                    actual_value=f"{int(cnt)} ACTIVE subscriptions",
                )
            )
        c, u, r = _upsert_findings_in_tx(
            session,
            tenant_id=tenant_ctx.tenant_id,
            run_id=run_id,
            lease_token=lease_token,
            drafts=drafts,
            now=now,
        )
        stats.findings_created += c
        stats.findings_updated += u
        stats.findings_reopened += r

    return stats


# ---------------------------------------------------------------------------
# Rule Group D: Provisioning & Accounting Anomaly Reconciliation
# ---------------------------------------------------------------------------
def _evaluate_provisioning_rules(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    run_id: UUID,
    lease_token: UUID,
    batch_size: int,
    settings: Settings,
    now: datetime,
) -> GroupEvalStats:
    stats = GroupEvalStats()
    stuck_cutoff = now - timedelta(seconds=settings.stuck_job_threshold_seconds)

    # 1. Subscriptions requiring provisioning (PENDING_ACTIVATION / READY_FOR_FIRST_USE) lacking job
    last_sub_id: UUID | None = None
    while True:
        with _fenced_batch_transaction(
            session_factory, tenant_ctx, run_id=run_id, lease_token=lease_token
        ) as session:
            stmt_s = (
                select(Subscription)
                .where(
                    Subscription.tenant_id == tenant_ctx.tenant_id,
                    Subscription.status.in_(("PENDING_ACTIVATION", "READY_FOR_FIRST_USE")),
                )
                .order_by(Subscription.id.asc())
                .limit(batch_size)
            )
            if last_sub_id is not None:
                stmt_s = stmt_s.where(Subscription.id > last_sub_id)
            subs = list(session.scalars(stmt_s).all())
            if not subs:
                break
            last_sub_id = subs[-1].id
            stats.records_inspected += len(subs)

            sub_ids = [s.id for s in subs]
            jobs_by_sub: dict[UUID, list[ProvisioningJob]] = {}
            for j in session.scalars(
                select(ProvisioningJob).where(
                    ProvisioningJob.tenant_id == tenant_ctx.tenant_id,
                    ProvisioningJob.subscription_id.in_(sub_ids),
                    ProvisioningJob.job_type == "ACTIVATE_RADIUS",
                )
            ).all():
                jobs_by_sub.setdefault(j.subscription_id, []).append(j)

            drafts: list[FindingDraft] = []
            for sub in subs:
                act_jobs = jobs_by_sub.get(sub.id, [])
                if not act_jobs:
                    drafts.append(
                        FindingDraft(
                            rule_code="PROV_SUBSCRIPTION_MISSING_JOB",
                            classification="DETERMINISTIC",
                            severity="HIGH",
                            resource_type="subscription",
                            resource_id=str(sub.id),
                            summary=(
                                "Subscription requires RADIUS provisioning but has no "
                                "ACTIVATE_RADIUS job."
                            ),
                            evidence_json={
                                "subscription_id": str(sub.id),
                                "subscription_status": sub.status,
                            },
                            expected_value=">= 1 ACTIVATE_RADIUS provisioning job",
                            actual_value="0 ACTIVATE_RADIUS provisioning jobs",
                        )
                    )
                elif sub.status == "PENDING_ACTIVATION" and any(
                    j.status == "SUCCEEDED" for j in act_jobs
                ):
                    drafts.append(
                        FindingDraft(
                            rule_code="PROV_STATE_INCONSISTENT_WITH_SUB",
                            classification="DETERMINISTIC",
                            severity="MEDIUM",
                            resource_type="subscription",
                            resource_id=str(sub.id),
                            summary=(
                                "ACTIVATE_RADIUS provisioning job succeeded but subscription "
                                "remains PENDING_ACTIVATION."
                            ),
                            evidence_json={
                                "subscription_id": str(sub.id),
                                "subscription_status": sub.status,
                                "succeeded_job_ids": [
                                    str(j.id) for j in act_jobs if j.status == "SUCCEEDED"
                                ],
                            },
                            expected_value="ACTIVE",
                            actual_value="PENDING_ACTIVATION",
                        )
                    )

            c, u, r = _upsert_findings_in_tx(
                session,
                tenant_id=tenant_ctx.tenant_id,
                run_id=run_id,
                lease_token=lease_token,
                drafts=drafts,
                now=now,
            )
            stats.findings_created += c
            stats.findings_updated += u
            stats.findings_reopened += r
            if len(subs) < batch_size:
                break

    # 2. Provisioning jobs stuck in RUNNING or DEAD_LETTER on active/entitled subscriptions
    last_job_id: UUID | None = None
    while True:
        with _fenced_batch_transaction(
            session_factory, tenant_ctx, run_id=run_id, lease_token=lease_token
        ) as session:
            stmt_j = (
                select(ProvisioningJob)
                .where(
                    ProvisioningJob.tenant_id == tenant_ctx.tenant_id,
                    ProvisioningJob.status.in_(("RUNNING", "DEAD_LETTER")),
                )
                .order_by(ProvisioningJob.id.asc())
                .limit(batch_size)
            )
            if last_job_id is not None:
                stmt_j = stmt_j.where(ProvisioningJob.id > last_job_id)
            jobs = list(session.scalars(stmt_j).all())
            if not jobs:
                break
            last_job_id = jobs[-1].id
            stats.records_inspected += len(jobs)

            sub_ids = list({j.subscription_id for j in jobs})
            subs_map: dict[UUID, Subscription] = {
                s.id: s
                for s in session.scalars(
                    select(Subscription).where(
                        Subscription.tenant_id == tenant_ctx.tenant_id,
                        Subscription.id.in_(sub_ids),
                    )
                ).all()
            }

            drafts = []
            for job in jobs:
                if job.status == "RUNNING" and job.updated_at < stuck_cutoff:
                    drafts.append(
                        FindingDraft(
                            rule_code="PROV_JOB_STUCK_RUNNING",
                            classification="POTENTIAL",
                            severity="HIGH",
                            resource_type="provisioning_job",
                            resource_id=str(job.id),
                            summary="Provisioning job has been stuck in RUNNING past threshold.",
                            evidence_json={
                                "provisioning_job_id": str(job.id),
                                "subscription_id": str(job.subscription_id),
                                "job_type": job.job_type,
                                "attempts": job.attempts,
                                "updated_at": job.updated_at.isoformat(),
                            },
                            expected_value="terminal status or fresh update",
                            actual_value="RUNNING (stuck)",
                        )
                    )
                if job.status == "DEAD_LETTER":
                    sub_opt = subs_map.get(job.subscription_id)
                    if sub_opt is not None and sub_opt.status in (
                        "ACTIVE",
                        "PENDING_ACTIVATION",
                        "READY_FOR_FIRST_USE",
                    ):
                        drafts.append(
                            FindingDraft(
                                rule_code="PROV_DEAD_LETTER_ON_ACTIVE_SUB",
                                classification="REQUIRES_MANUAL_REVIEW",
                                severity="HIGH",
                                resource_type="provisioning_job",
                                resource_id=str(job.id),
                                summary=(
                                    "Dead-letter provisioning job is associated with an "
                                    "active/entitled subscription."
                                ),
                                evidence_json={
                                    "provisioning_job_id": str(job.id),
                                    "subscription_id": str(job.subscription_id),
                                    "subscription_status": sub_opt.status,
                                    "job_type": job.job_type,
                                    "attempts": job.attempts,
                                },
                                expected_value="SUCCEEDED",
                                actual_value="DEAD_LETTER",
                            )
                        )

            c, u, r = _upsert_findings_in_tx(
                session,
                tenant_id=tenant_ctx.tenant_id,
                run_id=run_id,
                lease_token=lease_token,
                drafts=drafts,
                now=now,
            )
            stats.findings_created += c
            stats.findings_updated += u
            stats.findings_reopened += r
            if len(jobs) < batch_size:
                break

    # 3. Open accounting anomalies linked to ACTIVE subscriptions
    last_anom_id: UUID | None = None
    while True:
        with _fenced_batch_transaction(
            session_factory, tenant_ctx, run_id=run_id, lease_token=lease_token
        ) as session:
            stmt_an = (
                select(AccountingAnomaly)
                .where(
                    AccountingAnomaly.tenant_id == tenant_ctx.tenant_id,
                    AccountingAnomaly.resolution_status == "OPEN",
                    AccountingAnomaly.subscription_id.is_not(None),
                )
                .order_by(AccountingAnomaly.id.asc())
                .limit(batch_size)
            )
            if last_anom_id is not None:
                stmt_an = stmt_an.where(AccountingAnomaly.id > last_anom_id)
            anomalies = list(session.scalars(stmt_an).all())
            if not anomalies:
                break
            last_anom_id = anomalies[-1].id
            stats.records_inspected += len(anomalies)

            a_sub_ids = [a.subscription_id for a in anomalies if a.subscription_id is not None]
            active_sub_ids = set(
                session.scalars(
                    select(Subscription.id).where(
                        Subscription.tenant_id == tenant_ctx.tenant_id,
                        Subscription.id.in_(a_sub_ids),
                        Subscription.status == "ACTIVE",
                    )
                ).all()
            )
            drafts = []
            for anom in anomalies:
                if anom.subscription_id in active_sub_ids:
                    drafts.append(
                        FindingDraft(
                            rule_code="ACCT_OPEN_ANOMALY_ON_ACTIVE_SUB",
                            classification="REQUIRES_MANUAL_REVIEW",
                            severity="MEDIUM",
                            resource_type="accounting_anomaly",
                            resource_id=str(anom.id),
                            summary=(
                                "Open RADIUS accounting anomaly affects an ACTIVE subscription."
                            ),
                            evidence_json={
                                "accounting_anomaly_id": str(anom.id),
                                "subscription_id": str(anom.subscription_id),
                                "anomaly_type": anom.anomaly_type,
                            },
                            expected_value="RESOLVED accounting anomaly",
                            actual_value="OPEN",
                        )
                    )
            c, u, r = _upsert_findings_in_tx(
                session,
                tenant_id=tenant_ctx.tenant_id,
                run_id=run_id,
                lease_token=lease_token,
                drafts=drafts,
                now=now,
            )
            stats.findings_created += c
            stats.findings_updated += u
            stats.findings_reopened += r
            if len(anomalies) < batch_size:
                break

    return stats


_RULE_EVALUATORS: dict[
    str,
    Callable[..., GroupEvalStats],
] = {
    "payments": _evaluate_payment_rules,
    "refunds": _evaluate_refund_rules,
    "subscriptions": _evaluate_subscription_rules,
    "provisioning": _evaluate_provisioning_rules,
}


# ---------------------------------------------------------------------------
# Controlled Reconciliation Execution & Query APIs
# ---------------------------------------------------------------------------
def run_tenant_reconciliation(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    settings: Settings,
    batch_size: int = 200,
    trigger_source: str = "API",
    rule_groups: tuple[str, ...] | None = None,
    stale_run_timeout_seconds: int = 1800,
    request_id: str | None = None,
    now: datetime | None = None,
) -> ReconciliationRun:
    """Execute a bounded, idempotent, read-only reconciliation run for a single tenant."""
    eff_now = now or datetime.now(UTC)
    bounded_batch = max(1, min(batch_size, 1000))
    selected_groups = rule_groups or ALL_RULE_GROUPS
    for g in selected_groups:
        if g not in _RULE_EVALUATORS:
            raise AuthError(f"Unknown reconciliation rule group: {g}", status_code=422)

    # Transaction 0: Detect any genuinely abandoned RUNNING run (last_progress_at older than
    # stale_run_timeout_seconds), then create a new RUNNING run with a unique lease_token.
    # Legitimately slow but active runs refresh last_progress_at on every batch and are NOT stale.
    stale_cutoff = eff_now - timedelta(seconds=max(1, stale_run_timeout_seconds))
    lease_token = uuid4()
    try:
        with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
            # SKIP LOCKED guarantees stale-run recovery NEVER blocks on or reclaims a run
            # whose lease row lock is actively held by an executing batch transaction.
            stale_runs = session.scalars(
                select(ReconciliationRun)
                .where(
                    ReconciliationRun.tenant_id == tenant_ctx.tenant_id,
                    ReconciliationRun.status == "RUNNING",
                    ReconciliationRun.last_progress_at < stale_cutoff,
                )
                .with_for_update(skip_locked=True)
            ).all()
            for stale in stale_runs:
                stale.status = "FAILED"
                stale.finished_at = eff_now
                stale.error_summary = (
                    "Previous reconciliation run exceeded stale progress threshold "
                    "(no batch progress recorded; worker crashed or terminated)."
                )
            if stale_runs:
                session.flush()

            run = ReconciliationRun(
                tenant_id=tenant_ctx.tenant_id,
                status="RUNNING",
                trigger_source=trigger_source,
                triggered_by_user_id=(
                    tenant_ctx.user_id if tenant_ctx.user_id != UUID(int=0) else None
                ),
                batch_size=bounded_batch,
                started_at=eff_now,
                last_progress_at=eff_now,
                lease_token=lease_token,
                rules_evaluated_json=[],
                rules_failed_json=[],
            )
            session.add(run)
            session.flush()
            run_id = run.id
    except IntegrityError as exc:
        raise ConflictError("A reconciliation run is already in progress for this tenant.") from exc

    evaluated: list[str] = []
    failed: list[str] = []
    error_messages: list[str] = []
    total_inspected = 0
    total_created = 0
    total_updated = 0
    total_reopened = 0
    lease_lost = False

    try:
        for group_name in selected_groups:
            evaluator = _RULE_EVALUATORS[group_name]
            try:
                g_stats = evaluator(
                    session_factory,
                    tenant_ctx=tenant_ctx,
                    run_id=run_id,
                    lease_token=lease_token,
                    batch_size=bounded_batch,
                    settings=settings,
                    now=eff_now,
                )
                evaluated.append(group_name)
                total_inspected += g_stats.records_inspected
                total_created += g_stats.findings_created
                total_updated += g_stats.findings_updated
                total_reopened += g_stats.findings_reopened
            except RunLeaseLostError:
                lease_lost = True
                logger.warning(
                    "Reconciliation run %s for tenant %s lost lease ownership; stopping.",
                    run_id,
                    tenant_ctx.tenant_id,
                )
                break
            except Exception as exc:
                failed.append(group_name)
                error_messages.append(f"{group_name}: {type(exc).__name__}")
    finally:
        if not failed:
            final_status = "COMPLETED"
        elif evaluated:
            final_status = "PARTIAL_FAILURE"
        else:
            final_status = "FAILED"

        finished_at = datetime.now(UTC)
        summary_err = "; ".join(error_messages)[:500] if error_messages else None

        with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
            persisted_run = None
            if not lease_lost:
                # Fenced finalization: ONLY transition if this execution STILL owns RUNNING + lease.
                persisted_run = session.scalar(
                    select(ReconciliationRun)
                    .where(
                        ReconciliationRun.tenant_id == tenant_ctx.tenant_id,
                        ReconciliationRun.id == run_id,
                        ReconciliationRun.status == "RUNNING",
                        ReconciliationRun.lease_token == lease_token,
                    )
                    .with_for_update()
                )
            if persisted_run is not None:
                persisted_run.status = final_status
                persisted_run.finished_at = finished_at
                persisted_run.last_progress_at = finished_at
                persisted_run.rules_evaluated_json = evaluated
                persisted_run.rules_failed_json = failed
                persisted_run.records_inspected = total_inspected
                persisted_run.findings_created = total_created
                persisted_run.findings_updated = total_updated
                persisted_run.findings_reopened = total_reopened
                persisted_run.error_summary = summary_err

                session.add(
                    AuditLog(
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=(
                            tenant_ctx.user_id if tenant_ctx.user_id != UUID(int=0) else None
                        ),
                        action="reconciliation.run_finished",
                        resource_type="reconciliation_run",
                        resource_id=str(run_id),
                        request_id=request_id,
                        metadata_json={
                            "status": final_status,
                            "rules_evaluated": evaluated,
                            "rules_failed": failed,
                            "records_inspected": total_inspected,
                            "findings_created": total_created,
                            "findings_updated": total_updated,
                            "findings_reopened": total_reopened,
                        },
                    )
                )
                session.flush()
                session.refresh(persisted_run)
                result_run = persisted_run
            else:
                # Lease was lost (e.g., marked FAILED by stale recovery); NEVER overwrite status!
                logger.warning(
                    "Skipping finalization for reconciliation run %s: lease ownership lost.",
                    run_id,
                )
                existing_run = session.scalar(
                    select(ReconciliationRun).where(
                        ReconciliationRun.tenant_id == tenant_ctx.tenant_id,
                        ReconciliationRun.id == run_id,
                    )
                )
                if existing_run is None:
                    raise AuthError(
                        "Reconciliation run disappeared during execution.", status_code=500
                    )
                result_run = existing_run

    return result_run


def list_reconciliation_runs(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    limit: int = 50,
    offset: int = 0,
) -> list[ReconciliationRun]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(
                select(ReconciliationRun)
                .where(ReconciliationRun.tenant_id == tenant_ctx.tenant_id)
                .order_by(ReconciliationRun.started_at.desc(), ReconciliationRun.id.desc())
                .limit(max(1, min(limit, 200)))
                .offset(max(0, offset))
            ).all()
        )


def get_reconciliation_run(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    run_id: UUID,
) -> ReconciliationRun:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        run = session.scalar(
            select(ReconciliationRun).where(
                ReconciliationRun.tenant_id == tenant_ctx.tenant_id,
                ReconciliationRun.id == run_id,
            )
        )
        if run is None:
            raise AuthError("Reconciliation run not found.", status_code=404)
        return run


def list_reconciliation_findings(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    classification: str | None = None,
    severity: str | None = None,
    resolution_status: str | None = None,
    rule_code: str | None = None,
    resource_type: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[ReconciliationFinding]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        stmt = select(ReconciliationFinding).where(
            ReconciliationFinding.tenant_id == tenant_ctx.tenant_id
        )
        if classification:
            stmt = stmt.where(ReconciliationFinding.classification == classification)
        if severity:
            stmt = stmt.where(ReconciliationFinding.severity == severity)
        if resolution_status:
            stmt = stmt.where(ReconciliationFinding.resolution_status == resolution_status)
        if rule_code:
            stmt = stmt.where(ReconciliationFinding.rule_code == rule_code)
        if resource_type:
            stmt = stmt.where(ReconciliationFinding.resource_type == resource_type)
        return list(
            session.scalars(
                stmt.order_by(
                    ReconciliationFinding.last_detected_at.desc(),
                    ReconciliationFinding.id.desc(),
                )
                .limit(max(1, min(limit, 500)))
                .offset(max(0, offset))
            ).all()
        )


def get_reconciliation_finding(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    finding_id: UUID,
) -> ReconciliationFinding:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        finding = session.scalar(
            select(ReconciliationFinding).where(
                ReconciliationFinding.tenant_id == tenant_ctx.tenant_id,
                ReconciliationFinding.id == finding_id,
            )
        )
        if finding is None:
            raise AuthError("Reconciliation finding not found.", status_code=404)
        return finding


def update_reconciliation_finding_resolution(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    finding_id: UUID,
    resolution_status: str,
    resolution_notes: str | None = None,
    request_id: str | None = None,
) -> ReconciliationFinding:
    """Record operator review of a finding without mutating any source financial record."""
    if resolution_status not in ("OPEN", "ACKNOWLEDGED", "RESOLVED", "DISMISSED"):
        raise AuthError("Invalid resolution status.", status_code=422)

    now = datetime.now(UTC)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        finding = session.scalar(
            select(ReconciliationFinding)
            .where(
                ReconciliationFinding.tenant_id == tenant_ctx.tenant_id,
                ReconciliationFinding.id == finding_id,
            )
            .with_for_update()
        )
        if finding is None:
            raise AuthError("Reconciliation finding not found.", status_code=404)

        previous_status = finding.resolution_status
        finding.resolution_status = resolution_status
        if resolution_notes is not None:
            finding.resolution_notes = resolution_notes.strip() or None
        if resolution_status in ("RESOLVED", "DISMISSED"):
            finding.resolved_by_user_id = tenant_ctx.user_id
            finding.resolved_at = now
        elif resolution_status == "OPEN":
            finding.resolved_by_user_id = None
            finding.resolved_at = None

        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="reconciliation.finding_reviewed",
                resource_type="reconciliation_finding",
                resource_id=str(finding.id),
                request_id=request_id,
                metadata_json={
                    "rule_code": finding.rule_code,
                    "previous_status": previous_status,
                    "new_status": resolution_status,
                    "source_records_modified": False,
                },
            )
        )
        session.flush()
        session.refresh(finding)
        return finding


def get_reconciliation_summary(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> dict[str, Any]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        by_status: dict[str, int] = {}
        for st, cnt in session.execute(
            select(ReconciliationFinding.resolution_status, func.count(ReconciliationFinding.id))
            .where(ReconciliationFinding.tenant_id == tenant_ctx.tenant_id)
            .group_by(ReconciliationFinding.resolution_status)
        ).all():
            by_status[st] = int(cnt)

        by_classification: dict[str, int] = {}
        for cls_name, cnt in session.execute(
            select(ReconciliationFinding.classification, func.count(ReconciliationFinding.id))
            .where(
                ReconciliationFinding.tenant_id == tenant_ctx.tenant_id,
                ReconciliationFinding.resolution_status.in_(("OPEN", "ACKNOWLEDGED")),
            )
            .group_by(ReconciliationFinding.classification)
        ).all():
            by_classification[cls_name] = int(cnt)

        by_severity: dict[str, int] = {}
        for sev, cnt in session.execute(
            select(ReconciliationFinding.severity, func.count(ReconciliationFinding.id))
            .where(
                ReconciliationFinding.tenant_id == tenant_ctx.tenant_id,
                ReconciliationFinding.resolution_status.in_(("OPEN", "ACKNOWLEDGED")),
            )
            .group_by(ReconciliationFinding.severity)
        ).all():
            by_severity[sev] = int(cnt)

        by_rule_code: dict[str, int] = {}
        for rc, cnt in session.execute(
            select(ReconciliationFinding.rule_code, func.count(ReconciliationFinding.id))
            .where(
                ReconciliationFinding.tenant_id == tenant_ctx.tenant_id,
                ReconciliationFinding.resolution_status.in_(("OPEN", "ACKNOWLEDGED")),
            )
            .group_by(ReconciliationFinding.rule_code)
        ).all():
            by_rule_code[rc] = int(cnt)

        latest_run = session.scalar(
            select(ReconciliationRun)
            .where(ReconciliationRun.tenant_id == tenant_ctx.tenant_id)
            .order_by(ReconciliationRun.started_at.desc(), ReconciliationRun.id.desc())
            .limit(1)
        )

        return {
            "tenant_id": tenant_ctx.tenant_id,
            "evaluated_at": datetime.now(UTC),
            "total_findings": sum(by_status.values()),
            "open_findings": by_status.get("OPEN", 0),
            "acknowledged_findings": by_status.get("ACKNOWLEDGED", 0),
            "resolved_findings": by_status.get("RESOLVED", 0),
            "dismissed_findings": by_status.get("DISMISSED", 0),
            "open_by_classification": by_classification,
            "open_by_severity": by_severity,
            "open_by_rule_code": by_rule_code,
            "latest_run": latest_run,
        }
