"""Milestone 11.7.2 tests: dual-scope incidents, platform worker RLS, composite FKs & RBAC."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformWorkerContext,
    VerifiedTenantContext,
    platform_worker_transaction,
    tenant_scoped_transaction,
)
from app.modules.monitoring.models import IncidentEvent, OperationalIncident
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def m11_7_2_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=4, max_overflow=4)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.7.2 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_7_2_session_factory(m11_7_2_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_7_2_engine)


def _create_tenant(session_factory: sessionmaker[Session], prefix: str) -> Tenant:
    suffix = uuid4().hex[:8]
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        t = Tenant(name=f"{prefix}-{suffix}", slug=f"{prefix}-{suffix}", status="ACTIVE")
        session.add(t)
        session.flush()
        session.refresh(t)
        return t


def test_m11_7_2_rbac_and_rls_catalog_policies(m11_7_2_engine: Engine) -> None:
    with m11_7_2_engine.connect() as conn:
        roles = {
            row[0]
            for row in conn.execute(
                text(
                    """
                    SELECT r.code
                    FROM public.roles r
                    JOIN public.role_permissions rp ON rp.role_id = r.id
                    JOIN public.permissions p ON p.id = rp.permission_id
                    WHERE p.code = 'ops.incidents.manage'
                    """
                )
            ).fetchall()
        }
        assert roles == {"isp_owner", "isp_admin"}

        rls_flags: dict[str, tuple[bool, bool]] = {
            str(row[0]): (bool(row[1]), bool(row[2]))
            for row in conn.execute(
                text(
                    """
                    SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public'
                      AND c.relname IN ('operational_incidents', 'incident_events')
                    """
                )
            ).fetchall()
        }
        assert rls_flags["operational_incidents"] == (True, True)
        assert rls_flags["incident_events"] == (True, True)

        event_cmds = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT cmd FROM pg_policies "
                    "WHERE schemaname = 'public' AND tablename = 'incident_events'"
                )
            ).fetchall()
        }
        assert event_cmds == {"SELECT", "INSERT"}

        inc_cmds = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT cmd FROM pg_policies "
                    "WHERE schemaname = 'public' AND tablename = 'operational_incidents'"
                )
            ).fetchall()
        }
        assert inc_cmds == {"SELECT", "INSERT", "UPDATE"}


def test_m11_7_2_platform_worker_boundary_tenant_isolation_and_dedup(
    m11_7_2_session_factory: sessionmaker[Session],
) -> None:
    ta = _create_tenant(m11_7_2_session_factory, "inc-ta")
    tb = _create_tenant(m11_7_2_session_factory, "inc-tb")
    ctx_a = VerifiedTenantContext(tenant_id=ta.id, user_id=uuid4(), membership_id=uuid4())
    ctx_b = VerifiedTenantContext(tenant_id=tb.id, user_id=uuid4(), membership_id=uuid4())
    worker_ctx = VerifiedPlatformWorkerContext(
        worker_name="wiflow-platform-worker", task_name="detect_platform_incidents"
    )
    now = datetime.now(UTC)

    # 1. Tenant A creates a TENANT-scoped incident with hysteresis & dual SLA fields.
    dedup_t = f"router:{uuid4()}:connectivity"
    with tenant_scoped_transaction(m11_7_2_session_factory, ctx_a) as session:
        inc_a = OperationalIncident(
            scope="TENANT",
            tenant_id=ta.id,
            dedup_key=dedup_t,
            source_subsystem="NETWORK",
            category="router_connectivity",
            resource_type="router",
            resource_id=str(uuid4()),
            severity="HIGH",
            status="OPEN",
            title="Router offline",
            summary="Router failed 2 consecutive checks.",
            clear_observation_count=0,
            ack_sla_due_at=now + timedelta(minutes=15),
            resolve_sla_due_at=now + timedelta(hours=4),
        )
        session.add(inc_a)
        session.flush()
        inc_a_id = inc_a.id
        assert inc_a.owner_scope_key == ta.id

    # Duplicate active TENANT incident must fail uq_incidents_active_dedup.
    with (
        pytest.raises(IntegrityError),
        tenant_scoped_transaction(m11_7_2_session_factory, ctx_a) as session,
    ):
        session.add(
            OperationalIncident(
                scope="TENANT",
                tenant_id=ta.id,
                dedup_key=dedup_t,
                source_subsystem="NETWORK",
                category="router_connectivity",
                resource_type="router",
                resource_id=str(uuid4()),
                severity="HIGH",
                status="ACKNOWLEDGED",
                title="Duplicate active",
                summary="Should be blocked by partial unique index.",
            )
        )
        session.flush()

    # 2. Platform worker creates a PLATFORM-scoped incident (tenant_id IS NULL).
    dedup_p = f"worker:{uuid4()}:liveness"
    with platform_worker_transaction(m11_7_2_session_factory, worker_ctx) as session:
        inc_p = OperationalIncident(
            scope="PLATFORM",
            tenant_id=None,
            dedup_key=dedup_p,
            source_subsystem="WORKER",
            category="worker_liveness",
            resource_type="worker_heartbeat",
            resource_id=str(uuid4()),
            severity="CRITICAL",
            status="OPEN",
            title="Celery worker stale",
            summary="Heartbeat exceeded stale threshold.",
        )
        session.add(inc_p)
        session.flush()
        inc_p_id = inc_p.id

        # Platform worker CANNOT see Tenant A's incident (physically blocked by RLS)!
        assert (
            session.scalar(
                select(OperationalIncident).where(OperationalIncident.id == inc_a_id)
            )
            is None
        )

    # Platform worker CANNOT insert a TENANT-scoped incident!
    with (
        pytest.raises(DBAPIError),
        platform_worker_transaction(m11_7_2_session_factory, worker_ctx) as session,
    ):
        session.add(
            OperationalIncident(
                scope="TENANT",
                tenant_id=ta.id,
                dedup_key=f"forbid-{uuid4()}",
                source_subsystem="QUEUE",
                category="stuck_job",
                resource_type="provisioning_job",
                resource_id=str(uuid4()),
                severity="MEDIUM",
                status="OPEN",
                title="Forbidden tenant write from platform worker",
                summary="Must be blocked by RLS.",
            )
        )
        session.flush()

    # 3. Tenant B cannot see Tenant A's incident OR the PLATFORM incident.
    with tenant_scoped_transaction(m11_7_2_session_factory, ctx_b) as session:
        assert (
            session.scalar(
                select(OperationalIncident).where(OperationalIncident.id == inc_a_id)
            )
            is None
        )
        assert (
            session.scalar(
                select(OperationalIncident).where(OperationalIncident.id == inc_p_id)
            )
            is None
        )

    # 4. Once inc_a transitions to RESOLVED, a new active incident with same dedup_key is allowed.
    with tenant_scoped_transaction(m11_7_2_session_factory, ctx_a) as session:
        locked = session.scalar(
            select(OperationalIncident)
            .where(OperationalIncident.id == inc_a_id)
            .with_for_update()
        )
        assert locked is not None
        locked.status = "RESOLVED"
        locked.clear_observation_count = 2
        locked.last_clear_observed_at = now
        session.flush()

    with tenant_scoped_transaction(m11_7_2_session_factory, ctx_a) as session:
        inc_a2 = OperationalIncident(
            scope="TENANT",
            tenant_id=ta.id,
            dedup_key=dedup_t,
            source_subsystem="NETWORK",
            category="router_connectivity",
            resource_type="router",
            resource_id=str(uuid4()),
            severity="HIGH",
            status="OPEN",
            title="Router offline again",
            summary="Recurrence after resolution.",
            parent_incident_id=inc_a_id,
        )
        session.add(inc_a2)
        session.flush()
        assert inc_a2.id != inc_a_id


def test_m11_7_2_composite_fk_scope_integrity_and_append_only_incident_events(
    m11_7_2_session_factory: sessionmaker[Session],
) -> None:
    ta = _create_tenant(m11_7_2_session_factory, "ie-ta")
    tb = _create_tenant(m11_7_2_session_factory, "ie-tb")
    ctx_a = VerifiedTenantContext(tenant_id=ta.id, user_id=uuid4(), membership_id=uuid4())

    with tenant_scoped_transaction(m11_7_2_session_factory, ctx_a) as session:
        inc_a = OperationalIncident(
            scope="TENANT",
            tenant_id=ta.id,
            dedup_key=f"fk-test-{uuid4()}",
            source_subsystem="RECOVERY",
            category="recovery_exhausted",
            resource_type="recovery_operation",
            resource_id=str(uuid4()),
            severity="HIGH",
            status="OPEN",
            title="Recovery exhausted",
            summary="Operation exhausted retries.",
        )
        session.add(inc_a)
        session.flush()
        inc_a_id = inc_a.id

        evt_a = IncidentEvent(
            scope="TENANT",
            tenant_id=ta.id,
            incident_id=inc_a_id,
            event_type="DETECTED",
            status_before=None,
            status_after="OPEN",
            actor_type="SYSTEM_WORKER",
            actor_user_id=None,
        )
        session.add(evt_a)
        session.flush()
        evt_a_id = evt_a.id

    # Composite FK rejects linking Tenant B event to Tenant A incident even as platform admin!
    with (
        pytest.raises(IntegrityError),
        m11_7_2_session_factory() as session,
        session.begin(),
    ):
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        session.add(
            IncidentEvent(
                scope="TENANT",
                tenant_id=tb.id,
                incident_id=inc_a_id,
                event_type="COMMENTED",
                actor_type="PLATFORM_ADMIN",
                actor_user_id=uuid4(),
            )
        )
        session.flush()

    # Native composite FK rejects linking PLATFORM event to TENANT incident even as platform admin!
    with (
        pytest.raises(IntegrityError),
        m11_7_2_session_factory() as session,
        session.begin(),
    ):
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        session.add(
            IncidentEvent(
                scope="PLATFORM",
                tenant_id=None,
                incident_id=inc_a_id,
                event_type="COMMENTED",
                actor_type="PLATFORM_ADMIN",
                actor_user_id=uuid4(),
            )
        )
        session.flush()

    # Append-only immutability: UPDATE, DELETE, and TRUNCATE rejected even in platform_admin_mode!
    for sql_stmt in (
        "UPDATE public.incident_events SET event_type = 'CLOSED' WHERE id = :id",
        "DELETE FROM public.incident_events WHERE id = :id",
    ):
        with (
            pytest.raises(DBAPIError),
            m11_7_2_session_factory() as session,
            session.begin(),
        ):
            session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
            session.execute(text(sql_stmt), {"id": evt_a_id})

    with (
        pytest.raises(DBAPIError),
        m11_7_2_session_factory() as session,
        session.begin(),
    ):
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        session.execute(text("TRUNCATE TABLE public.incident_events"))
