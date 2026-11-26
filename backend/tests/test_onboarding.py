from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.auth import get_login_throttler
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.main import create_app
from app.modules.audit.models import AuditLog
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import TenantMembership, User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.tenants.models import TenantSettings, TenantSubscription


@pytest.fixture(scope="module")
def onboarding_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=2, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for Milestone 4 onboarding tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def onboarding_session_factory(onboarding_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(onboarding_engine)


@pytest.fixture()
def onboarding_client(
    onboarding_session_factory: sessionmaker[Session],
) -> TestClient:
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow Onboarding Test API",
        app_env="test",
        database_url=base.database_url,
        redis_url="redis://127.0.0.1:1/0",
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        cookie_secure=False,
        auth_expose_dev_tokens=True,
    )
    app = create_app(settings)
    throttler = LoginThrottler(settings)
    app.dependency_overrides[get_db_session_factory] = lambda: onboarding_session_factory
    app.dependency_overrides[get_login_throttler] = lambda: throttler
    return TestClient(app)


@pytest.fixture()
def platform_admin_fixture(
    onboarding_session_factory: sessionmaker[Session],
) -> Iterator[dict[str, object]]:
    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m4-admin-{suffix}@example.com"
    created_tenant_ids: list[UUID] = []
    created_plan_codes: list[str] = []
    created_emails: list[str] = [admin_email]

    with onboarding_session_factory() as session, session.begin():
        admin_user = User(
            email=admin_email,
            full_name="M4 Platform Super Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        session.add(admin_user)
        session.flush()
        admin_id = admin_user.id

    yield {
        "suffix": suffix,
        "password": password,
        "admin_id": admin_id,
        "admin_email": admin_email,
        "tenant_ids": created_tenant_ids,
        "plan_codes": created_plan_codes,
        "emails": created_emails,
    }

    cleanup_ctx = VerifiedPlatformAdminContext(
        actor_user_id=admin_id,
        reason=f"m4_test_cleanup_{suffix}",
    )
    with platform_admin_transaction(
        onboarding_session_factory, cleanup_ctx, record_audit=False
    ) as session:
        all_user_ids = list(
            session.scalars(select(User.id).where(User.email.in_(created_emails))).all()
        )
        session.execute(
            text(
                "DELETE FROM audit.audit_logs "
                "WHERE tenant_id = ANY(:tids) OR actor_user_id = ANY(:uids)"
            ),
            {"tids": created_tenant_ids, "uids": all_user_ids},
        )
        if created_tenant_ids:
            session.execute(
                text("DELETE FROM public.tenant_domains WHERE tenant_id = ANY(:tids)"),
                {"tids": created_tenant_ids},
            )
            session.execute(
                text("DELETE FROM public.tenant_settings WHERE tenant_id = ANY(:tids)"),
                {"tids": created_tenant_ids},
            )
            session.execute(
                text("DELETE FROM public.tenant_subscriptions WHERE tenant_id = ANY(:tids)"),
                {"tids": created_tenant_ids},
            )
            session.execute(
                text("DELETE FROM public.user_roles WHERE tenant_id = ANY(:tids)"),
                {"tids": created_tenant_ids},
            )
            session.execute(
                text("DELETE FROM public.tenant_memberships WHERE tenant_id = ANY(:tids)"),
                {"tids": created_tenant_ids},
            )
            session.execute(
                text("DELETE FROM public.tenants WHERE id = ANY(:tids)"),
                {"tids": created_tenant_ids},
            )
        if created_plan_codes:
            session.execute(
                text("DELETE FROM public.saas_plans WHERE code = ANY(:codes)"),
                {"codes": created_plan_codes},
            )
        session.execute(
            text("DELETE FROM public.users WHERE id = ANY(:uids)"),
            {"uids": all_user_ids},
        )


def test_platform_onboarding_settings_rls_and_suspension_enforcement(
    onboarding_client: TestClient,
    onboarding_session_factory: sessionmaker[Session],
    platform_admin_fixture: dict[str, object],
) -> None:
    suffix = str(platform_admin_fixture["suffix"])
    password = str(platform_admin_fixture["password"])
    tenant_ids = platform_admin_fixture["tenant_ids"]
    plan_codes = platform_admin_fixture["plan_codes"]
    emails = platform_admin_fixture["emails"]
    assert isinstance(tenant_ids, list)
    assert isinstance(plan_codes, list)
    assert isinstance(emails, list)

    # 1. Login as platform admin
    admin_login = onboarding_client.post(
        "/api/v1/auth/token",
        json={"email": platform_admin_fixture["admin_email"], "password": password},
    )
    assert admin_login.status_code == 200
    admin_hdr = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

    # 2. Create SaaS plan
    plan_code = f"starter-{suffix}"
    plan_codes.append(plan_code)
    plan_res = onboarding_client.post(
        "/api/v1/platform/saas-plans",
        headers=admin_hdr,
        json={
            "code": plan_code,
            "name": "Starter ISP",
            "monthly_price": "2500.00",
            "currency_code": "KES",
            "max_routers": 5,
            "max_sites": 2,
            "max_active_subscribers": 500,
        },
    )
    assert plan_res.status_code == 201
    assert plan_res.json()["monthly_price"] == "2500.00"

    # 3. Onboard Tenant A and Tenant B
    owner_a_email = f"owner-a-{suffix}@example.com"
    owner_b_email = f"owner-b-{suffix}@example.com"
    emails.extend([owner_a_email, owner_b_email])

    onboard_a = onboarding_client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": f"Nairobi Net {suffix}",
            "slug": f"nairobi-net-{suffix}",
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_a_email,
            "owner_full_name": "Nairobi Owner",
            "owner_password": password,
        },
    )
    assert onboard_a.status_code == 201
    tenant_a_id = UUID(onboard_a.json()["tenant"]["id"])
    tenant_ids.append(tenant_a_id)

    onboard_b = onboarding_client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": f"Mombasa Net {suffix}",
            "slug": f"mombasa-net-{suffix}",
            "saas_plan_code": plan_code,
            "subscription_status": "TRIAL",
            "owner_email": owner_b_email,
            "owner_full_name": "Mombasa Owner",
            "owner_password": password,
        },
    )
    assert onboard_b.status_code == 201
    tenant_b_id = UUID(onboard_b.json()["tenant"]["id"])
    tenant_ids.append(tenant_b_id)

    # 4. ISP Owner A logs in, cannot call platform admin endpoints, CAN access own /tenants/me
    owner_a_login = onboarding_client.post(
        "/api/v1/auth/token",
        json={"email": owner_a_email, "password": password},
    )
    assert owner_a_login.status_code == 200
    owner_a_hdr = {"Authorization": f"Bearer {owner_a_login.json()['access_token']}"}
    owner_a_user_id = UUID(owner_a_login.json()["user"]["id"])

    assert onboarding_client.get("/api/v1/platform/tenants", headers=owner_a_hdr).status_code == 403

    me_res = onboarding_client.get("/api/v1/tenants/me", headers=owner_a_hdr)
    assert me_res.status_code == 200
    assert me_res.json()["tenant"]["id"] == str(tenant_a_id)
    assert me_res.json()["subscription"]["plan_code"] == plan_code

    # 5. ISP Owner A updates own business settings
    patch_res = onboarding_client.patch(
        "/api/v1/tenants/me/settings",
        headers=owner_a_hdr,
        json={"brand_name": "Nairobi Fiber", "primary_color": "#0EA5E9"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["brand_name"] == "Nairobi Fiber"

    # 6. Verify RLS directly: Tenant A transaction sees ONLY Tenant A settings & subscriptions,
    #    and cannot mutate tenant_subscriptions directly!
    admin_id = platform_admin_fixture["admin_id"]
    assert isinstance(admin_id, UUID)
    admin_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="get_mem_a")
    with platform_admin_transaction(
        onboarding_session_factory, admin_ctx, record_audit=False
    ) as session:
        mem_a_id = session.scalar(
            select(TenantMembership.id).where(
                TenantMembership.tenant_id == tenant_a_id,
                TenantMembership.user_id == owner_a_user_id,
            )
        )
        assert mem_a_id is not None

    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id,
        user_id=owner_a_user_id,
        membership_id=mem_a_id,
    )
    with tenant_scoped_transaction(onboarding_session_factory, ctx_a) as session:
        visible_settings = session.scalars(select(TenantSettings)).all()
        visible_subs = session.scalars(select(TenantSubscription)).all()
        assert [s.tenant_id for s in visible_settings] == [tenant_a_id]
        assert [s.tenant_id for s in visible_subs] == [tenant_a_id]

    # Tenant session cannot directly INSERT into tenant_subscriptions (admin-write-only RLS)
    with (
        pytest.raises(ProgrammingError),
        tenant_scoped_transaction(onboarding_session_factory, ctx_a) as session,
    ):
        session.add(
            TenantSubscription(
                tenant_id=tenant_a_id,
                saas_plan_id=UUID(plan_res.json()["id"]),
                status="ACTIVE",
            )
        )
        session.flush()

    # 7. Suspending Tenant A's SaaS subscription immediately blocks /tenants/me with 403!
    sub_suspend = onboarding_client.put(
        f"/api/v1/platform/tenants/{tenant_a_id}/subscription",
        headers=admin_hdr,
        json={
            "saas_plan_code": plan_code,
            "status": "SUSPENDED",
            "reason": "overdue_saas_invoice",
        },
    )
    assert sub_suspend.status_code == 200
    blocked_sub = onboarding_client.get("/api/v1/tenants/me", headers=owner_a_hdr)
    assert blocked_sub.status_code == 403
    assert blocked_sub.json()["detail"]["code"] == "TENANT_SUBSCRIPTION_INACTIVE"

    # Reactivate subscription -> access restored
    assert (
        onboarding_client.put(
            f"/api/v1/platform/tenants/{tenant_a_id}/subscription",
            headers=admin_hdr,
            json={"saas_plan_code": plan_code, "status": "ACTIVE", "reason": "payment_received"},
        ).status_code
        == 200
    )
    assert onboarding_client.get("/api/v1/tenants/me", headers=owner_a_hdr).status_code == 200

    # 8. Suspending Tenant A status immediately blocks /tenants/me with 403!
    status_suspend = onboarding_client.patch(
        f"/api/v1/platform/tenants/{tenant_a_id}/status",
        headers=admin_hdr,
        json={"status": "SUSPENDED", "reason": "compliance_hold"},
    )
    assert status_suspend.status_code == 200
    assert onboarding_client.get("/api/v1/tenants/me", headers=owner_a_hdr).status_code == 403

    # 9. Verify durable audit logs were recorded for onboarding and settings update
    with platform_admin_transaction(
        onboarding_session_factory,
        VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="verify_m4_audits"),
        record_audit=False,
    ) as session:
        actions = set(
            session.scalars(
                select(AuditLog.action).where(AuditLog.tenant_id == tenant_a_id)
            ).all()
        )
        assert "platform.tenant_onboarded" in actions
        assert "tenant.settings_updated" in actions
        assert "platform.tenant_subscription_updated" in actions
        assert "platform.tenant_status_updated" in actions
