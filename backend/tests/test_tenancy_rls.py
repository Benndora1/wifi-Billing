from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    PLATFORM_ADMIN_SETTING_KEY,
    TENANT_SETTING_KEY,
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.modules.audit.models import AuditLog
from app.modules.identity.models import (
    Permission,
    Role,
    RolePermission,
    TenantMembership,
    User,
    UserRole,
)
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def db_engine() -> Iterator[Engine]:
    """Single-connection pool engine to deterministically test connection reuse."""
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=1, max_overflow=0)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - environment guard
        engine.dispose()
        pytest.skip(f"PostgreSQL not available for RLS integration tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def session_factory(db_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(db_engine)


@pytest.fixture()
def seeded_tenants(
    session_factory: sessionmaker[Session],
) -> Iterator[dict[str, UUID]]:
    """Seed a platform admin, two isolated tenants, roles, permissions, and audit logs."""
    suffix = uuid4().hex[:8]

    # Bootstrap an active platform admin user in global `public.users`.
    with session_factory() as session, session.begin():
        admin_user = User(
            email=f"platform-admin-{suffix}@example.com",
            full_name="Platform Super Admin",
            password_hash="placeholder-not-used-in-m2",
            is_active=True,
            is_platform_admin=True,
        )
        regular_user = User(
            email=f"regular-{suffix}@example.com",
            full_name="Non Admin User",
            password_hash="placeholder-not-used-in-m2",
            is_active=True,
            is_platform_admin=False,
        )
        session.add_all([admin_user, regular_user])
        session.flush()
        admin_user_id = admin_user.id
        regular_user_id = regular_user.id

    admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=admin_user_id,
        reason=f"milestone2_test_fixture_seed_{suffix}",
        request_id=f"req-seed-{suffix}",
    )

    with platform_admin_transaction(session_factory, admin_ctx) as session:
        tenant_a = Tenant(name=f"ISP Alpha {suffix}", slug=f"isp-alpha-{suffix}")
        tenant_b = Tenant(name=f"ISP Beta {suffix}", slug=f"isp-beta-{suffix}")
        user_a = User(
            email=f"alpha-{suffix}@example.com",
            full_name="Alpha Owner",
            password_hash="placeholder-not-used-in-m2",
        )
        user_b = User(
            email=f"beta-{suffix}@example.com",
            full_name="Beta Owner",
            password_hash="placeholder-not-used-in-m2",
        )
        perm_read = Permission(code=f"customers.read.{suffix}", description="Read customers")
        session.add_all([tenant_a, tenant_b, user_a, user_b, perm_read])
        session.flush()

        role_system = Role(
            tenant_id=None,
            code=f"isp_owner_{suffix}",
            name="ISP Owner",
            is_system=True,
        )
        role_custom_a = Role(
            tenant_id=tenant_a.id,
            code=f"custom_a_{suffix}",
            name="Alpha Custom Role",
            is_system=False,
        )
        role_custom_b = Role(
            tenant_id=tenant_b.id,
            code=f"custom_b_{suffix}",
            name="Beta Custom Role",
            is_system=False,
        )
        session.add_all([role_system, role_custom_a, role_custom_b])
        session.flush()

        rp_system = RolePermission(role_id=role_system.id, permission_id=perm_read.id)
        rp_custom_a = RolePermission(role_id=role_custom_a.id, permission_id=perm_read.id)
        rp_custom_b = RolePermission(role_id=role_custom_b.id, permission_id=perm_read.id)
        session.add_all([rp_system, rp_custom_a, rp_custom_b])

        membership_a = TenantMembership(tenant_id=tenant_a.id, user_id=user_a.id, status="ACTIVE")
        membership_b = TenantMembership(tenant_id=tenant_b.id, user_id=user_b.id, status="ACTIVE")
        session.add_all([membership_a, membership_b])
        session.flush()

        user_role_a = UserRole(
            tenant_id=tenant_a.id,
            membership_id=membership_a.id,
            role_id=role_system.id,
        )
        user_role_b = UserRole(
            tenant_id=tenant_b.id,
            membership_id=membership_b.id,
            role_id=role_system.id,
        )
        audit_a = AuditLog(
            tenant_id=tenant_a.id,
            actor_user_id=user_a.id,
            action="tenant.seeded",
            resource_type="tenant",
            resource_id=str(tenant_a.id),
        )
        audit_b = AuditLog(
            tenant_id=tenant_b.id,
            actor_user_id=user_b.id,
            action="tenant.seeded",
            resource_type="tenant",
            resource_id=str(tenant_b.id),
        )
        session.add_all([user_role_a, user_role_b, audit_a, audit_b])
        session.flush()

        ids = {
            "admin_user": admin_user_id,
            "regular_user": regular_user_id,
            "tenant_a": tenant_a.id,
            "tenant_b": tenant_b.id,
            "user_a": user_a.id,
            "user_b": user_b.id,
            "perm_read": perm_read.id,
            "role_system": role_system.id,
            "role_custom_a": role_custom_a.id,
            "role_custom_b": role_custom_b.id,
            "membership_a": membership_a.id,
            "membership_b": membership_b.id,
            "audit_a": audit_a.id,
            "audit_b": audit_b.id,
        }

    yield ids

    cleanup_ctx = VerifiedPlatformAdminContext(
        actor_user_id=admin_user_id,
        reason=f"milestone2_test_fixture_cleanup_{suffix}",
    )
    with platform_admin_transaction(session_factory, cleanup_ctx, record_audit=False) as session:
        session.execute(
            text(
                "DELETE FROM audit.audit_logs "
                "WHERE tenant_id = ANY(:tids) OR actor_user_id = :admin_id"
            ),
            {"tids": [ids["tenant_a"], ids["tenant_b"]], "admin_id": admin_user_id},
        )
        session.execute(
            text("DELETE FROM public.user_roles WHERE tenant_id = ANY(:tids)"),
            {"tids": [ids["tenant_a"], ids["tenant_b"]]},
        )
        session.execute(
            text("DELETE FROM public.tenant_memberships WHERE tenant_id = ANY(:tids)"),
            {"tids": [ids["tenant_a"], ids["tenant_b"]]},
        )
        session.execute(
            text("DELETE FROM public.role_permissions WHERE permission_id = :pid"),
            {"pid": ids["perm_read"]},
        )
        session.execute(
            text("DELETE FROM public.roles WHERE id = ANY(:rids)"),
            {"rids": [ids["role_system"], ids["role_custom_a"], ids["role_custom_b"]]},
        )
        session.execute(
            text("DELETE FROM public.permissions WHERE id = :pid"),
            {"pid": ids["perm_read"]},
        )
        session.execute(
            text("DELETE FROM public.tenants WHERE id = ANY(:tids)"),
            {"tids": [ids["tenant_a"], ids["tenant_b"]]},
        )
        session.execute(
            text("DELETE FROM public.users WHERE id = ANY(:uids)"),
            {"uids": [ids["user_a"], ids["user_b"], admin_user_id, regular_user_id]},
        )


def _ctx_a(ids: dict[str, UUID]) -> VerifiedTenantContext:
    return VerifiedTenantContext(
        tenant_id=ids["tenant_a"],
        user_id=ids["user_a"],
        membership_id=ids["membership_a"],
    )


def _ctx_b(ids: dict[str, UUID]) -> VerifiedTenantContext:
    return VerifiedTenantContext(
        tenant_id=ids["tenant_b"],
        user_id=ids["user_b"],
        membership_id=ids["membership_b"],
    )


def test_rls_fails_closed_without_tenant_context(
    session_factory: sessionmaker[Session],
    seeded_tenants: dict[str, UUID],
) -> None:
    with session_factory() as session, session.begin():
        tenants = session.scalars(select(Tenant)).all()
        memberships = session.scalars(select(TenantMembership)).all()
        user_roles = session.scalars(select(UserRole)).all()
        audits = session.scalars(select(AuditLog)).all()
        custom_roles = session.scalars(select(Role).where(Role.tenant_id.is_not(None))).all()

    assert tenants == []
    assert memberships == []
    assert user_roles == []
    assert audits == []
    assert custom_roles == []

    # Writing without tenant context must be rejected by RLS WITH CHECK.
    with (
        pytest.raises(ProgrammingError),
        session_factory() as session,
        session.begin(),
    ):
        session.add(
            AuditLog(
                tenant_id=seeded_tenants["tenant_a"],
                action="unauthorized.write",
                resource_type="test",
            )
        )
        session.flush()


def test_cross_tenant_reads_are_blocked_across_all_rls_tables(
    session_factory: sessionmaker[Session],
    seeded_tenants: dict[str, UUID],
) -> None:
    with tenant_scoped_transaction(session_factory, _ctx_a(seeded_tenants)) as session:
        tenants = session.scalars(select(Tenant)).all()
        memberships = session.scalars(select(TenantMembership)).all()
        user_roles = session.scalars(select(UserRole)).all()
        audits = session.scalars(select(AuditLog)).all()
        visible_role_ids = set(session.scalars(select(Role.id)).all())
        visible_rp_role_ids = set(session.scalars(select(RolePermission.role_id)).all())

    assert [t.id for t in tenants] == [seeded_tenants["tenant_a"]]
    assert [m.id for m in memberships] == [seeded_tenants["membership_a"]]
    assert all(r.tenant_id == seeded_tenants["tenant_a"] for r in user_roles)
    assert [a.id for a in audits] == [seeded_tenants["audit_a"]]

    # Tenant A can see global system roles + its own custom role, NEVER Tenant B's custom role.
    assert seeded_tenants["role_system"] in visible_role_ids
    assert seeded_tenants["role_custom_a"] in visible_role_ids
    assert seeded_tenants["role_custom_b"] not in visible_role_ids

    assert seeded_tenants["role_system"] in visible_rp_role_ids
    assert seeded_tenants["role_custom_a"] in visible_rp_role_ids
    assert seeded_tenants["role_custom_b"] not in visible_rp_role_ids


def test_cross_tenant_writes_updates_and_deletes_are_blocked(
    session_factory: sessionmaker[Session],
    seeded_tenants: dict[str, UUID],
) -> None:
    # Tenant A cannot insert an audit log owned by Tenant B.
    with (
        pytest.raises(ProgrammingError),
        tenant_scoped_transaction(session_factory, _ctx_a(seeded_tenants)) as session,
    ):
        session.add(
            AuditLog(
                tenant_id=seeded_tenants["tenant_b"],
                action="cross_tenant.attempt",
                resource_type="tenant",
            )
        )
        session.flush()

    # Tenant A cannot update or delete Tenant B's membership, tenant row, or custom role.
    with tenant_scoped_transaction(session_factory, _ctx_a(seeded_tenants)) as session:
        updated_memberships = session.execute(
            text(
                "UPDATE public.tenant_memberships SET status = 'REVOKED' "
                "WHERE id = :mid RETURNING id"
            ),
            {"mid": seeded_tenants["membership_b"]},
        ).scalars().all()
        deleted_memberships = session.execute(
            text("DELETE FROM public.tenant_memberships WHERE id = :mid RETURNING id"),
            {"mid": seeded_tenants["membership_b"]},
        ).scalars().all()
        updated_tenants = session.execute(
            text("UPDATE public.tenants SET status = 'SUSPENDED' WHERE id = :tid RETURNING id"),
            {"tid": seeded_tenants["tenant_b"]},
        ).scalars().all()
        deleted_system_roles = session.execute(
            text("DELETE FROM public.roles WHERE id = :rid RETURNING id"),
            {"rid": seeded_tenants["role_system"]},
        ).scalars().all()
        deleted_system_rp = session.execute(
            text("DELETE FROM public.role_permissions WHERE role_id = :rid RETURNING role_id"),
            {"rid": seeded_tenants["role_system"]},
        ).scalars().all()

    assert updated_memberships == []
    assert deleted_memberships == []
    assert updated_tenants == []
    assert deleted_system_roles == []
    assert deleted_system_rp == []


def test_audit_logs_are_immutable_for_tenants_and_cannot_be_updated_by_admins(
    session_factory: sessionmaker[Session],
    seeded_tenants: dict[str, UUID],
) -> None:
    # Tenant A cannot UPDATE or DELETE even its OWN audit log.
    with tenant_scoped_transaction(session_factory, _ctx_a(seeded_tenants)) as session:
        updated = session.execute(
            text("UPDATE audit.audit_logs SET action = 'tampered' WHERE id = :aid RETURNING id"),
            {"aid": seeded_tenants["audit_a"]},
        ).scalars().all()
        deleted = session.execute(
            text("DELETE FROM audit.audit_logs WHERE id = :aid RETURNING id"),
            {"aid": seeded_tenants["audit_a"]},
        ).scalars().all()

    assert updated == []
    assert deleted == []

    # Even platform admin cannot UPDATE an existing audit log (no UPDATE policy exists).
    admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=seeded_tenants["admin_user"],
        reason="verify_audit_immutability",
    )
    with platform_admin_transaction(session_factory, admin_ctx, record_audit=False) as session:
        admin_updated = session.execute(
            text("UPDATE audit.audit_logs SET action = 'tampered' WHERE id = :aid RETURNING id"),
            {"aid": seeded_tenants["audit_a"]},
        ).scalars().all()
    assert admin_updated == []


def test_global_role_code_uniqueness_and_scope_check(
    session_factory: sessionmaker[Session],
    seeded_tenants: dict[str, UUID],
) -> None:
    admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=seeded_tenants["admin_user"],
        reason="verify_global_role_constraints",
    )
    # Duplicate global system role code (tenant_id IS NULL) must fail with IntegrityError.
    with (
        pytest.raises(IntegrityError),
        platform_admin_transaction(session_factory, admin_ctx, record_audit=False) as session,
    ):
        existing_code = session.scalar(
            select(Role.code).where(Role.id == seeded_tenants["role_system"])
        )
        assert existing_code is not None
        session.add(
            Role(tenant_id=None, code=existing_code, name="Duplicate System Role", is_system=True)
        )
        session.flush()

    # Invalid system flag + non-null tenant_id must fail CHECK constraint.
    with (
        pytest.raises(IntegrityError),
        platform_admin_transaction(session_factory, admin_ctx, record_audit=False) as session,
    ):
        session.add(
            Role(
                tenant_id=seeded_tenants["tenant_a"],
                code="invalid_system_role",
                name="Invalid",
                is_system=True,
            )
        )
        session.flush()


def test_composite_fk_prevents_cross_tenant_user_role(
    session_factory: sessionmaker[Session],
    seeded_tenants: dict[str, UUID],
) -> None:
    admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=seeded_tenants["admin_user"],
        reason="verify_composite_fk_constraint",
    )
    with (
        pytest.raises(IntegrityError),
        platform_admin_transaction(session_factory, admin_ctx, record_audit=False) as session,
    ):
        session.add(
            UserRole(
                tenant_id=seeded_tenants["tenant_a"],
                membership_id=seeded_tenants["membership_b"],
                role_id=seeded_tenants["role_system"],
            )
        )
        session.flush()


def test_pooled_connection_does_not_leak_after_commit_or_rollback(
    session_factory: sessionmaker[Session],
    seeded_tenants: dict[str, UUID],
) -> None:
    # 1. Commit under Tenant A
    with tenant_scoped_transaction(session_factory, _ctx_a(seeded_tenants)) as session:
        pid_1 = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
        setting_1 = session.execute(
            text("SELECT current_setting(:key, true)"),
            {"key": TENANT_SETTING_KEY},
        ).scalar_one()
        assert setting_1 == str(seeded_tenants["tenant_a"])

    # 2. Reuse same pooled connection without context -> must be clean & empty
    with session_factory() as session, session.begin():
        pid_2 = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
        setting_2 = session.execute(
            text("SELECT current_setting(:key, true)"),
            {"key": TENANT_SETTING_KEY},
        ).scalar_one()
        admin_setting_2 = session.execute(
            text("SELECT current_setting(:key, true)"),
            {"key": PLATFORM_ADMIN_SETTING_KEY},
        ).scalar_one()
        memberships_after = session.scalars(select(TenantMembership)).all()

    assert pid_2 == pid_1
    assert setting_2 in (None, "")
    assert admin_setting_2 in (None, "", "false")
    assert memberships_after == []

    # 3. Force a ROLLBACK inside Tenant A transaction
    with (
        pytest.raises(RuntimeError, match="forced_rollback"),
        tenant_scoped_transaction(session_factory, _ctx_a(seeded_tenants)) as session,
    ):
        pid_3 = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
        assert pid_3 == pid_1
        raise RuntimeError("forced_rollback")

    # 4. Reuse same pooled connection after rollback -> must be clean & empty
    with session_factory() as session, session.begin():
        pid_4 = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
        setting_4 = session.execute(
            text("SELECT current_setting(:key, true)"),
            {"key": TENANT_SETTING_KEY},
        ).scalar_one()
        assert pid_4 == pid_1
        assert setting_4 in (None, "")
        assert session.scalars(select(TenantMembership)).all() == []

    # 5. Switch to Tenant B on the same pooled connection -> sees only Tenant B
    with tenant_scoped_transaction(session_factory, _ctx_b(seeded_tenants)) as session:
        pid_5 = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
        memberships_b = session.scalars(select(TenantMembership)).all()

    assert pid_5 == pid_1
    assert [m.id for m in memberships_b] == [seeded_tenants["membership_b"]]


def test_platform_admin_context_verifies_actor_requires_reason_and_audits(
    session_factory: sessionmaker[Session],
    seeded_tenants: dict[str, UUID],
) -> None:
    # Empty reason is rejected at context construction time.
    with pytest.raises(ValueError, match="reason"):
        VerifiedPlatformAdminContext(actor_user_id=seeded_tenants["admin_user"], reason="   ")

    # Non-platform-admin user is denied before enabling platform_admin_mode.
    non_admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=seeded_tenants["regular_user"],
        reason="unauthorized_escalation_attempt",
    )
    with (
        pytest.raises(PermissionError, match="not an active platform admin"),
        platform_admin_transaction(session_factory, non_admin_ctx),
    ):
        pass

    # Verified platform admin transaction persists a durable audit log with explicit reason.
    audit_reason = "audited_platform_review_check"
    admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=seeded_tenants["admin_user"],
        reason=audit_reason,
        request_id="req-audit-check",
    )
    with platform_admin_transaction(session_factory, admin_ctx) as session:
        recorded = session.scalar(
            select(AuditLog).where(
                AuditLog.action == "platform_admin.context_opened",
                AuditLog.actor_user_id == seeded_tenants["admin_user"],
                AuditLog.request_id == "req-audit-check",
            )
        )
        assert recorded is not None
        assert recorded.tenant_id is None
        assert recorded.metadata_json == {"reason": audit_reason}
