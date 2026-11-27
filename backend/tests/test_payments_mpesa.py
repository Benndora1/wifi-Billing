import base64
import logging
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
from app.core.config import Settings, get_settings
from app.core.logging import CallbackSecretRedactionFilter, JsonLogFormatter, redact_sensitive_urls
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
from app.main import create_app
from app.modules.audit.models import AuditLog
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.payments.models import (
    OutboxEvent,
    Payment,
    PaymentAllocation,
    PaymentGatewayAccount,
    PaymentIntent,
    PaymentRefund,
    Receipt,
)


class StubDarajaAdapter:
    """Deterministic test double wrapping real Daraja callback parsing."""

    def __init__(self) -> None:
        self._real = DarajaMpesaAdapter()
        self.initiate_calls: int = 0
        self.status_calls: int = 0
        self.next_status_result: ProviderStatusResult = ProviderStatusResult(
            reachable=True,
            settled=True,
            failed=False,
            result_code=0,
            result_desc="The service request is processed successfully.",
        )
        self.status_by_checkout_id: dict[str, ProviderStatusResult] = {}
        self.raise_on_checkout_id: dict[str, Exception] = {}

    def initiate_stk_push(
        self,
        config: GatewayCredentialsConfig,
        request: StkPushRequest,
    ) -> ProviderInitiationResult:
        self.initiate_calls += 1
        suffix = uuid4().hex[:10].upper()
        return ProviderInitiationResult(
            accepted=True,
            checkout_request_id=f"ws_CO_{suffix}",
            merchant_request_id=f"mr_{suffix}",
            response_code="0",
            response_description="Success. Request accepted for processing",
        )

    def query_transaction_status(
        self,
        config: GatewayCredentialsConfig,
        checkout_request_id: str,
    ) -> ProviderStatusResult:
        self.status_calls += 1
        if checkout_request_id in self.raise_on_checkout_id:
            raise self.raise_on_checkout_id[checkout_request_id]
        if checkout_request_id in self.status_by_checkout_id:
            return self.status_by_checkout_id[checkout_request_id]
        return self.next_status_result

    def parse_stk_callback(self, raw_payload: dict[str, Any]) -> ParsedPaymentCallback:
        return self._real.parse_stk_callback(raw_payload)


def _daraja_callback_payload(
    *,
    checkout_request_id: str,
    result_code: int,
    result_desc: str,
    amount: str | None = None,
    receipt_number: str | None = None,
    phone: str = "254712345678",
    merchant_request_id: str | None = None,
) -> dict[str, Any]:
    resolved_mr = merchant_request_id or checkout_request_id.replace("ws_CO_", "mr_")
    stk: dict[str, Any] = {
        "MerchantRequestID": resolved_mr,
        "CheckoutRequestID": checkout_request_id,
        "ResultCode": result_code,
        "ResultDesc": result_desc,
    }
    if result_code == 0:
        stk["CallbackMetadata"] = {
            "Item": [
                {"Name": "Amount", "Value": float(amount) if amount is not None else 0},
                {"Name": "MpesaReceiptNumber", "Value": receipt_number},
                {"Name": "TransactionDate", "Value": 20261127012000},
                {"Name": "PhoneNumber", "Value": int(phone)},
            ]
        }
    return {"Body": {"stkCallback": stk}}


@pytest.fixture(scope="module")
def m9_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=2, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for Milestone 9 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m9_session_factory(m9_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m9_engine)


@pytest.fixture()
def m9_stub_adapter() -> StubDarajaAdapter:
    return StubDarajaAdapter()


@pytest.fixture()
def m9_client(
    m9_session_factory: sessionmaker[Session],
    m9_stub_adapter: StubDarajaAdapter,
) -> TestClient:
    base = get_settings()
    enc_key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    settings = Settings(
        app_name="WiFiFlow M9 Test API",
        app_env="test",
        database_url=base.database_url,
        redis_url="redis://127.0.0.1:1/0",
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        credential_encryption_key=enc_key,
        credential_key_version=1,
        cookie_secure=False,
        auth_expose_dev_tokens=True,
    )
    app = create_app(settings)
    login_throttler = LoginThrottler(settings)
    app.dependency_overrides[get_db_session_factory] = lambda: m9_session_factory
    app.dependency_overrides[get_login_throttler] = lambda: login_throttler
    app.dependency_overrides[get_payment_adapter] = lambda: m9_stub_adapter
    return TestClient(app)


@pytest.fixture()
def m9_two_isps(
    m9_client: TestClient,
    m9_session_factory: sessionmaker[Session],
) -> Iterator[dict[str, Any]]:
    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m9-admin-{suffix}@example.com"
    owner_a_email = f"m9-owner-a-{suffix}@example.com"
    owner_b_email = f"m9-owner-b-{suffix}@example.com"
    plan_code = f"m9-plan-{suffix}"
    slug_a = f"m9-isp-a-{suffix}"
    slug_b = f"m9-isp-b-{suffix}"

    with m9_session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M9 Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        session.add(admin)
        session.flush()
        admin_id = admin.id

    admin_tok = m9_client.post(
        "/api/v1/auth/token",
        json={"email": admin_email, "password": password},
    ).json()["access_token"]
    admin_headers = {"Authorization": f"Bearer {admin_tok}"}

    plan_res = m9_client.post(
        "/api/v1/platform/saas-plans",
        headers=admin_headers,
        json={
            "code": plan_code,
            "name": "M9 Plan",
            "monthly_price": "5000.00",
            "currency_code": "KES",
        },
    )
    assert plan_res.status_code == 201
    plan_id = plan_res.json()["id"]

    t_a_res = m9_client.post(
        "/api/v1/platform/tenants",
        headers=admin_headers,
        json={
            "name": "M9 ISP Alpha",
            "slug": slug_a,
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_a_email,
            "owner_full_name": "Alpha Owner",
            "owner_password": password,
        },
    )
    assert t_a_res.status_code == 201
    tenant_a_id = UUID(t_a_res.json()["tenant"]["id"])

    t_b_res = m9_client.post(
        "/api/v1/platform/tenants",
        headers=admin_headers,
        json={
            "name": "M9 ISP Beta",
            "slug": slug_b,
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_b_email,
            "owner_full_name": "Beta Owner",
            "owner_password": password,
        },
    )
    assert t_b_res.status_code == 201
    tenant_b_id = UUID(t_b_res.json()["tenant"]["id"])

    tok_a = m9_client.post(
        "/api/v1/auth/token",
        json={"email": owner_a_email, "password": password},
    ).json()["access_token"]
    tok_b = m9_client.post(
        "/api/v1/auth/token",
        json={"email": owner_b_email, "password": password},
    ).json()["access_token"]

    headers_a = {"Authorization": f"Bearer {tok_a}"}
    headers_b = {"Authorization": f"Bearer {tok_b}"}

    # Create a customer, bandwidth profile, and internet package for Tenant A
    cust_res = m9_client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={
            "customer_code": f"CUST-{suffix}",
            "customer_type": "REGISTERED",
            "full_name": "Jane Wanjiku",
            "primary_phone_e164": "+254712345678",
        },
    )
    assert cust_res.status_code == 201
    customer_a_id = cust_res.json()["id"]

    bw_res = m9_client.post(
        "/api/v1/bandwidth-profiles",
        headers=headers_a,
        json={
            "name": "M9 10Mbps",
            "code": f"m9-10m-{suffix}",
            "download_kbps": 10240,
            "upload_kbps": 5120,
        },
    )
    assert bw_res.status_code == 201
    bw_id = bw_res.json()["id"]

    pkg_res = m9_client.post(
        "/api/v1/internet-packages",
        headers=headers_a,
        json={
            "bandwidth_profile_id": bw_id,
            "name": "M9 Weekly 500",
            "code": f"m9-weekly-{suffix}",
            "package_type": "UNLIMITED",
            "price": "500.00",
            "currency_code": "KES",
            "validity_minutes": 10080,
            "validity_start_policy": "PAYMENT_CONFIRMATION",
            "is_unlimited": True,
            "fair_usage_policy": "Standard fair usage policy.",
            "concurrent_session_limit": 1,
            "renewal_policy": "MANUAL",
        },
    )
    assert pkg_res.status_code == 201
    package_a_id = pkg_res.json()["id"]

    yield {
        "admin_id": admin_id,
        "tenant_a_id": tenant_a_id,
        "tenant_b_id": tenant_b_id,
        "headers_a": headers_a,
        "headers_b": headers_b,
        "customer_a_id": customer_a_id,
        "package_a_id": package_a_id,
    }

    # Cleanup in FK-safe order using platform admin context
    admin_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M9 test cleanup")
    with platform_admin_transaction(m9_session_factory, admin_ctx, record_audit=False) as session:
        tids = [tenant_a_id, tenant_b_id]
        for tbl in (
            "outbox_events",
            "payment_refunds",
            "payment_reconciliations",
            "receipts",
            "payment_allocations",
            "payments",
            "payment_callbacks",
            "payment_intents",
            "payment_gateway_accounts",
            "package_snapshots",
            "internet_packages",
            "bandwidth_profiles",
            "customer_contacts",
            "network_accounts",
            "customers",
            "tenant_subscriptions",
            "tenant_settings",
            "tenant_domains",
            "user_roles",
            "tenant_memberships",
        ):
            session.execute(
                text(f"DELETE FROM public.{tbl} WHERE tenant_id = ANY(:tids)"),
                {"tids": tids},
            )
        session.execute(
            text("DELETE FROM audit.audit_logs WHERE tenant_id = ANY(:tids)"),
            {"tids": tids},
        )
        session.execute(
            text("DELETE FROM public.tenants WHERE id = ANY(:tids)"),
            {"tids": tids},
        )
        session.execute(
            text("DELETE FROM public.saas_plans WHERE id = :pid"),
            {"pid": UUID(plan_id)},
        )


def test_m9_mpesa_end_to_end_lifecycle_overpayment_immutability_and_isolation(
    m9_client: TestClient,
    m9_session_factory: sessionmaker[Session],
    m9_stub_adapter: StubDarajaAdapter,
    m9_two_isps: dict[str, Any],
) -> None:
    headers_a = m9_two_isps["headers_a"]
    headers_b = m9_two_isps["headers_b"]
    tenant_a_id: UUID = m9_two_isps["tenant_a_id"]
    customer_a_id: str = m9_two_isps["customer_a_id"]
    package_a_id: str = m9_two_isps["package_a_id"]

    # 1. Gateway registration, AES-256-GCM encryption & secret redaction
    gw_a_res = m9_client.post(
        "/api/v1/payments/gateways",
        headers=headers_a,
        json={
            "provider_code": "MPESA_DARAJA",
            "environment": "SANDBOX",
            "shortcode": "174379",
            "shortcode_type": "PAYBILL",
            "callback_base_url": "https://api.wiflow.test",
            "consumer_key": "SUPER_SECRET_KEY_A",
            "consumer_secret": "SUPER_SECRET_VAL_A",
            "passkey": "SUPER_SECRET_PASSKEY_A",
        },
    )
    assert gw_a_res.status_code == 201
    gw_a_body = gw_a_res.json()
    gw_a_id = gw_a_body["id"]
    gw_a_callback_url: str = gw_a_body["callback_url"]
    gw_a_secret = gw_a_callback_url.rsplit("/", 1)[-1]
    assert "SUPER_SECRET" not in str(gw_a_body)
    assert "credentials_ciphertext" not in gw_a_body
    assert "callback_secret_hash" not in gw_a_body

    # Verify DB ciphertext does not contain plaintext secrets
    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    with tenant_scoped_transaction(m9_session_factory, ctx_a) as session:
        gw_row = session.scalar(
            select(PaymentGatewayAccount).where(PaymentGatewayAccount.id == UUID(gw_a_id))
        )
        assert gw_row is not None
        assert b"SUPER_SECRET_KEY_A" not in gw_row.credentials_ciphertext
        assert b"SUPER_SECRET_PASSKEY_A" not in gw_row.credentials_ciphertext
        assert gw_a_secret not in gw_row.callback_secret_hash

    # Tenant B registers its own gateway and cannot see Tenant A's gateway
    gw_b_res = m9_client.post(
        "/api/v1/payments/gateways",
        headers=headers_b,
        json={
            "provider_code": "MPESA_DARAJA",
            "environment": "SANDBOX",
            "shortcode": "600999",
            "shortcode_type": "TILL",
            "callback_base_url": "https://api.wiflow.test",
            "consumer_key": "KEY_B_1234",
            "consumer_secret": "SEC_B_1234",
            "passkey": "PASS_B_1234",
        },
    )
    assert gw_b_res.status_code == 201
    gw_b_id = gw_b_res.json()["id"]
    gw_b_secret = gw_b_res.json()["callback_url"].rsplit("/", 1)[-1]

    list_b = m9_client.get("/api/v1/payments/gateways", headers=headers_b).json()
    assert all(row["id"] != gw_a_id for row in list_b)

    # 2. STK Push initiation, idempotency replay & 409 conflict
    stk_payload = {
        "gateway_account_id": gw_a_id,
        "customer_id": customer_a_id,
        "internet_package_id": package_a_id,
        "expected_amount": "500.00",
        "currency_code": "KES",
        "payer_phone_e164": "+254712345678",
        "description": "Weekly 500",
    }
    idem_exact = f"idem-exact-{uuid4().hex[:8]}"
    stk_res = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": idem_exact},
        json=stk_payload,
    )
    assert stk_res.status_code == 201
    intent_exact = stk_res.json()
    assert intent_exact["status"] == "PENDING_CONFIRMATION"  # NEVER CONFIRMED on STK accept!
    assert intent_exact["package_snapshot_id"] is not None
    assert m9_stub_adapter.initiate_calls == 1

    # Replay same Idempotency-Key -> returns same intent, no duplicate Daraja call
    stk_replay = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": idem_exact},
        json=stk_payload,
    )
    assert stk_replay.status_code == 201
    assert stk_replay.json()["id"] == intent_exact["id"]
    assert m9_stub_adapter.initiate_calls == 1

    # Conflict: same Idempotency-Key with different amount -> 409
    stk_conflict = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": idem_exact},
        json={**stk_payload, "expected_amount": "999.00"},
    )
    assert stk_conflict.status_code == 409

    # Zero payments/outbox events exist before callback
    assert m9_client.get("/api/v1/payments", headers=headers_a).json() == []
    assert m9_client.get("/api/v1/payments/outbox", headers=headers_a).json() == []

    # 3. Callback auth failure (401) & cross-tenant isolation (404)
    exact_cb_body = _daraja_callback_payload(
        checkout_request_id=intent_exact["provider_checkout_request_id"],
        result_code=0,
        result_desc="The service request is processed successfully.",
        amount="500.00",
        receipt_number=f"EXACT{uuid4().hex[:6].upper()}",
    )
    bad_secret_res = m9_client.post(
        f"/api/v1/payments/callbacks/mpesa/{gw_a_id}/wrong-secret-value",
        json=exact_cb_body,
    )
    assert bad_secret_res.status_code == 401

    cross_tenant_res = m9_client.post(
        f"/api/v1/payments/callbacks/mpesa/{gw_b_id}/{gw_b_secret}",
        json=exact_cb_body,
    )
    assert cross_tenant_res.status_code == 404

    # 4. Exact payment callback + replay idempotency
    cb_exact_res = m9_client.post(
        f"/api/v1/payments/callbacks/mpesa/{gw_a_id}/{gw_a_secret}",
        json=exact_cb_body,
    )
    assert cb_exact_res.status_code == 200
    cb_exact_data = cb_exact_res.json()
    assert cb_exact_data["already_processed"] is False
    assert cb_exact_data["intent_status"] == "CONFIRMED"
    assert cb_exact_data["settlement_status"] == "CONFIRMED"
    exact_payment_id = cb_exact_data["payment_id"]

    # Replay identical callback -> already_processed=True, zero duplicates
    cb_exact_replay = m9_client.post(
        f"/api/v1/payments/callbacks/mpesa/{gw_a_id}/{gw_a_secret}",
        json=exact_cb_body,
    )
    assert cb_exact_replay.status_code == 200
    assert cb_exact_replay.json()["already_processed"] is True
    assert cb_exact_replay.json()["payment_id"] == exact_payment_id

    allocs_exact = m9_client.get(
        f"/api/v1/payments/{exact_payment_id}/allocations", headers=headers_a
    ).json()
    assert len(allocs_exact) == 1
    assert allocs_exact[0]["allocation_type"] == "PACKAGE_PURCHASE"
    assert Decimal(allocs_exact[0]["amount"]) == Decimal("500.00")

    # 5. Overpayment (Approved Option 1 — requires independently verified amount) + replay
    over_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-over-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    over_receipt = f"OVER{uuid4().hex[:6].upper()}"
    m9_stub_adapter.status_by_checkout_id[over_intent["provider_checkout_request_id"]] = (
        ProviderStatusResult(
            reachable=True,
            settled=True,
            failed=False,
            result_code=0,
            result_desc="The service request is processed successfully.",
            provider_transaction_ref=over_receipt,
            amount=Decimal("650.00"),
        )
    )
    over_cb_body = _daraja_callback_payload(
        checkout_request_id=over_intent["provider_checkout_request_id"],
        result_code=0,
        result_desc="The service request is processed successfully.",
        amount="650.00",
        receipt_number=over_receipt,
    )
    cb_over = m9_client.post(
        f"/api/v1/payments/callbacks/mpesa/{gw_a_id}/{gw_a_secret}",
        json=over_cb_body,
    )
    assert cb_over.status_code == 200
    over_data = cb_over.json()
    assert over_data["already_processed"] is False
    assert over_data["intent_status"] == "CONFIRMED"
    assert over_data["settlement_status"] == "OVERPAID"
    over_payment_id = over_data["payment_id"]

    # Replay overpayment callback -> idempotent, zero duplicate allocations/reconciliations/outbox
    cb_over_replay = m9_client.post(
        f"/api/v1/payments/callbacks/mpesa/{gw_a_id}/{gw_a_secret}",
        json=over_cb_body,
    )
    assert cb_over_replay.status_code == 200
    assert cb_over_replay.json()["already_processed"] is True

    over_allocs = m9_client.get(
        f"/api/v1/payments/{over_payment_id}/allocations", headers=headers_a
    ).json()
    assert len(over_allocs) == 2
    alloc_by_type = {a["allocation_type"]: a for a in over_allocs}
    assert Decimal(alloc_by_type["PACKAGE_PURCHASE"]["amount"]) == Decimal("500.00")
    assert Decimal(alloc_by_type["OVERPAYMENT_CREDIT"]["amount"]) == Decimal("150.00")
    assert alloc_by_type["OVERPAYMENT_CREDIT"]["customer_id"] == customer_a_id

    recons = m9_client.get("/api/v1/payments/reconciliations", headers=headers_a).json()
    over_recons = [
        r
        for r in recons
        if r["payment_id"] == over_payment_id and r["reconciliation_type"] == "OVERPAYMENT_EXCESS"
    ]
    assert len(over_recons) == 1
    assert over_recons[0]["status"] == "OPEN"
    assert Decimal(over_recons[0]["discrepancy_amount"]) == Decimal("150.00")

    outbox_rows = m9_client.get("/api/v1/payments/outbox", headers=headers_a).json()
    over_outbox = [e for e in outbox_rows if e["aggregate_id"] == over_payment_id]
    assert len(over_outbox) == 1
    assert over_outbox[0]["event_type"] == "payment.confirmed"
    assert over_outbox[0]["payload_json"]["settlement_status"] == "OVERPAID"

    # Verify zero auto-refunds were created for overpayment
    with tenant_scoped_transaction(m9_session_factory, ctx_a) as session:
        auto_refunds = session.scalars(
            select(PaymentRefund).where(PaymentRefund.payment_id == UUID(over_payment_id))
        ).all()
        assert len(auto_refunds) == 0

    # 6. Underpayment (independently verified shortfall) -> UNDERPAID, RECONCILIATION_REQUIRED
    under_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-under-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    under_receipt = f"UNDER{uuid4().hex[:6].upper()}"
    m9_stub_adapter.status_by_checkout_id[under_intent["provider_checkout_request_id"]] = (
        ProviderStatusResult(
            reachable=True,
            settled=True,
            failed=False,
            result_code=0,
            result_desc="Processed",
            provider_transaction_ref=under_receipt,
            amount=Decimal("300.00"),
        )
    )
    under_cb = m9_client.post(
        f"/api/v1/payments/callbacks/mpesa/{gw_a_id}/{gw_a_secret}",
        json=_daraja_callback_payload(
            checkout_request_id=under_intent["provider_checkout_request_id"],
            result_code=0,
            result_desc="Processed",
            amount="300.00",
            receipt_number=under_receipt,
        ),
    )
    assert under_cb.status_code == 200
    under_data = under_cb.json()
    assert under_data["intent_status"] == "RECONCILIATION_REQUIRED"
    assert under_data["settlement_status"] == "UNDERPAID"
    under_payment_id = under_data["payment_id"]
    assert (
        m9_client.get(f"/api/v1/payments/{under_payment_id}/allocations", headers=headers_a).json()
        == []
    )
    outbox_after_under = m9_client.get("/api/v1/payments/outbox", headers=headers_a).json()
    under_events = [e for e in outbox_after_under if e["aggregate_id"] == under_payment_id]
    assert len(under_events) == 1
    assert under_events[0]["event_type"] == "payment.reconciliation_required"

    # 7. Failed callback (ResultCode=1032) & Late callback (after expiry)
    fail_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-fail-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    m9_stub_adapter.status_by_checkout_id[fail_intent["provider_checkout_request_id"]] = (
        ProviderStatusResult(
            reachable=True,
            settled=False,
            failed=True,
            result_code=1032,
            result_desc="Request cancelled by user",
        )
    )
    fail_cb = m9_client.post(
        f"/api/v1/payments/callbacks/mpesa/{gw_a_id}/{gw_a_secret}",
        json=_daraja_callback_payload(
            checkout_request_id=fail_intent["provider_checkout_request_id"],
            result_code=1032,
            result_desc="Request cancelled by user",
        ),
    )
    assert fail_cb.status_code == 200
    assert fail_cb.json()["intent_status"] == "FAILED"
    assert fail_cb.json()["payment_id"] is None

    late_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-late-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    with tenant_scoped_transaction(m9_session_factory, ctx_a) as session:
        row_late = session.scalar(
            select(PaymentIntent).where(PaymentIntent.id == UUID(late_intent["id"]))
        )
        assert row_late is not None
        row_late.status = "EXPIRED"
        row_late.expires_at = datetime.now(UTC) - timedelta(minutes=30)
        session.flush()

    late_cb = m9_client.post(
        f"/api/v1/payments/callbacks/mpesa/{gw_a_id}/{gw_a_secret}",
        json=_daraja_callback_payload(
            checkout_request_id=late_intent["provider_checkout_request_id"],
            result_code=0,
            result_desc="Processed late",
            amount="500.00",
            receipt_number=f"LATE{uuid4().hex[:6].upper()}",
        ),
    )
    assert late_cb.status_code == 200
    assert late_cb.json()["intent_status"] == "RECONCILIATION_REQUIRED"
    assert late_cb.json()["payment_id"] is not None

    # 8. DB-level append-only immutability via PostgreSQL FORCE RLS
    with tenant_scoped_transaction(m9_session_factory, ctx_a) as session:
        updated_pay = (
            session.execute(
                text("UPDATE public.payments SET amount = 1.00 WHERE id = :pid RETURNING id"),
                {"pid": UUID(exact_payment_id)},
            )
            .scalars()
            .all()
        )
        assert updated_pay == []

        updated_alloc = (
            session.execute(
                text(
                    "UPDATE public.payment_allocations SET amount = 1.00 "
                    "WHERE payment_id = :pid RETURNING id"
                ),
                {"pid": UUID(exact_payment_id)},
            )
            .scalars()
            .all()
        )
        assert updated_alloc == []

        updated_rcp = (
            session.execute(
                text(
                    "UPDATE public.receipts SET amount = 1.00 WHERE payment_id = :pid RETURNING id"
                ),
                {"pid": UUID(exact_payment_id)},
            )
            .scalars()
            .all()
        )
        assert updated_rcp == []

        rcp_count = session.scalars(
            select(Receipt).where(Receipt.payment_id == UUID(exact_payment_id))
        ).all()
        assert len(rcp_count) == 1

    # 9. Status-query reconciliation, manual resolution, immutable refunds & tenant isolation
    recon_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-recon-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    m9_stub_adapter.next_status_result = ProviderStatusResult(
        reachable=True,
        settled=True,
        failed=False,
        result_code=0,
        result_desc="Settled via query",
        provider_transaction_ref=f"QRY{uuid4().hex[:6].upper()}",
        amount=Decimal("500.00"),
    )
    sq_res = m9_client.post(
        f"/api/v1/payments/intents/{recon_intent['id']}/reconcile",
        headers=headers_a,
    )
    assert sq_res.status_code == 200
    assert sq_res.json()["reconciliation_type"] == "STATUS_QUERY"
    assert sq_res.json()["status"] == "RESOLVED"
    assert sq_res.json()["payment_id"] is not None

    # Resolve the open OVERPAYMENT_EXCESS item manually
    man_res = m9_client.post(
        "/api/v1/payments/reconciliations/manual",
        headers=headers_a,
        json={
            "reconciliation_id": over_recons[0]["id"],
            "status": "RESOLVED",
            "reason": "Confirmed excess credit retained for customer next renewal.",
        },
    )
    assert man_res.status_code == 200
    assert man_res.json()["status"] == "RESOLVED"
    assert man_res.json()["resolved_by_user_id"] is not None

    # Record immutable partial refund (150.00) and verify over-refund is rejected (422)
    ref_res = m9_client.post(
        f"/api/v1/payments/{over_payment_id}/refunds",
        headers=headers_a,
        json={
            "refund_type": "PARTIAL_REFUND",
            "amount": "150.00",
            "reason": "Customer requested refund of excess overpayment credit.",
            "provider_reference": "B2C-REF-001",
        },
    )
    assert ref_res.status_code == 201
    assert Decimal(ref_res.json()["amount"]) == Decimal("150.00")

    over_ref_res = m9_client.post(
        f"/api/v1/payments/{over_payment_id}/refunds",
        headers=headers_a,
        json={
            "refund_type": "PARTIAL_REFUND",
            "amount": "600.00",
            "reason": "Exceeds remaining refundable amount.",
        },
    )
    assert over_ref_res.status_code == 422

    # Tenant B cannot read or mutate Tenant A's payments
    assert m9_client.get("/api/v1/payments", headers=headers_b).json() == []
    assert (
        m9_client.get(
            f"/api/v1/payments/{exact_payment_id}/allocations", headers=headers_b
        ).status_code
        == 404
    )
    assert (
        m9_client.post(
            f"/api/v1/payments/{exact_payment_id}/refunds",
            headers=headers_b,
            json={"refund_type": "FULL_REFUND", "amount": "500.00", "reason": "Cross tenant"},
        ).status_code
        == 404
    )

    # Audit trail check (zero secret leakage)
    with tenant_scoped_transaction(m9_session_factory, ctx_a) as session:
        audit_rows = session.scalars(
            select(AuditLog).where(AuditLog.action.like("payment.%"))
        ).all()
        actions = {a.action for a in audit_rows}
        assert "payment.gateway_configured" in actions
        assert "payment.stk_push_initiated" in actions
        assert "payment.settled" in actions
        assert "payment.reconciliation_status_query" in actions
        assert "payment.reconciliation_manual" in actions
        assert "payment.refund_recorded" in actions
        for a in audit_rows:
            assert "SUPER_SECRET" not in str(a.metadata_json)


def test_m9_payment_confirmation_remains_durable_when_downstream_provisioning_fails(
    m9_client: TestClient,
    m9_session_factory: sessionmaker[Session],
    m9_two_isps: dict[str, Any],
) -> None:
    """Prove payment ledger, allocations, receipt, and outbox survive downstream failure."""
    headers_a = m9_two_isps["headers_a"]
    tenant_a_id: UUID = m9_two_isps["tenant_a_id"]
    customer_a_id: str = m9_two_isps["customer_a_id"]
    package_a_id: str = m9_two_isps["package_a_id"]

    gw_res = m9_client.post(
        "/api/v1/payments/gateways",
        headers=headers_a,
        json={
            "provider_code": "MPESA_DARAJA",
            "environment": "SANDBOX",
            "shortcode": "174379",
            "shortcode_type": "PAYBILL",
            "callback_base_url": "https://api.wiflow.test",
            "consumer_key": "DURABILITY_KEY",
            "consumer_secret": "DURABILITY_SEC",
            "passkey": "DURABILITY_PASS",
        },
    )
    assert gw_res.status_code == 201
    gw_id = gw_res.json()["id"]
    gw_secret = gw_res.json()["callback_url"].rsplit("/", 1)[-1]

    intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-dur-{uuid4().hex[:8]}"},
        json={
            "gateway_account_id": gw_id,
            "customer_id": customer_a_id,
            "internet_package_id": package_a_id,
            "expected_amount": "500.00",
            "currency_code": "KES",
            "payer_phone_e164": "+254712345678",
            "description": "Durability test",
        },
    ).json()

    cb_res = m9_client.post(
        f"/api/v1/payments/callbacks/mpesa/{gw_id}/{gw_secret}",
        json=_daraja_callback_payload(
            checkout_request_id=intent["provider_checkout_request_id"],
            result_code=0,
            result_desc="Processed",
            amount="500.00",
            receipt_number=f"DUR{uuid4().hex[:6].upper()}",
        ),
    )
    assert cb_res.status_code == 200
    payment_id = UUID(cb_res.json()["payment_id"])

    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )

    # Simulate a downstream provisioning consumer reading the outbox event and crashing
    # mid-transaction (e.g., FreeRADIUS/router provisioning unreachable).
    with (
        pytest.raises(RuntimeError, match="Simulated downstream RADIUS provisioning failure"),
        tenant_scoped_transaction(m9_session_factory, ctx_a) as session,
    ):
        event = session.scalar(
            select(OutboxEvent)
            .where(
                OutboxEvent.aggregate_id == str(payment_id),
                OutboxEvent.event_type == "payment.confirmed",
            )
            .with_for_update()
        )
        assert event is not None
        assert event.status == "PENDING"
        event.attempts += 1
        session.flush()
        raise RuntimeError("Simulated downstream RADIUS provisioning failure")

    # Verify payment confirmation, allocations, receipt, intent, and retryable outbox
    # event all remain completely intact and durable after downstream rollback.
    with tenant_scoped_transaction(m9_session_factory, ctx_a) as session:
        persisted_payment = session.scalar(select(Payment).where(Payment.id == payment_id))
        assert persisted_payment is not None
        assert persisted_payment.settlement_status == "CONFIRMED"
        assert persisted_payment.amount == Decimal("500.00")

        persisted_intent = session.scalar(
            select(PaymentIntent).where(PaymentIntent.id == UUID(intent["id"]))
        )
        assert persisted_intent is not None
        assert persisted_intent.status == "CONFIRMED"

        persisted_allocs = session.scalars(
            select(PaymentAllocation).where(PaymentAllocation.payment_id == payment_id)
        ).all()
        assert len(persisted_allocs) == 1
        assert persisted_allocs[0].allocation_type == "PACKAGE_PURCHASE"

        persisted_receipt = session.scalar(select(Receipt).where(Receipt.payment_id == payment_id))
        assert persisted_receipt is not None
        assert persisted_receipt.amount == Decimal("500.00")

        persisted_outbox = session.scalar(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_id == str(payment_id),
                OutboxEvent.event_type == "payment.confirmed",
            )
        )
        assert persisted_outbox is not None
        assert persisted_outbox.status == "PENDING"
        assert persisted_outbox.published_at is None
        assert persisted_outbox.attempts == 0


def test_m9_callback_security_provider_verification_and_log_redaction(
    m9_client: TestClient,
    m9_session_factory: sessionmaker[Session],
    m9_stub_adapter: StubDarajaAdapter,
    m9_two_isps: dict[str, Any],
) -> None:
    """Verify Daraja trust model: independent STK Query verification, field checks & redaction."""
    headers_a = m9_two_isps["headers_a"]
    tenant_a_id: UUID = m9_two_isps["tenant_a_id"]
    customer_a_id: str = m9_two_isps["customer_a_id"]
    package_a_id: str = m9_two_isps["package_a_id"]

    gw_res = m9_client.post(
        "/api/v1/payments/gateways",
        headers=headers_a,
        json={
            "provider_code": "MPESA_DARAJA",
            "environment": "SANDBOX",
            "shortcode": "174379",
            "shortcode_type": "PAYBILL",
            "callback_base_url": "https://api.wiflow.test",
            "consumer_key": "SEC_KEY_999",
            "consumer_secret": "SEC_VAL_999",
            "passkey": "SEC_PASS_999",
        },
    )
    assert gw_res.status_code == 201
    gw_id = gw_res.json()["id"]
    gw_secret = gw_res.json()["callback_url"].rsplit("/", 1)[-1]
    cb_url = f"/api/v1/payments/callbacks/mpesa/{gw_id}/{gw_secret}"

    stk_payload = {
        "gateway_account_id": gw_id,
        "customer_id": customer_a_id,
        "internet_package_id": package_a_id,
        "expected_amount": "500.00",
        "currency_code": "KES",
        "payer_phone_e164": "+254712345678",
        "description": "Security test",
    }

    # 1. Fabricated ResultCode=0 callback (Daraja STK Query says transaction was cancelled)
    fab_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-fab-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    fab_checkout = fab_intent["provider_checkout_request_id"]
    m9_stub_adapter.status_by_checkout_id[fab_checkout] = ProviderStatusResult(
        reachable=True,
        settled=False,
        failed=True,
        result_code=1032,
        result_desc="Request cancelled by user",
    )
    fab_res = m9_client.post(
        cb_url,
        json=_daraja_callback_payload(
            checkout_request_id=fab_checkout,
            result_code=0,
            result_desc="Forged success",
            amount="500.00",
            receipt_number=f"FORGE{uuid4().hex[:6].upper()}",
        ),
    )
    assert fab_res.status_code == 200
    assert fab_res.json()["verification_status"] == "REJECTED"
    assert fab_res.json()["intent_status"] == "RECONCILIATION_REQUIRED"
    assert fab_res.json()["payment_id"] is None

    # 2. Mismatched amount between callback (500.00) and Daraja verification (100.00)
    mis_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-mis-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    mis_checkout = mis_intent["provider_checkout_request_id"]
    m9_stub_adapter.status_by_checkout_id[mis_checkout] = ProviderStatusResult(
        reachable=True,
        settled=True,
        failed=False,
        result_code=0,
        result_desc="Processed",
        amount=Decimal("100.00"),
    )
    mis_res = m9_client.post(
        cb_url,
        json=_daraja_callback_payload(
            checkout_request_id=mis_checkout,
            result_code=0,
            result_desc="Processed",
            amount="500.00",
            receipt_number=f"MISMT{uuid4().hex[:6].upper()}",
        ),
    )
    assert mis_res.status_code == 200
    assert mis_res.json()["verification_status"] == "REJECTED"
    assert mis_res.json()["intent_status"] == "RECONCILIATION_REQUIRED"
    assert mis_res.json()["payment_id"] is None

    # 3. Incorrect CheckoutRequestID (404), mismatched MerchantRequestID (400), bad receipt (400)
    bad_co = m9_client.post(
        cb_url,
        json=_daraja_callback_payload(
            checkout_request_id="ws_CO_NONEXISTENT999",
            result_code=0,
            result_desc="Processed",
            amount="500.00",
            receipt_number="VALIDREF123",
        ),
    )
    assert bad_co.status_code == 404

    val_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-val-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    val_checkout = val_intent["provider_checkout_request_id"]

    bad_mr = m9_client.post(
        cb_url,
        json=_daraja_callback_payload(
            checkout_request_id=val_checkout,
            merchant_request_id="mr_WRONG_MERCHANT_ID",
            result_code=0,
            result_desc="Processed",
            amount="500.00",
            receipt_number="VALIDREF456",
        ),
    )
    assert bad_mr.status_code == 400

    bad_ref = m9_client.post(
        cb_url,
        json=_daraja_callback_payload(
            checkout_request_id=val_checkout,
            result_code=0,
            result_desc="Processed",
            amount="500.00",
            receipt_number="bad!",
        ),
    )
    # Provider confirmed ResultCode=0 -> never discard malformed metadata; route to reconciliation.
    assert bad_ref.status_code == 200
    assert bad_ref.json()["verification_status"] == "RECONCILIATION_REQUIRED"
    assert bad_ref.json()["intent_status"] == "RECONCILIATION_REQUIRED"
    assert bad_ref.json()["payment_id"] is None

    # Use a fresh intent for provider-unreachable / recovery test below.
    val_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-val2-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    val_checkout = val_intent["provider_checkout_request_id"]

    bad_amt = m9_client.post(
        cb_url,
        json=_daraja_callback_payload(
            checkout_request_id=val_checkout,
            result_code=0,
            result_desc="Processed",
            amount="-50.00",
            receipt_number="VALIDREF789",
        ),
    )
    assert bad_amt.status_code == 200
    assert bad_amt.json()["verification_status"] == "RECONCILIATION_REQUIRED"
    assert bad_amt.json()["payment_id"] is None

    val_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-val3-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    val_checkout = val_intent["provider_checkout_request_id"]

    # 4. Provider-query failure (unreachable) & inconclusive (pending) -> NOT settled,
    #    then cleanly settles on retry once provider becomes reachable and confirms!
    m9_stub_adapter.status_by_checkout_id[val_checkout] = ProviderStatusResult(
        reachable=False,
        settled=False,
        failed=False,
        result_desc="Status query error: ConnectTimeout",
    )
    retry_receipt = f"RETRY{uuid4().hex[:6].upper()}"
    retry_payload = _daraja_callback_payload(
        checkout_request_id=val_checkout,
        result_code=0,
        result_desc="Processed",
        amount="500.00",
        receipt_number=retry_receipt,
    )
    unreach_res = m9_client.post(cb_url, json=retry_payload)
    assert unreach_res.status_code == 200
    assert unreach_res.json()["verification_status"] == "INCONCLUSIVE"
    assert unreach_res.json()["intent_status"] == "RECONCILIATION_REQUIRED"
    assert unreach_res.json()["payment_id"] is None

    # 4b. Provider-query timeout exception -> safely treated as INCONCLUSIVE (no settlement)
    to_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-to-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    to_checkout = to_intent["provider_checkout_request_id"]
    m9_stub_adapter.raise_on_checkout_id[to_checkout] = TimeoutError("Daraja query timed out")
    to_res = m9_client.post(
        cb_url,
        json=_daraja_callback_payload(
            checkout_request_id=to_checkout,
            result_code=0,
            result_desc="Processed",
            amount="500.00",
            receipt_number=f"TIMEO{uuid4().hex[:6].upper()}",
        ),
    )
    assert to_res.status_code == 200
    assert to_res.json()["verification_status"] == "INCONCLUSIVE"
    assert to_res.json()["intent_status"] == "RECONCILIATION_REQUIRED"
    assert to_res.json()["payment_id"] is None

    # Confirm zero payments and zero payment.confirmed events exist across all 4 failed/inconclusive
    assert m9_client.get("/api/v1/payments", headers=headers_a).json() == []
    outbox_before = m9_client.get("/api/v1/payments/outbox", headers=headers_a).json()
    assert all(e["event_type"] != "payment.confirmed" for e in outbox_before)

    # Provider recovers and confirms settlement -> retry succeeds atomically!
    m9_stub_adapter.status_by_checkout_id[val_checkout] = ProviderStatusResult(
        reachable=True,
        settled=True,
        failed=False,
        result_code=0,
        result_desc="The service request is processed successfully.",
        provider_transaction_ref=retry_receipt,
        amount=Decimal("500.00"),
    )
    ok_res = m9_client.post(cb_url, json=retry_payload)
    assert ok_res.status_code == 200
    assert ok_res.json()["verification_status"] == "VERIFIED"
    assert ok_res.json()["intent_status"] == "CONFIRMED"
    assert ok_res.json()["payment_id"] is not None

    # 5. Replay attempt on verified callback -> already_processed=True, NO extra provider query
    calls_before_replay = m9_stub_adapter.status_calls
    replay_res = m9_client.post(cb_url, json=retry_payload)
    assert replay_res.status_code == 200
    assert replay_res.json()["already_processed"] is True
    assert replay_res.json()["payment_id"] == ok_res.json()["payment_id"]
    assert m9_stub_adapter.status_calls == calls_before_replay

    # Verify audit events for rejected and inconclusive verifications
    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    with tenant_scoped_transaction(m9_session_factory, ctx_a) as session:
        audit_actions = {
            a.action
            for a in session.scalars(
                select(AuditLog).where(AuditLog.action.like("payment.%"))
            ).all()
        }
        assert "payment.callback_verification_failed" in audit_actions
        assert "payment.callback_verification_inconclusive" in audit_actions

    # 6. Log redaction: callback secret is scrubbed from application/access log output
    sample_line = (
        f"POST https://api.wiflow.test/api/v1/payments/callbacks/mpesa/{gw_id}/{gw_secret} 200"
    )
    redacted = redact_sensitive_urls(sample_line)
    assert gw_secret not in redacted
    assert f"/payments/callbacks/mpesa/{gw_id}/[REDACTED]" in redacted

    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="HTTP Request: %s",
        args=(sample_line,),
        exc_info=None,
    )
    CallbackSecretRedactionFilter().filter(record)
    formatted = JsonLogFormatter().format(record)
    assert gw_secret not in formatted
    assert "[REDACTED]" in formatted


def test_m9_concurrent_duplicate_callbacks_create_single_payment_and_outbox_event(
    m9_client: TestClient,
    m9_session_factory: sessionmaker[Session],
    m9_two_isps: dict[str, Any],
) -> None:
    """Fire 4 concurrent duplicate Daraja callbacks and prove strict single settlement."""
    headers_a = m9_two_isps["headers_a"]
    tenant_a_id: UUID = m9_two_isps["tenant_a_id"]
    customer_a_id: str = m9_two_isps["customer_a_id"]
    package_a_id: str = m9_two_isps["package_a_id"]

    gw_res = m9_client.post(
        "/api/v1/payments/gateways",
        headers=headers_a,
        json={
            "provider_code": "MPESA_DARAJA",
            "environment": "SANDBOX",
            "shortcode": "174379",
            "shortcode_type": "PAYBILL",
            "callback_base_url": "https://api.wiflow.test",
            "consumer_key": "CONC_KEY_1",
            "consumer_secret": "CONC_SEC_1",
            "passkey": "CONC_PASS_1",
        },
    )
    assert gw_res.status_code == 201
    gw_id = gw_res.json()["id"]
    gw_secret = gw_res.json()["callback_url"].rsplit("/", 1)[-1]
    cb_url = f"/api/v1/payments/callbacks/mpesa/{gw_id}/{gw_secret}"

    intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-conc-{uuid4().hex[:8]}"},
        json={
            "gateway_account_id": gw_id,
            "customer_id": customer_a_id,
            "internet_package_id": package_a_id,
            "expected_amount": "500.00",
            "currency_code": "KES",
            "payer_phone_e164": "+254712345678",
            "description": "Concurrency test",
        },
    ).json()

    receipt_ref = f"CONC{uuid4().hex[:6].upper()}"
    cb_payload = _daraja_callback_payload(
        checkout_request_id=intent["provider_checkout_request_id"],
        result_code=0,
        result_desc="The service request is processed successfully.",
        amount="500.00",
        receipt_number=receipt_ref,
    )

    barrier = threading.Barrier(4)

    def _send_callback(_idx: int) -> dict[str, Any]:
        barrier.wait(timeout=10)
        res = m9_client.post(cb_url, json=cb_payload)
        assert res.status_code == 200
        return dict(res.json())

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_send_callback, range(4)))

    processed_flags = [r["already_processed"] for r in results]
    assert processed_flags.count(False) == 1
    assert processed_flags.count(True) == 3
    payment_ids = {r["payment_id"] for r in results}
    assert len(payment_ids) == 1
    payment_id = UUID(next(iter(payment_ids)))

    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    with tenant_scoped_transaction(m9_session_factory, ctx_a) as session:
        payments = session.scalars(
            select(Payment).where(
                Payment.provider_transaction_ref == intent["provider_checkout_request_id"]
            )
        ).all()
        assert len(payments) == 1
        assert payments[0].callback_receipt_number == receipt_ref
        assert payments[0].receipt_verification_status == "UNVERIFIED_CALLBACK_METADATA"

        allocs = session.scalars(
            select(PaymentAllocation).where(PaymentAllocation.payment_id == payment_id)
        ).all()
        assert len(allocs) == 1

        receipts = session.scalars(select(Receipt).where(Receipt.payment_id == payment_id)).all()
        assert len(receipts) == 1

        outbox_rows = session.scalars(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_id == str(payment_id),
                OutboxEvent.event_type == "payment.confirmed",
            )
        ).all()
        assert len(outbox_rows) == 1


def test_m9_payment_integrity_callback_metadata_safeguards_and_reconciliation(
    m9_client: TestClient,
    m9_session_factory: sessionmaker[Session],
    m9_stub_adapter: StubDarajaAdapter,
    m9_two_isps: dict[str, Any],
) -> None:
    """Verify strict callback metadata trust boundary when STK Query returns status only."""
    headers_a = m9_two_isps["headers_a"]
    tenant_a_id: UUID = m9_two_isps["tenant_a_id"]
    customer_a_id: str = m9_two_isps["customer_a_id"]
    package_a_id: str = m9_two_isps["package_a_id"]

    gw_res = m9_client.post(
        "/api/v1/payments/gateways",
        headers=headers_a,
        json={
            "provider_code": "MPESA_DARAJA",
            "environment": "SANDBOX",
            "shortcode": "174379",
            "shortcode_type": "PAYBILL",
            "callback_base_url": "https://api.wiflow.test",
            "consumer_key": "INT_KEY_1",
            "consumer_secret": "INT_SEC_1",
            "passkey": "INT_PASS_1",
        },
    )
    assert gw_res.status_code == 201
    gw_id = gw_res.json()["id"]
    gw_secret = gw_res.json()["callback_url"].rsplit("/", 1)[-1]
    cb_url = f"/api/v1/payments/callbacks/mpesa/{gw_id}/{gw_secret}"

    stk_payload = {
        "gateway_account_id": gw_id,
        "customer_id": customer_a_id,
        "internet_package_id": package_a_id,
        "expected_amount": "500.00",
        "currency_code": "KES",
        "payer_phone_e164": "+254712345678",
        "description": "Integrity test",
    }

    # Standard Daraja STK Push Query response (ResultCode=0, NO amount/receipt/phone)
    status_only_ok = ProviderStatusResult(
        reachable=True,
        settled=True,
        failed=False,
        result_code=0,
        result_desc="The service request is processed successfully.",
    )

    # 1. Overpayment claim without independent amount verification -> NEVER create credit!
    unv_over_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-unv-over-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    unv_over_co = unv_over_intent["provider_checkout_request_id"]
    m9_stub_adapter.status_by_checkout_id[unv_over_co] = status_only_ok
    unv_over_cb = m9_client.post(
        cb_url,
        json=_daraja_callback_payload(
            checkout_request_id=unv_over_co,
            result_code=0,
            result_desc="Processed",
            amount="900.00",
            receipt_number=f"FAKEOV{uuid4().hex[:5].upper()}",
        ),
    )
    assert unv_over_cb.status_code == 200
    assert unv_over_cb.json()["verification_status"] == "RECONCILIATION_REQUIRED"
    assert unv_over_cb.json()["intent_status"] == "RECONCILIATION_REQUIRED"
    assert unv_over_cb.json()["payment_id"] is None

    # 2. Successful query with mismatched callback phone -> NEVER override intent phone!
    phone_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-phone-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    phone_co = phone_intent["provider_checkout_request_id"]
    m9_stub_adapter.status_by_checkout_id[phone_co] = status_only_ok
    phone_cb = m9_client.post(
        cb_url,
        json=_daraja_callback_payload(
            checkout_request_id=phone_co,
            result_code=0,
            result_desc="Processed",
            amount="500.00",
            receipt_number=f"PHNMIS{uuid4().hex[:5].upper()}",
            phone="254799999999",
        ),
    )
    assert phone_cb.status_code == 200
    assert phone_cb.json()["verification_status"] == "RECONCILIATION_REQUIRED"
    assert phone_cb.json()["intent_status"] == "RECONCILIATION_REQUIRED"
    assert phone_cb.json()["payment_id"] is None

    # 3. Successful query with fabricated receipt number (authoritative ref differs)
    ref_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-ref-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    ref_co = ref_intent["provider_checkout_request_id"]
    m9_stub_adapter.status_by_checkout_id[ref_co] = ProviderStatusResult(
        reachable=True,
        settled=True,
        failed=False,
        result_code=0,
        result_desc="Processed",
        provider_transaction_ref="AUTHREAL999",
        amount=Decimal("500.00"),
    )
    ref_cb = m9_client.post(
        cb_url,
        json=_daraja_callback_payload(
            checkout_request_id=ref_co,
            result_code=0,
            result_desc="Processed",
            amount="500.00",
            receipt_number="FORGEDREF111",
        ),
    )
    assert ref_cb.status_code == 200
    assert ref_cb.json()["verification_status"] == "REJECTED"
    assert ref_cb.json()["intent_status"] == "RECONCILIATION_REQUIRED"
    assert ref_cb.json()["payment_id"] is None

    # 4. Successful query with MISSING callback metadata -> preserved in RECONCILIATION_REQUIRED
    miss_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-miss-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    miss_co = miss_intent["provider_checkout_request_id"]
    m9_stub_adapter.status_by_checkout_id[miss_co] = status_only_ok
    missing_meta_payload = {
        "Body": {
            "stkCallback": {
                "MerchantRequestID": miss_intent["provider_merchant_request_id"],
                "CheckoutRequestID": miss_co,
                "ResultCode": 0,
                "ResultDesc": "The service request is processed successfully.",
            }
        }
    }
    miss_cb = m9_client.post(cb_url, json=missing_meta_payload)
    assert miss_cb.status_code == 200
    assert miss_cb.json()["verification_status"] == "RECONCILIATION_REQUIRED"
    assert miss_cb.json()["intent_status"] == "RECONCILIATION_REQUIRED"
    assert miss_cb.json()["payment_id"] is None

    # 5. Repeated reconciliation attempts -> zero duplicate financial entries or outbox events
    miss_cb_repeat = m9_client.post(cb_url, json=missing_meta_payload)
    assert miss_cb_repeat.status_code == 200
    assert miss_cb_repeat.json()["already_processed"] is True

    # Confirm ZERO payments, ZERO overpayment credits, and ZERO payment.confirmed outbox events
    assert m9_client.get("/api/v1/payments", headers=headers_a).json() == []
    outbox_rows = m9_client.get("/api/v1/payments/outbox", headers=headers_a).json()
    assert all(e["event_type"] != "payment.confirmed" for e in outbox_rows)
    # Exactly 1 pending reconciliation_required outbox event per intent (no duplicates)
    miss_outbox = [e for e in outbox_rows if e["aggregate_id"] == miss_intent["id"]]
    assert len(miss_outbox) == 1

    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    with tenant_scoped_transaction(m9_session_factory, ctx_a) as session:
        credits = session.scalars(
            select(PaymentAllocation).where(
                PaymentAllocation.allocation_type == "OVERPAYMENT_CREDIT"
            )
        ).all()
        assert len(credits) == 0

        # Original PaymentIntent expected_amount & payer_phone_e164 preserved unmodified
        persisted_phone_intent = session.scalar(
            select(PaymentIntent).where(PaymentIntent.id == UUID(phone_intent["id"]))
        )
        assert persisted_phone_intent is not None
        assert persisted_phone_intent.payer_phone_e164 == "+254712345678"
        assert persisted_phone_intent.expected_amount == Decimal("500.00")

        audit_actions = {
            a.action
            for a in session.scalars(
                select(AuditLog).where(AuditLog.action.like("payment.%"))
            ).all()
        }
        assert "payment.callback_unverified_overpayment" in audit_actions
        assert "payment.callback_unverified_phone_mismatch" in audit_actions
        assert "payment.callback_metadata_incomplete" in audit_actions
        assert "payment.callback_verification_failed" in audit_actions


def test_m9_verified_checkout_identity_separated_from_callback_receipt_metadata(
    m9_client: TestClient,
    m9_session_factory: sessionmaker[Session],
    m9_stub_adapter: StubDarajaAdapter,
    m9_two_isps: dict[str, Any],
) -> None:
    """Prove CheckoutRequestID is primary verified identity; callback receipt stays metadata."""
    headers_a = m9_two_isps["headers_a"]
    tenant_a_id: UUID = m9_two_isps["tenant_a_id"]
    customer_a_id: str = m9_two_isps["customer_a_id"]
    package_a_id: str = m9_two_isps["package_a_id"]

    gw_res = m9_client.post(
        "/api/v1/payments/gateways",
        headers=headers_a,
        json={
            "provider_code": "MPESA_DARAJA",
            "environment": "SANDBOX",
            "shortcode": "174379",
            "shortcode_type": "PAYBILL",
            "callback_base_url": "https://api.wiflow.test",
            "consumer_key": "SEP_KEY_1",
            "consumer_secret": "SEP_SEC_1",
            "passkey": "SEP_PASS_1",
        },
    )
    assert gw_res.status_code == 201
    gw_id = gw_res.json()["id"]
    gw_secret = gw_res.json()["callback_url"].rsplit("/", 1)[-1]
    cb_url = f"/api/v1/payments/callbacks/mpesa/{gw_id}/{gw_secret}"

    stk_payload = {
        "gateway_account_id": gw_id,
        "customer_id": customer_a_id,
        "internet_package_id": package_a_id,
        "expected_amount": "500.00",
        "currency_code": "KES",
        "payer_phone_e164": "+254712345678",
        "description": "Identity sep test",
    }

    # 1. Status-only STK Query (CheckoutRequestID + MerchantRequestID verified, no receipt)
    intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-sep-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    checkout_id = intent["provider_checkout_request_id"]
    merchant_id = intent["provider_merchant_request_id"]
    m9_stub_adapter.status_by_checkout_id[checkout_id] = ProviderStatusResult(
        reachable=True,
        settled=True,
        failed=False,
        result_code=0,
        result_desc="The service request is processed successfully.",
        merchant_request_id=merchant_id,
    )

    cb_1 = m9_client.post(
        cb_url,
        json=_daraja_callback_payload(
            checkout_request_id=checkout_id,
            merchant_request_id=merchant_id,
            result_code=0,
            result_desc="Processed",
            amount="500.00",
            receipt_number="FAKERCP001",
        ),
    )
    assert cb_1.status_code == 200
    assert cb_1.json()["already_processed"] is False
    assert cb_1.json()["intent_status"] == "CONFIRMED"
    payment_id = cb_1.json()["payment_id"]

    # Verify Payment uses CheckoutRequestID as primary provider_transaction_ref,
    # NOT the callback-supplied receipt, and marks receipt as UNVERIFIED_CALLBACK_METADATA.
    payments_list = m9_client.get("/api/v1/payments", headers=headers_a).json()
    assert len(payments_list) == 1
    pay = payments_list[0]
    assert pay["id"] == payment_id
    assert pay["provider_transaction_ref"] == checkout_id
    assert pay["provider_transaction_ref"] != "FAKERCP001"
    assert pay["callback_receipt_number"] == "FAKERCP001"
    assert pay["receipt_verification_status"] == "UNVERIFIED_CALLBACK_METADATA"
    assert Decimal(pay["amount"]) == Decimal("500.00")

    # 2. Second callback with a DIFFERENT fabricated receipt for the SAME CheckoutRequestID
    #    MUST NOT create a second payment, allocation, receipt, or outbox event!
    cb_2 = m9_client.post(
        cb_url,
        json=_daraja_callback_payload(
            checkout_request_id=checkout_id,
            merchant_request_id=merchant_id,
            result_code=0,
            result_desc="Processed",
            amount="500.00",
            receipt_number="FAKERCP002",
        ),
    )
    assert cb_2.status_code == 200
    assert cb_2.json()["already_processed"] is True
    assert cb_2.json()["payment_id"] == payment_id
    assert len(m9_client.get("/api/v1/payments", headers=headers_a).json()) == 1

    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    with tenant_scoped_transaction(m9_session_factory, ctx_a) as session:
        assert (
            len(
                session.scalars(
                    select(PaymentAllocation).where(
                        PaymentAllocation.payment_id == UUID(payment_id)
                    )
                ).all()
            )
            == 1
        )
        assert (
            len(
                session.scalars(select(Receipt).where(Receipt.payment_id == UUID(payment_id))).all()
            )
            == 1
        )
        assert (
            len(
                session.scalars(
                    select(OutboxEvent).where(
                        OutboxEvent.aggregate_id == payment_id,
                        OutboxEvent.event_type == "payment.confirmed",
                    )
                ).all()
            )
            == 1
        )

    # 3. Mismatched MerchantRequestID returned by Daraja STK Query -> REJECTED!
    bad_mr_intent = m9_client.post(
        "/api/v1/payments/stk-push",
        headers={**headers_a, "Idempotency-Key": f"idem-badmr-{uuid4().hex[:8]}"},
        json=stk_payload,
    ).json()
    bad_mr_co = bad_mr_intent["provider_checkout_request_id"]
    m9_stub_adapter.status_by_checkout_id[bad_mr_co] = ProviderStatusResult(
        reachable=True,
        settled=True,
        failed=False,
        result_code=0,
        result_desc="Processed",
        merchant_request_id="mr_DIFFERENT_FROM_INTENT",
    )
    bad_mr_cb = m9_client.post(
        cb_url,
        json=_daraja_callback_payload(
            checkout_request_id=bad_mr_co,
            merchant_request_id=bad_mr_intent["provider_merchant_request_id"],
            result_code=0,
            result_desc="Processed",
            amount="500.00",
            receipt_number="VALIDREF999",
        ),
    )
    assert bad_mr_cb.status_code == 200
    assert bad_mr_cb.json()["verification_status"] == "REJECTED"
    assert bad_mr_cb.json()["intent_status"] == "RECONCILIATION_REQUIRED"
    assert bad_mr_cb.json()["payment_id"] is None
    assert len(m9_client.get("/api/v1/payments", headers=headers_a).json()) == 1
