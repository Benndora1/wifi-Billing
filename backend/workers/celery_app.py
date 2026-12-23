"""Celery application initialization and process-level worker lifecycle wiring.

Start worker:
    celery -A workers.celery_app worker --loglevel=info
Start beat scheduler:
    celery -A workers.celery_app beat --loglevel=info
"""

import logging
import os
from typing import Any
from uuid import UUID

from celery import Celery, signals  # type: ignore[import-untyped]
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformWorkerContext,
    VerifiedTenantContext,
    tenant_scoped_transaction,
)
from app.integrations.radius.coa import RadclientCoaAdapter, SessionControlAdapter
from app.integrations.routers.base import RouterAdapter
from app.integrations.routers.mikrotik.adapter import MikroTikRouterAdapter
from app.modules.monitoring.alerting_service import (
    deliver_platform_notifications,
    deliver_tenant_notifications,
)
from app.modules.monitoring.incident_service import (
    evaluate_platform_sla_escalations,
    evaluate_tenant_sla_escalations,
    expire_platform_suppressed_incidents,
    expire_tenant_suppressed_incidents,
)
from app.modules.monitoring.network_monitoring_service import poll_tenant_routers_health
from app.modules.monitoring.reconciliation_service import run_tenant_reconciliation
from app.modules.monitoring.recovery_service import run_tenant_recovery_sweep
from app.modules.monitoring.worker_lifecycle import (
    WorkerLifecycleManager,
    attach_celery_lifecycle_hooks,
)
from app.modules.tenants.models import Tenant
from workers.subscription_tasks import (
    run_outbox_dispatch_cycle,
    run_subscription_sweep_cycle,
)

logger = logging.getLogger(__name__)
MAX_INCIDENT_SWEEP_ITEMS = 200

DEFAULT_WORKER_NAME = os.environ.get("WIFLOW_WORKER_NAME", "wiflow-celery-worker")
DEFAULT_WORKER_TYPE = os.environ.get("WIFLOW_WORKER_TYPE", "GENERAL")
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = float(
    os.environ.get("WIFLOW_WORKER_HEARTBEAT_INTERVAL_SECONDS", "15.0")
)
LIFECYCLE_DISPATCH_UID = "wiflow.celery.worker_lifecycle"


def create_celery_app(settings: Settings | None = None) -> Celery:
    """Create and configure the WiFiFlow Celery application."""
    eff = settings or get_settings()
    app = Celery(
        "wiflow",
        broker=eff.redis_url,
        backend=eff.redis_url,
    )
    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="UTC",
        enable_utc=True,
        worker_hijack_root_logger=False,
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        broker_connection_retry_on_startup=True,
        beat_schedule={
            "outbox-dispatch-every-15s": {
                "task": "workers.celery_app.outbox_dispatch_task",
                "schedule": 15.0,
            },
            "subscription-sweep-every-60s": {
                "task": "workers.celery_app.subscription_sweep_task",
                "schedule": 60.0,
            },
        },
    )
    return app


_settings = get_settings()
_worker_engine: Engine = create_db_engine(_settings.database_url, pool_size=4, max_overflow=4)
_worker_session_factory: sessionmaker[Session] = create_session_factory(_worker_engine)

celery_app: Celery = create_celery_app(_settings)

# Register process-level worker_ready / worker_shutdown lifecycle hooks once per worker process.
worker_lifecycle_manager: WorkerLifecycleManager = attach_celery_lifecycle_hooks(
    _worker_session_factory,
    worker_name=DEFAULT_WORKER_NAME,
    worker_type=DEFAULT_WORKER_TYPE,
    heartbeat_interval_seconds=DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
    dispatch_uid=LIFECYCLE_DISPATCH_UID,
)


def _dispose_engine_on_worker_process_init(**_kwargs: Any) -> None:
    """Dispose parent SQLAlchemy pool on prefork child init so connections are never shared."""
    _worker_engine.dispose()


signals.worker_process_init.connect(
    _dispose_engine_on_worker_process_init,
    dispatch_uid="wiflow.celery.dispose_engine_on_fork",
    weak=False,
)


def _active_worker_id() -> Any:
    try:
        return worker_lifecycle_manager.worker_id
    except RuntimeError:
        return None


def _outbox_dispatch_task(limit: int = 100) -> dict[str, dict[str, int]]:
    results = run_outbox_dispatch_cycle(
        _worker_session_factory,
        settings=_settings,
        limit=limit,
        worker_id=_active_worker_id(),
        worker_name=DEFAULT_WORKER_NAME,
    )
    return {str(tid): counts for tid, counts in results.items()}


def _subscription_sweep_task(limit: int = 100) -> dict[str, dict[str, int]]:
    results = run_subscription_sweep_cycle(
        _worker_session_factory,
        settings=_settings,
        limit=limit,
        worker_id=_active_worker_id(),
        worker_name=DEFAULT_WORKER_NAME,
    )
    return {str(tid): counts for tid, counts in results.items()}


outbox_dispatch_task = celery_app.task(
    name="workers.celery_app.outbox_dispatch_task",
)(_outbox_dispatch_task)

subscription_sweep_task = celery_app.task(
    name="workers.celery_app.subscription_sweep_task",
)(_subscription_sweep_task)


def _reconcile_tenant_task(
    tenant_id: str,
    batch_size: int = 200,
    stale_run_timeout_seconds: int = 1800,
) -> dict[str, Any]:
    """Run tenant-scoped read-only reconciliation via existing Celery infrastructure."""
    ctx = VerifiedTenantContext(
        tenant_id=UUID(tenant_id),
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    run = run_tenant_reconciliation(
        _worker_session_factory,
        tenant_ctx=ctx,
        settings=_settings,
        batch_size=batch_size,
        trigger_source="CELERY_SCHEDULED",
        stale_run_timeout_seconds=stale_run_timeout_seconds,
    )
    return {
        "run_id": str(run.id),
        "tenant_id": str(run.tenant_id),
        "status": run.status,
        "records_inspected": run.records_inspected,
        "findings_created": run.findings_created,
        "findings_updated": run.findings_updated,
        "findings_reopened": run.findings_reopened,
    }


reconcile_tenant_task = celery_app.task(
    name="workers.celery_app.reconcile_tenant_task",
)(_reconcile_tenant_task)


def _get_worker_router_adapter() -> RouterAdapter:
    return MikroTikRouterAdapter()


def _poll_tenant_routers_health_task(
    tenant_id: str,
    batch_size: int = 20,
    max_routers: int = 100,
    max_concurrency: int = 4,
) -> dict[str, Any]:
    """Bounded tenant-scoped router health sweep executed via existing Celery infrastructure."""
    ctx = VerifiedTenantContext(
        tenant_id=UUID(tenant_id),
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    sweep = poll_tenant_routers_health(
        _worker_session_factory,
        settings=_settings,
        adapter=_get_worker_router_adapter(),
        tenant_ctx=ctx,
        batch_size=batch_size,
        max_routers=max_routers,
        max_concurrency=max_concurrency,
    )
    return {
        "tenant_id": str(sweep["tenant_id"]),
        "total_eligible": sweep["total_eligible"],
        "polled": sweep["polled"],
        "online": sweep["online"],
        "degraded": sweep["degraded"],
        "offline": sweep["offline"],
        "skipped_in_progress": sweep["skipped_in_progress"],
        "skipped_lock_unavailable": sweep["skipped_lock_unavailable"],
        "errors": sweep["errors"],
        "truncated_by_limit": sweep["truncated_by_limit"],
    }


poll_tenant_routers_health_task = celery_app.task(
    name="workers.celery_app.poll_tenant_routers_health_task",
)(_poll_tenant_routers_health_task)


def _get_worker_coa_adapter() -> SessionControlAdapter:
    return RadclientCoaAdapter()


def _recover_tenant_task(
    tenant_id: str,
    max_operations: int = 25,
) -> dict[str, Any]:
    """Bounded on-demand tenant-scoped recovery sweep (no Beat schedule)."""
    ctx = VerifiedTenantContext(
        tenant_id=UUID(tenant_id),
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    report = run_tenant_recovery_sweep(
        _worker_session_factory,
        settings=_settings,
        coa_adapter=_get_worker_coa_adapter(),
        router_adapter=_get_worker_router_adapter(),
        tenant_ctx=ctx,
        trigger_source="AUTO_SWEEP",
        max_operations=max_operations,
    )
    return {
        "tenant_id": str(report["tenant_id"]),
        "supersession": report["supersession"],
        "detection": report["detection"],
        "execution": report["execution"],
    }


recover_tenant_task = celery_app.task(
    name="workers.celery_app.recover_tenant_task",
)(_recover_tenant_task)


def _deliver_tenant_notifications_task(
    tenant_id: str,
    batch_size: int = 20,
) -> dict[str, Any]:
    """Bounded on-demand tenant-scoped notification delivery (no Beat schedule)."""
    ctx = VerifiedTenantContext(
        tenant_id=UUID(tenant_id),
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    report = deliver_tenant_notifications(
        _worker_session_factory,
        settings=_settings,
        tenant_ctx=ctx,
        batch_size=max(1, min(batch_size, 100)),
    )
    return {
        "tenant_id": str(report["tenant_id"]),
        "claimed": report["claimed"],
        "sent": report["sent"],
        "retry_scheduled": report["retry_scheduled"],
        "dead_lettered": report["dead_lettered"],
        "suppressed_disabled": report["suppressed_disabled"],
        "deferred_quiet_hours": report["deferred_quiet_hours"],
        "lease_lost": report["lease_lost"],
    }


deliver_tenant_notifications_task = celery_app.task(
    name="workers.celery_app.deliver_tenant_notifications_task",
)(_deliver_tenant_notifications_task)


def _deliver_platform_notifications_task(
    batch_size: int = 20,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Bounded on-demand platform-scoped notification delivery (no Beat schedule)."""
    wctx = VerifiedPlatformWorkerContext(
        worker_name="wiflow-celery-worker",
        task_name="workers.celery_app.deliver_platform_notifications_task",
        request_id=request_id,
    )
    report = deliver_platform_notifications(
        _worker_session_factory,
        settings=_settings,
        worker_ctx=wctx,
        batch_size=max(1, min(batch_size, 100)),
    )
    return {
        "scope": report["scope"],
        "claimed": report["claimed"],
        "sent": report["sent"],
        "retry_scheduled": report["retry_scheduled"],
        "dead_lettered": report["dead_lettered"],
        "suppressed_disabled": report["suppressed_disabled"],
        "deferred_quiet_hours": report["deferred_quiet_hours"],
        "lease_lost": report["lease_lost"],
    }


deliver_platform_notifications_task = celery_app.task(
    name="workers.celery_app.deliver_platform_notifications_task",
)(_deliver_platform_notifications_task)


def _validate_and_bound_max_items(max_items: int) -> int:
    """Validate max_items is a positive integer (rejecting booleans) and clamp to [1, 200]."""
    if isinstance(max_items, bool) or not isinstance(max_items, int) or max_items < 1:
        raise ValueError("max_items must be a positive integer.")
    return min(max_items, MAX_INCIDENT_SWEEP_ITEMS)


def _resolve_verified_tenant_worker_context(tenant_id: str) -> VerifiedTenantContext | None:
    """Parse tenant_id and verify ACTIVE tenant existence under tenant-scoped FORCE RLS.

    Security boundary: the Celery broker is an internal control plane only and is NOT treated
    as tenant authorization. Database-enforced FORCE RLS (`app.current_tenant_id`) physically
    isolates every transaction to `parsed_tid`, and each downstream service transaction
    (`expire_tenant_suppressed_incidents`, `evaluate_tenant_sla_escalations`) independently
    re-verifies `Tenant.status == 'ACTIVE'` inside its own transaction to eliminate TOCTOU.
    """
    try:
        parsed_tid = UUID(str(tenant_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid tenant_id format.") from exc

    candidate_ctx = VerifiedTenantContext(
        tenant_id=parsed_tid,
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    with tenant_scoped_transaction(_worker_session_factory, candidate_ctx) as session:
        status = session.scalar(select(Tenant.status).where(Tenant.id == parsed_tid))
        if status != "ACTIVE":
            return None
    return candidate_ctx


def _evaluate_tenant_incident_sla_and_suppressions_task(
    tenant_id: str,
    max_items: int = 100,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Bounded on-demand tenant SLA escalation & suppression-expiry task (no Beat schedule)."""
    safe_tid = "invalid"
    try:
        bounded_max = _validate_and_bound_max_items(max_items)
        ctx = _resolve_verified_tenant_worker_context(tenant_id)
        if ctx is None:
            parsed_tid = UUID(str(tenant_id))
            safe_tid = str(parsed_tid)
            return {
                "scope": "TENANT",
                "tenant_id": safe_tid,
                "tenant_active": False,
                "max_items": bounded_max,
                "suppressions_evaluated": 0,
                "suppressions_expired_reopened": 0,
                "escalations_evaluated": 0,
                "escalated_level_1": 0,
                "escalated_level_2": 0,
            }

        safe_tid = str(ctx.tenant_id)
        exp_report = expire_tenant_suppressed_incidents(
            _worker_session_factory,
            settings=_settings,
            tenant_ctx=ctx,
            max_items=bounded_max,
            request_id=request_id,
        )
        esc_report = evaluate_tenant_sla_escalations(
            _worker_session_factory,
            settings=_settings,
            tenant_ctx=ctx,
            max_items=bounded_max,
            request_id=request_id,
        )
        return {
            "scope": "TENANT",
            "tenant_id": safe_tid,
            "tenant_active": True,
            "max_items": bounded_max,
            "suppressions_evaluated": exp_report["evaluated"],
            "suppressions_expired_reopened": exp_report["expired_reopened"],
            "escalations_evaluated": esc_report["evaluated"],
            "escalated_level_1": esc_report["escalated_level_1"],
            "escalated_level_2": esc_report["escalated_level_2"],
        }
    except Exception as exc:
        # Log only safe structural metadata — never raw exception payloads or tenant secrets.
        logger.error(
            "Tenant incident SLA/suppression task failed: tenant_id=%s request_id=%s error_type=%s",
            safe_tid,
            request_id,
            type(exc).__name__,
        )
        raise


evaluate_tenant_incident_sla_and_suppressions_task = celery_app.task(
    name="workers.celery_app.evaluate_tenant_incident_sla_and_suppressions_task",
)(_evaluate_tenant_incident_sla_and_suppressions_task)


def _evaluate_platform_incident_sla_and_suppressions_task(
    max_items: int = 100,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Bounded on-demand platform SLA escalation & suppression-expiry task (no Beat schedule)."""
    try:
        bounded_max = _validate_and_bound_max_items(max_items)
        wctx = VerifiedPlatformWorkerContext(
            worker_name=DEFAULT_WORKER_NAME,
            task_name="workers.celery_app.evaluate_platform_incident_sla_and_suppressions_task",
            request_id=request_id,
        )
        exp_report = expire_platform_suppressed_incidents(
            _worker_session_factory,
            settings=_settings,
            worker_ctx=wctx,
            max_items=bounded_max,
        )
        esc_report = evaluate_platform_sla_escalations(
            _worker_session_factory,
            settings=_settings,
            worker_ctx=wctx,
            max_items=bounded_max,
        )
        return {
            "scope": "PLATFORM",
            "max_items": bounded_max,
            "suppressions_evaluated": exp_report["evaluated"],
            "suppressions_expired_reopened": exp_report["expired_reopened"],
            "escalations_evaluated": esc_report["evaluated"],
            "escalated_level_1": esc_report["escalated_level_1"],
            "escalated_level_2": esc_report["escalated_level_2"],
        }
    except Exception as exc:
        logger.error(
            "Platform incident SLA/suppression task failed: request_id=%s error_type=%s",
            request_id,
            type(exc).__name__,
        )
        raise


evaluate_platform_incident_sla_and_suppressions_task = celery_app.task(
    name="workers.celery_app.evaluate_platform_incident_sla_and_suppressions_task",
)(_evaluate_platform_incident_sla_and_suppressions_task)
