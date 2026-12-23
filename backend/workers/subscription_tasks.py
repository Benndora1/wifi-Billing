"""Tenant-scoped background automation entrypoints with durable worker heartbeats (zero BYPASSRLS).

Each dispatcher discovers pending tenant_ids via narrowly scoped SECURITY DEFINER
functions (`app_list_tenants_with_pending_outbox` / `app_list_tenants_with_due_subscriptions`)
returning only UUIDs, then executes all domain reads/writes strictly inside
`tenant_scoped_transaction` under PostgreSQL FORCE ROW LEVEL SECURITY.
"""

import time
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.integrations.radius.coa import RadclientCoaAdapter, SessionControlAdapter
from app.modules.monitoring.worker_service import (
    register_worker_heartbeat,
    update_worker_heartbeat,
)
from app.modules.subscriptions.service import (
    discover_tenants_with_due_subscriptions,
    discover_tenants_with_pending_outbox,
    process_tenant_outbox_events,
    sweep_due_subscriptions_for_tenant,
)


def run_outbox_dispatch_cycle(
    session_factory: sessionmaker[Session] | None = None,
    *,
    settings: Settings | None = None,
    coa_adapter: SessionControlAdapter | None = None,
    limit: int = 100,
    worker_id: UUID | None = None,
    worker_name: str = "outbox-dispatcher",
) -> dict[UUID, dict[str, int]]:
    eff_settings = settings or get_settings()
    eff_adapter = coa_adapter or RadclientCoaAdapter()
    owns_engine = session_factory is None
    engine = None
    if session_factory is None:
        engine = create_db_engine(eff_settings.database_url)
        session_factory = create_session_factory(engine)
    try:
        active_worker_id = worker_id
        if active_worker_id is None:
            hb = register_worker_heartbeat(
                session_factory, worker_name=worker_name, worker_type="OUTBOX"
            )
            active_worker_id = hb.id

        started = time.monotonic()
        task_started_at = datetime.now(UTC)
        update_worker_heartbeat(
            session_factory,
            worker_id=active_worker_id,
            status="BUSY",
            current_task="run_outbox_dispatch_cycle",
            current_task_started_at=task_started_at,
        )

        try:
            tenant_ids = discover_tenants_with_pending_outbox(session_factory, limit=limit)
            results: dict[UUID, dict[str, int]] = {}
            total_processed = 0
            for tid in tenant_ids:
                res = process_tenant_outbox_events(
                    session_factory,
                    settings=eff_settings,
                    coa_adapter=eff_adapter,
                    tenant_id=tid,
                )
                results[tid] = res
                total_processed += res.get("processed", 0)
            elapsed_ms = int((time.monotonic() - started) * 1000)
            update_worker_heartbeat(
                session_factory,
                worker_id=active_worker_id,
                status="IDLE",
                current_task=None,
                current_task_started_at=None,
                last_successful_cycle_at=datetime.now(UTC),
                last_cycle_duration_ms=elapsed_ms,
                last_processed_count=total_processed,
                reset_failures=True,
            )
            return results
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            update_worker_heartbeat(
                session_factory,
                worker_id=active_worker_id,
                status="DEGRADED",
                current_task=None,
                current_task_started_at=None,
                last_cycle_duration_ms=elapsed_ms,
                error=exc,
            )
            raise
    finally:
        if owns_engine and engine is not None:
            engine.dispose()


def run_subscription_sweep_cycle(
    session_factory: sessionmaker[Session] | None = None,
    *,
    settings: Settings | None = None,
    coa_adapter: SessionControlAdapter | None = None,
    limit: int = 100,
    worker_id: UUID | None = None,
    worker_name: str = "subscription-sweeper",
) -> dict[UUID, dict[str, int]]:
    eff_settings = settings or get_settings()
    eff_adapter = coa_adapter or RadclientCoaAdapter()
    owns_engine = session_factory is None
    engine = None
    if session_factory is None:
        engine = create_db_engine(eff_settings.database_url)
        session_factory = create_session_factory(engine)
    try:
        active_worker_id = worker_id
        if active_worker_id is None:
            hb = register_worker_heartbeat(
                session_factory, worker_name=worker_name, worker_type="SUBSCRIPTION_SWEEP"
            )
            active_worker_id = hb.id

        started = time.monotonic()
        task_started_at = datetime.now(UTC)
        update_worker_heartbeat(
            session_factory,
            worker_id=active_worker_id,
            status="BUSY",
            current_task="run_subscription_sweep_cycle",
            current_task_started_at=task_started_at,
        )

        try:
            tenant_ids = discover_tenants_with_due_subscriptions(session_factory, limit=limit)
            results: dict[UUID, dict[str, int]] = {}
            total_processed = 0
            for tid in tenant_ids:
                res = sweep_due_subscriptions_for_tenant(
                    session_factory,
                    settings=eff_settings,
                    coa_adapter=eff_adapter,
                    tenant_id=tid,
                )
                results[tid] = res
                total_processed += res.get("activated", 0) + res.get("expired", 0)
            elapsed_ms = int((time.monotonic() - started) * 1000)
            update_worker_heartbeat(
                session_factory,
                worker_id=active_worker_id,
                status="IDLE",
                current_task=None,
                current_task_started_at=None,
                last_successful_cycle_at=datetime.now(UTC),
                last_cycle_duration_ms=elapsed_ms,
                last_processed_count=total_processed,
                reset_failures=True,
            )
            return results
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            update_worker_heartbeat(
                session_factory,
                worker_id=active_worker_id,
                status="DEGRADED",
                current_task=None,
                current_task_started_at=None,
                last_cycle_duration_ms=elapsed_ms,
                error=exc,
            )
            raise
    finally:
        if owns_engine and engine is not None:
            engine.dispose()
