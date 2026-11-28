"""Celery application initialization and process-level worker lifecycle wiring.

Start worker:
    celery -A workers.celery_app worker --loglevel=info
Start beat scheduler:
    celery -A workers.celery_app beat --loglevel=info
"""

import os
from typing import Any
from uuid import UUID

from celery import Celery, signals  # type: ignore[import-untyped]
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import VerifiedPlatformWorkerContext, VerifiedTenantContext
from app.integrations.radius.coa import RadclientCoaAdapter, SessionControlAdapter
from app.integrations.routers.base import RouterAdapter
from app.integrations.routers.mikrotik.adapter import MikroTikRouterAdapter
from app.modules.monitoring.alerting_service import (
    deliver_platform_notifications,
    deliver_tenant_notifications,
)
from app.modules.monitoring.network_monitoring_service import poll_tenant_routers_health
from app.modules.monitoring.reconciliation_service import run_tenant_reconciliation
from app.modules.monitoring.recovery_service import run_tenant_recovery_sweep
from app.modules.monitoring.worker_lifecycle import (
    WorkerLifecycleManager,
    attach_celery_lifecycle_hooks,
)
from workers.subscription_tasks import (
    run_outbox_dispatch_cycle,
    run_subscription_sweep_cycle,
)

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
