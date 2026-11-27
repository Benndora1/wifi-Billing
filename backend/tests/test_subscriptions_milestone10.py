import base64
import os
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.auth import get_login_throttler
from app.api.v1.payments import get_payment_adapter
from app.api.v1.subscriptions import get_coa_adapter
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.integrations.payments.base import (
    GatewayCredentialsConfig,
    ParsedPaymentCallback,
    ProviderInitiationResult,
    ProviderStatusResult,
    StkPushRequest,
)
from app.integrations.payments.mpesa.daraja import DarajaMpesaAdapter
from app.integrations.radius.coa import CoaDisconnectRequest, CoaDisconnectResult
from app.main import create_app
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.network.models import NetworkSession
from app.modules.payments.models import PaymentRefund
from app.modules.radius.models import RadCheck, RadReply
from app.modules.subscriptions.accounting_service import process_subscription_accounting_event
from app.modules.subscriptions.models import (
    ProvisioningJob,
)
from app.modules.subscriptions.service import (
    discover_tenants_with_pending_outbox,
    execute_provisioning_job,
    process_tenant_outbox_events,
    sweep_due_subscriptions_for_tenant,
)
from workers.subscription_tasks import run_outbox_dispatch_cycle


class StubDarajaM10Adapter:
    def __init__(self) -> None:
        self._real = DarajaMpesaAdapter()
        self.status_by_checkout_id: dict[str, ProviderStatusResult] = {}

    def initiate_stk_push(
        self, config: GatewayCredentialsConfig, request: StkPushRequest
    ) -> ProviderInitiationResult:
        suffix = uuid4().hex[:10].upper()
        return ProviderInitiationResult(
            accepted=True,
            checkout_request_id=f"ws_CO_{suffix}",
            merchant_request_id=f"mr_{suffix}",
            response_code="0",
            response_description="Success",
        )

    def query_transaction_status(
        self, config: GatewayCredentialsConfig, checkout_request_id: str
    ) -> ProviderStatusResult:
        if checkout_request_id in self.status_by_checkout_id:
            return self.status_by_checkout_id[checkout_request_id]
        return ProviderStatusResult(
            reachable=True,
            settled=True,
            failed=False,
            result_code=0,
            result_desc="Processed",
        )

    def parse_stk_callback(self, raw_payload: dict[str, Any]) -> ParsedPaymentCallback:
        return self._real.parse_stk_callback(raw_payload)


class StubCoaAdapter:
    def __init__(self) -> None:
        self.requests: list[CoaDisconnectRequest] = []
        self.next_result = CoaDisconnectResult(outcome="ACKED", latency_ms=12)

    def send_disconnect(self, request: CoaDisconnectRequest) -> CoaDisconnectResult:
        self.requests.append(request)
        return self.next_result


def _cb_payload(
    *, checkout_id: str, amount: str, receipt: str, phone: str = "254712345678"
) -> dict[str, Any]:
    return {
        "Body": {
            "stkCallback": {
                "MerchantRequestID": checkout_id.replace("ws_CO_", "mr_"),
                "CheckoutRequestID": checkout_id,
                "ResultCode": 0,
                "ResultDesc": "Processed",
                "CallbackMetadata": {
                    "Item": [
                        {"Name": "Amount", "Value": float(amount)},
                        {"Name": "MpesaReceiptNumber", "Value": receipt},
                        {"Name": "PhoneNumber", "Value": int(phone)},
                    ]
                },
            }
        }
    }


@pytest.fixture(scope="module")
def m10_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=4, max_overflow=4)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for Milestone 10 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m10_session_factory(m10_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m10_engine)


@pytest.fixture()
def m10_daraja() -> StubDarajaM10Adapter:
    return StubDarajaM10Adapter()


@pytest.fixture()
def m10_coa() -> StubCoaAdapter:
    return StubCoaAdapter()


@pytest.fixture()
def m10_settings() -> Settings:
    base = get_settings()
    enc_key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    return Settings(
        app_name="WiFiFlow M10 Test API",
        app_env="test",
        database_url=base.database_url,
        redis_url="redis://127.0.0.1:1/0",
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        credential_encryption_key=enc_key,
        credential_key_version=1,
        coa_allowed_management_cidrs="10.250.0.0/16",
        coa_require_allowlist=True,
        cookie_secure=False,
        auth_expose_dev_tokens=True,
    )


@pytest.fixture()
def m10_client(
    m10_session_factory: sessionmaker[Session],
    m10_settings: Settings,
    m10_daraja: StubDarajaM10Adapter,
    m10_coa: StubCoaAdapter,
) -> TestClient:
    app = create_app(m10_settings)
    login_throttler = LoginThrottler(m10_settings)
    app.dependency_overrides[get_db_session_factory] = lambda: m10_session_factory
    app.dependency_overrides[get_login_throttler] = lambda: login_throttler
    app.dependency_overrides[get_payment_adapter] = lambda: m10_daraja
    app.dependency_overrides[get_coa_adapter] = lambda: m10_coa
    return TestClient(app)


@pytest.fixture()
def m10_env(
    m10_client: TestClient,
    m10_session_factory: sessionmaker[Session],
) -> Iterator[dict[str, Any]]:
    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m10-admin-{suffix}@example.com"
    owner_a_email = f"m10-owner-a-{suffix}@example.com"
    owner_b_email = f"m10-owner-b-{suffix}@example.com"
    plan_code = f"m10-plan-{suffix}"
    slug_a = f"m10-isp-a-{suffix}"
    slug_b = f"m10-isp-b-{suffix}"

    with m10_session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M10 Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        session.add(admin)
        session.flush()
        admin_id = admin.id

    admin_tok = m10_client.post(
        "/api/v1/auth/token", json={"email": admin_email, "password": password}
    ).json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    plan_id = m10_client.post(
        "/api/v1/platform/saas-plans",
        headers=admin_hdr,
        json={
            "code": plan_code,
            "name": "M10 Plan",
            "monthly_price": "5000.00",
            "currency_code": "KES",
        },
    ).json()["id"]

    t_a = m10_client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": "M10 ISP Alpha",
            "slug": slug_a,
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_a_email,
            "owner_full_name": "Owner A",
            "owner_password": password,
        },
    ).json()
    t_b = m10_client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": "M10 ISP Beta",
            "slug": slug_b,
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_b_email,
            "owner_full_name": "Owner B",
            "owner_password": password,
        },
    ).json()
    tenant_a_id = UUID(t_a["tenant"]["id"])
    tenant_b_id = UUID(t_b["tenant"]["id"])

    tok_a = m10_client.post(
        "/api/v1/auth/token", json={"email": owner_a_email, "password": password}
    ).json()["access_token"]
    tok_b = m10_client.post(
        "/api/v1/auth/token", json={"email": owner_b_email, "password": password}
    ).json()["access_token"]
    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    hdr_b = {"Authorization": f"Bearer {tok_b}"}

    # Setup Gateway, Customer, NetworkAccount, Router+NAS, BandwidthProfile, Packages
    gw = m10_client.post(
        "/api/v1/payments/gateways",
        headers=hdr_a,
        json={
            "provider_code": "MPESA_DARAJA",
            "environment": "SANDBOX",
            "shortcode": "174379",
            "shortcode_type": "PAYBILL",
            "callback_base_url": "https://api.wiflow.test",
            "consumer_key": "M10_KEY",
            "consumer_secret": "M10_SEC",
            "passkey": "M10_PASS",
        },
    ).json()
    gw_id = gw["id"]
    gw_secret = gw["callback_url"].rsplit("/", 1)[-1]

    cust = m10_client.post(
        "/api/v1/customers",
        headers=hdr_a,
        json={
            "customer_code": f"C10-{suffix}",
            "customer_type": "REGISTERED",
            "full_name": "M10 Subscriber",
            "primary_phone_e164": "+254712345678",
        },
    ).json()
    customer_id = cust["id"]

    acct_username = f"m10user_{suffix}"
    acct = m10_client.post(
        f"/api/v1/customers/{customer_id}/network-accounts",
        headers=hdr_a,
        json={"account_type": "HOTSPOT", "username": acct_username},
    ).json()

    nas_ip = f"10.250.{int(suffix[:2], 16) % 200 + 1}.{int(suffix[2:4], 16) % 200 + 10}"
    nas_secret = f"M10NasSec_{suffix}"
    router = m10_client.post(
        "/api/v1/routers",
        headers=hdr_a,
        json={
            "name": f"M10 Router {suffix}",
            "management_host": nas_ip,
            "management_port": 8729,
            "use_tls": True,
            "nas_identifier": f"m10-nas-{suffix}",
            "nas_ip_address": nas_ip,
            "coa_port": 3799,
            "api_username": "admin",
            "api_password": "RouterPassword123!",
            "radius_shared_secret": nas_secret,
        },
    ).json()
    router_id = router["id"]
    assert (
        m10_client.post(f"/api/v1/radius/routers/{router_id}/sync-nas", headers=hdr_a).status_code
        == 200
    )

    bw = m10_client.post(
        "/api/v1/bandwidth-profiles",
        headers=hdr_a,
        json={
            "name": "M10 10M",
            "code": f"m10-10m-{suffix}",
            "download_kbps": 10240,
            "upload_kbps": 4096,
        },
    ).json()

    pkg_immediate = m10_client.post(
        "/api/v1/internet-packages",
        headers=hdr_a,
        json={
            "bandwidth_profile_id": bw["id"],
            "name": "M10 Data 5GB",
            "code": f"m10-5g-{suffix}",
            "package_type": "DATA_BASED",
            "price": "500.00",
            "currency_code": "KES",
            "validity_minutes": 1440,
            "validity_start_policy": "PAYMENT_CONFIRMATION",
            "data_allowance_mb": 5120,
            "is_unlimited": False,
        },
    ).json()

    pkg_first_auth = m10_client.post(
        "/api/v1/internet-packages",
        headers=hdr_a,
        json={
            "bandwidth_profile_id": bw["id"],
            "name": "M10 FirstAuth 24h",
            "code": f"m10-fa-{suffix}",
            "package_type": "TIME_BASED",
            "price": "200.00",
            "currency_code": "KES",
            "validity_minutes": 1440,
            "validity_start_policy": "FIRST_AUTHENTICATION",
            "is_unlimited": False,
        },
    ).json()

    pkg_scheduled = m10_client.post(
        "/api/v1/internet-packages",
        headers=hdr_a,
        json={
            "bandwidth_profile_id": bw["id"],
            "name": "M10 Scheduled 24h",
            "code": f"m10-sch-{suffix}",
            "package_type": "TIME_BASED",
            "price": "300.00",
            "currency_code": "KES",
            "validity_minutes": 1440,
            "validity_start_policy": "SCHEDULED_START",
            "is_unlimited": False,
        },
    ).json()

    yield {
        "suffix": suffix,
        "admin_id": admin_id,
        "tenant_a_id": tenant_a_id,
        "tenant_b_id": tenant_b_id,
        "hdr_a": hdr_a,
        "hdr_b": hdr_b,
        "gw_id": gw_id,
        "gw_secret": gw_secret,
        "customer_id": customer_id,
        "account_id": acct["id"],
        "username": acct_username,
        "router_id": router_id,
        "nas_ip": nas_ip,
        "nas_secret": nas_secret,
        "pkg_immediate_id": pkg_immediate["id"],
        "pkg_first_auth_id": pkg_first_auth["id"],
        "pkg_scheduled_id": pkg_scheduled["id"],
    }

    # Cleanup
    admin_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M10 test cleanup")
    with platform_admin_transaction(m10_session_factory, admin_ctx, record_audit=False) as session:
        tids = [tenant_a_id, tenant_b_id]
        for stmt in [
            "DELETE FROM public.scheduler_tenant_queue WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.disconnect_attempts WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.provisioning_jobs WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.accounting_anomalies WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.subscription_usage_watermarks WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.accounting_event_receipts WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.payment_refund_allocations WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.subscription_allocations WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.subscriptions WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.outbox_events WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.payment_refunds WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.payment_reconciliations WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.receipts WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.payment_allocations WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.payments WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.payment_callbacks WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.payment_intents WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.payment_gateway_accounts WHERE tenant_id = ANY(:tids)",
            "DELETE FROM radius.radcheck WHERE tenant_id = ANY(:tids)",
            "DELETE FROM radius.radreply WHERE tenant_id = ANY(:tids)",
            "DELETE FROM radius.nas WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.network_sessions WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.router_credentials WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.routers WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.package_snapshots WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.internet_packages WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.bandwidth_profiles WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.network_accounts WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.customers WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_subscriptions WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_settings WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_domains WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.user_roles WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_memberships WHERE tenant_id = ANY(:tids)",
            "DELETE FROM audit.audit_logs WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenants WHERE id = ANY(:tids)",
        ]:
            session.execute(text(stmt), {"tids": tids})
        session.execute(
            text("DELETE FROM public.saas_plans WHERE id = :pid"), {"pid": UUID(plan_id)}
        )


def _pay_for_package(
    client: TestClient,
    env: dict[str, Any],
    *,
    package_id: str,
    expected_amount: str,
    paid_amount: str | None = None,
    daraja: StubDarajaM10Adapter | None = None,
) -> tuple[str, str]:
    intent = client.post(
        "/api/v1/payments/stk-push",
        headers={**env["hdr_a"], "Idempotency-Key": f"idem-{uuid4().hex[:10]}"},
        json={
            "gateway_account_id": env["gw_id"],
            "customer_id": env["customer_id"],
            "internet_package_id": package_id,
            "expected_amount": expected_amount,
            "currency_code": "KES",
            "payer_phone_e164": "+254712345678",
            "description": "M10 test",
        },
    ).json()
    co_id = intent["provider_checkout_request_id"]
    receipt = f"M10R{uuid4().hex[:6].upper()}"
    eff_paid = paid_amount or expected_amount
    if daraja is not None and eff_paid != expected_amount:
        daraja.status_by_checkout_id[co_id] = ProviderStatusResult(
            reachable=True,
            settled=True,
            failed=False,
            result_code=0,
            result_desc="Processed",
            provider_transaction_ref=receipt,
            amount=Decimal(eff_paid),
        )
    cb = client.post(
        f"/api/v1/payments/callbacks/mpesa/{env['gw_id']}/{env['gw_secret']}",
        json=_cb_payload(checkout_id=co_id, amount=eff_paid, receipt=receipt),
    )
    assert cb.status_code == 200
    assert cb.json()["payment_id"] is not None
    return cb.json()["payment_id"], co_id


def test_m10_subscription_lifecycle_start_policies_expiry_and_outbox_idempotency(
    m10_client: TestClient,
    m10_session_factory: sessionmaker[Session],
    m10_settings: Settings,
    m10_coa: StubCoaAdapter,
    m10_env: dict[str, Any],
) -> None:
    tenant_a_id: UUID = m10_env["tenant_a_id"]
    hdr_a = m10_env["hdr_a"]
    hdr_b = m10_env["hdr_b"]

    # 1. PAYMENT_CONFIRMATION + SECURITY DEFINER discovery + outbox dispatch + idempotency
    _pay_for_package(
        m10_client, m10_env, package_id=m10_env["pkg_immediate_id"], expected_amount="500.00"
    )
    discovered = discover_tenants_with_pending_outbox(m10_session_factory)
    assert tenant_a_id in discovered

    dispatch_res = run_outbox_dispatch_cycle(
        m10_session_factory, settings=m10_settings, coa_adapter=m10_coa
    )
    assert dispatch_res[tenant_a_id]["processed"] >= 1

    # Duplicate outbox processing creates zero duplicate subscriptions
    process_tenant_outbox_events(
        m10_session_factory, settings=m10_settings, coa_adapter=m10_coa, tenant_id=tenant_a_id
    )
    subs = m10_client.get("/api/v1/subscriptions", headers=hdr_a).json()
    assert len(subs) == 1
    assert subs[0]["status"] == "ACTIVE"
    assert subs[0]["data_allowance_bytes"] == 5120 * 1024 * 1024

    # Tenant B cannot see Tenant A's subscriptions
    assert m10_client.get("/api/v1/subscriptions", headers=hdr_b).json() == []

    # Verify RADIUS radcheck & radreply synced with Mikrotik-Rate-Limit = upload/download
    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    with tenant_scoped_transaction(m10_session_factory, ctx_a) as session:
        checks = session.scalars(
            select(RadCheck).where(RadCheck.username == m10_env["username"])
        ).all()
        replies = session.scalars(
            select(RadReply).where(RadReply.username == m10_env["username"])
        ).all()
        assert any(c.attribute == "Cleartext-Password" for c in checks)
        assert any(
            r.attribute == "Mikrotik-Rate-Limit" and r.value == "4096k/10240k" for r in replies
        )

    # 2. FIRST_AUTHENTICATION policy -> READY_FOR_FIRST_USE until first Accounting-Start
    _pay_for_package(
        m10_client, m10_env, package_id=m10_env["pkg_first_auth_id"], expected_amount="200.00"
    )
    m10_client.post("/api/v1/subscriptions/process-outbox", headers=hdr_a)
    subs_after_fa = m10_client.get("/api/v1/subscriptions", headers=hdr_a).json()
    fa_sub = next(s for s in subs_after_fa if s["validity_start_policy"] == "FIRST_AUTHENTICATION")
    assert fa_sub["status"] == "READY_FOR_FIRST_USE"
    assert fa_sub["starts_at"] is None

    # First Accounting-Start activates it!
    start_ts = int(datetime.now(UTC).timestamp())
    acct_res = m10_client.post(
        "/api/v1/subscriptions/accounting/events",
        json={
            "nas_ip_address": m10_env["nas_ip"],
            "nas_secret": m10_env["nas_secret"],
            "acct_status_type": "Start",
            "username": m10_env["username"],
            "acct_session_id": "sess-fa-1",
            "acct_unique_id": f"uniq-fa-{m10_env['suffix']}",
            "event_timestamp": start_ts,
        },
    )
    assert acct_res.status_code == 200
    subs_after_start = m10_client.get("/api/v1/subscriptions", headers=hdr_a).json()
    fa_sub_now = next(s for s in subs_after_start if s["id"] == fa_sub["id"])
    assert fa_sub_now["status"] == "ACTIVE"
    assert fa_sub_now["starts_at"] is not None
    assert fa_sub_now["expires_at"] is not None

    # 3. SCHEDULED_START policy -> stays SCHEDULED until scheduled_start_at <= now
    _pay_for_package(
        m10_client, m10_env, package_id=m10_env["pkg_scheduled_id"], expected_amount="300.00"
    )
    m10_client.post("/api/v1/subscriptions/process-outbox", headers=hdr_a)
    subs_sch = m10_client.get("/api/v1/subscriptions", headers=hdr_a).json()
    sch_sub = next(s for s in subs_sch if s["validity_start_policy"] == "SCHEDULED_START")
    assert sch_sub["status"] == "SCHEDULED"

    # Advance sweep clock 2 hours into future -> activates scheduled & expires nothing yet;
    # advance 48 hours -> expires active subscriptions and triggers CoA ACKED!
    sweep_1 = sweep_due_subscriptions_for_tenant(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        tenant_id=tenant_a_id,
        now=datetime.now(UTC) + timedelta(hours=2),
    )
    assert sweep_1["activated"] == 1
    sweep_2 = sweep_due_subscriptions_for_tenant(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        tenant_id=tenant_a_id,
        now=datetime.now(UTC) + timedelta(hours=48),
    )
    assert sweep_2["expired"] >= 2
    assert len(m10_coa.requests) >= 1


def test_m10_refund_allocations_concurrency_overpayment_isolation_and_revocation(
    m10_client: TestClient,
    m10_session_factory: sessionmaker[Session],
    m10_daraja: StubDarajaM10Adapter,
    m10_coa: StubCoaAdapter,
    m10_env: dict[str, Any],
) -> None:
    hdr_a = m10_env["hdr_a"]
    tenant_a_id: UUID = m10_env["tenant_a_id"]

    # Verified Option 1 overpayment: 500.00 PACKAGE_PURCHASE + 150.00 OVERPAYMENT_CREDIT
    over_pay_id, _ = _pay_for_package(
        m10_client,
        m10_env,
        package_id=m10_env["pkg_immediate_id"],
        expected_amount="500.00",
        paid_amount="650.00",
        daraja=m10_daraja,
    )
    m10_client.post("/api/v1/subscriptions/process-outbox", headers=hdr_a)
    subs = m10_client.get("/api/v1/subscriptions", headers=hdr_a).json()
    assert len(subs) == 1
    sub_id = subs[0]["id"]
    assert subs[0]["status"] == "ACTIVE"

    allocs = m10_client.get(f"/api/v1/payments/{over_pay_id}/allocations", headers=hdr_a).json()
    pkg_alloc = next(a for a in allocs if a["allocation_type"] == "PACKAGE_PURCHASE")
    credit_alloc = next(a for a in allocs if a["allocation_type"] == "OVERPAYMENT_CREDIT")

    # 1. Refunding OVERPAYMENT_CREDIT (150.00) must NOT affect active subscription!
    cred_ref = m10_client.post(
        f"/api/v1/subscriptions/payments/{over_pay_id}/allocated-refunds",
        headers=hdr_a,
        json={
            "refund_type": "PARTIAL_REFUND",
            "reason": "Refund excess overpayment credit to customer.",
            "allocations": [{"payment_allocation_id": credit_alloc["id"], "amount": "150.00"}],
        },
    )
    assert cred_ref.status_code == 201
    assert cred_ref.json()["affected_subscription_ids"] == []
    assert m10_client.get("/api/v1/subscriptions", headers=hdr_a).json()[0]["status"] == "ACTIVE"

    # 2. Concurrent refund requests (4 threads x 300.00 against 500.00 PACKAGE_PURCHASE):
    #    Exactly 1 succeeds (201), 3 rejected (422 refund_exceeds_allocation)!
    barrier = threading.Barrier(4)

    def _attempt_partial_refund(_idx: int) -> int:
        barrier.wait(timeout=10)
        res = m10_client.post(
            f"/api/v1/subscriptions/payments/{over_pay_id}/allocated-refunds",
            headers=hdr_a,
            json={
                "refund_type": "PARTIAL_REFUND",
                "reason": "Concurrent partial refund test",
                "allocations": [{"payment_allocation_id": pkg_alloc["id"], "amount": "300.00"}],
            },
        )
        return res.status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(_attempt_partial_refund, range(4)))
    assert codes.count(201) == 1
    assert codes.count(422) == 3

    # Partial refund on PACKAGE_PURCHASE -> SUSPENDED
    sub_after_partial = next(
        s
        for s in m10_client.get("/api/v1/subscriptions", headers=hdr_a).json()
        if s["id"] == sub_id
    )
    assert sub_after_partial["status"] == "SUSPENDED"

    # 3. Full refund / PROVIDER_REVERSAL on a second subscription -> REVOKED + CoA
    pay2_id, _ = _pay_for_package(
        m10_client, m10_env, package_id=m10_env["pkg_immediate_id"], expected_amount="500.00"
    )
    m10_client.post("/api/v1/subscriptions/process-outbox", headers=hdr_a)
    allocs2 = m10_client.get(f"/api/v1/payments/{pay2_id}/allocations", headers=hdr_a).json()
    pkg_alloc2 = next(a for a in allocs2 if a["allocation_type"] == "PACKAGE_PURCHASE")

    # Failed refund must NOT consume refundable allocation capacity
    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    with tenant_scoped_transaction(m10_session_factory, ctx_a) as session:
        failed_ref = PaymentRefund(
            tenant_id=tenant_a_id,
            payment_id=UUID(pay2_id),
            refund_type="FULL_REFUND",
            amount=Decimal("500.00"),
            currency_code="KES",
            reason="Failed B2C attempt",
            status="FAILED",
        )
        session.add(failed_ref)
        session.flush()

    rev_res = m10_client.post(
        f"/api/v1/subscriptions/payments/{pay2_id}/allocated-refunds",
        headers=hdr_a,
        json={
            "refund_type": "PROVIDER_REVERSAL",
            "reason": "Safaricom reversal confirmed",
            "provider_reference": "REV-999",
            "allocations": [{"payment_allocation_id": pkg_alloc2["id"], "amount": "500.00"}],
        },
    )
    assert rev_res.status_code == 201
    revoked_sub_id = rev_res.json()["affected_subscription_ids"][0]
    revoked_sub = next(
        s
        for s in m10_client.get("/api/v1/subscriptions", headers=hdr_a).json()
        if s["id"] == revoked_sub_id
    )
    assert revoked_sub["status"] == "REVOKED"


def test_m10_accounting_identity_delayed_start_tier123_dedup_regressions_and_gigawords(
    m10_client: TestClient,
    m10_session_factory: sessionmaker[Session],
    m10_settings: Settings,
    m10_coa: StubCoaAdapter,
    m10_env: dict[str, Any],
) -> None:
    hdr_a = m10_env["hdr_a"]

    # Activate 5GB DATA_BASED subscription
    _pay_for_package(
        m10_client, m10_env, package_id=m10_env["pkg_immediate_id"], expected_amount="500.00"
    )
    m10_client.post("/api/v1/subscriptions/process-outbox", headers=hdr_a)

    t0 = 1_795_000_000  # 10:00

    # Scenario 1: 10:00 Start -> 10:30 Stop -> 10:35 delayed Start (with Acct-Unique-Session-Id)
    r_s1 = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Start",
        username=m10_env["username"],
        acct_session_id="S1",
        acct_unique_id="UNIQ-S1",
        event_timestamp=t0,
    )
    assert r_s1.processing_status == "APPLIED"
    assert r_s1.tier == "T1" and r_s1.confidence_level == "DETERMINISTIC"

    # Scenario 5: Exact NAS retransmission with incrementing Acct-Delay-Time -> DUPLICATE_DROPPED
    r_dup_delay = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Start",
        username=m10_env["username"],
        acct_session_id="S1",
        acct_unique_id="UNIQ-S1",
        event_timestamp=t0,
        acct_delay_time=15,
    )
    assert r_dup_delay.processing_status == "DUPLICATE_DROPPED"

    # Scenario 6: Two legitimate idle Interim-Updates 5 min apart with identical counters
    r_i1 = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Interim-Update",
        username=m10_env["username"],
        acct_session_id="S1",
        acct_unique_id="UNIQ-S1",
        event_timestamp=t0 + 300,
        acct_session_time=300,
        input_octets=1_000_000,
        output_octets=2_000_000,
    )
    assert r_i1.processing_status == "APPLIED" and r_i1.delta_bytes_applied == 3_000_000

    r_i2_idle = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Interim-Update",
        username=m10_env["username"],
        acct_session_id="S1",
        acct_unique_id="UNIQ-S1",
        event_timestamp=t0 + 600,
        acct_session_time=600,
        input_octets=1_000_000,
        output_octets=2_000_000,
    )
    assert r_i2_idle.processing_status == "APPLIED" and r_i2_idle.delta_bytes_applied == 0

    # Scenario 9: Ambiguous counter regression -> quarantined, 0 bytes added!
    r_reg = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Interim-Update",
        username=m10_env["username"],
        acct_session_id="S1",
        acct_unique_id="UNIQ-S1",
        event_timestamp=t0 + 900,
        acct_session_time=900,
        input_octets=500_000,
        output_octets=2_000_000,
    )
    assert r_reg.processing_status == "QUARANTINED_AMBIGUOUS"
    assert r_reg.anomaly_type == "AMBIGUOUS_COUNTER_REGRESSION"
    assert r_reg.delta_bytes_applied == 0

    # Stop at 10:30
    r_stop1 = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Stop",
        username=m10_env["username"],
        acct_session_id="S1",
        acct_unique_id="UNIQ-S1",
        event_timestamp=t0 + 1800,
        acct_session_time=1800,
        input_octets=1_500_000,
        output_octets=2_500_000,
    )
    assert r_stop1.processing_status == "APPLIED" and r_stop1.delta_bytes_applied == 1_000_000

    # Scenario 8: Delayed Interim-Update after Stop -> STALE_AFTER_STOP, 0 bytes
    r_late_i = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Interim-Update",
        username=m10_env["username"],
        acct_session_id="S1",
        acct_unique_id="UNIQ-S1",
        event_timestamp=t0 + 1500,
        acct_session_time=1500,
        input_octets=1_200_000,
        output_octets=2_200_000,
    )
    assert r_late_i.processing_status == "STALE_AFTER_STOP" and r_late_i.delta_bytes_applied == 0

    # Scenario 1 continued: Delayed Start at 10:35 with same Acct-Unique-Session-Id -> blocked!
    r_delayed_s1 = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Start",
        username=m10_env["username"],
        acct_session_id="S1",
        acct_unique_id="UNIQ-S1",
        event_timestamp=t0 + 2100,
    )
    assert r_delayed_s1.processing_status == "STALE_START_BEFORE_STOP"

    # Scenarios 2, 3, 4: Fallback without Acct-Unique-Session-Id
    r_s2_start = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Start",
        username=m10_env["username"],
        acct_session_id="REUSED-ID",
        acct_unique_id=None,
        event_timestamp=t0 + 3000,
    )
    assert r_s2_start.processing_status == "APPLIED"
    first_reused_sess_id = r_s2_start.session_id

    process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Stop",
        username=m10_env["username"],
        acct_session_id="REUSED-ID",
        acct_unique_id=None,
        event_timestamp=t0 + 4800,
        acct_session_time=1800,
    )

    # Scenario 2: Delayed Start with Event-Timestamp <= Stop (t0+3500 <= t0+4800) -> STALE_START
    r_s2_stale = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Start",
        username=m10_env["username"],
        acct_session_id="REUSED-ID",
        acct_unique_id=None,
        event_timestamp=t0 + 3500,
    )
    assert r_s2_stale.processing_status == "STALE_START_BEFORE_STOP"

    # Scenario 4: Start reusing Acct-Session-Id (NO Event-Timestamp) -> AMBIGUOUS_START_AFTER_STOP
    r_s4_ambig = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Start",
        username=m10_env["username"],
        acct_session_id="REUSED-ID",
        acct_unique_id=None,
        event_timestamp=None,
    )
    assert r_s4_ambig.processing_status == "QUARANTINED_AMBIGUOUS"
    assert r_s4_ambig.anomaly_type == "AMBIGUOUS_START_AFTER_STOP"

    # Scenario 3: Legitimate new Start reusing Acct-Session-Id (Event-Timestamp > Stop) -> NEW UUID!
    r_s3_new = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Start",
        username=m10_env["username"],
        acct_session_id="REUSED-ID",
        acct_unique_id=None,
        event_timestamp=t0 + 5100,
    )
    assert r_s3_new.processing_status == "APPLIED"
    assert r_s3_new.session_id != first_reused_sess_id

    # Scenario 7: Tier 3 degraded NAS crossing 10s bucket -> BEST_EFFORT_HEURISTIC, 0 bytes!
    t_b1 = datetime(2026, 11, 27, 10, 0, 9, tzinfo=UTC)
    t_b2 = datetime(2026, 11, 27, 10, 0, 11, tzinfo=UTC)
    r_t3_1 = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Interim-Update",
        username=m10_env["username"],
        acct_session_id="REUSED-ID",
        acct_unique_id=None,
        event_timestamp=None,
        acct_session_time=None,
        input_octets=500_000,
        output_octets=500_000,
        server_received_at=t_b1,
    )
    assert r_t3_1.tier == "T3" and r_t3_1.confidence_level == "BEST_EFFORT_HEURISTIC"
    assert r_t3_1.delta_bytes_applied == 1_000_000

    r_t3_cross = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Interim-Update",
        username=m10_env["username"],
        acct_session_id="REUSED-ID",
        acct_unique_id=None,
        event_timestamp=None,
        acct_session_time=None,
        input_octets=500_000,
        output_octets=500_000,
        server_received_at=t_b2,
    )
    assert r_t3_cross.processing_status == "ZERO_DELTA_REPLAY"
    assert r_t3_cross.anomaly_type == "TIER3_CROSS_BOUNDARY_ZERO_DELTA_REPLAY"
    assert r_t3_cross.delta_bytes_applied == 0

    # Scenario 10: NAS reboot + 64-bit gigaword quota exhaustion (>5GB) -> EXPIRED + CoA!
    process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Accounting-On",
        username="system",
        acct_session_id="nas-reboot",
    )
    process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Start",
        username=m10_env["username"],
        acct_session_id="S-GIGA",
        acct_unique_id="UNIQ-GIGA",
        event_timestamp=t0 + 6000,
    )
    r_giga = process_subscription_accounting_event(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        nas_ip_address=m10_env["nas_ip"],
        nas_secret=m10_env["nas_secret"],
        acct_status_type="Interim-Update",
        username=m10_env["username"],
        acct_session_id="S-GIGA",
        acct_unique_id="UNIQ-GIGA",
        event_timestamp=t0 + 6300,
        acct_session_time=300,
        input_octets=500_000_000,
        output_octets=1_000_000_000,
        input_gigawords=1,  # 1 * 2^32 (~4.29GB) + 1.5GB > 5GB allowance!
        output_gigawords=0,
    )
    assert r_giga.processing_status == "APPLIED"
    assert r_giga.delta_bytes_applied == (1 << 32) + 1_500_000_000
    assert m10_client.get("/api/v1/subscriptions", headers=hdr_a).json()[0]["status"] == "EXPIRED"
    assert len(m10_coa.requests) >= 1

    # Operator resolves an OPEN accounting anomaly
    anomalies = m10_client.get(
        "/api/v1/subscriptions/accounting/anomalies?resolution_status=OPEN", headers=hdr_a
    ).json()
    assert len(anomalies) >= 3
    res_anom = m10_client.post(
        f"/api/v1/subscriptions/accounting/anomalies/{anomalies[0]['id']}/resolve",
        headers=hdr_a,
        json={"resolution_status": "RESOLVED", "resolution_notes": "Verified NAS clock & NTP."},
    )
    assert res_anom.status_code == 200
    assert res_anom.json()["resolution_status"] == "RESOLVED"


def test_m10_provisioning_partial_retry_dead_letter_and_coa_network_restrictions(
    m10_client: TestClient,
    m10_session_factory: sessionmaker[Session],
    m10_settings: Settings,
    m10_coa: StubCoaAdapter,
    m10_env: dict[str, Any],
) -> None:
    hdr_a = m10_env["hdr_a"]
    tenant_a_id: UUID = m10_env["tenant_a_id"]
    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )

    # 1. Partial provisioning failure at radreply -> PARTIAL_RETRY, then succeeds on retry!
    _pay_for_package(
        m10_client, m10_env, package_id=m10_env["pkg_immediate_id"], expected_amount="500.00"
    )
    m10_client.post("/api/v1/subscriptions/process-outbox", headers=hdr_a)
    sub = m10_client.get("/api/v1/subscriptions", headers=hdr_a).json()[0]

    with tenant_scoped_transaction(m10_session_factory, ctx_a) as session:
        retry_job = ProvisioningJob(
            tenant_id=tenant_a_id,
            subscription_id=UUID(sub["id"]),
            job_type="ACTIVATE_RADIUS",
            status="PENDING",
            idempotency_key=f"partial-test-{uuid4().hex[:8]}",
            max_attempts=2,
        )
        session.add(retry_job)
        session.flush()
        retry_job_id = retry_job.id

    j1 = execute_provisioning_job(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        tenant_ctx=ctx_a,
        job_id=retry_job_id,
        simulate_failure_step="radreply",
    )
    assert j1.status == "PARTIAL_RETRY"
    assert j1.step_state_json.get("radcheck") is True

    # Failing again hits max_attempts=2 -> DEAD_LETTER
    j2 = execute_provisioning_job(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        tenant_ctx=ctx_a,
        job_id=retry_job_id,
        simulate_failure_step="radreply",
    )
    assert j2.status == "DEAD_LETTER"

    # Manual operator retry succeeds!
    j3 = m10_client.post(
        f"/api/v1/subscriptions/provisioning-jobs/{retry_job_id}/retry", headers=hdr_a
    )
    assert j3.status_code == 200
    assert j3.json()["status"] == "SUCCEEDED"

    # 2. CoA network restriction: router outside COA_ALLOWED_MANAGEMENT_CIDRS -> NETWORK_BLOCKED!
    with tenant_scoped_transaction(m10_session_factory, ctx_a) as session:
        net_sess = NetworkSession(
            tenant_id=tenant_a_id,
            router_id=UUID(m10_env["router_id"]),
            network_account_id=UUID(m10_env["account_id"]),
            acct_unique_id=f"coa-test-{uuid4().hex[:8]}",
            acct_session_id="sess-coa-1",
            username=m10_env["username"],
            nas_ip_address=m10_env["nas_ip"],
            status="ACTIVE",
            started_at=datetime.now(UTC),
        )
        session.add(net_sess)
        session.flush()
        disc_job = ProvisioningJob(
            tenant_id=tenant_a_id,
            subscription_id=UUID(sub["id"]),
            network_session_id=net_sess.id,
            job_type="DISCONNECT_SESSION",
            status="PENDING",
            idempotency_key=f"coa-block-{uuid4().hex[:8]}",
            max_attempts=3,
        )
        session.add(disc_job)
        session.flush()
        disc_job_id = disc_job.id

    strict_empty_settings = m10_settings.model_copy(
        update={"coa_allowed_management_cidrs": "", "coa_require_allowlist": True}
    )
    blocked_job = execute_provisioning_job(
        m10_session_factory,
        settings=strict_empty_settings,
        coa_adapter=m10_coa,
        tenant_ctx=ctx_a,
        job_id=disc_job_id,
    )
    assert blocked_job.status == "DEAD_LETTER"
    assert blocked_job.result_json["outcome"] == "NETWORK_BLOCKED"

    # 3. CoA TIMED_OUT -> accurately recorded as TIMED_OUT, never falsely ACKED
    m10_coa.next_result = CoaDisconnectResult(
        outcome="TIMED_OUT", latency_ms=3000, error_code="coa_timeout"
    )
    with tenant_scoped_transaction(m10_session_factory, ctx_a) as session:
        to_job = ProvisioningJob(
            tenant_id=tenant_a_id,
            subscription_id=UUID(sub["id"]),
            network_session_id=net_sess.id,
            job_type="DISCONNECT_SESSION",
            status="PENDING",
            idempotency_key=f"coa-to-{uuid4().hex[:8]}",
            max_attempts=3,
        )
        session.add(to_job)
        session.flush()
        to_job_id = to_job.id

    timed_out_job = execute_provisioning_job(
        m10_session_factory,
        settings=m10_settings,
        coa_adapter=m10_coa,
        tenant_ctx=ctx_a,
        job_id=to_job_id,
    )
    assert timed_out_job.status == "FAILED"
    assert timed_out_job.result_json["outcome"] == "TIMED_OUT"
    assert timed_out_job.next_retry_at is not None

    attempts = m10_client.get("/api/v1/subscriptions/disconnect-attempts", headers=hdr_a).json()
    outcomes = {a["outcome"] for a in attempts}
    assert "NETWORK_BLOCKED" in outcomes
    assert "TIMED_OUT" in outcomes

    # 4. Even a misconfigured 0.0.0.0/0 allowlist must NEVER permit public IP CoA targets!
    from app.integrations.radius.coa import validate_coa_target_ip

    pub_ok, pub_reason = validate_coa_target_ip(
        nas_ip_address="8.8.8.8",
        allowed_cidrs=["0.0.0.0/0"],
        require_allowlist=True,
    )
    assert pub_ok is False
    assert pub_reason == "public_coa_target_forbidden"

    cgnat_ok, cgnat_reason = validate_coa_target_ip(
        nas_ip_address="100.64.10.5",
        allowed_cidrs=["100.64.0.0/10"],
        require_allowlist=True,
    )
    assert cgnat_ok is True
    assert cgnat_reason is None
