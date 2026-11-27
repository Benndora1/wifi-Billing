"""Tenant-scoped background automation entrypoints (zero BYPASSRLS).

Each dispatcher discovers pending tenant_ids via narrowly scoped SECURITY DEFINER
functions (`app_list_tenants_with_pending_outbox` / `app_list_tenants_with_due_subscriptions`)
returning only UUIDs, then executes all domain reads/writes strictly inside
`tenant_scoped_transaction` under PostgreSQL FORCE ROW LEVEL SECURITY.
"""

from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.integrations.radius.coa import RadclientCoaAdapter, SessionControlAdapter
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
) -> dict[UUID, dict[str, int]]:
    eff_settings = settings or get_settings()
    eff_adapter = coa_adapter or RadclientCoaAdapter()
    owns_engine = session_factory is None
    engine = None
    if session_factory is None:
        engine = create_db_engine(eff_settings.database_url)
        session_factory = create_session_factory(engine)
    try:
        tenant_ids = discover_tenants_with_pending_outbox(session_factory, limit=limit)
        results: dict[UUID, dict[str, int]] = {}
        for tid in tenant_ids:
            results[tid] = process_tenant_outbox_events(
                session_factory,
                settings=eff_settings,
                coa_adapter=eff_adapter,
                tenant_id=tid,
            )
        return results
    finally:
        if owns_engine and engine is not None:
            engine.dispose()


def run_subscription_sweep_cycle(
    session_factory: sessionmaker[Session] | None = None,
    *,
    settings: Settings | None = None,
    coa_adapter: SessionControlAdapter | None = None,
    limit: int = 100,
) -> dict[UUID, dict[str, int]]:
    eff_settings = settings or get_settings()
    eff_adapter = coa_adapter or RadclientCoaAdapter()
    owns_engine = session_factory is None
    engine = None
    if session_factory is None:
        engine = create_db_engine(eff_settings.database_url)
        session_factory = create_session_factory(engine)
    try:
        tenant_ids = discover_tenants_with_due_subscriptions(session_factory, limit=limit)
        results: dict[UUID, dict[str, int]] = {}
        for tid in tenant_ids:
            results[tid] = sweep_due_subscriptions_for_tenant(
                session_factory,
                settings=eff_settings,
                coa_adapter=eff_adapter,
                tenant_id=tid,
            )
        return results
    finally:
        if owns_engine and engine is not None:
            engine.dispose()
