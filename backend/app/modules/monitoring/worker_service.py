import os
import socket
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.modules.identity.service import AuthError
from app.modules.monitoring.health_service import sanitize_infra_error
from app.modules.monitoring.models import WorkerHeartbeat
from app.modules.payments.models import OutboxEvent
from app.modules.subscriptions.models import (
    AccountingAnomaly,
    AccountingEventReceipt,
    DisconnectAttempt,
    ProvisioningJob,
    Subscription,
)

WorkerLiveness = Literal["ALIVE", "LONG_RUNNING", "STALE", "STOPPED"]
WorkerExecutionHealth = Literal["HEALTHY", "DEGRADED", "UNHEALTHY"]


@dataclass(frozen=True, slots=True)
class EvaluatedWorker:
    heartbeat: WorkerHeartbeat
    liveness_status: WorkerLiveness
    execution_health: WorkerExecutionHealth
    heartbeat_age_seconds: float


def register_worker_heartbeat(
    session_factory: sessionmaker[Session],
    *,
    worker_name: str,
    worker_type: str,
    worker_id: UUID | None = None,
    hostname: str | None = None,
    pid: int | None = None,
    now: datetime | None = None,
) -> WorkerHeartbeat:
    eff_now = now or datetime.now(UTC)
    wid = worker_id or uuid4()
    with session_factory() as session, session.begin():
        hb = WorkerHeartbeat(
            id=wid,
            worker_name=worker_name.strip()[:128],
            worker_type=worker_type,
            hostname=(hostname or socket.gethostname())[:255],
            pid=pid or os.getpid(),
            status="STARTING",
            started_at=eff_now,
            last_heartbeat_at=eff_now,
            last_processed_count=0,
            consecutive_failures=0,
        )
        session.add(hb)
        session.flush()
        session.refresh(hb)
        return hb


def update_worker_heartbeat(
    session_factory: sessionmaker[Session],
    *,
    worker_id: UUID,
    status: str,
    current_task: str | None = None,
    current_task_started_at: datetime | None = None,
    last_successful_cycle_at: datetime | None = None,
    last_cycle_duration_ms: int | None = None,
    last_processed_count: int | None = None,
    error: BaseException | str | None = None,
    reset_failures: bool = False,
    now: datetime | None = None,
) -> WorkerHeartbeat:
    eff_now = now or datetime.now(UTC)
    with session_factory() as session, session.begin():
        hb = session.scalar(
            select(WorkerHeartbeat).where(WorkerHeartbeat.id == worker_id).with_for_update()
        )
        if hb is None:
            raise AuthError("Worker heartbeat instance not found.", status_code=404)

        hb.status = status
        hb.last_heartbeat_at = eff_now
        hb.current_task = current_task[:160] if current_task else None
        hb.current_task_started_at = current_task_started_at
        if last_successful_cycle_at is not None:
            hb.last_successful_cycle_at = last_successful_cycle_at
        if last_cycle_duration_ms is not None:
            hb.last_cycle_duration_ms = max(0, last_cycle_duration_ms)
        if last_processed_count is not None:
            hb.last_processed_count = max(0, last_processed_count)
        if reset_failures:
            hb.consecutive_failures = 0
            hb.last_error = None
        elif error is not None:
            hb.consecutive_failures += 1
            hb.last_error = sanitize_infra_error(error, component=hb.worker_name)[:500]

        session.flush()
        session.refresh(hb)
        return hb


def mark_worker_stopped(
    session_factory: sessionmaker[Session],
    *,
    worker_id: UUID,
    now: datetime | None = None,
) -> WorkerHeartbeat:
    return update_worker_heartbeat(
        session_factory,
        worker_id=worker_id,
        status="STOPPED",
        current_task=None,
        current_task_started_at=None,
        now=now,
    )


def refresh_worker_heartbeat_tick(
    session_factory: sessionmaker[Session],
    *,
    worker_id: UUID,
    now: datetime | None = None,
) -> WorkerHeartbeat | None:
    """Refresh only `last_heartbeat_at` without clobbering active status or current task."""
    eff_now = now or datetime.now(UTC)
    with session_factory() as session, session.begin():
        hb = session.scalar(
            select(WorkerHeartbeat).where(WorkerHeartbeat.id == worker_id).with_for_update()
        )
        if hb is None or hb.status == "STOPPED":
            return hb
        hb.last_heartbeat_at = eff_now
        session.flush()
        session.refresh(hb)
        return hb


def evaluate_worker_health(
    hb: WorkerHeartbeat,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> EvaluatedWorker:
    """Distinguish worker liveness (heartbeats/long-running tasks) from execution health."""
    eff_now = now or datetime.now(UTC)
    age_sec = max(0.0, round((eff_now - hb.last_heartbeat_at).total_seconds(), 2))

    if hb.status == "STOPPED":
        liveness: WorkerLiveness = "STOPPED"
        exec_health: WorkerExecutionHealth = (
            "DEGRADED"
            if hb.consecutive_failures >= settings.worker_max_consecutive_failures
            else "HEALTHY"
        )
        return EvaluatedWorker(hb, liveness, exec_health, age_sec)

    if age_sec > settings.worker_heartbeat_stale_seconds:
        return EvaluatedWorker(hb, "STALE", "UNHEALTHY", age_sec)

    # Worker heartbeat is fresh -> alive! Check if executing a long-running task.
    if (
        hb.status == "BUSY"
        and hb.current_task_started_at is not None
        and (eff_now - hb.current_task_started_at).total_seconds()
        > settings.worker_heartbeat_stale_seconds
    ):
        liveness = "LONG_RUNNING"
    else:
        liveness = "ALIVE"

    if (
        hb.status == "DEGRADED"
        or hb.consecutive_failures >= settings.worker_max_consecutive_failures
    ):
        exec_health = "DEGRADED"
    else:
        exec_health = "HEALTHY"

    return EvaluatedWorker(hb, liveness, exec_health, age_sec)


def list_workers(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    now: datetime | None = None,
) -> list[EvaluatedWorker]:
    with session_factory() as session, session.begin():
        rows = list(
            session.scalars(
                select(WorkerHeartbeat).order_by(WorkerHeartbeat.last_heartbeat_at.desc())
            ).all()
        )
    return [evaluate_worker_health(r, settings=settings, now=now) for r in rows]


def get_worker(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    worker_id: UUID,
    now: datetime | None = None,
) -> EvaluatedWorker:
    with session_factory() as session, session.begin():
        row = session.scalar(select(WorkerHeartbeat).where(WorkerHeartbeat.id == worker_id))
        if row is None:
            raise AuthError("Worker instance not found.", status_code=404)
    return evaluate_worker_health(row, settings=settings, now=now)


def _age_seconds(oldest: datetime | None, now: datetime) -> float | None:
    if oldest is None:
        return None
    return max(0.0, round((now - oldest).total_seconds(), 2))


def get_tenant_queue_metrics(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    now: datetime | None = None,
) -> list[dict[str, object]]:
    """Read-only queue observability across all 5 processing channels under tenant RLS."""
    eff_now = now or datetime.now(UTC)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        # 1. Outbox events
        outbox_rows = session.scalars(select(OutboxEvent)).all()
        ob_pending = [r for r in outbox_rows if r.status == "PENDING"]
        ob_failed = [r for r in outbox_rows if r.status == "FAILED"]
        ob_oldest = min((r.created_at for r in ob_pending), default=None)
        outbox_q = {
            "queue_name": "outbox_events",
            "pending": len(ob_pending),
            "processing": 0,
            "failed": len(ob_failed),
            "dead_letter": 0,
            "oldest_pending_age_seconds": _age_seconds(ob_oldest, eff_now),
            "total_retries": sum(max(0, r.attempts - 1) for r in outbox_rows),
            "avg_latency_ms": None,
            "extra": {"published": sum(1 for r in outbox_rows if r.status == "PUBLISHED")},
        }

        # 2. Subscription processing
        sub_rows = session.scalars(select(Subscription)).all()
        sub_pending = [s for s in sub_rows if s.status in ("PENDING_ACTIVATION", "SCHEDULED")]
        sub_oldest = min((s.created_at for s in sub_pending), default=None)
        subs_q = {
            "queue_name": "subscriptions",
            "pending": len(sub_pending),
            "processing": sum(1 for s in sub_rows if s.status == "READY_FOR_FIRST_USE"),
            "failed": 0,
            "dead_letter": 0,
            "oldest_pending_age_seconds": _age_seconds(sub_oldest, eff_now),
            "total_retries": 0,
            "avg_latency_ms": None,
            "extra": {
                "active": sum(1 for s in sub_rows if s.status == "ACTIVE"),
                "expired": sum(1 for s in sub_rows if s.status == "EXPIRED"),
                "suspended": sum(1 for s in sub_rows if s.status == "SUSPENDED"),
                "revoked": sum(1 for s in sub_rows if s.status == "REVOKED"),
            },
        }

        # 3. RADIUS provisioning jobs
        all_jobs = session.scalars(select(ProvisioningJob)).all()
        rad_jobs = [j for j in all_jobs if j.job_type in ("ACTIVATE_RADIUS", "REVOKE_RADIUS")]
        rad_pending = [j for j in rad_jobs if j.status in ("PENDING", "PARTIAL_RETRY")]
        rad_oldest = min((j.created_at for j in rad_pending), default=None)
        rad_q = {
            "queue_name": "radius_provisioning",
            "pending": len(rad_pending),
            "processing": sum(1 for j in rad_jobs if j.status == "RUNNING"),
            "failed": sum(1 for j in rad_jobs if j.status == "FAILED"),
            "dead_letter": sum(1 for j in rad_jobs if j.status == "DEAD_LETTER"),
            "oldest_pending_age_seconds": _age_seconds(rad_oldest, eff_now),
            "total_retries": sum(max(0, j.attempts - 1) for j in rad_jobs),
            "avg_latency_ms": None,
            "extra": {"succeeded": sum(1 for j in rad_jobs if j.status == "SUCCEEDED")},
        }

        # 4. Accounting events & anomalies
        acct_receipts = session.scalars(select(AccountingEventReceipt)).all()
        open_anomalies = (
            session.scalar(
                select(func.count(AccountingAnomaly.id)).where(
                    AccountingAnomaly.resolution_status == "OPEN"
                )
            )
            or 0
        )
        acct_q = {
            "queue_name": "accounting_events",
            "pending": 0,
            "processing": 0,
            "failed": int(open_anomalies),
            "dead_letter": 0,
            "oldest_pending_age_seconds": None,
            "total_retries": 0,
            "avg_latency_ms": None,
            "extra": {
                "applied": sum(1 for r in acct_receipts if r.processing_status == "APPLIED"),
                "duplicates_dropped": sum(
                    1 for r in acct_receipts if r.processing_status == "DUPLICATE_DROPPED"
                ),
                "tier3_best_effort": sum(1 for r in acct_receipts if r.tier == "T3"),
                "open_anomalies": int(open_anomalies),
            },
        }

        # 5. CoA / Disconnect operations
        coa_jobs = [j for j in all_jobs if j.job_type in ("DISCONNECT_SESSION", "COA_UPDATE")]
        coa_pending = [j for j in coa_jobs if j.status in ("PENDING", "PARTIAL_RETRY")]
        coa_oldest = min((j.created_at for j in coa_pending), default=None)
        disc_attempts = session.scalars(select(DisconnectAttempt)).all()
        latencies = [a.latency_ms for a in disc_attempts if a.latency_ms is not None]
        avg_lat = round(sum(latencies) / len(latencies), 2) if latencies else None
        coa_q = {
            "queue_name": "coa_disconnect",
            "pending": len(coa_pending),
            "processing": sum(1 for j in coa_jobs if j.status == "RUNNING"),
            "failed": sum(1 for j in coa_jobs if j.status == "FAILED"),
            "dead_letter": sum(1 for j in coa_jobs if j.status == "DEAD_LETTER"),
            "oldest_pending_age_seconds": _age_seconds(coa_oldest, eff_now),
            "total_retries": sum(max(0, j.attempts - 1) for j in coa_jobs),
            "avg_latency_ms": avg_lat,
            "extra": {
                "acked": sum(1 for a in disc_attempts if a.outcome == "ACKED"),
                "timed_out": sum(1 for a in disc_attempts if a.outcome == "TIMED_OUT"),
                "network_blocked": sum(1 for a in disc_attempts if a.outcome == "NETWORK_BLOCKED"),
            },
        }

        return [outbox_q, subs_q, rad_q, acct_q, coa_q]


def get_tenant_jobs_summary(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, object]:
    eff_now = now or datetime.now(UTC)
    stuck_cutoff = eff_now - timedelta(seconds=settings.stuck_job_threshold_seconds)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        jobs = session.scalars(select(ProvisioningJob)).all()
        by_type: dict[str, int] = {}
        for j in jobs:
            by_type[j.job_type] = by_type.get(j.job_type, 0) + 1
        return {
            "tenant_id": tenant_ctx.tenant_id,
            "evaluated_at": eff_now,
            "total_jobs": len(jobs),
            "pending": sum(1 for j in jobs if j.status == "PENDING"),
            "running": sum(1 for j in jobs if j.status == "RUNNING"),
            "partial_retry": sum(1 for j in jobs if j.status == "PARTIAL_RETRY"),
            "succeeded": sum(1 for j in jobs if j.status == "SUCCEEDED"),
            "failed": sum(1 for j in jobs if j.status == "FAILED"),
            "dead_letter": sum(1 for j in jobs if j.status == "DEAD_LETTER"),
            "stuck_running": sum(
                1 for j in jobs if j.status == "RUNNING" and j.updated_at <= stuck_cutoff
            ),
            "total_attempts": sum(j.attempts for j in jobs),
            "by_job_type": by_type,
        }


def list_tenant_stuck_jobs(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    settings: Settings,
    now: datetime | None = None,
) -> list[dict[str, object]]:
    """Read-only detection of stuck RUNNING jobs, dead-letter/excessive retries & delayed outbox."""
    eff_now = now or datetime.now(UTC)
    stuck_cutoff = eff_now - timedelta(seconds=settings.stuck_job_threshold_seconds)
    outbox_cutoff = eff_now - timedelta(seconds=settings.outbox_delay_threshold_seconds)
    items: list[dict[str, object]] = []

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        jobs = session.scalars(
            select(ProvisioningJob).where(
                ProvisioningJob.status.in_(["RUNNING", "FAILED", "PARTIAL_RETRY", "DEAD_LETTER"])
            )
        ).all()
        for j in jobs:
            if j.status == "RUNNING" and j.updated_at <= stuck_cutoff:
                reason = "stuck_in_running"
            elif j.status == "DEAD_LETTER":
                reason = "dead_letter"
            elif j.status in ("FAILED", "PARTIAL_RETRY") and j.attempts >= 3:
                reason = "excessive_retries"
            else:
                continue
            items.append(
                {
                    "resource_type": "provisioning_job",
                    "resource_id": j.id,
                    "job_type": j.job_type,
                    "status": j.status,
                    "reason": reason,
                    "attempts": j.attempts,
                    "age_seconds": max(0.0, round((eff_now - j.updated_at).total_seconds(), 2)),
                    "last_error": j.last_error,
                    "updated_at": j.updated_at,
                }
            )

        delayed_outbox = session.scalars(
            select(OutboxEvent).where(
                OutboxEvent.status == "PENDING",
                OutboxEvent.created_at <= outbox_cutoff,
            )
        ).all()
        for evt in delayed_outbox:
            items.append(
                {
                    "resource_type": "outbox_event",
                    "resource_id": evt.id,
                    "job_type": evt.event_type,
                    "status": evt.status,
                    "reason": "outbox_processing_delayed",
                    "attempts": evt.attempts,
                    "age_seconds": max(0.0, round((eff_now - evt.created_at).total_seconds(), 2)),
                    "last_error": None,
                    "updated_at": evt.created_at,
                }
            )

    return items
