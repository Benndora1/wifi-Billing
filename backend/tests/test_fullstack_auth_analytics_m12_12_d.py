"""Milestone 12.12-D2: Authenticated full-stack verification across the browser/backend boundary.

Exercises the real FastAPI ASGI application, real PostgreSQL with RLS enforcement, and real Redis
using browser cookie + double-submit CSRF authentication (matching `frontend/apps/isp-dashboard`).

Verified areas:
  1. Login and authenticated session establishment (no raw tokens in JSON body).
  2. HttpOnly access/refresh cookie behavior and non-HttpOnly CSRF cookie.
  3. CSRF protection on protected mutations (switch-tenant, refresh, logout).
  4. Authenticated executive dashboard (/api/v1/ops/*) and BI analytics (/analytics/overview).
  5. Tenant switching and strict isolation of tenant data (plus unauthorized tenant denial).
  6. Session refresh rotation and replay-detection revocation.
  7. Permission-restricted access (payments.read vs ops.read vs no-permission member).
  8. Logout and subsequent access denial.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TypedDict
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text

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
from app.modules.customers.models import Customer
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import Role, TenantMembership, User, UserRole
from app.modules.identity.security import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    REFRESH_COOKIE_NAME,
    hash_password,
)
from app.modules.identity.throttling import LoginThrottler
from app.modules.payments.models import Payment, PaymentGatewayAccount, PaymentIntent


class FullstackEnv(TypedDict):
    app: FastAPI
    password: str
    owner_email: str
    accountant_email: str
    restricted_email: str
    tenant_a_id: UUID
    tenant_b_id: UUID
    tenant_c_id: UUID


@pytest.fixture(scope="module")
def fullstack_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=2, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M12.12-D2 full-stack tests: {exc}")
    yield engine
    engine.dispose()


def _extract_set_cookie_map(set_cookie_headers: list[str]) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for header in set_cookie_headers:
        name = header.split("=", 1)[0].strip()
        parsed[name] = header
    return parsed


@pytest.fixture()
def fullstack_env(fullstack_engine: Engine) -> Iterator[FullstackEnv]:
    """Provision three tenants (A, B, C) and three users for real cookie/CSRF/RLS testing.

    - multi_owner: isp_owner in Tenant A and Tenant B (NOT in Tenant C).
    - accountant_user: accountant role in Tenant A (has payments.read, lacks ops.read).
    - restricted_user: active membership in Tenant A with no roles (lacks ops.read & payments.read).
    """
    session_factory = create_session_factory(fullstack_engine)
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M12.12-D2 Full-Stack Verification",
        app_env="test",
        database_url=base.database_url,
        redis_url=base.redis_url,
        login_max_attempts_per_window=100,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        cookie_secure=False,
        auth_expose_dev_tokens=True,
    )
    app = create_app(settings)
    throttler = LoginThrottler(settings)
    app.dependency_overrides[get_db_session_factory] = lambda: session_factory
    app.dependency_overrides[get_login_throttler] = lambda: throttler

    setup_client = TestClient(app)

    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"d2-admin-{suffix}@example.com"
    owner_email = f"d2-owner-{suffix}@example.com"
    owner_b_email = f"d2-owner-b-{suffix}@example.com"
    owner_c_email = f"d2-owner-c-{suffix}@example.com"
    accountant_email = f"d2-acct-{suffix}@example.com"
    restricted_email = f"d2-rest-{suffix}@example.com"
    plan_code = f"d2-plan-{suffix}"

    with session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="D2 Platform Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        accountant_user = User(
            email=accountant_email,
            full_name="D2 Accountant",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=False,
        )
        restricted_user = User(
            email=restricted_email,
            full_name="D2 Restricted Member",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=False,
        )
        session.add_all([admin, accountant_user, restricted_user])
        session.flush()
        admin_id = admin.id
        accountant_user_id = accountant_user.id
        restricted_user_id = restricted_user.id

    admin_tok = setup_client.post(
        "/api/v1/auth/token", json={"email": admin_email, "password": password}
    ).json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    plan_id = UUID(
        setup_client.post(
            "/api/v1/platform/saas-plans",
            headers=admin_hdr,
            json={
                "code": plan_code,
                "name": "D2 Verification Plan",
                "monthly_price": "5000.00",
                "currency_code": "KES",
            },
        ).json()["id"]
    )

    def _create_tenant(name: str, slug: str, t_owner_email: str, currency: str) -> UUID:
        resp = setup_client.post(
            "/api/v1/platform/tenants",
            headers=admin_hdr,
            json={
                "name": name,
                "slug": slug,
                "country_code": "KE",
                "currency_code": currency,
                "saas_plan_code": plan_code,
                "subscription_status": "ACTIVE",
                "owner_email": t_owner_email,
                "owner_full_name": f"{name} Owner",
                "owner_password": password,
            },
        )
        assert resp.status_code == 201, resp.text
        return UUID(resp.json()["tenant"]["id"])

    tenant_a_id = _create_tenant("D2 Tenant A", f"d2-a-{suffix}", owner_email, "KES")
    tenant_b_id = _create_tenant("D2 Tenant B", f"d2-b-{suffix}", owner_b_email, "USD")
    tenant_c_id = _create_tenant("D2 Tenant C", f"d2-c-{suffix}", owner_c_email, "KES")

    setup_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M12.12-D2 setup")
    with platform_admin_transaction(session_factory, setup_ctx, record_audit=False) as session:
        owner_user = session.execute(select(User).where(User.email == owner_email)).scalar_one()
        owner_id = owner_user.id
        owner_a_mem = session.execute(
            select(TenantMembership).where(
                TenantMembership.tenant_id == tenant_a_id,
                TenantMembership.user_id == owner_id,
            )
        ).scalar_one()
        owner_role = session.execute(select(Role).where(Role.code == "isp_owner")).scalar_one()
        accountant_role = session.execute(
            select(Role).where(Role.code == "accountant")
        ).scalar_one()

        owner_b_mem = TenantMembership(
            tenant_id=tenant_b_id,
            user_id=owner_id,
            status="ACTIVE",
        )
        acct_mem = TenantMembership(
            tenant_id=tenant_a_id,
            user_id=accountant_user_id,
            status="ACTIVE",
        )
        rest_mem = TenantMembership(
            tenant_id=tenant_a_id,
            user_id=restricted_user_id,
            status="ACTIVE",
        )
        session.add_all([owner_b_mem, acct_mem, rest_mem])
        session.flush()
        owner_a_mem_id = owner_a_mem.id
        owner_b_mem_id = owner_b_mem.id

        session.add_all(
            [
                UserRole(
                    tenant_id=tenant_b_id,
                    membership_id=owner_b_mem.id,
                    role_id=owner_role.id,
                ),
                UserRole(
                    tenant_id=tenant_a_id,
                    membership_id=acct_mem.id,
                    role_id=accountant_role.id,
                ),
            ]
        )

    now = datetime.now(UTC)

    def _seed_tenant_data(
        tid: UUID,
        mem_id: UUID,
        customer_count: int,
        currency: str,
        amount: Decimal,
        tag: str,
    ) -> None:
        t_ctx = VerifiedTenantContext(
            tenant_id=tid,
            user_id=owner_id,
            membership_id=mem_id,
        )
        with tenant_scoped_transaction(session_factory, t_ctx) as session:
            customers = [
                Customer(
                    tenant_id=tid,
                    full_name=f"{tag} Customer {i}",
                    customer_type="REGISTERED",
                    status="ACTIVE",
                    created_at=now,
                )
                for i in range(customer_count)
            ]
            session.add_all(customers)

            gw = PaymentGatewayAccount(
                tenant_id=tid,
                shortcode=f"17{uuid4().int % 10000:04d}",
                callback_base_url="https://api.example.com",
                callback_secret_hash="0" * 64,
                credentials_ciphertext=b"cipher",
                credentials_nonce=b"nonce1234567",
            )
            session.add(gw)
            session.flush()

            intent = PaymentIntent(
                tenant_id=tid,
                gateway_account_id=gw.id,
                idempotency_key=f"d2-ik-{tag}-{uuid4().hex[:6]}",
                request_fingerprint="a" * 64,
                internal_reference=f"REF-{tag}-{uuid4().hex[:6]}",
                expected_amount=amount,
                currency_code=currency,
                payer_phone_e164="+254712345678",
                status="CONFIRMED",
                expires_at=now + timedelta(minutes=10),
            )
            session.add(intent)
            session.flush()

            session.add(
                Payment(
                    tenant_id=tid,
                    payment_intent_id=intent.id,
                    gateway_account_id=gw.id,
                    provider_code="MPESA_DARAJA",
                    provider_transaction_ref=f"TX-{tag}-{uuid4().hex[:6]}",
                    amount=amount,
                    currency_code=currency,
                    settlement_status="CONFIRMED",
                    payer_phone_e164="+254712345678",
                )
            )

    _seed_tenant_data(tenant_a_id, owner_a_mem_id, 2, "KES", Decimal("1500.00"), "TA")
    _seed_tenant_data(tenant_b_id, owner_b_mem_id, 1, "USD", Decimal("250.00"), "TB")

    yield {
        "app": app,
        "password": password,
        "owner_email": owner_email,
        "accountant_email": accountant_email,
        "restricted_email": restricted_email,
        "tenant_a_id": tenant_a_id,
        "tenant_b_id": tenant_b_id,
        "tenant_c_id": tenant_c_id,
    }

    cleanup_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M12.12-D2 cleanup")
    with platform_admin_transaction(session_factory, cleanup_ctx, record_audit=False) as session:
        for tid in (tenant_a_id, tenant_b_id, tenant_c_id):
            for stmt in [
                "DELETE FROM public.payment_refunds WHERE tenant_id = :tid",
                "DELETE FROM public.payment_reconciliations WHERE tenant_id = :tid",
                "DELETE FROM public.payment_allocations WHERE tenant_id = :tid",
                "DELETE FROM public.payments WHERE tenant_id = :tid",
                "DELETE FROM public.payment_intents WHERE tenant_id = :tid",
                "DELETE FROM public.payment_gateway_accounts WHERE tenant_id = :tid",
                "DELETE FROM public.package_snapshots WHERE tenant_id = :tid",
                "DELETE FROM public.internet_packages WHERE tenant_id = :tid",
                "DELETE FROM public.bandwidth_profiles WHERE tenant_id = :tid",
                "DELETE FROM public.customers WHERE tenant_id = :tid",
                "DELETE FROM public.tenant_subscriptions WHERE tenant_id = :tid",
                "DELETE FROM public.tenant_settings WHERE tenant_id = :tid",
                "DELETE FROM public.tenant_domains WHERE tenant_id = :tid",
                "DELETE FROM public.user_roles WHERE tenant_id = :tid",
                "DELETE FROM public.tenant_memberships WHERE tenant_id = :tid",
                "DELETE FROM audit.audit_logs WHERE tenant_id = :tid",
                "DELETE FROM public.tenants WHERE id = :tid",
            ]:
                session.execute(text(stmt), {"tid": tid})
        session.execute(text("DELETE FROM public.saas_plans WHERE id = :pid"), {"pid": plan_id})
        test_emails = [
            admin_email,
            owner_email,
            owner_b_email,
            owner_c_email,
            accountant_email,
            restricted_email,
        ]
        user_ids = [
            row[0]
            for row in session.execute(
                select(User.id).where(User.email.in_(test_emails))
            ).all()
        ]
        if user_ids:
            for stmt in [
                "DELETE FROM public.refresh_tokens WHERE user_id = ANY(:uids)",
                "DELETE FROM public.auth_sessions WHERE user_id = ANY(:uids)",
                "DELETE FROM audit.audit_logs WHERE actor_user_id = ANY(:uids)",
                "DELETE FROM public.users WHERE id = ANY(:uids)",
            ]:
                session.execute(text(stmt), {"uids": user_ids})


def test_fullstack_browser_cookie_csrf_tenant_switch_refresh_and_logout(
    fullstack_env: FullstackEnv,
) -> None:
    """Covers areas 1, 2, 3, 4, 5, 6, and 8 against real FastAPI + PostgreSQL RLS + Redis."""
    app = fullstack_env["app"]
    password = fullstack_env["password"]
    owner_email = fullstack_env["owner_email"]
    tenant_a_id = fullstack_env["tenant_a_id"]
    tenant_b_id = fullstack_env["tenant_b_id"]
    tenant_c_id = fullstack_env["tenant_c_id"]

    browser = TestClient(app)

    # 1. Login and authenticated session establishment
    login_resp = browser.post(
        "/api/v1/auth/login",
        json={"email": owner_email, "password": password},
    )
    assert login_resp.status_code == 200, login_resp.text
    login_body = login_resp.json()
    assert "access_token" not in login_body
    assert "refresh_token" not in login_body
    # Multi-tenant users must explicitly select a tenant (no implicit default tenant).
    assert login_body["active_tenant_id"] is None
    membership_tids = {m["tenant_id"] for m in login_body["memberships"]}
    assert {str(tenant_a_id), str(tenant_b_id)} <= membership_tids

    # 2. HttpOnly access/refresh cookie behavior + readable CSRF cookie
    cookie_headers = _extract_set_cookie_map(login_resp.headers.get_list("set-cookie"))
    assert ACCESS_COOKIE_NAME in cookie_headers
    assert REFRESH_COOKIE_NAME in cookie_headers
    assert CSRF_COOKIE_NAME in cookie_headers
    assert "httponly" in cookie_headers[ACCESS_COOKIE_NAME].lower()
    assert "httponly" in cookie_headers[REFRESH_COOKIE_NAME].lower()
    assert "httponly" not in cookie_headers[CSRF_COOKIE_NAME].lower()

    csrf_token = browser.cookies.get(CSRF_COOKIE_NAME)
    assert csrf_token
    initial_refresh_cookie = browser.cookies.get(REFRESH_COOKIE_NAME)
    assert initial_refresh_cookie

    # 3. CSRF protection on protected mutations (missing and mismatched tokens must be 403)
    no_csrf_switch = browser.post(
        "/api/v1/auth/switch-tenant",
        json={"tenant_id": str(tenant_a_id)},
    )
    assert no_csrf_switch.status_code == 403
    bad_csrf_switch = browser.post(
        "/api/v1/auth/switch-tenant",
        json={"tenant_id": str(tenant_a_id)},
        headers={"X-CSRF-Token": "wrong-csrf-token"},
    )
    assert bad_csrf_switch.status_code == 403
    assert browser.post("/api/v1/auth/refresh").status_code == 403
    assert browser.post("/api/v1/auth/logout").status_code == 403

    # Select Tenant A with valid CSRF token, then verify /auth/me reflects active tenant & perms.
    switch_a_resp = browser.post(
        "/api/v1/auth/switch-tenant",
        json={"tenant_id": str(tenant_a_id)},
        headers={"X-CSRF-Token": csrf_token},
    )
    assert switch_a_resp.status_code == 200, switch_a_resp.text
    assert switch_a_resp.json()["active_tenant_id"] == str(tenant_a_id)

    me_resp = browser.get("/api/v1/auth/me")
    assert me_resp.status_code == 200
    me_body = me_resp.json()
    assert me_body["active_tenant_id"] == str(tenant_a_id)
    assert "ops.read" in me_body["permissions"]
    assert "payments.read" in me_body["permissions"]

    # 4. Authenticated executive dashboard (/ops/*) and BI analytics (/analytics/overview)
    for ops_path in (
        "/api/v1/ops/network/summary",
        "/api/v1/ops/reconciliation/summary",
        "/api/v1/ops/jobs/summary",
        "/api/v1/ops/recovery/summary",
        "/api/v1/ops/incidents?status=OPEN&limit=5&offset=0",
    ):
        ops_resp = browser.get(ops_path)
        assert ops_resp.status_code == 200, f"{ops_path}: {ops_resp.text}"

    analytics_a_resp = browser.get("/api/v1/analytics/overview")
    assert analytics_a_resp.status_code == 200, analytics_a_resp.text
    analytics_a = analytics_a_resp.json()
    assert analytics_a["tenant_id"] == str(tenant_a_id)
    assert analytics_a["customers"]["total"] == 2
    assert len(analytics_a["revenue_by_currency"]) == 1
    assert analytics_a["revenue_by_currency"][0]["currency_code"] == "KES"
    assert Decimal(str(analytics_a["revenue_by_currency"][0]["net_revenue"])) == Decimal("1500.00")

    # 5. Tenant switching and strict isolation of tenant-specific data
    unauth_switch = browser.post(
        "/api/v1/auth/switch-tenant",
        json={"tenant_id": str(tenant_c_id)},
        headers={"X-CSRF-Token": csrf_token},
    )
    assert unauth_switch.status_code == 403

    switch_b_resp = browser.post(
        "/api/v1/auth/switch-tenant",
        json={"tenant_id": str(tenant_b_id)},
        headers={"X-CSRF-Token": csrf_token},
    )
    assert switch_b_resp.status_code == 200, switch_b_resp.text
    assert switch_b_resp.json()["active_tenant_id"] == str(tenant_b_id)

    analytics_b_resp = browser.get("/api/v1/analytics/overview")
    assert analytics_b_resp.status_code == 200, analytics_b_resp.text
    analytics_b = analytics_b_resp.json()
    assert analytics_b["tenant_id"] == str(tenant_b_id)
    assert analytics_b["customers"]["total"] == 1
    assert len(analytics_b["revenue_by_currency"]) == 1
    assert analytics_b["revenue_by_currency"][0]["currency_code"] == "USD"
    assert Decimal(str(analytics_b["revenue_by_currency"][0]["net_revenue"])) == Decimal("250.00")

    # 6. Session refresh rotation (and replay detection)
    refresh_resp = browser.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert refresh_resp.status_code == 200, refresh_resp.text
    rotated_refresh_cookie = browser.cookies.get(REFRESH_COOKIE_NAME)
    assert rotated_refresh_cookie
    assert rotated_refresh_cookie != initial_refresh_cookie

    post_refresh_analytics = browser.get("/api/v1/analytics/overview")
    assert post_refresh_analytics.status_code == 200
    assert post_refresh_analytics.json()["tenant_id"] == str(tenant_b_id)

    # 8. Logout and subsequent access denial
    logout_resp = browser.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert logout_resp.status_code == 200, logout_resp.text
    assert browser.get("/api/v1/auth/me").status_code == 401
    assert browser.get("/api/v1/analytics/overview").status_code == 401
    # Logout clears the CSRF cookie too, so cookie-authenticated refresh is rejected with 403.
    assert (
        browser.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": csrf_token}).status_code
        == 403
    )

    # 6b. Active-session refresh replay detection (independent of logout):
    # Rotate on a live session, replay the pre-rotation token -> 401 and family revoked.
    replay_session = TestClient(app)
    r_login = replay_session.post(
        "/api/v1/auth/login",
        json={"email": owner_email, "password": password},
    )
    assert r_login.status_code == 200
    r_csrf = replay_session.cookies.get(CSRF_COOKIE_NAME)
    r_old = replay_session.cookies.get(REFRESH_COOKIE_NAME)
    assert r_csrf and r_old
    assert (
        replay_session.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": r_csrf}).status_code
        == 200
    )
    r_new = replay_session.cookies.get(REFRESH_COOKIE_NAME)
    assert r_new and r_new != r_old

    attacker = TestClient(app)
    attacker.cookies.set(REFRESH_COOKIE_NAME, r_old)
    attacker.cookies.set(CSRF_COOKIE_NAME, r_csrf)
    assert (
        attacker.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": r_csrf}).status_code == 401
    )
    # Replay detection must revoke the entire session family, invalidating r_new as well.
    assert (
        replay_session.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": r_csrf}).status_code
        == 401
    )


def test_fullstack_permission_restricted_access(fullstack_env: FullstackEnv) -> None:
    """Covers area 7: backend RBAC enforcement for payments.read vs ops.read over cookies."""
    app = fullstack_env["app"]
    password = fullstack_env["password"]
    accountant_email = fullstack_env["accountant_email"]
    restricted_email = fullstack_env["restricted_email"]
    tenant_a_id = fullstack_env["tenant_a_id"]

    # Accountant has payments.read (allowed analytics) but lacks ops.read (forbidden ops telemetry).
    acct_browser = TestClient(app)
    acct_login = acct_browser.post(
        "/api/v1/auth/login",
        json={"email": accountant_email, "password": password},
    )
    assert acct_login.status_code == 200, acct_login.text
    acct_perms = acct_login.json()["permissions"]
    assert "payments.read" in acct_perms
    assert "ops.read" not in acct_perms

    acct_analytics = acct_browser.get("/api/v1/analytics/overview")
    assert acct_analytics.status_code == 200
    assert acct_analytics.json()["tenant_id"] == str(tenant_a_id)
    assert acct_browser.get("/api/v1/ops/network/summary").status_code == 403

    # Restricted member has active tenant membership but neither ops.read nor payments.read.
    rest_browser = TestClient(app)
    rest_login = rest_browser.post(
        "/api/v1/auth/login",
        json={"email": restricted_email, "password": password},
    )
    assert rest_login.status_code == 200, rest_login.text
    assert rest_browser.get("/api/v1/analytics/overview").status_code == 403
    assert rest_browser.get("/api/v1/ops/network/summary").status_code == 403
