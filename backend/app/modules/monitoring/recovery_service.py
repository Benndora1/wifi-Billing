"""Milestone 11.6.4: Reuse-first, database-fenced automated recovery orchestration service.

Strictly delegates all execution to existing WiFlow pathways:
- Provisioning retries & approved DEAD_LETTER replays -> `execute_provisioning_job(...)`
- Targeted outbox dispatch & FAILED replays -> `process_tenant_outbox_events(..., event_id=...)`
- Router health rechecks -> `poll_tenant_routers_health(..., router_ids=[...])`

Zero competing execution pathways. Zero network I/O inside DB transactions.
All authoritative lease validity checks use PostgreSQL `clock_timestamp()`.
"""

from collections.abc import Callable
from contextlib import suppress
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import redis
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.integrations.radius.coa import SessionControlAdapter
from app.integrations.routers.base import RouterAdapter
from app.modules.identity.service import AuthError
from app.modules.monitoring.health_service import sanitize_infra_error
from app.modules.monitoring.models import RecoveryEvent, RecoveryOperation
from app.modules.monitoring.network_monitoring_service import poll_tenant_routers_health
from app.modules.network.models import Router, RouterCredential, RouterHealthMetric
from app.modules.payments.models import OutboxEvent
from app.modules.subscriptions.models import DisconnectAttempt, ProvisioningJob, Subscription
from app.modules.subscriptions.service import (
    ProvisioningJobInProgressError,
    ProvisioningJobLeaseLostError,
    ProvisioningJobStaleRunningError,
    ProvisioningReplayNotAllowedError,
    UnsupportedProvisioningJobTypeError,
    execute_provisioning_job,
    process_tenant_outbox_events,
)
from app.modules.tenants.models import Tenant

SUPPORTED_OUTBOX_EVENT_TYPES: tuple[str, ...] = (
    "payment.confirmed",
    "payment.refund_recorded",
)
_AUTOMATIC_ACTION_TYPES: frozenset[str] = frozenset(
    {
        "RETRY_PROVISIONING_JOB",
        "DISPATCH_ORPHANED_OUTBOX",
        "RECHECK_ROUTER_HEALTH",
    }
)

_ACTIVATE_COMPATIBLE_SUB_STATUSES: frozenset[str] = frozenset(
    {"PENDING_ACTIVATION", "ACTIVE", "READY_FOR_FIRST_USE"}
)
_COOLDOWN_EVENT_TYPES: tuple[str, ...] = (
    "EXECUTION_SUCCEEDED",
    "EXECUTION_FAILED",
    "RETRY_SCHEDULED",
    "EXHAUSTED",
    "LEASE_LOST",
)


class RecoveryError(RuntimeError):
    """Base error for M11.6 recovery orchestration."""


class RecoveryOperationLeaseLostError(RecoveryError):
    """Raised when recovery operation finalization fails DB clock_timestamp() fencing."""


class RecoveryPolicyRejectedError(RecoveryError):
    """Raised when a target is forbidden by recovery policy (e.g., NETWORK_BLOCKED, COA_UPDATE)."""


class RecoveryConflictError(RecoveryError):
    """Raised on invalid state transitions or active recovery conflicts."""


def _set_recovery_tx_timeouts(session: Session) -> None:
    session.execute(text("SELECT set_config('lock_timeout', '2000ms', true)"))
    session.execute(text("SELECT set_config('statement_timeout', '5000ms', true)"))


def _db_clock_now(session: Session) -> datetime:
    db_now = session.execute(text("SELECT clock_timestamp()")).scalar_one()
    assert isinstance(db_now, datetime)
    return db_now


def _actor_fields(
    tenant_ctx: VerifiedTenantContext,
    *,
    actor_type: str | None = None,
) -> tuple[str, UUID | None]:
    if actor_type is not None:
        uid = tenant_ctx.user_id if tenant_ctx.user_id.int != 0 else None
        return actor_type, (None if actor_type == "SYSTEM_WORKER" else uid)
    if tenant_ctx.user_id.int == 0:
        return "SYSTEM_WORKER", None
    return "TENANT_USER", tenant_ctx.user_id


def _append_recovery_event(
    session: Session,
    *,
    tenant_id: UUID,
    recovery_operation_id: UUID | None,
    action_type: str,
    target_resource_type: str,
    target_resource_id: UUID,
    event_type: str,
    actor_type: str,
    actor_user_id: UUID | None,
    status_before: str | None = None,
    status_after: str | None = None,
    execution_epoch: int = 0,
    attempt_number: int = 0,
    replay_generation: int = 0,
    error_message: str | None = None,
    details_json: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> RecoveryEvent:
    evt = RecoveryEvent(
        tenant_id=tenant_id,
        recovery_operation_id=recovery_operation_id,
        action_type=action_type,
        target_resource_type=target_resource_type,
        target_resource_id=target_resource_id,
        event_type=event_type,
        status_before=status_before,
        status_after=status_after,
        execution_epoch=execution_epoch,
        attempt_number=attempt_number,
        replay_generation=replay_generation,
        actor_type=actor_type,
        actor_user_id=None if actor_type == "SYSTEM_WORKER" else actor_user_id,
        error_message=error_message[:500] if error_message else None,
        details_json=details_json or {},
        request_id=request_id,
    )
    session.add(evt)
    return evt


def _is_provisioning_job_network_blocked(
    session: Session,
    *,
    tenant_id: UUID,
    job: ProvisioningJob,
) -> bool:
    if job.result_json.get("outcome") == "NETWORK_BLOCKED":
        return True
    blocked_row = session.scalar(
        select(DisconnectAttempt.id)
        .where(
            DisconnectAttempt.tenant_id == tenant_id,
            DisconnectAttempt.provisioning_job_id == job.id,
            DisconnectAttempt.outcome == "NETWORK_BLOCKED",
        )
        .limit(1)
    )
    return blocked_row is not None


def _is_router_poll_lock_active(
    settings: Settings,
    *,
    tenant_id: UUID,
    router_id: UUID,
) -> bool | None:
    """Non-destructively check whether the M11.5 Redis router poll lock is currently held.

    Returns:
        True  -> lock key exists (previous poll may still be active)
        False -> lock key absent (previous poll confirmed terminated)
        None  -> Redis unavailable (fail-closed: cannot confirm termination)
    """
    lock_key = f"wiflow:router_poll_lock:{tenant_id}:{router_id}"
    client: redis.Redis | None = None
    try:
        client = redis.Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
        return bool(client.exists(lock_key))
    except Exception:
        return None
    finally:
        if client is not None:
            with suppress(Exception):
                client.close()  # type: ignore[no-untyped-call]


def _is_target_in_cooldown(
    session: Session,
    *,
    tenant_id: UUID,
    target_resource_type: str,
    target_resource_id: UUID,
    cooldown_seconds: int,
) -> bool:
    if cooldown_seconds <= 0:
        return False
    recent = session.scalar(
        select(RecoveryEvent.id)
        .where(
            RecoveryEvent.tenant_id == tenant_id,
            RecoveryEvent.target_resource_type == target_resource_type,
            RecoveryEvent.target_resource_id == target_resource_id,
            RecoveryEvent.event_type.in_(_COOLDOWN_EVENT_TYPES),
            RecoveryEvent.created_at
            > text("clock_timestamp() - make_interval(secs => :sec)").bindparams(
                sec=cooldown_seconds
            ),
        )
        .limit(1)
    )
    return recent is not None


def _is_tenant_circuit_open(
    session: Session,
    *,
    tenant_id: UUID,
    settings: Settings,
) -> bool:
    """Check whether consecutive recent recovery failures trip the per-tenant circuit breaker."""
    window_sec = settings.recovery_circuit_breaker_window_seconds
    threshold = settings.recovery_circuit_breaker_failure_threshold
    recent_events = session.scalars(
        select(RecoveryEvent.event_type)
        .where(
            RecoveryEvent.tenant_id == tenant_id,
            RecoveryEvent.event_type.in_(("EXECUTION_SUCCEEDED", "EXECUTION_FAILED", "EXHAUSTED")),
            RecoveryEvent.created_at
            >= text("clock_timestamp() - make_interval(secs => :sec)").bindparams(sec=window_sec),
        )
        .order_by(RecoveryEvent.created_at.desc())
        .limit(threshold)
    ).all()
    consecutive_failures = 0
    for etype in recent_events:
        if etype == "EXECUTION_SUCCEEDED":
            break
        consecutive_failures += 1
    return consecutive_failures >= threshold


def supersede_expired_recovery_operations(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    tenant_ctx: VerifiedTenantContext,
    batch_limit: int = 25,
    actor_type: str | None = None,
    request_id: str | None = None,
) -> dict[str, int]:
    """Explicitly supersede ownership of expired RUNNING recovery operations.

    - Locks expired RUNNING rows with `FOR UPDATE SKIP LOCKED`.
    - Increments `execution_epoch`, invalidates `lease_token`, clears `lease_expires_at`.
    - For provisioning/outbox: inspects actual target state; marks `SUCCEEDED` only if
      conclusively established, otherwise escalates to `MANUAL_REVIEW` (never blindly retries).
    - For router health checks: marks `SUCCEEDED` if fresh metric exists; retries (`FAILED`)
      only if previous M11.5 lock is confirmed terminated and router remains eligible.
    """
    actor_type, actor_uid = _actor_fields(tenant_ctx, actor_type=actor_type)
    superseded = 0
    resolved_succeeded = 0
    escalated_manual_review = 0
    scheduled_retry = 0
    exhausted = 0

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        _set_recovery_tx_timeouts(session)
        expired_ops = session.scalars(
            select(RecoveryOperation)
            .where(
                RecoveryOperation.tenant_id == tenant_ctx.tenant_id,
                RecoveryOperation.status == "RUNNING",
                (
                    RecoveryOperation.lease_expires_at.is_(None)
                    | (RecoveryOperation.lease_expires_at <= text("clock_timestamp()"))
                ),
            )
            .order_by(RecoveryOperation.lease_expires_at.asc().nulls_first())
            .limit(batch_limit)
            .with_for_update(skip_locked=True)
        ).all()

        for op in expired_ops:
            db_now = _db_clock_now(session)
            if op.lease_expires_at is not None and op.lease_expires_at > db_now:
                continue

            # Explicitly supersede ownership so the prior worker can never finalize.
            op.execution_epoch += 1
            op.lease_token = None
            op.lease_expires_at = None
            op.last_progress_at = db_now
            superseded += 1

            _append_recovery_event(
                session,
                tenant_id=tenant_ctx.tenant_id,
                recovery_operation_id=op.id,
                action_type=op.action_type,
                target_resource_type=op.target_resource_type,
                target_resource_id=op.target_resource_id,
                event_type="LEASE_LOST",
                actor_type=actor_type,
                actor_user_id=actor_uid,
                status_before="RUNNING",
                status_after="RUNNING",
                execution_epoch=op.execution_epoch,
                attempt_number=op.attempts,
                replay_generation=op.replay_generation,
                details_json={"reason": "lease_expired_ownership_superseded"},
                request_id=request_id,
            )

            if op.target_resource_type == "provisioning_job":
                job = session.scalar(
                    select(ProvisioningJob).where(
                        ProvisioningJob.tenant_id == tenant_ctx.tenant_id,
                        ProvisioningJob.id == op.target_resource_id,
                    )
                )
                if job is not None and job.status == "SUCCEEDED":
                    op.status = "SUCCEEDED"
                    op.last_error = None
                    op.result_json = {"verified_target_status": "SUCCEEDED", "via": "supersession"}
                    resolved_succeeded += 1
                    _append_recovery_event(
                        session,
                        tenant_id=tenant_ctx.tenant_id,
                        recovery_operation_id=op.id,
                        action_type=op.action_type,
                        target_resource_type=op.target_resource_type,
                        target_resource_id=op.target_resource_id,
                        event_type="EXECUTION_SUCCEEDED",
                        actor_type=actor_type,
                        actor_user_id=actor_uid,
                        status_before="RUNNING",
                        status_after="SUCCEEDED",
                        execution_epoch=op.execution_epoch,
                        attempt_number=op.attempts,
                        replay_generation=op.replay_generation,
                        details_json={"verified_target_status": "SUCCEEDED"},
                        request_id=request_id,
                    )
                else:
                    op.status = "MANUAL_REVIEW"
                    op.last_error = "Recovery lease expired with ambiguous provisioning outcome."
                    op.result_json = {
                        "verified_target_status": job.status if job is not None else "MISSING"
                    }
                    escalated_manual_review += 1
                    _append_recovery_event(
                        session,
                        tenant_id=tenant_ctx.tenant_id,
                        recovery_operation_id=op.id,
                        action_type=op.action_type,
                        target_resource_type=op.target_resource_type,
                        target_resource_id=op.target_resource_id,
                        event_type="MANUAL_REVIEW_REQUIRED",
                        actor_type=actor_type,
                        actor_user_id=actor_uid,
                        status_before="RUNNING",
                        status_after="MANUAL_REVIEW",
                        execution_epoch=op.execution_epoch,
                        attempt_number=op.attempts,
                        replay_generation=op.replay_generation,
                        error_message=op.last_error,
                        details_json=op.result_json,
                        request_id=request_id,
                    )
            elif op.target_resource_type == "outbox_event":
                evt = session.scalar(
                    select(OutboxEvent).where(
                        OutboxEvent.tenant_id == tenant_ctx.tenant_id,
                        OutboxEvent.id == op.target_resource_id,
                    )
                )
                if evt is not None and evt.status == "PUBLISHED" and evt.published_at is not None:
                    op.status = "SUCCEEDED"
                    op.last_error = None
                    op.result_json = {"verified_target_status": "PUBLISHED", "via": "supersession"}
                    resolved_succeeded += 1
                    _append_recovery_event(
                        session,
                        tenant_id=tenant_ctx.tenant_id,
                        recovery_operation_id=op.id,
                        action_type=op.action_type,
                        target_resource_type=op.target_resource_type,
                        target_resource_id=op.target_resource_id,
                        event_type="EXECUTION_SUCCEEDED",
                        actor_type=actor_type,
                        actor_user_id=actor_uid,
                        status_before="RUNNING",
                        status_after="SUCCEEDED",
                        execution_epoch=op.execution_epoch,
                        attempt_number=op.attempts,
                        replay_generation=op.replay_generation,
                        details_json={"verified_target_status": "PUBLISHED"},
                        request_id=request_id,
                    )
                else:
                    op.status = "MANUAL_REVIEW"
                    op.last_error = "Recovery lease expired with ambiguous outbox outcome."
                    op.result_json = {
                        "verified_target_status": evt.status if evt is not None else "MISSING"
                    }
                    escalated_manual_review += 1
                    _append_recovery_event(
                        session,
                        tenant_id=tenant_ctx.tenant_id,
                        recovery_operation_id=op.id,
                        action_type=op.action_type,
                        target_resource_type=op.target_resource_type,
                        target_resource_id=op.target_resource_id,
                        event_type="MANUAL_REVIEW_REQUIRED",
                        actor_type=actor_type,
                        actor_user_id=actor_uid,
                        status_before="RUNNING",
                        status_after="MANUAL_REVIEW",
                        execution_epoch=op.execution_epoch,
                        attempt_number=op.attempts,
                        replay_generation=op.replay_generation,
                        error_message=op.last_error,
                        details_json=op.result_json,
                        request_id=request_id,
                    )
            else:
                # Router health check: check if fresh metric was persisted since op creation.
                fresh_metric = session.scalar(
                    select(RouterHealthMetric)
                    .where(
                        RouterHealthMetric.tenant_id == tenant_ctx.tenant_id,
                        RouterHealthMetric.router_id == op.target_resource_id,
                        RouterHealthMetric.checked_at >= op.created_at,
                    )
                    .order_by(RouterHealthMetric.checked_at.desc())
                    .limit(1)
                )
                if fresh_metric is not None:
                    op.status = "SUCCEEDED"
                    op.last_error = None
                    op.result_json = {
                        "router_status": fresh_metric.status,
                        "via": "supersession",
                    }
                    resolved_succeeded += 1
                    _append_recovery_event(
                        session,
                        tenant_id=tenant_ctx.tenant_id,
                        recovery_operation_id=op.id,
                        action_type=op.action_type,
                        target_resource_type=op.target_resource_type,
                        target_resource_id=op.target_resource_id,
                        event_type="EXECUTION_SUCCEEDED",
                        actor_type=actor_type,
                        actor_user_id=actor_uid,
                        status_before="RUNNING",
                        status_after="SUCCEEDED",
                        execution_epoch=op.execution_epoch,
                        attempt_number=op.attempts,
                        replay_generation=op.replay_generation,
                        details_json=op.result_json,
                        request_id=request_id,
                    )
                else:
                    lock_active = _is_router_poll_lock_active(
                        settings,
                        tenant_id=tenant_ctx.tenant_id,
                        router_id=op.target_resource_id,
                    )
                    router = session.scalar(
                        select(Router).where(
                            Router.tenant_id == tenant_ctx.tenant_id,
                            Router.id == op.target_resource_id,
                        )
                    )
                    if (
                        lock_active is False
                        and router is not None
                        and router.status != "MAINTENANCE"
                    ):
                        if op.attempts >= op.max_attempts:
                            op.status = "EXHAUSTED"
                            op.next_retry_at = None
                            op.last_error = "Router recheck lease expired; retry budget exhausted."
                            exhausted += 1
                            evt_kind = "EXHAUSTED"
                        else:
                            backoff = 30 * (2 ** max(0, op.attempts - 1))
                            op.status = "FAILED"
                            op.next_retry_at = db_now + timedelta(seconds=backoff)
                            op.last_error = "Router recheck lease expired; confirmed terminated."
                            scheduled_retry += 1
                            evt_kind = "RETRY_SCHEDULED"
                        _append_recovery_event(
                            session,
                            tenant_id=tenant_ctx.tenant_id,
                            recovery_operation_id=op.id,
                            action_type=op.action_type,
                            target_resource_type=op.target_resource_type,
                            target_resource_id=op.target_resource_id,
                            event_type=evt_kind,
                            actor_type=actor_type,
                            actor_user_id=actor_uid,
                            status_before="RUNNING",
                            status_after=op.status,
                            execution_epoch=op.execution_epoch,
                            attempt_number=op.attempts,
                            replay_generation=op.replay_generation,
                            error_message=op.last_error,
                            request_id=request_id,
                        )
                    else:
                        op.status = "MANUAL_REVIEW"
                        op.last_error = (
                            "Router recheck lease expired; prior poll not confirmed terminated."
                        )
                        escalated_manual_review += 1
                        _append_recovery_event(
                            session,
                            tenant_id=tenant_ctx.tenant_id,
                            recovery_operation_id=op.id,
                            action_type=op.action_type,
                            target_resource_type=op.target_resource_type,
                            target_resource_id=op.target_resource_id,
                            event_type="MANUAL_REVIEW_REQUIRED",
                            actor_type=actor_type,
                            actor_user_id=actor_uid,
                            status_before="RUNNING",
                            status_after="MANUAL_REVIEW",
                            execution_epoch=op.execution_epoch,
                            attempt_number=op.attempts,
                            replay_generation=op.replay_generation,
                            error_message=op.last_error,
                            details_json={"lock_active": lock_active},
                            request_id=request_id,
                        )

        session.flush()

    return {
        "superseded": superseded,
        "resolved_succeeded": resolved_succeeded,
        "escalated_manual_review": escalated_manual_review,
        "scheduled_retry": scheduled_retry,
        "exhausted": exhausted,
    }


def _revalidate_target_in_tx(
    session: Session,
    *,
    tenant_id: UUID,
    op: RecoveryOperation,
) -> tuple[bool, str | None]:
    """Business-state revalidation immediately before delegated execution."""
    tenant = session.scalar(select(Tenant).where(Tenant.id == tenant_id))
    if tenant is None or tenant.status != "ACTIVE":
        return False, "tenant_not_active"

    if op.target_resource_type == "provisioning_job":
        job = session.scalar(
            select(ProvisioningJob).where(
                ProvisioningJob.tenant_id == tenant_id,
                ProvisioningJob.id == op.target_resource_id,
            )
        )
        if job is None:
            return False, "provisioning_job_missing"
        if job.status == "SUCCEEDED":
            return False, "provisioning_job_already_succeeded"
        if job.status == "RUNNING":
            return False, "provisioning_job_running_observe_only"
        if job.job_type == "COA_UPDATE":
            return False, "unsupported_job_type_coa_update"
        if _is_provisioning_job_network_blocked(session, tenant_id=tenant_id, job=job):
            return False, "network_blocked_never_automate"

        sub = session.scalar(
            select(Subscription).where(
                Subscription.tenant_id == tenant_id,
                Subscription.id == job.subscription_id,
            )
        )
        if sub is None:
            return False, "subscription_missing"
        if (
            job.job_type == "ACTIVATE_RADIUS"
            and sub.status not in _ACTIVATE_COMPATIBLE_SUB_STATUSES
        ):
            return False, f"subscription_incompatible_status:{sub.status}"

        if op.action_type == "RETRY_PROVISIONING_JOB":
            if job.status not in ("FAILED", "PARTIAL_RETRY"):
                return False, f"job_status_changed:{job.status}"
            if job.attempts >= job.max_attempts:
                return False, "job_attempts_exhausted"
            db_now = _db_clock_now(session)
            if job.next_retry_at is not None and job.next_retry_at > db_now:
                return False, "job_retry_not_due"
            return True, None

        if op.action_type == "REPLAY_DEAD_LETTER_JOB":
            if job.status != "DEAD_LETTER":
                return False, f"replay_job_not_dead_letter:{job.status}"
            if job.replay_attempts_used >= job.replay_budget_max:
                return False, "replay_budget_exhausted"
            return True, None

        return False, f"unsupported_action:{op.action_type}"

    if op.target_resource_type == "outbox_event":
        evt = session.scalar(
            select(OutboxEvent).where(
                OutboxEvent.tenant_id == tenant_id,
                OutboxEvent.id == op.target_resource_id,
            )
        )
        if evt is None:
            return False, "outbox_event_missing"
        if evt.status == "PUBLISHED":
            return False, "outbox_event_already_published"
        if evt.status != "PENDING":
            return False, f"outbox_event_status_not_pending:{evt.status}"
        if evt.event_type not in SUPPORTED_OUTBOX_EVENT_TYPES:
            return False, f"unsupported_outbox_event_type:{evt.event_type}"
        db_now = _db_clock_now(session)
        if evt.next_attempt_at is not None and evt.next_attempt_at > db_now:
            return False, "outbox_next_attempt_in_future"
        return True, None

    if op.target_resource_type == "router":
        router = session.scalar(
            select(Router).where(
                Router.tenant_id == tenant_id,
                Router.id == op.target_resource_id,
            )
        )
        if router is None:
            return False, "router_missing"
        if router.status == "MAINTENANCE":
            return False, "router_in_maintenance"
        has_api_cred = session.scalar(
            select(RouterCredential.id)
            .where(
                RouterCredential.tenant_id == tenant_id,
                RouterCredential.router_id == router.id,
                RouterCredential.credential_type == "ROUTER_API",
                RouterCredential.is_active.is_(True),
            )
            .limit(1)
        )
        if has_api_cred is None:
            return False, "router_missing_api_credential"
        return True, None

    return False, f"unsupported_target_type:{op.target_resource_type}"


def detect_and_enqueue_recovery_candidates(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    tenant_ctx: VerifiedTenantContext,
    trigger_source: str = "AUTO_SWEEP",
    max_operations: int | None = None,
    actor_type: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Detect eligible AUTOMATIC_RECOVERY targets and enqueue durable PENDING operations."""
    eff_limit = max(
        1,
        min(
            max_operations or settings.recovery_max_operations_per_sweep,
            settings.recovery_max_operations_per_sweep,
        ),
    )
    actor_type, actor_uid = _actor_fields(tenant_ctx, actor_type=actor_type)
    created_ids: list[UUID] = []
    skipped_cooldown = 0
    skipped_circuit_open = 0
    skipped_existing_active = 0

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        _set_recovery_tx_timeouts(session)
        tenant = session.scalar(select(Tenant).where(Tenant.id == tenant_ctx.tenant_id))
        if tenant is None or tenant.status != "ACTIVE":
            return {
                "created_operation_ids": [],
                "skipped_cooldown": 0,
                "skipped_circuit_open": 0,
                "skipped_existing_active": 0,
                "circuit_open": False,
            }

        if _is_tenant_circuit_open(session, tenant_id=tenant_ctx.tenant_id, settings=settings):
            _append_recovery_event(
                session,
                tenant_id=tenant_ctx.tenant_id,
                recovery_operation_id=None,
                action_type="RETRY_PROVISIONING_JOB",
                target_resource_type="provisioning_job",
                target_resource_id=tenant_ctx.tenant_id,
                event_type="SKIPPED_CIRCUIT_OPEN",
                actor_type=actor_type,
                actor_user_id=actor_uid,
                details_json={
                    "threshold": settings.recovery_circuit_breaker_failure_threshold,
                    "window_seconds": settings.recovery_circuit_breaker_window_seconds,
                },
                request_id=request_id,
            )
            session.flush()
            return {
                "created_operation_ids": [],
                "skipped_cooldown": 0,
                "skipped_circuit_open": 1,
                "skipped_existing_active": 0,
                "circuit_open": True,
            }

        candidates: list[tuple[str, str, UUID, str]] = []

        # 1. Due FAILED or PARTIAL_RETRY provisioning jobs (excludes RUNNING/COA_UPDATE/DEAD_LETTER)
        due_jobs = session.scalars(
            select(ProvisioningJob)
            .where(
                ProvisioningJob.tenant_id == tenant_ctx.tenant_id,
                ProvisioningJob.status.in_(("FAILED", "PARTIAL_RETRY")),
                ProvisioningJob.job_type != "COA_UPDATE",
                ProvisioningJob.attempts < ProvisioningJob.max_attempts,
                (
                    ProvisioningJob.next_retry_at.is_(None)
                    | (ProvisioningJob.next_retry_at <= text("clock_timestamp()"))
                ),
            )
            .order_by(ProvisioningJob.next_retry_at.asc().nulls_first())
            .limit(eff_limit)
        ).all()
        for job in due_jobs:
            if _is_provisioning_job_network_blocked(
                session, tenant_id=tenant_ctx.tenant_id, job=job
            ):
                continue
            candidates.append(
                (
                    "RETRY_PROVISIONING_JOB",
                    "provisioning_job",
                    job.id,
                    f"Automatic retry for due {job.status} {job.job_type} job.",
                )
            )

        # 2. Eligible orphaned PENDING outbox events (separate age grace vs next_attempt_at)
        remaining = eff_limit - len(candidates)
        if remaining > 0:
            orphaned_events = session.scalars(
                select(OutboxEvent)
                .where(
                    OutboxEvent.tenant_id == tenant_ctx.tenant_id,
                    OutboxEvent.status == "PENDING",
                    OutboxEvent.event_type.in_(SUPPORTED_OUTBOX_EVENT_TYPES),
                    OutboxEvent.created_at
                    <= text("clock_timestamp() - make_interval(secs => :grace)").bindparams(
                        grace=settings.recovery_outbox_dispatch_grace_seconds
                    ),
                    (
                        OutboxEvent.next_attempt_at.is_(None)
                        | (OutboxEvent.next_attempt_at <= text("clock_timestamp()"))
                    ),
                )
                .order_by(OutboxEvent.created_at.asc())
                .limit(remaining)
            ).all()
            for evt in orphaned_events:
                candidates.append(
                    (
                        "DISPATCH_ORPHANED_OUTBOX",
                        "outbox_event",
                        evt.id,
                        f"Automatic dispatch for orphaned PENDING outbox event ({evt.event_type}).",
                    )
                )

        # 3. Stale non-MAINTENANCE routers with active ROUTER_API credential
        remaining = eff_limit - len(candidates)
        if remaining > 0:
            stale_routers = session.scalars(
                select(Router)
                .where(
                    Router.tenant_id == tenant_ctx.tenant_id,
                    Router.status != "MAINTENANCE",
                    (
                        Router.last_health_check_at.is_(None)
                        | (
                            Router.last_health_check_at
                            <= text("clock_timestamp() - make_interval(secs => :stale)").bindparams(
                                stale=settings.router_health_stale_seconds
                            )
                        )
                    ),
                )
                .order_by(Router.last_health_check_at.asc().nulls_first())
                .limit(remaining)
            ).all()
            for router in stale_routers:
                has_cred = session.scalar(
                    select(RouterCredential.id)
                    .where(
                        RouterCredential.tenant_id == tenant_ctx.tenant_id,
                        RouterCredential.router_id == router.id,
                        RouterCredential.credential_type == "ROUTER_API",
                        RouterCredential.is_active.is_(True),
                    )
                    .limit(1)
                )
                if has_cred is None:
                    continue
                candidates.append(
                    (
                        "RECHECK_ROUTER_HEALTH",
                        "router",
                        router.id,
                        "Automatic bounded health recheck for stale router.",
                    )
                )

        for action_type, target_type, target_id, reason in candidates[:eff_limit]:
            if _is_target_in_cooldown(
                session,
                tenant_id=tenant_ctx.tenant_id,
                target_resource_type=target_type,
                target_resource_id=target_id,
                cooldown_seconds=settings.recovery_target_cooldown_seconds,
            ):
                skipped_cooldown += 1
                _append_recovery_event(
                    session,
                    tenant_id=tenant_ctx.tenant_id,
                    recovery_operation_id=None,
                    action_type=action_type,
                    target_resource_type=target_type,
                    target_resource_id=target_id,
                    event_type="SKIPPED_COOLDOWN",
                    actor_type=actor_type,
                    actor_user_id=actor_uid,
                    details_json={"cooldown_seconds": settings.recovery_target_cooldown_seconds},
                    request_id=request_id,
                )
                continue

            op_id = uuid4()
            idem_key = f"{trigger_source.lower()}:{action_type}:{target_id}:{op_id.hex[:12]}"
            insert_stmt = (
                pg_insert(RecoveryOperation)
                .values(
                    id=op_id,
                    tenant_id=tenant_ctx.tenant_id,
                    action_type=action_type,
                    target_resource_type=target_type,
                    target_resource_id=target_id,
                    status="PENDING",
                    trigger_source=trigger_source,
                    idempotency_key=idem_key,
                    max_attempts=settings.recovery_default_max_attempts,
                    requested_by_user_id=actor_uid,
                    reason=reason,
                    request_id=request_id,
                )
                .on_conflict_do_nothing()
                .returning(RecoveryOperation.id)
            )
            inserted_id = session.execute(insert_stmt).scalar_one_or_none()
            if inserted_id is None:
                skipped_existing_active += 1
                continue

            created_ids.append(inserted_id)
            _append_recovery_event(
                session,
                tenant_id=tenant_ctx.tenant_id,
                recovery_operation_id=inserted_id,
                action_type=action_type,
                target_resource_type=target_type,
                target_resource_id=target_id,
                event_type="CREATED",
                actor_type=actor_type,
                actor_user_id=actor_uid,
                status_before=None,
                status_after="PENDING",
                details_json={"trigger_source": trigger_source},
                request_id=request_id,
            )

        session.flush()

    return {
        "created_operation_ids": created_ids,
        "skipped_cooldown": skipped_cooldown,
        "skipped_circuit_open": skipped_circuit_open,
        "skipped_existing_active": skipped_existing_active,
        "circuit_open": False,
    }


def execute_recovery_operation(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    coa_adapter: SessionControlAdapter,
    router_adapter: RouterAdapter,
    tenant_ctx: VerifiedTenantContext,
    operation_id: UUID,
    actor_type: str | None = None,
    request_id: str | None = None,
    on_before_finalize: Callable[[], None] | None = None,
) -> RecoveryOperation:
    """Execute one durable recovery operation with DB-clock lease fencing & zero competing paths."""
    actor_type, actor_uid = _actor_fields(tenant_ctx, actor_type=actor_type)
    claimed_epoch: int | None = None
    claimed_lease_token: UUID | None = None
    action_type = ""
    target_type = ""
    target_id: UUID | None = None
    op_attempts = 0
    op_replay_gen = 0

    # TX1: Claim operation via FOR UPDATE SKIP LOCKED + business-state revalidation.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        _set_recovery_tx_timeouts(session)
        op = session.scalar(
            select(RecoveryOperation)
            .where(
                RecoveryOperation.tenant_id == tenant_ctx.tenant_id,
                RecoveryOperation.id == operation_id,
            )
            .with_for_update(skip_locked=True)
        )
        if op is None:
            exists_op = session.scalar(
                select(RecoveryOperation).where(
                    RecoveryOperation.tenant_id == tenant_ctx.tenant_id,
                    RecoveryOperation.id == operation_id,
                )
            )
            if exists_op is None:
                raise AuthError("Recovery operation not found.", status_code=404)
            raise RecoveryConflictError(
                f"Recovery operation {operation_id} is currently locked by another worker."
            )

        if op.status not in ("PENDING", "FAILED"):
            return op

        db_now = _db_clock_now(session)
        if op.status == "FAILED" and op.next_retry_at is not None and op.next_retry_at > db_now:
            return op

        # Independently enforce per-tenant circuit breaker before claiming automatic operations.
        # Explicitly approved manual replays remain executable subject to their own policy checks.
        if op.action_type in _AUTOMATIC_ACTION_TYPES and _is_tenant_circuit_open(
            session, tenant_id=tenant_ctx.tenant_id, settings=settings
        ):
            _append_recovery_event(
                session,
                tenant_id=tenant_ctx.tenant_id,
                recovery_operation_id=op.id,
                action_type=op.action_type,
                target_resource_type=op.target_resource_type,
                target_resource_id=op.target_resource_id,
                event_type="SKIPPED_CIRCUIT_OPEN",
                actor_type=actor_type,
                actor_user_id=actor_uid,
                status_before=op.status,
                status_after=op.status,
                execution_epoch=op.execution_epoch,
                attempt_number=op.attempts,
                replay_generation=op.replay_generation,
                details_json={
                    "threshold": settings.recovery_circuit_breaker_failure_threshold,
                    "window_seconds": settings.recovery_circuit_breaker_window_seconds,
                },
                request_id=request_id,
            )
            session.flush()
            session.refresh(op)
            return op

        prior_status = op.status
        op.execution_epoch += 1
        claimed_epoch = op.execution_epoch
        claimed_lease_token = uuid4()
        op.lease_token = claimed_lease_token
        op.lease_expires_at = db_now + timedelta(
            seconds=settings.recovery_operation_lease_ttl_seconds
        )
        op.last_progress_at = db_now
        op.status = "RUNNING"
        op.attempts += 1

        action_type = op.action_type
        target_type = op.target_resource_type
        target_id = op.target_resource_id
        op_attempts = op.attempts
        op_replay_gen = op.replay_generation

        _append_recovery_event(
            session,
            tenant_id=tenant_ctx.tenant_id,
            recovery_operation_id=op.id,
            action_type=action_type,
            target_resource_type=target_type,
            target_resource_id=target_id,
            event_type="CLAIMED",
            actor_type=actor_type,
            actor_user_id=actor_uid,
            status_before=prior_status,
            status_after="RUNNING",
            execution_epoch=claimed_epoch,
            attempt_number=op_attempts,
            replay_generation=op_replay_gen,
            request_id=request_id,
        )

        # Immediately revalidate target business state before releasing TX1.
        eligible, inelig_reason = _revalidate_target_in_tx(
            session, tenant_id=tenant_ctx.tenant_id, op=op
        )
        if not eligible:
            op.status = "CANCELLED"
            op.lease_token = None
            op.lease_expires_at = None
            op.last_error = inelig_reason
            op.result_json = {"skipped_reason": inelig_reason}
            _append_recovery_event(
                session,
                tenant_id=tenant_ctx.tenant_id,
                recovery_operation_id=op.id,
                action_type=action_type,
                target_resource_type=target_type,
                target_resource_id=target_id,
                event_type="SKIPPED_INELIGIBLE",
                actor_type=actor_type,
                actor_user_id=actor_uid,
                status_before="RUNNING",
                status_after="CANCELLED",
                execution_epoch=claimed_epoch,
                attempt_number=op_attempts,
                replay_generation=op_replay_gen,
                error_message=inelig_reason,
                details_json={"reason": inelig_reason},
                request_id=request_id,
            )
            session.flush()
            session.refresh(op)
            return op

        _append_recovery_event(
            session,
            tenant_id=tenant_ctx.tenant_id,
            recovery_operation_id=op.id,
            action_type=action_type,
            target_resource_type=target_type,
            target_resource_id=target_id,
            event_type="EXECUTION_STARTED",
            actor_type=actor_type,
            actor_user_id=actor_uid,
            status_before="RUNNING",
            status_after="RUNNING",
            execution_epoch=claimed_epoch,
            attempt_number=op_attempts,
            replay_generation=op_replay_gen,
            request_id=request_id,
        )
        session.flush()

    # Delegated execution strictly OUTSIDE any outer DB transaction!
    assert target_id is not None
    assert claimed_epoch is not None and claimed_lease_token is not None

    outcome_status: str = "FAILED"
    outcome_event: str = "EXECUTION_FAILED"
    outcome_error: str | None = None
    outcome_result: dict[str, Any] = {}

    try:
        if action_type in ("RETRY_PROVISIONING_JOB", "REPLAY_DEAD_LETTER_JOB"):
            is_replay = action_type == "REPLAY_DEAD_LETTER_JOB"
            job = execute_provisioning_job(
                session_factory,
                settings=settings,
                coa_adapter=coa_adapter,
                tenant_ctx=tenant_ctx,
                job_id=target_id,
                request_id=request_id,
                is_replay=is_replay,
            )
            outcome_result = {
                "job_status": job.status,
                "job_attempts": job.attempts,
                "replay_attempts_used": job.replay_attempts_used,
                "execution_epoch": job.execution_epoch,
            }
            if job.status == "SUCCEEDED":
                outcome_status = "SUCCEEDED"
                outcome_event = "EXECUTION_SUCCEEDED"
            elif job.status == "DEAD_LETTER":
                outcome_status = "MANUAL_REVIEW"
                outcome_event = "MANUAL_REVIEW_REQUIRED"
                outcome_error = job.last_error or "Provisioning job transitioned to DEAD_LETTER."
            else:
                outcome_status = "FAILED"
                outcome_event = "EXECUTION_FAILED"
                outcome_error = job.last_error or f"Provisioning job ended in {job.status}."

        elif action_type in ("DISPATCH_ORPHANED_OUTBOX", "REPLAY_FAILED_OUTBOX"):
            dispatch_res = process_tenant_outbox_events(
                session_factory,
                settings=settings,
                coa_adapter=coa_adapter,
                tenant_id=tenant_ctx.tenant_id,
                event_id=target_id,
            )
            outcome_result = dict(dispatch_res)
            # Target-level verification happens inside TX2 by re-reading OutboxEvent.
            outcome_status = "VERIFY_OUTBOX"

        elif action_type == "RECHECK_ROUTER_HEALTH":
            sweep = poll_tenant_routers_health(
                session_factory,
                settings=settings,
                adapter=router_adapter,
                tenant_ctx=tenant_ctx,
                router_ids=[target_id],
                batch_size=1,
                max_routers=1,
                max_concurrency=1,
                request_id=request_id,
            )
            results = sweep.get("results", [])
            if not results:
                outcome_status = "CANCELLED"
                outcome_event = "SKIPPED_INELIGIBLE"
                outcome_error = "Router ineligible or in MAINTENANCE."
            else:
                first = results[0]
                r_outcome = str(first.get("outcome", "ERROR"))
                outcome_result = {
                    "router_outcome": r_outcome,
                    "latency_ms": first.get("latency_ms"),
                }
                if r_outcome in ("ONLINE", "DEGRADED", "OFFLINE"):
                    outcome_status = "SUCCEEDED"
                    outcome_event = "EXECUTION_SUCCEEDED"
                elif r_outcome in ("SKIPPED_IN_PROGRESS", "SKIPPED_LOCK_UNAVAILABLE"):
                    outcome_status = "FAILED"
                    outcome_event = "SKIPPED_LOCKED"
                    outcome_error = first.get("error") or f"Router poll {r_outcome}."
                else:
                    outcome_status = "FAILED"
                    outcome_event = "EXECUTION_FAILED"
                    outcome_error = first.get("error") or "Router health check failed."
        else:
            outcome_status = "MANUAL_REVIEW"
            outcome_event = "REJECTED_POLICY"
            outcome_error = f"Unsupported recovery action_type: {action_type}"

    except (ProvisioningJobInProgressError, ProvisioningJobStaleRunningError) as exc:
        outcome_status = "MANUAL_REVIEW"
        outcome_event = "MANUAL_REVIEW_REQUIRED"
        outcome_error = sanitize_infra_error(exc, component="recovery")
    except (UnsupportedProvisioningJobTypeError, ProvisioningReplayNotAllowedError) as exc:
        outcome_status = "CANCELLED"
        outcome_event = "REJECTED_POLICY"
        outcome_error = sanitize_infra_error(exc, component="recovery")
    except ProvisioningJobLeaseLostError as exc:
        outcome_status = "MANUAL_REVIEW"
        outcome_event = "LEASE_LOST"
        outcome_error = sanitize_infra_error(exc, component="recovery")
    except Exception as exc:
        outcome_status = "FAILED"
        outcome_event = "EXECUTION_FAILED"
        outcome_error = sanitize_infra_error(exc, component="recovery")

    if on_before_finalize is not None:
        on_before_finalize()

    # TX2: Authoritative 3-condition DB clock_timestamp() fenced finalization.
    try:
        with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
            _set_recovery_tx_timeouts(session)
            locked_op = session.scalar(
                select(RecoveryOperation)
                .where(
                    RecoveryOperation.tenant_id == tenant_ctx.tenant_id,
                    RecoveryOperation.id == operation_id,
                    RecoveryOperation.execution_epoch == claimed_epoch,
                    RecoveryOperation.lease_token == claimed_lease_token,
                    RecoveryOperation.lease_expires_at > text("clock_timestamp()"),
                )
                .with_for_update()
            )
            if locked_op is None:
                raise RecoveryOperationLeaseLostError(
                    f"Recovery operation {operation_id} lost lease before finalization "
                    f"(epoch={claimed_epoch})."
                )

            db_now = _db_clock_now(session)

            # Verify OutboxEvent state directly inside TX2 for targeted outbox dispatch.
            if outcome_status == "VERIFY_OUTBOX":
                evt_row = session.scalar(
                    select(OutboxEvent).where(
                        OutboxEvent.tenant_id == tenant_ctx.tenant_id,
                        OutboxEvent.id == target_id,
                    )
                )
                if (
                    evt_row is not None
                    and evt_row.status == "PUBLISHED"
                    and evt_row.published_at is not None
                ):
                    outcome_status = "SUCCEEDED"
                    outcome_event = "EXECUTION_SUCCEEDED"
                    outcome_result["verified_outbox_status"] = "PUBLISHED"
                elif evt_row is not None and evt_row.status == "PENDING":
                    outcome_status = "FAILED"
                    outcome_event = "SKIPPED_LOCKED"
                    outcome_error = "Outbox event remained PENDING (locked by concurrent dispatch)."
                    outcome_result["verified_outbox_status"] = "PENDING"
                else:
                    outcome_status = "MANUAL_REVIEW"
                    outcome_event = "MANUAL_REVIEW_REQUIRED"
                    outcome_error = (
                        f"Outbox event ended in status "
                        f"'{evt_row.status if evt_row else 'MISSING'}'."
                    )
                    outcome_result["verified_outbox_status"] = (
                        evt_row.status if evt_row else "MISSING"
                    )

            locked_op.lease_token = None
            locked_op.lease_expires_at = None
            locked_op.last_progress_at = db_now
            locked_op.result_json = outcome_result
            locked_op.last_error = outcome_error[:500] if outcome_error else None

            if outcome_status == "FAILED":
                if locked_op.attempts >= locked_op.max_attempts:
                    locked_op.status = "EXHAUSTED"
                    locked_op.next_retry_at = None
                    outcome_event = "EXHAUSTED"
                else:
                    backoff = 30 * (2 ** max(0, locked_op.attempts - 1))
                    locked_op.status = "FAILED"
                    locked_op.next_retry_at = db_now + timedelta(seconds=backoff)
            else:
                locked_op.status = outcome_status
                locked_op.next_retry_at = None

            _append_recovery_event(
                session,
                tenant_id=tenant_ctx.tenant_id,
                recovery_operation_id=locked_op.id,
                action_type=action_type,
                target_resource_type=target_type,
                target_resource_id=target_id,
                event_type=outcome_event,
                actor_type=actor_type,
                actor_user_id=actor_uid,
                status_before="RUNNING",
                status_after=locked_op.status,
                execution_epoch=claimed_epoch,
                attempt_number=locked_op.attempts,
                replay_generation=locked_op.replay_generation,
                error_message=locked_op.last_error,
                details_json=outcome_result,
                request_id=request_id,
            )
            session.flush()
            session.refresh(locked_op)
            return locked_op
    except RecoveryOperationLeaseLostError:
        # Record immutable LEASE_LOST diagnostic event in a separate short TX without mutating op.
        with tenant_scoped_transaction(session_factory, tenant_ctx) as diag_session:
            _append_recovery_event(
                diag_session,
                tenant_id=tenant_ctx.tenant_id,
                recovery_operation_id=operation_id,
                action_type=action_type,
                target_resource_type=target_type,
                target_resource_id=target_id,
                event_type="LEASE_LOST",
                actor_type=actor_type,
                actor_user_id=actor_uid,
                status_before="RUNNING",
                status_after="RUNNING",
                execution_epoch=claimed_epoch,
                attempt_number=op_attempts,
                replay_generation=op_replay_gen,
                error_message="Finalization aborted: lease expired or superseded.",
                request_id=request_id,
            )
            diag_session.flush()
        raise


def run_tenant_recovery_sweep(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    coa_adapter: SessionControlAdapter,
    router_adapter: RouterAdapter,
    tenant_ctx: VerifiedTenantContext,
    trigger_source: str = "AUTO_SWEEP",
    max_operations: int | None = None,
    actor_type: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Run one bounded tenant-scoped automatic recovery sweep with per-target isolation."""
    eff_limit = max(
        1,
        min(
            max_operations or settings.recovery_max_operations_per_sweep,
            settings.recovery_max_operations_per_sweep,
        ),
    )
    supersession = supersede_expired_recovery_operations(
        session_factory,
        settings=settings,
        tenant_ctx=tenant_ctx,
        batch_limit=eff_limit,
        actor_type=actor_type,
        request_id=request_id,
    )
    detection = detect_and_enqueue_recovery_candidates(
        session_factory,
        settings=settings,
        tenant_ctx=tenant_ctx,
        trigger_source=trigger_source,
        max_operations=eff_limit,
        actor_type=actor_type,
        request_id=request_id,
    )

    counts = {
        "executed": 0,
        "succeeded": 0,
        "failed": 0,
        "exhausted": 0,
        "manual_review": 0,
        "cancelled": 0,
        "skipped_circuit_open": 0,
        "skipped_not_eligible": 0,
        "lease_lost": 0,
    }

    # Short-circuit immediately when the tenant circuit breaker is already open:
    # never execute pre-existing PENDING or due FAILED automatic operations.
    if detection["circuit_open"]:
        return {
            "tenant_id": tenant_ctx.tenant_id,
            "supersession": supersession,
            "detection": {
                "created": len(detection["created_operation_ids"]),
                "skipped_cooldown": detection["skipped_cooldown"],
                "skipped_circuit_open": detection["skipped_circuit_open"],
                "skipped_existing_active": detection["skipped_existing_active"],
                "circuit_open": detection["circuit_open"],
            },
            "execution": counts,
        }

    # Collect due PENDING or due FAILED automatic operations for this tenant up to eff_limit.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        due_ops = list(
            session.execute(
                select(
                    RecoveryOperation.id,
                    RecoveryOperation.attempts,
                    RecoveryOperation.execution_epoch,
                )
                .where(
                    RecoveryOperation.tenant_id == tenant_ctx.tenant_id,
                    RecoveryOperation.action_type.in_(tuple(_AUTOMATIC_ACTION_TYPES)),
                    (
                        (RecoveryOperation.status == "PENDING")
                        | (
                            (RecoveryOperation.status == "FAILED")
                            & (
                                RecoveryOperation.next_retry_at.is_(None)
                                | (RecoveryOperation.next_retry_at <= text("clock_timestamp()"))
                            )
                        )
                    ),
                )
                .order_by(RecoveryOperation.created_at.asc())
                .limit(eff_limit)
            ).all()
        )

    for oid, pre_attempts, pre_epoch in due_ops:
        try:
            op = execute_recovery_operation(
                session_factory,
                settings=settings,
                coa_adapter=coa_adapter,
                router_adapter=router_adapter,
                tenant_ctx=tenant_ctx,
                operation_id=oid,
                actor_type=actor_type,
                request_id=request_id,
            )
            if op.attempts == pre_attempts and op.execution_epoch == pre_epoch:
                # Operation was not claimed (circuit opened mid-sweep, terminal, or not due).
                with tenant_scoped_transaction(session_factory, tenant_ctx) as chk_session:
                    if _is_tenant_circuit_open(
                        chk_session, tenant_id=tenant_ctx.tenant_id, settings=settings
                    ):
                        counts["skipped_circuit_open"] += 1
                    else:
                        counts["skipped_not_eligible"] += 1
                continue

            counts["executed"] += 1
            if op.status == "SUCCEEDED":
                counts["succeeded"] += 1
            elif op.status == "FAILED":
                counts["failed"] += 1
            elif op.status == "EXHAUSTED":
                counts["exhausted"] += 1
            elif op.status == "MANUAL_REVIEW":
                counts["manual_review"] += 1
            elif op.status == "CANCELLED":
                counts["cancelled"] += 1
        except RecoveryOperationLeaseLostError:
            counts["executed"] += 1
            counts["lease_lost"] += 1
        except RecoveryConflictError:
            counts["skipped_not_eligible"] += 1
            continue

    return {
        "tenant_id": tenant_ctx.tenant_id,
        "supersession": supersession,
        "detection": {
            "created": len(detection["created_operation_ids"]),
            "skipped_cooldown": detection["skipped_cooldown"],
            "skipped_circuit_open": detection["skipped_circuit_open"],
            "skipped_existing_active": detection["skipped_existing_active"],
            "circuit_open": detection["circuit_open"],
        },
        "execution": counts,
    }


def approve_dead_letter_job_replay(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    coa_adapter: SessionControlAdapter,
    router_adapter: RouterAdapter,
    tenant_ctx: VerifiedTenantContext,
    job_id: UUID,
    reason: str,
    trigger_source: str = "TENANT_API",
    actor_type: str = "TENANT_USER",
    execute_now: bool = True,
    request_id: str | None = None,
) -> RecoveryOperation:
    """Explicitly approve and replay an eligible DEAD_LETTER provisioning job.

    - Never resets `attempts` or mutates `max_attempts`.
    - Increments `replay_generation` and `replay_budget_max` by 1 up to hard ceiling.
    - Hard-rejects `NETWORK_BLOCKED` and `COA_UPDATE` jobs with immutable `REJECTED_POLICY` event.
    """
    clean_reason = reason.strip()
    if not clean_reason:
        raise RecoveryPolicyRejectedError("A non-empty approval reason is required for replay.")
    actor_type, actor_uid = _actor_fields(tenant_ctx, actor_type=actor_type)

    rejection_message: str | None = None
    op_id: UUID | None = None
    created_op: RecoveryOperation | None = None

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        _set_recovery_tx_timeouts(session)
        job = session.scalar(
            select(ProvisioningJob)
            .where(
                ProvisioningJob.tenant_id == tenant_ctx.tenant_id,
                ProvisioningJob.id == job_id,
            )
            .with_for_update()
        )
        if job is None:
            raise AuthError("Provisioning job not found.", status_code=404)

        if _is_provisioning_job_network_blocked(session, tenant_id=tenant_ctx.tenant_id, job=job):
            _append_recovery_event(
                session,
                tenant_id=tenant_ctx.tenant_id,
                recovery_operation_id=None,
                action_type="REPLAY_DEAD_LETTER_JOB",
                target_resource_type="provisioning_job",
                target_resource_id=job.id,
                event_type="REJECTED_POLICY",
                actor_type=actor_type,
                actor_user_id=actor_uid,
                error_message="NETWORK_BLOCKED jobs may never be replayed.",
                details_json={"reason": clean_reason, "policy": "NEVER_AUTOMATE"},
                request_id=request_id,
            )
            session.flush()
            rejection_message = (
                f"Provisioning job {job_id} is NETWORK_BLOCKED and may never be replayed."
            )
        elif job.job_type == "COA_UPDATE":
            _append_recovery_event(
                session,
                tenant_id=tenant_ctx.tenant_id,
                recovery_operation_id=None,
                action_type="REPLAY_DEAD_LETTER_JOB",
                target_resource_type="provisioning_job",
                target_resource_id=job.id,
                event_type="REJECTED_POLICY",
                actor_type=actor_type,
                actor_user_id=actor_uid,
                error_message="COA_UPDATE jobs are unsupported until an executor exists.",
                request_id=request_id,
            )
            session.flush()
            rejection_message = "COA_UPDATE jobs cannot be replayed."
        elif job.status != "DEAD_LETTER":
            raise RecoveryConflictError(
                f"Only DEAD_LETTER jobs can be replayed; job {job_id} is '{job.status}'."
            )
        elif job.replay_generation >= settings.recovery_max_replay_generations:
            _append_recovery_event(
                session,
                tenant_id=tenant_ctx.tenant_id,
                recovery_operation_id=None,
                action_type="REPLAY_DEAD_LETTER_JOB",
                target_resource_type="provisioning_job",
                target_resource_id=job.id,
                event_type="REJECTED_POLICY",
                actor_type=actor_type,
                actor_user_id=actor_uid,
                error_message="Replay generation ceiling reached.",
                details_json={
                    "replay_generation": job.replay_generation,
                    "max_replay_generations": settings.recovery_max_replay_generations,
                },
                request_id=request_id,
            )
            session.flush()
            rejection_message = (
                f"Provisioning job {job_id} reached max replay generations "
                f"({settings.recovery_max_replay_generations})."
            )
        else:
            db_now = _db_clock_now(session)
            # Grant one bounded replay slot without touching original attempts or max_attempts.
            job.replay_generation += 1
            job.replay_budget_max += 1
            new_gen = job.replay_generation

            op = RecoveryOperation(
                tenant_id=tenant_ctx.tenant_id,
                action_type="REPLAY_DEAD_LETTER_JOB",
                target_resource_type="provisioning_job",
                target_resource_id=job.id,
                status="PENDING",
                trigger_source=trigger_source,
                idempotency_key=f"replay:prov:{job.id}:gen:{new_gen}",
                max_attempts=1,
                replay_generation=new_gen,
                requested_by_user_id=actor_uid,
                approved_by_user_id=actor_uid,
                approved_at=db_now,
                reason=clean_reason,
                request_id=request_id,
            )
            session.add(op)
            session.flush()
            op_id = op.id

            _append_recovery_event(
                session,
                tenant_id=tenant_ctx.tenant_id,
                recovery_operation_id=op_id,
                action_type="REPLAY_DEAD_LETTER_JOB",
                target_resource_type="provisioning_job",
                target_resource_id=job.id,
                event_type="APPROVED",
                actor_type=actor_type,
                actor_user_id=actor_uid,
                status_before=None,
                status_after="PENDING",
                replay_generation=new_gen,
                details_json={"reason": clean_reason, "original_attempts": job.attempts},
                request_id=request_id,
            )
            _append_recovery_event(
                session,
                tenant_id=tenant_ctx.tenant_id,
                recovery_operation_id=op_id,
                action_type="REPLAY_DEAD_LETTER_JOB",
                target_resource_type="provisioning_job",
                target_resource_id=job.id,
                event_type="REPLAY_CREATED",
                actor_type=actor_type,
                actor_user_id=actor_uid,
                status_before="PENDING",
                status_after="PENDING",
                replay_generation=new_gen,
                request_id=request_id,
            )
            session.flush()
            session.refresh(op)
            created_op = op

    if rejection_message is not None:
        raise RecoveryPolicyRejectedError(rejection_message)

    assert created_op is not None and op_id is not None
    if not execute_now:
        return created_op

    return execute_recovery_operation(
        session_factory,
        settings=settings,
        coa_adapter=coa_adapter,
        router_adapter=router_adapter,
        tenant_ctx=tenant_ctx,
        operation_id=op_id,
        actor_type=actor_type,
        request_id=request_id,
    )


def approve_failed_outbox_replay(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    coa_adapter: SessionControlAdapter,
    router_adapter: RouterAdapter,
    tenant_ctx: VerifiedTenantContext,
    event_id: UUID,
    reason: str,
    trigger_source: str = "TENANT_API",
    actor_type: str = "TENANT_USER",
    execute_now: bool = True,
    request_id: str | None = None,
) -> RecoveryOperation:
    """Explicitly approve and replay a FAILED outbox event through process_tenant_outbox_events."""
    clean_reason = reason.strip()
    if not clean_reason:
        raise RecoveryPolicyRejectedError("A non-empty approval reason is required for replay.")
    actor_type, actor_uid = _actor_fields(tenant_ctx, actor_type=actor_type)

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        _set_recovery_tx_timeouts(session)
        evt = session.scalar(
            select(OutboxEvent)
            .where(
                OutboxEvent.tenant_id == tenant_ctx.tenant_id,
                OutboxEvent.id == event_id,
            )
            .with_for_update()
        )
        if evt is None:
            raise AuthError("Outbox event not found.", status_code=404)
        if evt.event_type not in SUPPORTED_OUTBOX_EVENT_TYPES:
            raise RecoveryPolicyRejectedError(
                f"Unsupported outbox event type '{evt.event_type}' for replay."
            )
        if evt.status != "FAILED":
            raise RecoveryConflictError(
                f"Only FAILED outbox events can be replayed; event {event_id} is '{evt.status}'."
            )

        prior_replays = int(
            session.scalar(
                select(func.count(RecoveryOperation.id)).where(
                    RecoveryOperation.tenant_id == tenant_ctx.tenant_id,
                    RecoveryOperation.target_resource_type == "outbox_event",
                    RecoveryOperation.target_resource_id == event_id,
                    RecoveryOperation.action_type == "REPLAY_FAILED_OUTBOX",
                )
            )
            or 0
        )
        if prior_replays >= settings.recovery_max_replay_generations:
            raise RecoveryPolicyRejectedError(
                f"Outbox event {event_id} reached max replay generations "
                f"({settings.recovery_max_replay_generations})."
            )

        db_now = _db_clock_now(session)
        new_gen = prior_replays + 1
        evt.status = "PENDING"
        evt.next_attempt_at = db_now

        op = RecoveryOperation(
            tenant_id=tenant_ctx.tenant_id,
            action_type="REPLAY_FAILED_OUTBOX",
            target_resource_type="outbox_event",
            target_resource_id=evt.id,
            status="PENDING",
            trigger_source=trigger_source,
            idempotency_key=f"replay:outbox:{evt.id}:gen:{new_gen}",
            max_attempts=1,
            replay_generation=new_gen,
            requested_by_user_id=actor_uid,
            approved_by_user_id=actor_uid,
            approved_at=db_now,
            reason=clean_reason,
            request_id=request_id,
        )
        session.add(op)
        session.flush()
        op_id = op.id

        _append_recovery_event(
            session,
            tenant_id=tenant_ctx.tenant_id,
            recovery_operation_id=op_id,
            action_type="REPLAY_FAILED_OUTBOX",
            target_resource_type="outbox_event",
            target_resource_id=evt.id,
            event_type="APPROVED",
            actor_type=actor_type,
            actor_user_id=actor_uid,
            status_before=None,
            status_after="PENDING",
            replay_generation=new_gen,
            details_json={"reason": clean_reason, "event_type": evt.event_type},
            request_id=request_id,
        )
        session.flush()
        session.refresh(op)

    if not execute_now:
        return op

    return execute_recovery_operation(
        session_factory,
        settings=settings,
        coa_adapter=coa_adapter,
        router_adapter=router_adapter,
        tenant_ctx=tenant_ctx,
        operation_id=op_id,
        actor_type=actor_type,
        request_id=request_id,
    )


def cancel_recovery_operation(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    operation_id: UUID,
    reason: str,
    actor_type: str = "TENANT_USER",
    request_id: str | None = None,
) -> RecoveryOperation:
    """Cancel a PENDING or FAILED recovery operation."""
    actor_type, actor_uid = _actor_fields(tenant_ctx, actor_type=actor_type)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        _set_recovery_tx_timeouts(session)
        op = session.scalar(
            select(RecoveryOperation)
            .where(
                RecoveryOperation.tenant_id == tenant_ctx.tenant_id,
                RecoveryOperation.id == operation_id,
            )
            .with_for_update()
        )
        if op is None:
            raise AuthError("Recovery operation not found.", status_code=404)
        if op.status not in ("PENDING", "FAILED"):
            raise RecoveryConflictError(
                f"Cannot cancel recovery operation in status '{op.status}'."
            )
        prior_status = op.status
        op.status = "CANCELLED"
        op.lease_token = None
        op.lease_expires_at = None
        op.next_retry_at = None
        op.last_error = reason.strip()[:500] or "Cancelled by operator."
        _append_recovery_event(
            session,
            tenant_id=tenant_ctx.tenant_id,
            recovery_operation_id=op.id,
            action_type=op.action_type,
            target_resource_type=op.target_resource_type,
            target_resource_id=op.target_resource_id,
            event_type="CANCELLED",
            actor_type=actor_type,
            actor_user_id=actor_uid,
            status_before=prior_status,
            status_after="CANCELLED",
            execution_epoch=op.execution_epoch,
            attempt_number=op.attempts,
            replay_generation=op.replay_generation,
            error_message=op.last_error,
            request_id=request_id,
        )
        session.flush()
        session.refresh(op)
        return op


def list_recovery_operations(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    status: str | None = None,
    action_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[RecoveryOperation]:
    eff_limit = max(1, min(limit, 200))
    eff_offset = max(0, offset)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        stmt = select(RecoveryOperation).where(
            RecoveryOperation.tenant_id == tenant_ctx.tenant_id
        )
        if status is not None:
            stmt = stmt.where(RecoveryOperation.status == status)
        if action_type is not None:
            stmt = stmt.where(RecoveryOperation.action_type == action_type)
        stmt = (
            stmt.order_by(RecoveryOperation.created_at.desc())
            .limit(eff_limit)
            .offset(eff_offset)
        )
        return list(session.scalars(stmt).all())


def get_recovery_operation(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    operation_id: UUID,
) -> RecoveryOperation:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        op = session.scalar(
            select(RecoveryOperation).where(
                RecoveryOperation.tenant_id == tenant_ctx.tenant_id,
                RecoveryOperation.id == operation_id,
            )
        )
        if op is None:
            raise AuthError("Recovery operation not found.", status_code=404)
        return op


def list_recovery_events(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    operation_id: UUID | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[RecoveryEvent]:
    eff_limit = max(1, min(limit, 200))
    eff_offset = max(0, offset)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        stmt = select(RecoveryEvent).where(RecoveryEvent.tenant_id == tenant_ctx.tenant_id)
        if operation_id is not None:
            stmt = stmt.where(RecoveryEvent.recovery_operation_id == operation_id)
        stmt = (
            stmt.order_by(RecoveryEvent.created_at.desc())
            .limit(eff_limit)
            .offset(eff_offset)
        )
        return list(session.scalars(stmt).all())


def get_recovery_summary(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    settings: Settings,
) -> dict[str, Any]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        ops = list(
            session.scalars(
                select(RecoveryOperation).where(
                    RecoveryOperation.tenant_id == tenant_ctx.tenant_id
                )
            ).all()
        )
        by_status: dict[str, int] = {}
        by_action: dict[str, int] = {}
        for op in ops:
            by_status[op.status] = by_status.get(op.status, 0) + 1
            by_action[op.action_type] = by_action.get(op.action_type, 0) + 1
        circuit_open = _is_tenant_circuit_open(
            session, tenant_id=tenant_ctx.tenant_id, settings=settings
        )
        return {
            "tenant_id": tenant_ctx.tenant_id,
            "total_operations": len(ops),
            "by_status": by_status,
            "by_action_type": by_action,
            "circuit_breaker_open": circuit_open,
        }
