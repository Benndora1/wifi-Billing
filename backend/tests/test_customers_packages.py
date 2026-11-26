from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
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


@pytest.fixture(scope="module")
def m5_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=2, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for Milestone 5 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m5_session_factory(m5_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m5_engine)


@pytest.fixture()
def m5_client(m5_session_factory: sessionmaker[Session]) -> TestClient:
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M5 Test API",
        app_env="test",
        database_url=base.database_url,
        redis_url="redis://127.0.0.1:1/0",
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        cookie_secure=False,
        auth_expose_dev_tokens=True,
    )
    app = create_app(settings)
    throttler = LoginThrottler(settings)
    app.dependency_overrides[get_db_session_factory] = lambda: m5_session_factory
    app.dependency_overrides[get_login_throttler] = lambda: throttler
    return TestClient(app)


@pytest.fixture()
def two_onboarded_isps(
    m5_client: TestClient,
    m5_session_factory: sessionmaker[Session],
) -> Iterator[dict[str, object]]:
    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m5-admin-{suffix}@example.com"
    owner_a_email = f"m5-owner-a-{suffix}@example.com"
    owner_b_email = f"m5-owner-b-{suffix}@example.com"
    plan_code = f"m5-plan-{suffix}"

    with m5_session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M5 Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        session.add(admin)
        session.flush()
        admin_id = admin.id

    admin_tok = m5_client.post(
        "/api/v1/auth/token", json={"email": admin_email, "password": password}
    ).json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    assert (
        m5_client.post(
            "/api/v1/platform/saas-plans",
            headers=admin_hdr,
            json={
                "code": plan_code,
                "name": "M5 Plan",
                "monthly_price": "3000.00",
                "currency_code": "KES",
            },
        ).status_code
        == 201
    )

    resp_a = m5_client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": f"M5 ISP A {suffix}",
            "slug": f"m5-isp-a-{suffix}",
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_a_email,
            "owner_full_name": "Owner A",
            "owner_password": password,
        },
    )
    assert resp_a.status_code == 201
    tenant_a_id = UUID(resp_a.json()["tenant"]["id"])

    resp_b = m5_client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": f"M5 ISP B {suffix}",
            "slug": f"m5-isp-b-{suffix}",
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_b_email,
            "owner_full_name": "Owner B",
            "owner_password": password,
        },
    )
    assert resp_b.status_code == 201
    tenant_b_id = UUID(resp_b.json()["tenant"]["id"])

    login_a = m5_client.post(
        "/api/v1/auth/token", json={"email": owner_a_email, "password": password}
    ).json()
    login_b = m5_client.post(
        "/api/v1/auth/token", json={"email": owner_b_email, "password": password}
    ).json()

    yield {
        "suffix": suffix,
        "admin_id": admin_id,
        "tenant_a": tenant_a_id,
        "tenant_b": tenant_b_id,
        "user_a": UUID(login_a["user"]["id"]),
        "hdr_a": {"Authorization": f"Bearer {login_a['access_token']}"},
        "hdr_b": {"Authorization": f"Bearer {login_b['access_token']}"},
    }

    cleanup_ctx = VerifiedPlatformAdminContext(
        actor_user_id=admin_id,
        reason=f"m5_cleanup_{suffix}",
    )
    with platform_admin_transaction(m5_session_factory, cleanup_ctx, record_audit=False) as session:
        tids = [tenant_a_id, tenant_b_id]
        uids = list(
            session.scalars(
                select(User.id).where(User.email.in_([admin_email, owner_a_email, owner_b_email]))
            ).all()
        )
        session.execute(
            text(
                "DELETE FROM audit.audit_logs "
                "WHERE tenant_id = ANY(:tids) OR actor_user_id = ANY(:uids)"
            ),
            {"tids": tids, "uids": uids},
        )
        for stmt in [
            "DELETE FROM public.package_snapshots WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.internet_packages WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.bandwidth_profiles WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.network_accounts WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.customer_contacts WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.customers WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.network_sites WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_domains WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_settings WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_subscriptions WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.user_roles WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_memberships WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenants WHERE id = ANY(:tids)",
        ]:
            session.execute(text(stmt), {"tids": tids})
        session.execute(text("DELETE FROM public.saas_plans WHERE code = :c"), {"c": plan_code})
        session.execute(text("DELETE FROM public.users WHERE id = ANY(:uids)"), {"uids": uids})


def test_customers_multi_accounts_sites_and_tenant_isolation(
    m5_client: TestClient,
    two_onboarded_isps: dict[str, object],
) -> None:
    suffix = str(two_onboarded_isps["suffix"])
    hdr_a = two_onboarded_isps["hdr_a"]
    hdr_b = two_onboarded_isps["hdr_b"]
    assert isinstance(hdr_a, dict) and isinstance(hdr_b, dict)

    # 1. Tenant A creates a network site
    site_res = m5_client.post(
        "/api/v1/network-sites",
        headers=hdr_a,
        json={"name": "Westlands POP", "code": f"westlands-{suffix}", "timezone": "Africa/Nairobi"},
    )
    assert site_res.status_code == 201
    site_id = site_res.json()["id"]

    # 2. Tenant A creates a customer with multiple contacts and multiple network accounts
    cust_res = m5_client.post(
        "/api/v1/customers",
        headers=hdr_a,
        json={
            "full_name": "Jane Wanjiku",
            "primary_phone_e164": "+254712345678",
            "email": f"jane-{suffix}@example.com",
            "customer_type": "REGISTERED",
        },
    )
    assert cust_res.status_code == 201
    cust_id = cust_res.json()["id"]

    assert (
        m5_client.post(
            f"/api/v1/customers/{cust_id}/contacts",
            headers=hdr_a,
            json={"contact_type": "WHATSAPP", "value": "+254712345678", "is_primary": True},
        ).status_code
        == 201
    )

    acc1 = m5_client.post(
        f"/api/v1/customers/{cust_id}/network-accounts",
        headers=hdr_a,
        json={"account_type": "HOTSPOT", "username": f"hs_jane_{suffix}", "site_id": site_id},
    )
    acc2 = m5_client.post(
        f"/api/v1/customers/{cust_id}/network-accounts",
        headers=hdr_a,
        json={"account_type": "PPPOE", "username": f"pppoe_jane_{suffix}", "site_id": site_id},
    )
    assert acc1.status_code == 201
    assert acc2.status_code == 201

    accounts = m5_client.get(
        f"/api/v1/customers/{cust_id}/network-accounts", headers=hdr_a
    ).json()
    assert len(accounts) == 2

    # 3. Tenant B cannot see Tenant A's sites, customers, contacts, or network accounts
    assert m5_client.get("/api/v1/network-sites", headers=hdr_b).json() == []
    assert m5_client.get("/api/v1/customers", headers=hdr_b).json() == []
    assert (
        m5_client.post(
            f"/api/v1/customers/{cust_id}/network-accounts",
            headers=hdr_b,
            json={"account_type": "HOTSPOT", "username": f"cross_{suffix}"},
        ).status_code
        == 404
    )

    # Tenant B cannot attach its own customer's network account to Tenant A's site
    cust_b_id = m5_client.post(
        "/api/v1/customers",
        headers=hdr_b,
        json={"full_name": "Tenant B Customer"},
    ).json()["id"]
    cross_site_acc = m5_client.post(
        f"/api/v1/customers/{cust_b_id}/network-accounts",
        headers=hdr_b,
        json={"account_type": "HOTSPOT", "username": f"b_cross_{suffix}", "site_id": site_id},
    )
    assert cross_site_acc.status_code == 404


def test_package_business_rules_versioning_and_immutable_snapshots(
    m5_client: TestClient,
    m5_session_factory: sessionmaker[Session],
    two_onboarded_isps: dict[str, object],
) -> None:
    suffix = str(two_onboarded_isps["suffix"])
    hdr_a = two_onboarded_isps["hdr_a"]
    hdr_b = two_onboarded_isps["hdr_b"]
    tenant_a_id = two_onboarded_isps["tenant_a"]
    user_a_id = two_onboarded_isps["user_a"]
    admin_id = two_onboarded_isps["admin_id"]
    assert isinstance(hdr_a, dict) and isinstance(hdr_b, dict)
    assert isinstance(tenant_a_id, UUID) and isinstance(user_a_id, UUID)
    assert isinstance(admin_id, UUID)

    # 1. Invalid burst < base bandwidth is rejected (422)
    bad_bw = m5_client.post(
        "/api/v1/bandwidth-profiles",
        headers=hdr_a,
        json={
            "name": "Bad Burst",
            "code": f"bad-bw-{suffix}",
            "download_kbps": 10000,
            "upload_kbps": 5000,
            "burst_download_kbps": 5000,
        },
    )
    assert bad_bw.status_code == 422

    # 2. Valid bandwidth profile
    bw_res = m5_client.post(
        "/api/v1/bandwidth-profiles",
        headers=hdr_a,
        json={
            "name": "10Mbps Home",
            "code": f"10m-{suffix}",
            "download_kbps": 10000,
            "upload_kbps": 5000,
            "burst_download_kbps": 12000,
            "priority": 4,
        },
    )
    assert bw_res.status_code == 201
    bw_id = bw_res.json()["id"]

    # Tenant B cannot reference Tenant A's bandwidth profile
    assert (
        m5_client.post(
            "/api/v1/internet-packages",
            headers=hdr_b,
            json={
                "bandwidth_profile_id": bw_id,
                "name": "Stolen Profile Pkg",
                "code": f"stolen-{suffix}",
                "package_type": "TIME_BASED",
                "price": "100.00",
                "validity_minutes": 60,
            },
        ).status_code
        == 404
    )

    # 3. Unlimited package without fair_usage_policy is rejected (422)
    assert (
        m5_client.post(
            "/api/v1/internet-packages",
            headers=hdr_a,
            json={
                "bandwidth_profile_id": bw_id,
                "name": "No FUP Unlimited",
                "code": f"nofup-{suffix}",
                "package_type": "UNLIMITED",
                "price": "2500.00",
                "is_unlimited": True,
            },
        ).status_code
        == 422
    )

    # DATA_BASED without data_allowance_mb is rejected (422)
    assert (
        m5_client.post(
            "/api/v1/internet-packages",
            headers=hdr_a,
            json={
                "bandwidth_profile_id": bw_id,
                "name": "No Allowance",
                "code": f"nodata-{suffix}",
                "package_type": "DATA_BASED",
                "price": "200.00",
            },
        ).status_code
        == 422
    )

    # 4. Create valid TIME_BASED package (v1, price=500.00, 10Mbps)
    pkg_res = m5_client.post(
        "/api/v1/internet-packages",
        headers=hdr_a,
        json={
            "bandwidth_profile_id": bw_id,
            "name": "Weekly 10Mbps",
            "code": f"weekly-10m-{suffix}",
            "package_type": "TIME_BASED",
            "price": "500.00",
            "currency_code": "KES",
            "validity_minutes": 10080,
            "validity_start_policy": "FIRST_AUTHENTICATION",
            "concurrent_session_limit": 2,
        },
    )
    assert pkg_res.status_code == 201
    pkg_id = pkg_res.json()["id"]
    assert pkg_res.json()["version"] == 1

    # 5. Snapshot #1 at v1
    snap1 = m5_client.post(f"/api/v1/internet-packages/{pkg_id}/snapshots", headers=hdr_a)
    assert snap1.status_code == 201
    snap1_id = snap1.json()["id"]
    assert snap1.json()["package_version"] == 1
    assert snap1.json()["price"] == "500.00"
    assert snap1.json()["download_kbps"] == 10000

    # Tenant B cannot read Tenant A's snapshot
    assert (
        m5_client.get(f"/api/v1/internet-packages/snapshots/{snap1_id}", headers=hdr_b).status_code
        == 404
    )

    # 6. Update package price (500 -> 750, version 1 -> 2) AND bandwidth profile (10Mbps -> 20Mbps)
    upd_pkg = m5_client.patch(
        f"/api/v1/internet-packages/{pkg_id}",
        headers=hdr_a,
        json={"price": "750.00"},
    )
    assert upd_pkg.status_code == 200
    assert upd_pkg.json()["version"] == 2
    assert upd_pkg.json()["price"] == "750.00"

    assert (
        m5_client.patch(
            f"/api/v1/bandwidth-profiles/{bw_id}",
            headers=hdr_a,
            json={"download_kbps": 20000, "burst_download_kbps": 25000},
        ).status_code
        == 200
    )

    # 7. Verify Snapshot #1 is COMPLETELY UNCHANGED!
    snap1_again = m5_client.get(
        f"/api/v1/internet-packages/snapshots/{snap1_id}", headers=hdr_a
    ).json()
    assert snap1_again["package_version"] == 1
    assert snap1_again["price"] == "500.00"
    assert snap1_again["download_kbps"] == 10000

    # 8. Snapshot #2 reflects v2 + new 20Mbps speed
    snap2 = m5_client.post(f"/api/v1/internet-packages/{pkg_id}/snapshots", headers=hdr_a).json()
    assert snap2["package_version"] == 2
    assert snap2["price"] == "750.00"
    assert snap2["download_kbps"] == 20000

    # 9. Verify DB-level append-only immutability on package_snapshots under tenant RLS
    admin_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="m5_rls_verify")
    with platform_admin_transaction(
        m5_session_factory, admin_ctx, record_audit=False
    ) as session:
        mem_a_id = session.scalar(
            select(TenantMembership.id).where(
                TenantMembership.tenant_id == tenant_a_id,
                TenantMembership.user_id == user_a_id,
            )
        )
        assert mem_a_id is not None

    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id, user_id=user_a_id, membership_id=mem_a_id
    )
    with tenant_scoped_transaction(m5_session_factory, ctx_a) as session:
        tampered = session.execute(
            text("UPDATE public.package_snapshots SET price = 1.00 WHERE id = :sid RETURNING id"),
            {"sid": UUID(snap1_id)},
        ).scalars().all()
        deleted = session.execute(
            text("DELETE FROM public.package_snapshots WHERE id = :sid RETURNING id"),
            {"sid": UUID(snap1_id)},
        ).scalars().all()
        assert tampered == []
        assert deleted == []

    # 10. Verify durable audit trail for package lifecycle
    with platform_admin_transaction(
        m5_session_factory, admin_ctx, record_audit=False
    ) as session:
        actions = set(
            session.scalars(select(AuditLog.action).where(AuditLog.tenant_id == tenant_a_id)).all()
        )
        assert "bandwidth_profile.created" in actions
        assert "internet_package.created" in actions
        assert "internet_package.updated" in actions
        assert "package_snapshot.created" in actions
