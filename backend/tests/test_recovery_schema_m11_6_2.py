"""Milestone 11.6.2 tests: recovery schema, append-only immutability, RLS, fencing & RBAC."""

from collections.abc import Iterator
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.modules.monitoring.models import RecoveryEvent, RecoveryOperation
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def m11_6_2_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=4, max_overflow=4)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.6.2 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_6_2_session_factory(m11_6_2_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_6_2_engine)


def _create_temp_tenant(session_factory: sessionmaker[Session], prefix: str) -> Tenant:
    suffix = uuid4().hex[:8]
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        tenant = Tenant(
            name=f"{prefix}-{suffix}",
            slug=f"{prefix}-{suffix}",
            status="ACTIVE",
        )
        session.add(tenant)
        session.flush()
        session.refresh(tenant)
        return tenant


def test_m11_6_2_config_defaults_and_hard_ceilings() -> None:
    s = Settings(
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        coa_timeout_seconds=3.0,
    )
    assert s.recovery_max_replay_generations == 2
    assert s.provisioning_job_lease_ttl_seconds == 30

    s_slow_coa = Settings(
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        coa_timeout_seconds=12.0,
    )
    # ceil(12.0 * 3) + 10 = 46 > 30
    assert s_slow_coa.provisioning_job_lease_ttl_seconds == 46

    s_max = Settings(
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        recovery_max_replay_generations=3,
    )
    assert s_max.recovery_max_replay_generations == 3

    with pytest.raises(ValidationError):
        Settings(
            app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
            recovery_max_replay_generations=4,
        )
    with pytest.raises(ValidationError):
        Settings(
            app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
            recovery_max_replay_generations=0,
        )


def test_m11_6_2_rbac_least_privilege_seed(m11_6_2_engine: Engine) -> None:
    with m11_6_2_engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT r.code, p.code
                FROM public.roles r
                JOIN public.role_permissions rp ON rp.role_id = r.id
                JOIN public.permissions p ON p.id = rp.permission_id
                WHERE p.code IN ('ops.recover', 'ops.recover.approve')
                ORDER BY p.code, r.code
                """
            )
        ).fetchall()
    by_perm: dict[str, set[str]] = {}
    for role_code, perm_code in rows:
        by_perm.setdefault(perm_code, set()).add(role_code)

    assert by_perm["ops.recover"] == {"isp_owner", "isp_admin"}
    assert by_perm["ops.recover.approve"] == {"isp_owner"}


def test_m11_6_2_rls_policies_and_force_rls(m11_6_2_engine: Engine) -> None:
    with m11_6_2_engine.connect() as conn:
        rls_flags: dict[str, tuple[bool, bool]] = {
            str(row[0]): (bool(row[1]), bool(row[2]))
            for row in conn.execute(
                text(
                    """
                    SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public'
                      AND c.relname IN ('recovery_operations', 'recovery_events')
                    """
                )
            ).fetchall()
        }
        assert rls_flags["recovery_operations"] == (True, True)
        assert rls_flags["recovery_events"] == (True, True)

        event_cmds = {
            row[0]
            for row in conn.execute(
                text(
                    """
                    SELECT cmd
                    FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = 'recovery_events'
                    """
                )
            ).fetchall()
        }
        assert event_cmds == {"SELECT", "INSERT"}

        op_cmds = {
            row[0]
            for row in conn.execute(
                text(
                    """
                    SELECT cmd
                    FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = 'recovery_operations'
                    """
                )
            ).fetchall()
        }
        assert op_cmds == {"SELECT", "INSERT", "UPDATE"}


def test_m11_6_2_recovery_operations_active_uniqueness_and_rls_isolation(
    m11_6_2_session_factory: sessionmaker[Session],
) -> None:
    tenant_a = _create_temp_tenant(m11_6_2_session_factory, "rec-ops-a")
    tenant_b = _create_temp_tenant(m11_6_2_session_factory, "rec-ops-b")
    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a.id, user_id=uuid4(), membership_id=uuid4()
    )
    ctx_b = VerifiedTenantContext(
        tenant_id=tenant_b.id, user_id=uuid4(), membership_id=uuid4()
    )
    target_id = uuid4()

    with tenant_scoped_transaction(m11_6_2_session_factory, ctx_a) as session:
        op1 = RecoveryOperation(
            tenant_id=tenant_a.id,
            action_type="RETRY_PROVISIONING_JOB",
            target_resource_type="provisioning_job",
            target_resource_id=target_id,
            status="PENDING",
            trigger_source="AUTO_SWEEP",
            idempotency_key=f"auto:{target_id}:1",
            reason="Due FAILED provisioning job.",
        )
        session.add(op1)
        session.flush()
        op1_id = op1.id

    # Duplicate active (PENDING/RUNNING) op for same target must fail partial unique index.
    with (
        pytest.raises(IntegrityError),
        tenant_scoped_transaction(m11_6_2_session_factory, ctx_a) as session,
    ):
        session.add(
            RecoveryOperation(
                tenant_id=tenant_a.id,
                action_type="RETRY_PROVISIONING_JOB",
                target_resource_type="provisioning_job",
                target_resource_id=target_id,
                status="RUNNING",
                trigger_source="AUTO_SWEEP",
                idempotency_key=f"auto:{target_id}:2",
                reason="Duplicate active attempt.",
            )
        )
        session.flush()

    # Cross-tenant RLS isolation: Tenant B cannot read Tenant A's operation.
    with tenant_scoped_transaction(m11_6_2_session_factory, ctx_b) as session:
        assert (
            session.scalar(select(RecoveryOperation).where(RecoveryOperation.id == op1_id))
            is None
        )

    # Once op1 transitions to SUCCEEDED, a new operation for the same target is allowed.
    with tenant_scoped_transaction(m11_6_2_session_factory, ctx_a) as session:
        locked = session.scalar(
            select(RecoveryOperation).where(RecoveryOperation.id == op1_id).with_for_update()
        )
        assert locked is not None
        locked.status = "SUCCEEDED"
        session.flush()

    with tenant_scoped_transaction(m11_6_2_session_factory, ctx_a) as session:
        op2 = RecoveryOperation(
            tenant_id=tenant_a.id,
            action_type="RETRY_PROVISIONING_JOB",
            target_resource_type="provisioning_job",
            target_resource_id=target_id,
            status="PENDING",
            trigger_source="TENANT_API",
            idempotency_key=f"manual:{target_id}:3",
            reason="Subsequent operation after prior completion.",
        )
        session.add(op2)
        session.flush()
        assert op2.id != op1_id


def test_m11_6_2_recovery_events_append_only_under_tenant_and_platform_admin(
    m11_6_2_session_factory: sessionmaker[Session],
) -> None:
    tenant_a = _create_temp_tenant(m11_6_2_session_factory, "rec-evt-a")
    tenant_b = _create_temp_tenant(m11_6_2_session_factory, "rec-evt-b")
    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a.id, user_id=uuid4(), membership_id=uuid4()
    )
    ctx_b = VerifiedTenantContext(
        tenant_id=tenant_b.id, user_id=uuid4(), membership_id=uuid4()
    )
    target_id = uuid4()

    with tenant_scoped_transaction(m11_6_2_session_factory, ctx_a) as session:
        evt = RecoveryEvent(
            tenant_id=tenant_a.id,
            recovery_operation_id=None,
            action_type="RECHECK_ROUTER_HEALTH",
            target_resource_type="router",
            target_resource_id=target_id,
            event_type="SKIPPED_COOLDOWN",
            actor_type="SYSTEM_WORKER",
            actor_user_id=None,
            details_json={"cooldown_seconds": 300},
        )
        session.add(evt)
        session.flush()
        evt_id = evt.id

    # Tenant B cannot read Tenant A's event.
    with tenant_scoped_transaction(m11_6_2_session_factory, ctx_b) as session:
        assert session.scalar(select(RecoveryEvent).where(RecoveryEvent.id == evt_id)) is None

    # Tenant A cannot UPDATE or DELETE.
    with (
        pytest.raises(DBAPIError),
        tenant_scoped_transaction(m11_6_2_session_factory, ctx_a) as session,
    ):
        session.execute(
            text("UPDATE public.recovery_events SET event_type = 'CANCELLED' WHERE id = :id"),
            {"id": evt_id},
        )
    with (
        pytest.raises(DBAPIError),
        tenant_scoped_transaction(m11_6_2_session_factory, ctx_a) as session,
    ):
        session.execute(
            text("DELETE FROM public.recovery_events WHERE id = :id"),
            {"id": evt_id},
        )

    # In platform_admin_mode, cross-tenant SELECT works, but UPDATE/DELETE/TRUNCATE fail.
    with m11_6_2_session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        found = session.scalar(select(RecoveryEvent).where(RecoveryEvent.id == evt_id))
        assert found is not None
        assert found.event_type == "SKIPPED_COOLDOWN"

    with (
        pytest.raises(DBAPIError),
        m11_6_2_session_factory() as session,
        session.begin(),
    ):
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        session.execute(
            text("UPDATE public.recovery_events SET event_type = 'CANCELLED' WHERE id = :id"),
            {"id": evt_id},
        )

    with (
        pytest.raises(DBAPIError),
        m11_6_2_session_factory() as session,
        session.begin(),
    ):
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        session.execute(
            text("DELETE FROM public.recovery_events WHERE id = :id"),
            {"id": evt_id},
        )

    with (
        pytest.raises(DBAPIError),
        m11_6_2_session_factory() as session,
        session.begin(),
    ):
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        session.execute(text("TRUNCATE TABLE public.recovery_events"))

    # Confirm the event row still exists untouched.
    with tenant_scoped_transaction(m11_6_2_session_factory, ctx_a) as session:
        still_there = session.scalar(select(RecoveryEvent).where(RecoveryEvent.id == evt_id))
        assert still_there is not None
        assert still_there.event_type == "SKIPPED_COOLDOWN"


def test_m11_6_2_provisioning_jobs_fencing_and_replay_columns(m11_6_2_engine: Engine) -> None:
    with m11_6_2_engine.connect() as conn:
        cols = {
            row[0]
            for row in conn.execute(
                text(
                    """
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'provisioning_jobs'
                    """
                )
            ).fetchall()
        }
        expected = {
            "execution_epoch",
            "lease_token",
            "lease_expires_at",
            "replay_generation",
            "replay_attempts_used",
            "replay_budget_max",
        }
        assert expected.issubset(cols)
