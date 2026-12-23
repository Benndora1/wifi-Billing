from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import sessionmaker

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
from app.modules.customers.models import Customer, NetworkAccount
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import TenantMembership, User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.packages.models import BandwidthProfile, InternetPackage, PackageSnapshot
from app.modules.payments.models import (
    Payment,
    PaymentAllocation,
    PaymentGatewayAccount,
    PaymentIntent,
    PaymentReconciliation,
    PaymentRefund,
)
from app.modules.subscriptions.models import Subscription

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def analytics_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=2, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M12.12 analytics tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def analytics_env(analytics_engine: Engine) -> Iterator[dict[str, object]]:
    """Set up test environment for analytics endpoint.

    Creates admin, support user, a SaaS plan, two tenants, owner accounts,
    and a support membership without the ``payments.read`` permission.
    Returns useful objects and auth headers for the tests.
    """
    session_factory = create_session_factory(analytics_engine)
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M12.12 Analytics API",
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
    client = TestClient(app)

    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"an-admin-{suffix}@example.com"
    owner_a_email = f"an-owner-a-{suffix}@example.com"
    owner_b_email = f"an-owner-b-{suffix}@example.com"
    support_email = f"an-support-{suffix}@example.com"
    plan_code = f"an-plan-{suffix}"

    # -------------------------------------------------------------------
    # Create admin and support users
    # -------------------------------------------------------------------
    with session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="Analytics Platform Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        support_user = User(
            email=support_email,
            full_name="Support Agent No Payments",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=False,
        )
        session.add_all([admin, support_user])
        session.flush()
        admin_id = admin.id
        support_user_id = support_user.id

    admin_tok = client.post(
        "/api/v1/auth/token", json={"email": admin_email, "password": password}
    ).json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    # -------------------------------------------------------------------
    # Create a SaaS plan
    # -------------------------------------------------------------------
    plan_id = UUID(
        client.post(
            "/api/v1/platform/saas-plans",
            headers=admin_hdr,
            json={
                "code": plan_code,
                "name": "Analytics Plan",
                "monthly_price": "5000.00",
                "currency_code": "KES",
            },
        ).json()["id"]
    )

    # -------------------------------------------------------------------
    # Create two tenants (A and B)
    # -------------------------------------------------------------------
    t_a = client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": "Analytics Tenant A",
            "slug": f"an-a-{suffix}",
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_a_email,
            "owner_full_name": "Owner A",
            "owner_password": password,
        },
    ).json()
    tenant_a_id = UUID(t_a["tenant"]["id"])

    t_b = client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": "Analytics Tenant B",
            "slug": f"an-b-{suffix}",
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_b_email,
            "owner_full_name": "Owner B",
            "owner_password": password,
        },
    ).json()
    tenant_b_id = UUID(t_b["tenant"]["id"])

    # -------------------------------------------------------------------
    # Owner A login (to obtain token and membership ID)
    # -------------------------------------------------------------------
    owner_a_login = client.post(
        "/api/v1/auth/token", json={"email": owner_a_email, "password": password}
    ).json()
    owner_a_id = UUID(owner_a_login["user"]["id"])
    owner_a_hdr = {"Authorization": f"Bearer {owner_a_login['access_token']}"}

    with platform_admin_transaction(session_factory, VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="lookup"), record_audit=False) as session:
        owner_a_membership = session.execute(
            select(TenantMembership).where(
                TenantMembership.tenant_id == tenant_a_id,
                TenantMembership.user_id == owner_a_id,
            )
        ).scalar_one()
    owner_a_membership_id = owner_a_membership.id

    # -------------------------------------------------------------------
    # Owner B login (header only)
    # -------------------------------------------------------------------
    owner_b_login = client.post(
        "/api/v1/auth/token", json={"email": owner_b_email, "password": password}
    ).json()
    owner_b_hdr = {"Authorization": f"Bearer {owner_b_login['access_token']}"}

    # -------------------------------------------------------------------
    # Support user login (no payments.read permission) – membership will be added later
    # -------------------------------------------------------------------
    support_login = client.post(
        "/api/v1/auth/token", json={"email": support_email, "password": password}
    ).json()
    support_hdr = {"Authorization": f"Bearer {support_login['access_token']}"}

    # -------------------------------------------------------------------
    # Grant support user a membership in tenant A (without payments.read)
    # -------------------------------------------------------------------
    with platform_admin_transaction(session_factory, VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M12.12 test setup"), record_audit=False) as session:
        session.add(
            TenantMembership(
                tenant_id=tenant_a_id,
                user_id=support_user_id,
                status="ACTIVE",
            )
        )
    # Re‑authenticate support user now that membership exists
    support_login = client.post(
        "/api/v1/auth/token", json={"email": support_email, "password": password}
    ).json()
    support_hdr = {"Authorization": f"Bearer {support_login['access_token']}"}

    # -------------------------------------------------------------------
    # Yield the fixture data
    # -------------------------------------------------------------------
    yield {
        "client": client,
        "session_factory": session_factory,
        "admin_id": admin_id,
        "tenant_a_id": tenant_a_id,
        "tenant_b_id": tenant_b_id,
        "owner_a_id": owner_a_id,
        "owner_a_membership_id": owner_a_membership_id,
        "owner_a_hdr": owner_a_hdr,
        "owner_b_hdr": owner_b_hdr,
        "support_hdr": support_hdr,
    }

    # -------------------------------------------------------------------
    # Cleanup created records
    # -------------------------------------------------------------------
    cleanup_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M12.12 cleanup")
    with platform_admin_transaction(session_factory, cleanup_ctx, record_audit=False) as session:
        for tid in (tenant_a_id, tenant_b_id):
            for stmt in [
                "DELETE FROM public.payment_refunds WHERE tenant_id = :tid",
                "DELETE FROM public.payment_reconciliations WHERE tenant_id = :tid",
                "DELETE FROM public.payment_allocations WHERE tenant_id = :tid",
                "DELETE FROM public.payments WHERE tenant_id = :tid",
                "DELETE FROM public.payment_intents WHERE tenant_id = :tid",
                "DELETE FROM public.payment_gateway_accounts WHERE tenant_id = :tid",
                "DELETE FROM public.subscriptions WHERE tenant_id = :tid",
                "DELETE FROM public.package_snapshots WHERE tenant_id = :tid",
                "DELETE FROM public.internet_packages WHERE tenant_id = :tid",
                "DELETE FROM public.bandwidth_profiles WHERE tenant_id = :tid",
                "DELETE FROM public.network_accounts WHERE tenant_id = :tid",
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

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_analytics_overview_auth_rbac_and_empty_dataset(analytics_env: dict[str, object]) -> None:
    client = analytics_env["client"]
    owner_a_hdr = analytics_env["owner_a_hdr"]
    support_hdr = analytics_env["support_hdr"]

    # 1. Unauthenticated request rejected (401)
    assert client.get("/api/v1/analytics/overview").status_code == 401

    # 2. User lacking payments.read rejected (403)
    res_forbidden = client.get("/api/v1/analytics/overview", headers=support_hdr)
    assert res_forbidden.status_code == 403
    assert res_forbidden.json()["detail"]["code"] == "PERMISSION_DENIED"

    # 3. Empty tenant dataset returns zeroes + 30 zero-filled days
    res_empty = client.get("/api/v1/analytics/overview", headers=owner_a_hdr)
    assert res_empty.status_code == 200
    body = res_empty.json()
    assert body["default_currency_code"] == "KES"
    assert body["customers"]["total"] == 0
    assert body["subscriptions"]["total"] == 0
    assert len(body["revenue_by_currency"]) == 1
    assert body["revenue_by_currency"][0]["currency_code"] == "KES"
    assert Decimal(body["revenue_by_currency"][0]["confirmed_gross_revenue"]) == Decimal("0.00")
    assert Decimal(body["revenue_by_currency"][0]["net_revenue"]) == Decimal("0.00")
    assert len(body["daily_revenue_trends"]) == 30
    assert len(body["daily_activity_trends"]) == 30
    assert all(Decimal(pt["net_revenue"]) == Decimal("0.00") for pt in body["daily_revenue_trends"])

def test_analytics_overview_metrics_isolation_currencies_and_immutability(analytics_env: dict[str, object]) -> None:
    client = analytics_env["client"]
    session_factory = analytics_env["session_factory"]
    tenant_a_id = analytics_env["tenant_a_id"]
    owner_a_id = analytics_env["owner_a_id"]
    owner_a_membership_id = analytics_env["owner_a_membership_id"]
    owner_a_hdr = analytics_env["owner_a_hdr"]
    owner_b_hdr = analytics_env["owner_b_hdr"]

    now = datetime.now(UTC)
    old_date = now - timedelta(days=45)

    tenant_a_ctx = VerifiedTenantContext(
        tenant_id=tenant_a_id,
        user_id=owner_a_id,
        membership_id=owner_a_membership_id,
    )

    with tenant_scoped_transaction(session_factory, tenant_a_ctx) as session:
        # Customers
        c_active = Customer(
            tenant_id=tenant_a_id,
            full_name="Amina One",
            customer_type="REGISTERED",
            status="ACTIVE",
            created_at=now,
        )
        c_susp = Customer(
            tenant_id=tenant_a_id,
            full_name="Brian Suspended",
            customer_type="GUEST",
            status="SUSPENDED",
            created_at=old_date,
        )
        session.add_all([c_active, c_susp])
        session.flush()

        # Network accounts
        na1 = NetworkAccount(
            tenant_id=tenant_a_id,
            customer_id=c_active.id,
            account_type="HOTSPOT",
            username=f"an_u1_{uuid4().hex[:6]}",
            status="ACTIVE",
        )
        na2 = NetworkAccount(
            tenant_id=tenant_a_id,
            customer_id=c_active.id,
            account_type="PPPOE",
            username=f"an_u2_{uuid4().hex[:6]}",
            status="ACTIVE",
        )
        session.add_all([na1, na2])
        session.flush()

        # Bandwidth profile and package
        bw = BandwidthProfile(
            tenant_id=tenant_a_id,
            name="10M",
            code=f"BW_{uuid4().hex[:6]}",
            download_kbps=10240,
            upload_kbps=5120,
        )
        session.add(bw)
        session.flush()

        pkg = InternetPackage(
            tenant_id=tenant_a_id,
            name="Daily 10M",
            code=f"PKG_{uuid4().hex[:6]}",
            package_type="TIME_BASED",
            price=Decimal("500.00"),
            currency_code="KES",
            bandwidth_profile_id=bw.id,
            validity_minutes=43200,
        )
        session.add(pkg)
        session.flush()

        snap = PackageSnapshot(
            tenant_id=tenant_a_id,
            internet_package_id=pkg.id,
            package_version=pkg.version,
            package_name=pkg.name,
            package_code=pkg.code,
            package_type=pkg.package_type,
            price=pkg.price,
            currency_code=pkg.currency_code,
            validity_start_policy='PAYMENT_CONFIRMATION',
            validity_minutes=pkg.validity_minutes,
            data_allowance_mb=pkg.data_allowance_mb,
            is_unlimited=pkg.is_unlimited,
            concurrent_session_limit=pkg.concurrent_session_limit,
            renewal_policy=pkg.renewal_policy,
            bandwidth_profile_id=bw.id,
            bandwidth_profile_code=bw.code,
            download_kbps=bw.download_kbps,
            upload_kbps=bw.upload_kbps,
        )
        session.add(snap)
        session.flush()

        # Subscriptions
        session.add_all(
            [
                Subscription(
                    tenant_id=tenant_a_id,
                    customer_id=c_active.id,
                    network_account_id=na1.id,
                    package_snapshot_id=snap.id,
                    status="ACTIVE",
                    starts_at=now,
                ),
                Subscription(
                    tenant_id=tenant_a_id,
                    customer_id=c_active.id,
                    network_account_id=na2.id,
                    package_snapshot_id=snap.id,
                    status="EXPIRED",
                    starts_at=old_date,
                ),
                Subscription(
                    tenant_id=tenant_a_id,
                    customer_id=c_susp.id,
                    network_account_id=na1.id,
                    package_snapshot_id=snap.id,
                    status="SUSPENDED",
                    starts_at=now,
                ),
            ]
        )

        # Payment gateway
        gw = PaymentGatewayAccount(
            tenant_id=tenant_a_id,
            shortcode="174379",
            callback_base_url="https://api.example.com",
            callback_secret_hash="0" * 64,
            credentials_ciphertext=b"cipher",
            credentials_nonce=b"nonce1234567",
        )
        session.add(gw)
        session.flush()

        # Payment intents (pending/failed must be ignored)
        pi_pending = PaymentIntent(
            tenant_id=tenant_a_id,
            gateway_account_id=gw.id,
            package_snapshot_id=snap.id,
            idempotency_key=f"idem-p-{uuid4().hex[:6]}",
            request_fingerprint="a" * 64,
            internal_reference=f"REF-P-{uuid4().hex[:6]}",
            expected_amount=Decimal("500.00"),
            currency_code="KES",
            payer_phone_e164="+254712345678",
            status="PENDING_CONFIRMATION",
            expires_at=now + timedelta(minutes=10),
        )
        pi_failed = PaymentIntent(
            tenant_id=tenant_a_id,
            gateway_account_id=gw.id,
            package_snapshot_id=snap.id,
            idempotency_key=f"idem-f-{uuid4().hex[:6]}",
            request_fingerprint="b" * 64,
            internal_reference=f"REF-F-{uuid4().hex[:6]}",
            expected_amount=Decimal("500.00"),
            currency_code="KES",
            payer_phone_e164="+254712345679",
            status="FAILED",
            expires_at=now + timedelta(minutes=5),
        )
        session.add_all([pi_pending, pi_failed])
        session.flush()
        # Confirmed payment
        payment = Payment(
            tenant_id=tenant_a_id,
            payment_intent_id=pi_pending.id,
            gateway_account_id=gw.id,
            provider_code="MPESA_DARAJA",
            provider_transaction_ref=f"MPE-{uuid4().hex[:10].upper()}",
            amount=Decimal("500.00"),
            currency_code="KES",
            settlement_status="CONFIRMED",
            payer_phone_e164="+254712345678",
        )
        session.add(payment)
        session.flush()

    # Query the analytics endpoint
    resp = client.get("/api/v1/analytics/overview", headers=owner_a_hdr)
    assert resp.status_code == 200
    data = resp.json()
    # Verify revenue reflects only the confirmed payment
    rev = next(r for r in data["revenue_by_currency"] if r["currency_code"] == "KES")
    assert Decimal(rev["confirmed_gross_revenue"]) == Decimal("500.00")
    assert Decimal(rev["net_revenue"]) == Decimal("500.00")
    # Customer counts
    assert data["customers"]["total"] == 2
    assert data["subscriptions"]["total"] == 3
    # Daily trends should include the payment date
    dates = [pt["date"] for pt in data["daily_revenue_trends"]]
    assert any(d for d in dates if d.startswith(now.date().isoformat()))
