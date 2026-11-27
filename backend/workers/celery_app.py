"""Celery application initialization and process-level worker lifecycle wiring.

Start worker:
    celery -A workers.celery_app worker --loglevel=info
Start beat scheduler:
    celery -A workers.celery_app beat --loglevel=info
"""

import os
from typing import Any

from celery import Celery  # type: ignore[import-untyped]
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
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
