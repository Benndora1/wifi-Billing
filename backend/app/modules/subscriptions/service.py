import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, exists, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.encryption import build_credential_aad, decrypt_secret
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.integrations.radius.coa import (
    CoaDisconnectRequest,
    CoaDisconnectResult,
    SessionControlAdapter,
    validate_coa_target_ip,
)
from app.modules.audit.models import AuditLog
from app.modules.customers.models import Customer, NetworkAccount
from app.modules.identity.service import AuthError
from app.modules.monitoring.health_service import sanitize_infra_error
from app.modules.network.models import NetworkSession, Router, RouterCredential
from app.modules.packages.models import PackageSnapshot
from app.modules.payments.models import OutboxEvent, Payment, PaymentAllocation, PaymentRefund
from app.modules.radius.models import RadCheck, RadReply
from app.modules.radius.service import format_mikrotik_rate_limit
from app.modules.subscriptions.models import (
    AccountingAnomaly,
    DisconnectAttempt,
    PaymentRefundAllocation,
    ProvisioningJob,
    SchedulerTenantQueue,
    Subscription,
    SubscriptionAllocation,
)
from app.modules.tenants.models import Tenant


def enqueue_scheduler_tenant(
    session: Session,
    *,
    tenant_id: UUID,
    queue_kind: str,
    due_at: datetime | None = None,
) -> None:
    """Register a tenant in the PII-free scheduler discovery queue."""
    effective_due = due_at or datetime.now(UTC)
    stmt = (
        pg_insert(SchedulerTenantQueue)
        .values(tenant_id=tenant_id, queue_kind=queue_kind, due_at=effective_due)
        .on_conflict_do_update(
            index_elements=["tenant_id", "queue_kind"],
            set_={"due_at": effective_due},
        )
    )
    session.execute(stmt)


def discover_tenants_with_pending_outbox(
    session_factory: sessionmaker[Session],
    *,
    limit: int = 100,
) -> list[UUID]:
    """Call SECURITY DEFINER helper returning only tenant_ids with pending outbox work."""
    with session_factory() as session, session.begin():
        rows = (
            session.execute(
                text("SELECT tenant_id FROM public.app_list_tenants_with_pending_outbox(:lim)"),
                {"lim": limit},
            )
            .scalars()
            .all()
        )
        return list(rows)


def discover_tenants_with_due_subscriptions(
    session_factory: sessionmaker[Session],
    *,
    limit: int = 100,
) -> list[UUID]:
    """Call SECURITY DEFINER helper returning only tenant_ids with due subscriptions."""
    with session_factory() as session, session.begin():
        rows = (
            session.execute(
                text("SELECT tenant_id FROM public.app_list_tenants_with_due_subscriptions(:lim)"),
                {"lim": limit},
            )
            .scalars()
            .all()
        )
        return list(rows)


def _sync_radius_for_subscription_in_tx(
    session: Session,
    *,
    tenant_id: UUID,
    subscription: Subscription,
    account: NetworkAccount,
    snapshot: PackageSnapshot,
    step_state: dict[str, Any],
    simulate_failure_step: str | None = None,
) -> dict[str, Any]:
    """Idempotently write radcheck and radreply for a subscription inside an atomic savepoint."""
    state = dict(step_state)
    # Always verify/sync radcheck idempotently when not committed or previously rolled back.
    if not state.get("radcheck") or state.get("rolled_back"):
        if simulate_failure_step == "radcheck":
            raise RuntimeError("Simulated partial provisioning failure at radcheck step.")
        existing_pw = session.scalar(
            select(RadCheck).where(
                RadCheck.tenant_id == tenant_id,
                RadCheck.network_account_id == account.id,
                RadCheck.attribute == "Cleartext-Password",
            )
        )
        if existing_pw is None:
            session.add(
                RadCheck(
                    username=account.username,
                    attribute="Cleartext-Password",
                    op=":=",
                    value=secrets.token_urlsafe(12),
                    tenant_id=tenant_id,
                    network_account_id=account.id,
                )
            )
        # Ensure simultaneous-use limit matches snapshot
        session.execute(
            delete(RadCheck).where(
                RadCheck.tenant_id == tenant_id,
                RadCheck.network_account_id == account.id,
                RadCheck.attribute == "Simultaneous-Use",
            )
        )
        session.add(
            RadCheck(
                username=account.username,
                attribute="Simultaneous-Use",
                op=":=",
                value=str(snapshot.concurrent_session_limit),
                tenant_id=tenant_id,
                network_account_id=account.id,
            )
        )
        session.flush()
        state["radcheck"] = True

    if not state.get("radreply") or state.get("rolled_back"):
        if simulate_failure_step == "radreply":
            raise RuntimeError("Simulated partial provisioning failure at radreply step.")
        session.execute(
            delete(RadReply).where(
                RadReply.tenant_id == tenant_id,
                RadReply.network_account_id == account.id,
            )
        )
        rate_limit = format_mikrotik_rate_limit(
            upload_kbps=snapshot.upload_kbps,
            download_kbps=snapshot.download_kbps,
        )
        session.add(
            RadReply(
                username=account.username,
                attribute="Mikrotik-Rate-Limit",
                op="=",
                value=rate_limit,
                tenant_id=tenant_id,
                network_account_id=account.id,
            )
        )
        if snapshot.validity_minutes:
            session.add(
                RadReply(
                    username=account.username,
                    attribute="Session-Timeout",
                    op="=",
                    value=str(snapshot.validity_minutes * 60),
                    tenant_id=tenant_id,
                    network_account_id=account.id,
                )
            )
        if subscription.data_allowance_bytes is not None:
            session.add(
                RadReply(
                    username=account.username,
                    attribute="Mikrotik-Total-Limit",
                    op="=",
                    value=str(subscription.data_allowance_bytes),
                    tenant_id=tenant_id,
                    network_account_id=account.id,
                )
            )
        session.flush()
        state["radreply"] = True

    state.pop("rolled_back", None)
    return state


def revoke_radius_for_account_in_tx(
    session: Session,
    *,
    tenant_id: UUID,
    network_account_id: UUID,
) -> None:
    """Atomically revoke RADIUS authorization rows so new logins are immediately blocked."""
    session.execute(
        delete(RadCheck).where(
            RadCheck.tenant_id == tenant_id,
            RadCheck.network_account_id == network_account_id,
        )
    )
    session.execute(
        delete(RadReply).where(
            RadReply.tenant_id == tenant_id,
            RadReply.network_account_id == network_account_id,
        )
    )


def enqueue_disconnect_jobs_for_subscription_in_tx(
    session: Session,
    *,
    tenant_id: UUID,
    subscription: Subscription,
    reason_key: str,
) -> list[ProvisioningJob]:
    """Enqueue idempotent DISCONNECT_SESSION jobs for all ACTIVE sessions of a subscription."""
    active_sessions = session.scalars(
        select(NetworkSession).where(
            NetworkSession.tenant_id == tenant_id,
            NetworkSession.network_account_id == subscription.network_account_id,
            NetworkSession.status == "ACTIVE",
        )
    ).all()
    jobs: list[ProvisioningJob] = []
    for net_sess in active_sessions:
        idem_key = f"disc:{subscription.id}:{net_sess.id}:{reason_key}"
        existing = session.scalar(
            select(ProvisioningJob).where(
                ProvisioningJob.tenant_id == tenant_id,
                ProvisioningJob.idempotency_key == idem_key,
            )
        )
        if existing is not None:
            jobs.append(existing)
            continue
        job = ProvisioningJob(
            tenant_id=tenant_id,
            subscription_id=subscription.id,
            network_session_id=net_sess.id,
            job_type="DISCONNECT_SESSION",
            status="PENDING",
            idempotency_key=idem_key,
            max_attempts=5,
        )
        session.add(job)
        jobs.append(job)
    session.flush()
    return jobs


def activate_subscriptions_from_payment_in_tx(
    session: Session,
    *,
    tenant_id: UUID,
    payment_id: UUID,
    actor_user_id: UUID | None = None,
    scheduled_start_at: datetime | None = None,
    request_id: str | None = None,
) -> list[Subscription]:
    """Idempotently create subscriptions from PACKAGE_PURCHASE allocations of a payment.

    Never consumes or mutates OVERPAYMENT_CREDIT allocations.
    """
    payment = session.scalar(select(Payment).where(Payment.id == payment_id))
    if payment is None:
        return []

    purchase_allocs = session.scalars(
        select(PaymentAllocation)
        .where(
            PaymentAllocation.tenant_id == tenant_id,
            PaymentAllocation.payment_id == payment_id,
            PaymentAllocation.allocation_type == "PACKAGE_PURCHASE",
        )
        .order_by(PaymentAllocation.created_at.asc())
    ).all()

    now = datetime.now(UTC)
    created_or_existing: list[Subscription] = []

    for alloc in purchase_allocs:
        existing_link = session.scalar(
            select(SubscriptionAllocation).where(
                SubscriptionAllocation.tenant_id == tenant_id,
                SubscriptionAllocation.payment_allocation_id == alloc.id,
            )
        )
        if existing_link is not None:
            existing_sub = session.scalar(
                select(Subscription).where(Subscription.id == existing_link.subscription_id)
            )
            if existing_sub is not None:
                created_or_existing.append(existing_sub)
            continue

        if not alloc.target_resource_id or alloc.target_resource_type != "package_snapshot":
            continue
        snapshot = session.scalar(
            select(PackageSnapshot).where(PackageSnapshot.id == UUID(alloc.target_resource_id))
        )
        if snapshot is None:
            continue

        customer_id = alloc.customer_id or payment.customer_id
        if customer_id is None:
            continue
        customer = session.scalar(select(Customer).where(Customer.id == customer_id))
        if customer is None:
            continue

        # Reuse customer's first active network account, or auto-provision one.
        account = session.scalar(
            select(NetworkAccount)
            .where(
                NetworkAccount.tenant_id == tenant_id,
                NetworkAccount.customer_id == customer.id,
                NetworkAccount.status == "ACTIVE",
            )
            .order_by(NetworkAccount.created_at.asc())
        )
        if account is None:
            account = NetworkAccount(
                tenant_id=tenant_id,
                customer_id=customer.id,
                account_type="HOTSPOT",
                username=f"wf_{secrets.token_hex(6)}",
                status="ACTIVE",
            )
            session.add(account)
            session.flush()

        policy = snapshot.validity_start_policy
        allowance_bytes = (
            int(snapshot.data_allowance_mb) * 1024 * 1024
            if snapshot.data_allowance_mb is not None and not snapshot.is_unlimited
            else None
        )

        starts_at: datetime | None = None
        expires_at: datetime | None = None
        activation_deadline_at: datetime | None = None
        eff_scheduled: datetime | None = None

        if policy == "FIRST_AUTHENTICATION":
            initial_status = "READY_FOR_FIRST_USE"
            activation_deadline_at = now + timedelta(days=30)
        elif policy == "SCHEDULED_START":
            eff_scheduled = scheduled_start_at or (now + timedelta(hours=1))
            initial_status = "SCHEDULED"
        else:
            initial_status = "PENDING_ACTIVATION"
            starts_at = now
            if snapshot.validity_minutes:
                expires_at = now + timedelta(minutes=snapshot.validity_minutes)

        sub = Subscription(
            tenant_id=tenant_id,
            customer_id=customer.id,
            network_account_id=account.id,
            package_snapshot_id=snapshot.id,
            status=initial_status,
            validity_start_policy=policy,
            scheduled_start_at=eff_scheduled,
            starts_at=starts_at,
            expires_at=expires_at,
            activation_deadline_at=activation_deadline_at,
            data_allowance_bytes=allowance_bytes,
            data_used_bytes=0,
        )
        session.add(sub)
        session.flush()

        session.add(
            SubscriptionAllocation(
                tenant_id=tenant_id,
                subscription_id=sub.id,
                payment_allocation_id=alloc.id,
                allocated_amount=alloc.amount,
                currency_code=alloc.currency_code,
            )
        )

        if initial_status in ("PENDING_ACTIVATION", "READY_FOR_FIRST_USE"):
            job = ProvisioningJob(
                tenant_id=tenant_id,
                subscription_id=sub.id,
                job_type="ACTIVATE_RADIUS",
                status="PENDING",
                idempotency_key=f"activate:{sub.id}",
                max_attempts=5,
            )
            session.add(job)
        if expires_at is not None:
            enqueue_scheduler_tenant(
                session, tenant_id=tenant_id, queue_kind="SUBSCRIPTION_DUE", due_at=expires_at
            )
        elif eff_scheduled is not None:
            enqueue_scheduler_tenant(
                session, tenant_id=tenant_id, queue_kind="SUBSCRIPTION_DUE", due_at=eff_scheduled
            )

        session.add(
            AuditLog(
                tenant_id=tenant_id,
                actor_user_id=actor_user_id,
                action="subscription.created_from_payment",
                resource_type="subscription",
                resource_id=str(sub.id),
                request_id=request_id,
                metadata_json={
                    "payment_id": str(payment_id),
                    "payment_allocation_id": str(alloc.id),
                    "package_snapshot_id": str(snapshot.id),
                    "validity_start_policy": policy,
                    "status": initial_status,
                },
            )
        )
        created_or_existing.append(sub)

    session.flush()
    return created_or_existing


class ProvisioningExecutionError(RuntimeError):
    """Base error for fenced provisioning job execution."""


class ProvisioningJobInProgressError(ProvisioningExecutionError):
    """Raised when a provisioning job is actively leased by another worker."""


class ProvisioningJobStaleRunningError(ProvisioningExecutionError):
    """Raised when a provisioning job is stuck in RUNNING with an expired lease (OBSERVE_ONLY)."""


class ProvisioningJobLeaseLostError(ProvisioningExecutionError):
    """Raised when TX2 fencing fails (epoch, token, or DB clock_timestamp expiry)."""


class UnsupportedProvisioningJobTypeError(ProvisioningExecutionError):
    """Raised when an unsupported job type (e.g., COA_UPDATE) is submitted for execution."""


class ProvisioningReplayNotAllowedError(ProvisioningExecutionError):
    """Raised when DEAD_LETTER replay is forbidden (e.g., NETWORK_BLOCKED or budget exhausted)."""


def _set_provisioning_tx_timeouts(session: Session) -> None:
    session.execute(text("SELECT set_config('lock_timeout', '2000ms', true)"))
    session.execute(text("SELECT set_config('statement_timeout', '5000ms', true)"))


def _db_clock_now(session: Session) -> datetime:
    db_now = session.execute(text("SELECT clock_timestamp()")).scalar_one()
    assert isinstance(db_now, datetime)
    return db_now


def _is_job_network_blocked(session: Session, *, tenant_id: UUID, job: ProvisioningJob) -> bool:
    if job.result_json.get("outcome") == "NETWORK_BLOCKED":
        return True
    has_blocked = session.scalar(
        select(
            exists().where(
                DisconnectAttempt.tenant_id == tenant_id,
                DisconnectAttempt.provisioning_job_id == job.id,
                DisconnectAttempt.outcome == "NETWORK_BLOCKED",
            )
        )
    )
    return bool(has_blocked)


def execute_provisioning_job(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    coa_adapter: SessionControlAdapter,
    tenant_ctx: VerifiedTenantContext,
    job_id: UUID,
    simulate_failure_step: str | None = None,
    request_id: str | None = None,
    is_replay: bool = False,
    on_before_tx2: Callable[[], None] | None = None,
) -> ProvisioningJob:
    """Execute a provisioning or CoA/Disconnect job with savepoint atomicity and DB-clock fencing.

    - ACTIVATE_RADIUS / REVOKE_RADIUS: Single atomic transaction with SQLAlchemy savepoint
      (`session.begin_nested()`) so partial RADIUS mutations never survive a failed attempt.
    - DISCONNECT_SESSION: Two-transaction split around external UDP 3799 CoA I/O with
      authoritative DB `clock_timestamp()`, `execution_epoch`, and `lease_token` fencing.
    - COA_UPDATE: Explicitly rejected as unsupported (`MANUAL_REVIEW`).
    - Stale RUNNING jobs: Rejected as `OBSERVE_ONLY` (never auto-taken over).
    """
    coa_request: CoaDisconnectRequest | None = None
    coa_meta: dict[str, Any] = {}
    claimed_epoch: int | None = None
    claimed_lease_token: UUID | None = None
    lease_ttl_seconds = settings.provisioning_job_lease_ttl_seconds

    # Transaction 1: Lock job, enforce common fencing & job-type rules, run DB-only work
    # inside a savepoint or persist RUNNING + lease for external CoA I/O.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        _set_provisioning_tx_timeouts(session)
        job = session.scalar(
            select(ProvisioningJob).where(ProvisioningJob.id == job_id).with_for_update()
        )
        if job is None:
            raise AuthError("Provisioning job not found.", status_code=404)
        if job.status == "SUCCEEDED":
            return job

        db_now = _db_clock_now(session)

        if job.status == "RUNNING":
            if job.lease_expires_at is not None and job.lease_expires_at > db_now:
                raise ProvisioningJobInProgressError(
                    f"Provisioning job {job_id} is actively leased until {job.lease_expires_at}."
                )
            raise ProvisioningJobStaleRunningError(
                f"Provisioning job {job_id} is stale RUNNING (OBSERVE_ONLY in M11.6)."
            )

        if job.job_type == "COA_UPDATE":
            raise UnsupportedProvisioningJobTypeError(
                f"Provisioning job {job_id} has unsupported job_type 'COA_UPDATE' (MANUAL_REVIEW)."
            )

        if is_replay:
            if job.status != "DEAD_LETTER":
                raise ProvisioningReplayNotAllowedError(
                    f"Replay requires DEAD_LETTER status; job {job_id} is '{job.status}'."
                )
            if _is_job_network_blocked(session, tenant_id=tenant_ctx.tenant_id, job=job):
                raise ProvisioningReplayNotAllowedError(
                    f"Provisioning job {job_id} is NETWORK_BLOCKED and may never be replayed."
                )
            if job.replay_attempts_used >= job.replay_budget_max:
                raise ProvisioningReplayNotAllowedError(
                    f"Provisioning job {job_id} has exhausted its replay budget."
                )

        sub = session.scalar(
            select(Subscription).where(Subscription.id == job.subscription_id).with_for_update()
        )
        if sub is None:
            raise AuthError("Subscription not found for provisioning job.", status_code=404)

        # Increment fencing epoch and appropriate counter in outer TX before any business work.
        job.execution_epoch += 1
        if is_replay:
            job.replay_attempts_used += 1
        else:
            job.attempts += 1

        # ------------------------------------------------------------------
        # A. DB-ONLY JOBS: ACTIVATE_RADIUS & REVOKE_RADIUS (Single Atomic TX)
        # Never commit a standalone RUNNING claim; protect writes via savepoint.
        # ------------------------------------------------------------------
        if job.job_type == "ACTIVATE_RADIUS":
            account = session.scalar(
                select(NetworkAccount).where(NetworkAccount.id == sub.network_account_id)
            )
            snapshot = session.scalar(
                select(PackageSnapshot).where(PackageSnapshot.id == sub.package_snapshot_id)
            )
            if account is None or snapshot is None:
                job.status = "DEAD_LETTER"
                job.lease_token = None
                job.lease_expires_at = None
                job.next_retry_at = None
                job.last_error = "Missing network account or package snapshot."
                session.flush()
                session.refresh(job)
                return job

            prior_step_state = dict(job.step_state_json)
            job.lease_token = None
            job.lease_expires_at = None
            session.flush()

            try:
                with session.begin_nested():
                    new_state = _sync_radius_for_subscription_in_tx(
                        session,
                        tenant_id=tenant_ctx.tenant_id,
                        subscription=sub,
                        account=account,
                        snapshot=snapshot,
                        step_state=prior_step_state,
                        simulate_failure_step=simulate_failure_step,
                    )
                    if sub.status == "PENDING_ACTIVATION":
                        sub.status = "ACTIVE"
                    session.flush()
                job.step_state_json = new_state
                job.status = "SUCCEEDED"
                job.last_error = None
                job.next_retry_at = None
                job.result_json = {"radcheck": True, "radreply": True}
            except Exception as exc:
                # Savepoint rolled back 100% of partial RadCheck/RadReply/Subscription writes.
                if not session.is_active:
                    raise
                session.refresh(job)
                session.refresh(sub)
                fail_now = _db_clock_now(session)
                job.last_error = sanitize_infra_error(exc, component="provisioning")[:500]
                job.lease_token = None
                job.lease_expires_at = None
                if simulate_failure_step == "radreply":
                    job.step_state_json = {
                        **prior_step_state,
                        "radcheck": True,
                        "rolled_back": True,
                    }
                if is_replay or job.attempts >= job.max_attempts:
                    job.status = "DEAD_LETTER"
                    job.next_retry_at = None
                else:
                    backoff_sec = 30 * (2 ** (job.attempts - 1))
                    job.status = "PARTIAL_RETRY" if job.step_state_json else "FAILED"
                    job.next_retry_at = fail_now + timedelta(seconds=backoff_sec)
            session.flush()
            session.refresh(job)
            return job

        if job.job_type == "REVOKE_RADIUS":
            job.lease_token = None
            job.lease_expires_at = None
            session.flush()
            try:
                with session.begin_nested():
                    if simulate_failure_step == "revoke_radreply":
                        session.execute(
                            delete(RadCheck).where(
                                RadCheck.tenant_id == tenant_ctx.tenant_id,
                                RadCheck.network_account_id == sub.network_account_id,
                            )
                        )
                        session.flush()
                        raise RuntimeError("Simulated partial revocation failure at radreply step.")
                    revoke_radius_for_account_in_tx(
                        session,
                        tenant_id=tenant_ctx.tenant_id,
                        network_account_id=sub.network_account_id,
                    )
                    session.flush()
                job.status = "SUCCEEDED"
                job.last_error = None
                job.next_retry_at = None
                job.result_json = {"revoked": True}
            except Exception as exc:
                if not session.is_active:
                    raise
                session.refresh(job)
                session.refresh(sub)
                fail_now = _db_clock_now(session)
                job.last_error = sanitize_infra_error(exc, component="provisioning")[:500]
                job.lease_token = None
                job.lease_expires_at = None
                if is_replay or job.attempts >= job.max_attempts:
                    job.status = "DEAD_LETTER"
                    job.next_retry_at = None
                else:
                    backoff_sec = 30 * (2 ** (job.attempts - 1))
                    job.status = "FAILED"
                    job.next_retry_at = fail_now + timedelta(seconds=backoff_sec)
            session.flush()
            session.refresh(job)
            return job

        # ------------------------------------------------------------------
        # B. EXTERNAL-I/O JOB: DISCONNECT_SESSION (TX1 Claim -> CoA -> TX2 Fence)
        # ------------------------------------------------------------------
        if job.job_type == "DISCONNECT_SESSION":
            if job.network_session_id is None:
                job.status = "DEAD_LETTER"
                job.lease_token = None
                job.lease_expires_at = None
                job.last_error = "Missing network_session_id for DISCONNECT_SESSION job."
                session.flush()
                session.refresh(job)
                return job

            net_sess = session.scalar(
                select(NetworkSession).where(
                    NetworkSession.id == job.network_session_id,
                    NetworkSession.tenant_id == tenant_ctx.tenant_id,
                )
            )
            if net_sess is None:
                job.status = "DEAD_LETTER"
                job.lease_token = None
                job.lease_expires_at = None
                job.last_error = "Network session not found for tenant."
                session.flush()
                session.refresh(job)
                return job

            router = session.scalar(
                select(Router).where(
                    Router.id == net_sess.router_id,
                    Router.tenant_id == tenant_ctx.tenant_id,
                )
            )
            if router is None or router.status == "DISABLED":
                job.status = "DEAD_LETTER"
                job.lease_token = None
                job.lease_expires_at = None
                job.last_error = "Registered active router not found for session."
                session.flush()
                session.refresh(job)
                return job

            nas_ip = str(router.nas_ip_address) if router.nas_ip_address else None
            allowed, block_reason = validate_coa_target_ip(
                nas_ip_address=nas_ip,
                allowed_cidrs=settings.coa_allowed_cidr_list,
                require_allowlist=settings.coa_require_allowlist,
            )
            if not allowed or nas_ip is None:
                session.add(
                    DisconnectAttempt(
                        tenant_id=tenant_ctx.tenant_id,
                        provisioning_job_id=job.id,
                        subscription_id=sub.id,
                        router_id=router.id,
                        acct_session_id=net_sess.acct_session_id,
                        framed_ip_address=(
                            str(net_sess.framed_ip_address) if net_sess.framed_ip_address else None
                        ),
                        outcome="NETWORK_BLOCKED",
                        latency_ms=0,
                        error_code=block_reason or "network_blocked",
                    )
                )
                job.status = "DEAD_LETTER"
                job.lease_token = None
                job.lease_expires_at = None
                job.next_retry_at = None
                job.last_error = f"CoA target blocked: {block_reason}"
                job.result_json = {"outcome": "NETWORK_BLOCKED", "reason": block_reason}
                session.add(
                    AuditLog(
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=tenant_ctx.user_id if tenant_ctx.user_id.int != 0 else None,
                        action="subscription.coa_network_blocked",
                        resource_type="router",
                        resource_id=str(router.id),
                        request_id=request_id,
                        metadata_json={"reason": block_reason, "router_id": str(router.id)},
                    )
                )
                session.flush()
                session.refresh(job)
                return job

            # Decrypt CoA secret (prefer RADIUS_COA_SECRET, fallback to RADIUS_NAS_SECRET) in RAM.
            cred = session.scalar(
                select(RouterCredential).where(
                    RouterCredential.router_id == router.id,
                    RouterCredential.credential_type == "RADIUS_COA_SECRET",
                    RouterCredential.is_active.is_(True),
                )
            )
            if cred is None:
                cred = session.scalar(
                    select(RouterCredential).where(
                        RouterCredential.router_id == router.id,
                        RouterCredential.credential_type == "RADIUS_NAS_SECRET",
                        RouterCredential.is_active.is_(True),
                    )
                )
            if cred is None:
                job.status = "DEAD_LETTER"
                job.lease_token = None
                job.lease_expires_at = None
                job.last_error = "No active RADIUS_COA_SECRET or RADIUS_NAS_SECRET on router."
                session.flush()
                session.refresh(job)
                return job

            aad = build_credential_aad(
                tenant_id=tenant_ctx.tenant_id,
                router_id=router.id,
                credential_type=cred.credential_type,
                key_version=cred.key_version,
            )
            coa_secret = decrypt_secret(
                ciphertext=cred.secret_ciphertext,
                nonce=cred.secret_nonce,
                encoded_key=settings.credential_encryption_key,
                aad=aad,
            )
            coa_request = CoaDisconnectRequest(
                nas_ip_address=nas_ip,
                coa_port=router.coa_port,
                coa_secret=coa_secret,
                acct_session_id=net_sess.acct_session_id,
                username=net_sess.username,
                framed_ip_address=(
                    str(net_sess.framed_ip_address) if net_sess.framed_ip_address else None
                ),
                timeout_seconds=settings.coa_timeout_seconds,
            )
            coa_meta = {
                "subscription_id": sub.id,
                "router_id": router.id,
                "acct_session_id": net_sess.acct_session_id,
                "framed_ip_address": (
                    str(net_sess.framed_ip_address) if net_sess.framed_ip_address else None
                ),
            }

            # Persist RUNNING + ownership lease using authoritative PostgreSQL clock_timestamp().
            claimed_epoch = job.execution_epoch
            claimed_lease_token = uuid4()
            job.status = "RUNNING"
            job.lease_token = claimed_lease_token
            job.lease_expires_at = _db_clock_now(session) + timedelta(seconds=lease_ttl_seconds)
            session.flush()

    # External UDP 3799 CoA/Disconnect strictly OUTSIDE any open DB transaction.
    assert coa_request is not None
    assert claimed_epoch is not None and claimed_lease_token is not None
    coa_res: CoaDisconnectResult = coa_adapter.send_disconnect(coa_request)
    if on_before_tx2 is not None:
        on_before_tx2()

    # Transaction 2: Authoritative 3-condition DB-clock fenced result persistence.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        _set_provisioning_tx_timeouts(session)
        locked_job = session.scalar(
            select(ProvisioningJob)
            .where(
                ProvisioningJob.id == job_id,
                ProvisioningJob.execution_epoch == claimed_epoch,
                ProvisioningJob.lease_token == claimed_lease_token,
                ProvisioningJob.lease_expires_at > text("clock_timestamp()"),
            )
            .with_for_update()
        )
        if locked_job is None:
            raise ProvisioningJobLeaseLostError(
                f"Provisioning job {job_id} lost execution lease before TX2 commit "
                f"(epoch={claimed_epoch})."
            )

        session.add(
            DisconnectAttempt(
                tenant_id=tenant_ctx.tenant_id,
                provisioning_job_id=locked_job.id,
                subscription_id=coa_meta["subscription_id"],
                router_id=coa_meta["router_id"],
                acct_session_id=coa_meta["acct_session_id"],
                framed_ip_address=coa_meta["framed_ip_address"],
                outcome=coa_res.outcome,
                latency_ms=coa_res.latency_ms,
                error_code=coa_res.error_code,
            )
        )
        locked_job.result_json = {
            "outcome": coa_res.outcome,
            "latency_ms": coa_res.latency_ms,
            "error_code": coa_res.error_code,
        }
        locked_job.lease_token = None
        locked_job.lease_expires_at = None
        if coa_res.outcome == "ACKED":
            locked_job.status = "SUCCEEDED"
            locked_job.last_error = None
            locked_job.next_retry_at = None
        else:
            locked_job.last_error = f"CoA disconnect {coa_res.outcome}: {coa_res.error_code or ''}"
            if is_replay or locked_job.attempts >= locked_job.max_attempts:
                locked_job.status = "DEAD_LETTER"
                locked_job.next_retry_at = None
            else:
                backoff_sec = 30 * (2 ** (locked_job.attempts - 1))
                locked_job.status = "FAILED"
                locked_job.next_retry_at = _db_clock_now(session) + timedelta(seconds=backoff_sec)

        session.flush()
        session.refresh(locked_job)
        return locked_job


def process_tenant_outbox_events(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    coa_adapter: SessionControlAdapter,
    tenant_id: UUID,
    max_events: int = 50,
    scheduled_start_at: datetime | None = None,
    event_id: UUID | None = None,
) -> dict[str, int]:
    """Process PENDING outbox events strictly under tenant RLS (zero BYPASSRLS).

    When `event_id` is supplied, restricts selection to that single target event inside
    the same `FOR UPDATE SKIP LOCKED` transaction (zero competing dispatchers).
    """
    worker_ctx = VerifiedTenantContext(
        tenant_id=tenant_id,
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    now = datetime.now(UTC)
    processed = 0
    jobs_to_run: list[UUID] = []

    with tenant_scoped_transaction(session_factory, worker_ctx) as session:
        tenant = session.scalar(select(Tenant).where(Tenant.id == tenant_id))
        if tenant is None or tenant.status != "ACTIVE":
            return {"processed": 0, "jobs_executed": 0}

        stmt = (
            select(OutboxEvent)
            .where(
                OutboxEvent.tenant_id == tenant_id,
                OutboxEvent.status == "PENDING",
                (
                    OutboxEvent.next_attempt_at.is_(None)
                    | (OutboxEvent.next_attempt_at <= text("clock_timestamp()"))
                ),
            )
            .order_by(OutboxEvent.created_at.asc())
        )
        if event_id is not None:
            stmt = stmt.where(OutboxEvent.id == event_id).limit(1)
        else:
            stmt = stmt.limit(max_events)
        events = session.scalars(stmt.with_for_update(skip_locked=True)).all()

        for evt in events:
            evt.attempts += 1
            if evt.event_type == "payment.confirmed":
                raw_pid = evt.payload_json.get("payment_id")
                if raw_pid:
                    subs = activate_subscriptions_from_payment_in_tx(
                        session,
                        tenant_id=tenant_id,
                        payment_id=UUID(str(raw_pid)),
                        scheduled_start_at=scheduled_start_at,
                    )
                    for sub in subs:
                        pending_jobs = session.scalars(
                            select(ProvisioningJob).where(
                                ProvisioningJob.tenant_id == tenant_id,
                                ProvisioningJob.subscription_id == sub.id,
                                ProvisioningJob.status == "PENDING",
                            )
                        ).all()
                        jobs_to_run.extend(j.id for j in pending_jobs)
                evt.status = "PUBLISHED"
                evt.published_at = now
                processed += 1
            elif evt.event_type == "payment.refund_recorded":
                raw_rid = evt.payload_json.get("refund_id")
                if raw_rid:
                    refund_jobs = apply_refund_consequences_in_tx(
                        session,
                        tenant_id=tenant_id,
                        refund_id=UUID(str(raw_rid)),
                    )
                    jobs_to_run.extend(j.id for j in refund_jobs)
                evt.status = "PUBLISHED"
                evt.published_at = now
                processed += 1
            else:
                evt.status = "PUBLISHED"
                evt.published_at = now
                processed += 1

        session.flush()

    executed = 0
    for jid in jobs_to_run:
        execute_provisioning_job(
            session_factory,
            settings=settings,
            coa_adapter=coa_adapter,
            tenant_ctx=worker_ctx,
            job_id=jid,
        )
        executed += 1

    return {"processed": processed, "jobs_executed": executed}


def apply_refund_consequences_in_tx(
    session: Session,
    *,
    tenant_id: UUID,
    refund_id: UUID,
    actor_user_id: UUID | None = None,
    request_id: str | None = None,
) -> list[ProvisioningJob]:
    """Apply subscription revocation/suspension rules for a recorded refund's allocations."""
    refund = session.scalar(select(PaymentRefund).where(PaymentRefund.id == refund_id))
    if refund is None or refund.status == "FAILED":
        return []

    refund_allocs = session.scalars(
        select(PaymentRefundAllocation).where(
            PaymentRefundAllocation.tenant_id == tenant_id,
            PaymentRefundAllocation.payment_refund_id == refund_id,
        )
    ).all()

    now = datetime.now(UTC)
    disconnect_jobs: list[ProvisioningJob] = []

    for r_alloc in refund_allocs:
        pay_alloc = session.scalar(
            select(PaymentAllocation).where(PaymentAllocation.id == r_alloc.payment_allocation_id)
        )
        if pay_alloc is None:
            continue

        if pay_alloc.allocation_type == "OVERPAYMENT_CREDIT":
            session.add(
                AuditLog(
                    tenant_id=tenant_id,
                    actor_user_id=actor_user_id,
                    action="subscription.overpayment_credit_refunded",
                    resource_type="payment_allocation",
                    resource_id=str(pay_alloc.id),
                    request_id=request_id,
                    metadata_json={
                        "refund_id": str(refund_id),
                        "amount": str(r_alloc.amount),
                    },
                )
            )
            continue

        if pay_alloc.allocation_type != "PACKAGE_PURCHASE":
            continue

        sub_link = session.scalar(
            select(SubscriptionAllocation).where(
                SubscriptionAllocation.tenant_id == tenant_id,
                SubscriptionAllocation.payment_allocation_id == pay_alloc.id,
            )
        )
        if sub_link is None:
            continue

        sub = session.scalar(
            select(Subscription)
            .where(Subscription.id == sub_link.subscription_id)
            .with_for_update()
        )
        if sub is None or sub.status in ("REVOKED", "CANCELLED"):
            continue

        # Calculate cumulative non-failed refunds against this PACKAGE_PURCHASE allocation.
        total_refunded = sum(
            (
                row.amount
                for row in session.scalars(
                    select(PaymentRefundAllocation)
                    .join(
                        PaymentRefund,
                        PaymentRefund.id == PaymentRefundAllocation.payment_refund_id,
                    )
                    .where(
                        PaymentRefundAllocation.tenant_id == tenant_id,
                        PaymentRefundAllocation.payment_allocation_id == pay_alloc.id,
                        PaymentRefund.status != "FAILED",
                    )
                ).all()
            ),
            start=pay_alloc.amount * 0,
        )

        is_full_or_reversal = (
            refund.refund_type in ("FULL_REFUND", "PROVIDER_REVERSAL")
            or total_refunded >= pay_alloc.amount
        )

        if is_full_or_reversal:
            sub.status = "REVOKED"
            sub.revoked_at = now
            sub.status_reason = f"Revoked due to {refund.refund_type} ({refund.id})."
        else:
            sub.status = "SUSPENDED"
            sub.suspended_at = now
            sub.status_reason = "PARTIAL_REFUND_ON_PACKAGE_ALLOCATION"

        revoke_radius_for_account_in_tx(
            session, tenant_id=tenant_id, network_account_id=sub.network_account_id
        )
        jobs = enqueue_disconnect_jobs_for_subscription_in_tx(
            session,
            tenant_id=tenant_id,
            subscription=sub,
            reason_key=f"refund:{refund.id}",
        )
        disconnect_jobs.extend(jobs)

        session.add(
            AuditLog(
                tenant_id=tenant_id,
                actor_user_id=actor_user_id,
                action="subscription.refund_applied",
                resource_type="subscription",
                resource_id=str(sub.id),
                request_id=request_id,
                metadata_json={
                    "refund_id": str(refund_id),
                    "refund_type": refund.refund_type,
                    "new_status": sub.status,
                    "payment_allocation_id": str(pay_alloc.id),
                },
            )
        )

    session.flush()
    return disconnect_jobs


def sweep_due_subscriptions_for_tenant(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    coa_adapter: SessionControlAdapter,
    tenant_id: UUID,
    now: datetime | None = None,
) -> dict[str, int]:
    """Activate scheduled subscriptions and expire overdue/exhausted ones under tenant RLS."""
    worker_ctx = VerifiedTenantContext(
        tenant_id=tenant_id,
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    eff_now = now or datetime.now(UTC)
    activated = 0
    expired = 0
    jobs_to_run: list[UUID] = []

    with tenant_scoped_transaction(session_factory, worker_ctx) as session:
        # 1. Activate due SCHEDULED subscriptions.
        due_scheduled = session.scalars(
            select(Subscription)
            .where(
                Subscription.tenant_id == tenant_id,
                Subscription.status == "SCHEDULED",
                Subscription.scheduled_start_at.is_not(None),
                Subscription.scheduled_start_at <= eff_now,
            )
            .with_for_update(skip_locked=True)
        ).all()
        for sub in due_scheduled:
            snap = session.scalar(
                select(PackageSnapshot).where(PackageSnapshot.id == sub.package_snapshot_id)
            )
            sub.status = "PENDING_ACTIVATION"
            sub.starts_at = eff_now
            if snap and snap.validity_minutes:
                sub.expires_at = eff_now + timedelta(minutes=snap.validity_minutes)
            idem = f"activate:{sub.id}"
            job = session.scalar(
                select(ProvisioningJob).where(
                    ProvisioningJob.tenant_id == tenant_id,
                    ProvisioningJob.idempotency_key == idem,
                )
            )
            if job is None:
                job = ProvisioningJob(
                    tenant_id=tenant_id,
                    subscription_id=sub.id,
                    job_type="ACTIVATE_RADIUS",
                    status="PENDING",
                    idempotency_key=idem,
                    max_attempts=5,
                )
                session.add(job)
                session.flush()
            jobs_to_run.append(job.id)
            activated += 1

        # 2. Expire overdue ACTIVE or unused READY_FOR_FIRST_USE subscriptions.
        expiring = session.scalars(
            select(Subscription)
            .where(
                Subscription.tenant_id == tenant_id,
                (
                    (
                        (Subscription.status == "ACTIVE")
                        & Subscription.expires_at.is_not(None)
                        & (Subscription.expires_at <= eff_now)
                    )
                    | (
                        (Subscription.status == "READY_FOR_FIRST_USE")
                        & Subscription.activation_deadline_at.is_not(None)
                        & (Subscription.activation_deadline_at <= eff_now)
                    )
                ),
            )
            .with_for_update(skip_locked=True)
        ).all()
        for sub in expiring:
            sub.status = "EXPIRED"
            sub.expired_at = eff_now
            sub.status_reason = "Validity period elapsed."
            revoke_radius_for_account_in_tx(
                session, tenant_id=tenant_id, network_account_id=sub.network_account_id
            )
            disc_jobs = enqueue_disconnect_jobs_for_subscription_in_tx(
                session,
                tenant_id=tenant_id,
                subscription=sub,
                reason_key="expiry",
            )
            jobs_to_run.extend(j.id for j in disc_jobs)
            expired += 1

        session.flush()

    for jid in jobs_to_run:
        execute_provisioning_job(
            session_factory,
            settings=settings,
            coa_adapter=coa_adapter,
            tenant_ctx=worker_ctx,
            job_id=jid,
        )

    return {"activated": activated, "expired": expired, "jobs_executed": len(jobs_to_run)}


def suspend_subscription(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    coa_adapter: SessionControlAdapter,
    tenant_ctx: VerifiedTenantContext,
    subscription_id: UUID,
    reason: str,
    request_id: str | None = None,
) -> Subscription:
    now = datetime.now(UTC)
    disc_job_ids: list[UUID] = []
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        sub = session.scalar(
            select(Subscription).where(Subscription.id == subscription_id).with_for_update()
        )
        if sub is None:
            raise AuthError("Subscription not found.", status_code=404)
        sub.status = "SUSPENDED"
        sub.suspended_at = now
        sub.status_reason = reason.strip()[:500]
        revoke_radius_for_account_in_tx(
            session, tenant_id=tenant_ctx.tenant_id, network_account_id=sub.network_account_id
        )
        jobs = enqueue_disconnect_jobs_for_subscription_in_tx(
            session,
            tenant_id=tenant_ctx.tenant_id,
            subscription=sub,
            reason_key=f"suspend:{int(now.timestamp())}",
        )
        disc_job_ids = [j.id for j in jobs]
        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="subscription.suspended",
                resource_type="subscription",
                resource_id=str(sub.id),
                request_id=request_id,
                metadata_json={"reason": reason.strip()[:200]},
            )
        )
        session.flush()
        session.refresh(sub)

    for jid in disc_job_ids:
        execute_provisioning_job(
            session_factory,
            settings=settings,
            coa_adapter=coa_adapter,
            tenant_ctx=tenant_ctx,
            job_id=jid,
            request_id=request_id,
        )
    return sub


def list_subscriptions(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> list[Subscription]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(select(Subscription).order_by(Subscription.created_at.desc())).all()
        )


def list_provisioning_jobs(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> list[ProvisioningJob]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(
                select(ProvisioningJob).order_by(ProvisioningJob.created_at.desc())
            ).all()
        )


def list_disconnect_attempts(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> list[DisconnectAttempt]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(
                select(DisconnectAttempt).order_by(DisconnectAttempt.created_at.desc())
            ).all()
        )


def list_accounting_anomalies(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    status: str | None = None,
) -> list[AccountingAnomaly]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        stmt = select(AccountingAnomaly).order_by(AccountingAnomaly.created_at.desc())
        if status:
            stmt = stmt.where(AccountingAnomaly.resolution_status == status)
        return list(session.scalars(stmt).all())


def resolve_accounting_anomaly(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    anomaly_id: UUID,
    resolution_status: str,
    resolution_notes: str,
    request_id: str | None = None,
) -> AccountingAnomaly:
    now = datetime.now(UTC)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        anomaly = session.scalar(
            select(AccountingAnomaly).where(AccountingAnomaly.id == anomaly_id).with_for_update()
        )
        if anomaly is None:
            raise AuthError("Accounting anomaly not found.", status_code=404)
        anomaly.resolution_status = resolution_status
        anomaly.resolution_notes = resolution_notes.strip()
        anomaly.resolved_by_user_id = tenant_ctx.user_id
        anomaly.resolved_at = now
        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="accounting.anomaly_resolved",
                resource_type="accounting_anomaly",
                resource_id=str(anomaly.id),
                request_id=request_id,
                metadata_json={"resolution_status": resolution_status},
            )
        )
        session.flush()
        session.refresh(anomaly)
        return anomaly
