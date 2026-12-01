"""Milestone 12.10.2: Celery application entrypoint, opt-in Beat schedule, and worker lifecycle.

Thin task wrappers that delegate strictly to existing tenant-scoped / platform-worker services
(zero duplicated business logic, zero BYPASSRLS).

Reliability & prefork safety (M12.10.2-R2):
- Bounded execution via `task_soft_time_limit`, `task_time_limit`, and `task_reject_on_worker_lost`.
- Per-tenant sweep tasks isolate individual tenant errors while raising `TenantSweepFailureError`
  if 100% of discovered tenants fail (never falsely reporting SUCCESS on total failure).
- No SQLAlchemy engine or session factory is constructed at module import time; prefork child
  processes dispose any inherited engine on `worker_process_init`, and worker lifecycle hooks are
  attached lazily on `worker_ready`.
"""

import logging
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

import redis
from celery import Celery, signals  # type: ignore[import-untyped]

from app.core.config import Settings, get_settings
from app.db.session import get_engine, get_session_factory
from app.db.tenant_context import VerifiedPlatformWorkerContext
from app.integrations.payments.pesapal.adapter import PesapalAdapter
from app.integrations.radius.coa import RadclientCoaAdapter
from app.modules.monitoring.alerting_service import deliver_platform_notifications
from app.modules.monitoring.incident_service import (
    evaluate_platform_sla_escalations,
    expire_platform_suppressed_incidents,
)
from app.modules.monitoring.worker_lifecycle import attach_celery_lifecycle_hooks
from app.modules.payments.pesapal_service import process_due_pesapal_verification_jobs
from app.modules.subscriptions.service import (
    discover_tenants_with_due_subscriptions,
    discover_tenants_with_pending_outbox,
    process_tenant_outbox_events,
    sweep_due_subscriptions_for_tenant,
)

logger = logging.getLogger(__name__)

DEFAULT_TASK_SOFT_TIME_LIMIT_SECONDS = 120
DEFAULT_TASK_TIME_LIMIT_SECONDS = 180


class TenantSweepFailureError(RuntimeError):
    """Raised when every discovered tenant fails during a multi-tenant sweep task."""


def is_celery_beat_cmdline(raw_cmdline: bytes) -> bool:
    """Return True iff raw NUL-delimited /proc/1/cmdline belongs to our Celery Beat process."""
    args = [arg for arg in raw_cmdline.decode("utf-8", errors="ignore").split("\x00") if arg]
    if len(args) < 3 or "-c" in args:
        return False
    has_celery_bin = any(Path(token).name == "celery" for token in args[:2])
    return has_celery_bin and "beat" in args and "app.celery_app" in args


def verify_celery_beat_health(
    *,
    cmdline_path: Path = Path("/proc/1/cmdline"),
    redis_url: str | None = None,
) -> None:
    """Fail-closed Celery Beat container health check (PID 1 identity + Redis broker ping)."""
    try:
        raw_cmdline = cmdline_path.read_bytes()
    except OSError as exc:
        raise RuntimeError(f"Unable to read Beat PID 1 cmdline at {cmdline_path}.") from exc

    if not is_celery_beat_cmdline(raw_cmdline):
        raise RuntimeError("Container PID 1 is not the expected Celery Beat process.")

    target_redis_url = redis_url or os.environ.get("REDIS_URL") or get_settings().redis_url
    client = redis.Redis.from_url(target_redis_url, socket_connect_timeout=3)
    try:
        if not client.ping():
            raise RuntimeError("Redis broker ping returned falsy for Celery Beat health check.")
    finally:
        client.close()  # type: ignore[no-untyped-call]


def create_celery_app(settings: Settings | None = None) -> Celery:
    app_settings = settings or get_settings()
    app = Celery(
        "wiflow",
        broker=app_settings.redis_url,
        backend=app_settings.redis_url,
    )

    # Beat schedule is strictly empty by default (M12.10.2-R1).
    # Only approved M10 outbox/subscription schedules may be opted in via explicit configuration.
    # M11.7.5 notification/SLA/suppression tasks and M11.6 recovery remain strictly on-demand.
    beat_schedule: dict[str, dict[str, Any]] = {}
    if app_settings.celery_beat_enabled:
        if app_settings.celery_schedule_m10_outbox_enabled:
            beat_schedule["sweep-payment-outbox-every-5s"] = {
                "task": "wiflow.sweep_payment_outbox",
                "schedule": 5.0,
            }
        if app_settings.celery_schedule_m10_subscriptions_enabled:
            beat_schedule["sweep-due-subscriptions-every-60s"] = {
                "task": "wiflow.sweep_due_subscriptions",
                "schedule": 60.0,
            }
        if app_settings.celery_schedule_m13_pesapal_verification_enabled:
            interval = max(
                5.0,
                float(app_settings.celery_schedule_m13_pesapal_verification_interval_seconds),
            )
            beat_schedule["sweep-pesapal-verification-jobs"] = {
                "task": "wiflow.sweep_pesapal_verification_jobs",
                "schedule": interval,
            }

    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="UTC",
        enable_utc=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_soft_time_limit=DEFAULT_TASK_SOFT_TIME_LIMIT_SECONDS,
        task_time_limit=DEFAULT_TASK_TIME_LIMIT_SECONDS,
        beat_schedule=beat_schedule,
    )
    return app


def _on_worker_process_init(**_kwargs: Any) -> None:
    """Dispose any inherited SQLAlchemy engine after prefork child initialization (M3)."""
    if get_engine.cache_info().currsize > 0:
        get_engine().dispose()
        get_engine.cache_clear()


def _on_worker_ready(**_kwargs: Any) -> None:
    """Lazily initialize session factory and start worker heartbeat lifecycle on boot (M3)."""
    manager = attach_celery_lifecycle_hooks(
        get_session_factory(),
        worker_name="wiflow-celery-worker",
        worker_type="GENERAL",
        dispatch_uid="wiflow.celery_app.worker_lifecycle",
    )
    manager.start()


def register_celery_worker_signals() -> None:
    """Connect prefork engine disposal and lazy lifecycle startup signals idempotently."""
    signals.worker_process_init.connect(
        _on_worker_process_init,
        dispatch_uid="wiflow.celery_app.worker_process_init",
        weak=False,
    )
    signals.worker_ready.connect(
        _on_worker_ready,
        dispatch_uid="wiflow.celery_app.worker_ready",
        weak=False,
    )


celery_app = create_celery_app()
register_celery_worker_signals()


@celery_app.task(name="wiflow.sweep_payment_outbox")  # type: ignore[misc]
def sweep_payment_outbox_task(limit: int = 100, max_events_per_tenant: int = 50) -> dict[str, Any]:
    """Discover tenants with pending payment outbox events and provision under tenant RLS."""
    settings = get_settings()
    session_factory = get_session_factory()
    coa_adapter = RadclientCoaAdapter()

    tenant_ids = discover_tenants_with_pending_outbox(session_factory, limit=limit)
    tenants_processed = 0
    total_events = 0
    errors = 0

    for tenant_id in tenant_ids:
        try:
            result = process_tenant_outbox_events(
                session_factory,
                settings=settings,
                coa_adapter=coa_adapter,
                tenant_id=tenant_id,
                max_events=max_events_per_tenant,
            )
            tenants_processed += 1
            total_events += int(result.get("processed", 0))
        except Exception:
            errors += 1
            logger.exception("Outbox processing failed for tenant_id=%s", tenant_id)

    if tenant_ids and errors == len(tenant_ids):
        raise TenantSweepFailureError(
            f"All {errors} discovered tenant(s) failed during payment outbox sweep."
        )

    return {
        "tenants_discovered": len(tenant_ids),
        "tenants_processed": tenants_processed,
        "events_processed": total_events,
        "errors": errors,
        "partial_failure": errors > 0,
    }


@celery_app.task(name="wiflow.sweep_due_subscriptions")  # type: ignore[misc]
def sweep_due_subscriptions_task(limit: int = 100) -> dict[str, Any]:
    """Discover tenants with due/expiring subscriptions and sweep each under tenant RLS."""
    settings = get_settings()
    session_factory = get_session_factory()
    coa_adapter = RadclientCoaAdapter()

    tenant_ids = discover_tenants_with_due_subscriptions(session_factory, limit=limit)
    tenants_processed = 0
    activated = 0
    expired = 0
    errors = 0

    for tenant_id in tenant_ids:
        try:
            result = sweep_due_subscriptions_for_tenant(
                session_factory,
                settings=settings,
                coa_adapter=coa_adapter,
                tenant_id=tenant_id,
            )
            tenants_processed += 1
            activated += int(result.get("activated", 0))
            expired += int(result.get("expired", 0))
        except Exception:
            errors += 1
            logger.exception("Due subscription sweep failed for tenant_id=%s", tenant_id)

    if tenant_ids and errors == len(tenant_ids):
        raise TenantSweepFailureError(
            f"All {errors} discovered tenant(s) failed during due subscription sweep."
        )

    return {
        "tenants_discovered": len(tenant_ids),
        "tenants_processed": tenants_processed,
        "activated": activated,
        "expired": expired,
        "errors": errors,
        "partial_failure": errors > 0,
    }


@celery_app.task(name="wiflow.deliver_platform_notifications")  # type: ignore[misc]
def deliver_platform_notifications_task(batch_size: int = 20) -> dict[str, Any]:
    """Deliver due PLATFORM alert notifications strictly under platform_worker_transaction."""
    settings = get_settings()
    session_factory = get_session_factory()
    worker_ctx = VerifiedPlatformWorkerContext(
        worker_name="wiflow-celery-worker",
        task_name="wiflow.deliver_platform_notifications",
        request_id=f"celery-notif-{uuid4().hex[:12]}",
    )
    return deliver_platform_notifications(
        session_factory,
        settings=settings,
        worker_ctx=worker_ctx,
        batch_size=batch_size,
    )


@celery_app.task(name="wiflow.sweep_platform_sla_and_suppressions")  # type: ignore[misc]
def sweep_platform_sla_and_suppressions_task(max_items: int = 100) -> dict[str, Any]:
    """Expire overdue PLATFORM suppressions and evaluate PLATFORM SLA escalations."""
    settings = get_settings()
    session_factory = get_session_factory()
    worker_ctx = VerifiedPlatformWorkerContext(
        worker_name="wiflow-celery-worker",
        task_name="wiflow.sweep_platform_sla_and_suppressions",
        request_id=f"celery-sla-{uuid4().hex[:12]}",
    )
    suppression_result = expire_platform_suppressed_incidents(
        session_factory,
        settings=settings,
        worker_ctx=worker_ctx,
        max_items=max_items,
    )
    sla_result = evaluate_platform_sla_escalations(
        session_factory,
        settings=settings,
        worker_ctx=worker_ctx,
        max_items=max_items,
    )
    return {
        "suppressions": suppression_result,
        "sla_escalations": sla_result,
    }


@celery_app.task(name="wiflow.sweep_pesapal_verification_jobs")  # type: ignore[misc]
def sweep_pesapal_verification_jobs_task(limit: int = 50) -> dict[str, int]:
    """Process due Pesapal verification jobs under strict per-tenant RLS (M13.2)."""
    settings = get_settings()
    session_factory = get_session_factory()
    return process_due_pesapal_verification_jobs(
        session_factory,
        settings=settings,
        adapter=PesapalAdapter(),
        limit=limit,
    )
