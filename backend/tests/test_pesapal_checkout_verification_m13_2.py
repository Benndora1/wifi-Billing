"""Milestone 13.2: Comprehensive Pesapal API 3.0 checkout, IPN & verification tests.

All outbound Pesapal HTTP requests use deterministic `httpx.MockTransport` (zero live calls).
All DB, RLS, ledger, reconciliation, and outbox tests run against real PostgreSQL.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, TypedDict
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.auth import get_login_throttler
from app.api.v1.payments import get_pesapal_adapter
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.integrations.payments.base import CheckoutInitiationRequest, PesapalCredentialsConfig
from app.integrations.payments.pesapal.adapter import (
    PesapalAdapter,
    PesapalApiError,
    validate_pesapal_redirect_url,
)
from app.main import create_app
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import TenantMembership, User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.payments.models import (
    OutboxEvent,
    Payment,
    PaymentCallback,
    PaymentReconciliation,
    PaymentVerificationJob,
)
from app.modules.payments.pesapal_service import (
    process_due_pesapal_verification_jobs,
    verify_pesapal_payment_intent,
)


class M132Env(TypedDict):
    app: FastAPI
    client: TestClient
    session_factory: sessionmaker[Session]
    settings: Settings
    tenant_a_id: UUID
    tenant_b_id: UUID
    owner_a_id: UUID
    owner_a_mem_id: UUID
    owner_b_id: UUID
    owner_b_mem_id: UUID
    owner_a_hdr: dict[str, str]
    owner_b_hdr: dict[str, str]


def _future_expiry_iso(seconds: int = 300) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()


# ---------------------------------------------------------------------------
# 1. Adapter unit tests: Authentication, Token Caching, IPN Registration, Checkout
# ---------------------------------------------------------------------------


def test_pesapal_auth_token_reuse_expiry_failure_timeout_and_no_secret_leak(
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls: list[str] = []
    now_clock = [1000.0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/Auth/RequestToken"):
            return httpx.Response(
                200,
                json={
                    "token": f"jwt-secret-token-{len(calls)}",
                    "expiryDate": _future_expiry_iso(300),
                    "status": "200",
                },
            )
        return httpx.Response(404)

    adapter = PesapalAdapter(
        http_transport=httpx.MockTransport(handler),
        clock=lambda: now_clock[0],
    )
    cfg = PesapalCredentialsConfig(
        environment="SANDBOX",
        consumer_key="super-secret-ck",
        consumer_secret="super-secret-cs",
    )

    with caplog.at_level(logging.DEBUG):
        t1 = adapter.get_access_token(cfg)
        # Reused before expiry (300s - 30s margin = 270s)
        now_clock[0] += 100.0
        t2 = adapter.get_access_token(cfg)
        assert t1 == t2 == "jwt-secret-token-1"
        assert len(calls) == 1

        # Expired after 300s -> refreshed automatically
        now_clock[0] += 250.0
        t3 = adapter.get_access_token(cfg)
        assert t3 == "jwt-secret-token-2"
        assert len(calls) == 2

    # Zero secret leakage in logs
    log_text = caplog.text
    assert "super-secret-ck" not in log_text
    assert "super-secret-cs" not in log_text
    assert "jwt-secret-token-" not in log_text

    # Auth 401 failure -> non-transient PesapalApiError
    err_adapter = PesapalAdapter(
        http_transport=httpx.MockTransport(lambda _r: httpx.Response(401, json={"error": "bad"})),
    )
    with pytest.raises(PesapalApiError) as exc_info:
        err_adapter.get_access_token(cfg)
    assert exc_info.value.transient is False

    # Timeout -> transient PesapalApiError
    def _timeout(_r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    timeout_adapter = PesapalAdapter(http_transport=httpx.MockTransport(_timeout))
    with pytest.raises(PesapalApiError) as t_exc:
        timeout_adapter.get_access_token(cfg)
    assert t_exc.value.transient is True

    # Malformed non-JSON response
    bad_json_adapter = PesapalAdapter(
        http_transport=httpx.MockTransport(lambda _r: httpx.Response(200, text="<html>err</html>")),
    )
    with pytest.raises(PesapalApiError):
        bad_json_adapter.get_access_token(cfg)


def test_pesapal_ipn_registration_reuse_and_errors() -> None:
    register_calls = 0
    existing_ipns: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal register_calls
        if request.url.path.endswith("/Auth/RequestToken"):
            return httpx.Response(200, json={"token": "tok-1", "expiryDate": _future_expiry_iso()})
        if request.url.path.endswith("/URLSetup/GetIpnList"):
            return httpx.Response(200, json=existing_ipns)
        if request.url.path.endswith("/URLSetup/RegisterIPN"):
            register_calls += 1
            body = json.loads(request.content.decode())
            reg = {
                "ipn_id": "ipn-guid-001",
                "url": body["url"],
                "ipn_notification_type": body["ipn_notification_type"],
                "ipn_status": 1,
            }
            existing_ipns.append(reg)
            return httpx.Response(200, json=reg)
        return httpx.Response(404)

    adapter = PesapalAdapter(http_transport=httpx.MockTransport(handler))
    cfg = PesapalCredentialsConfig(environment="SANDBOX", consumer_key="ck", consumer_secret="cs")
    target_url = "https://api.example.com/api/v1/payments/callbacks/pesapal/gw-1/sec-1"

    r1 = adapter.register_ipn(cfg, ipn_url=target_url, notification_type="GET")
    assert r1.ipn_id == "ipn-guid-001"
    assert r1.already_registered is False
    assert register_calls == 1

    # Retrying reuses existing IPN from GetIpnList without calling RegisterIPN again.
    r2 = adapter.register_ipn(cfg, ipn_url=target_url, notification_type="GET")
    assert r2.ipn_id == "ipn-guid-001"
    assert r2.already_registered is True
    assert register_calls == 1

    # Invalid RegisterIPN response (missing ipn_id) raises PesapalApiError.
    def bad_reg(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/Auth/RequestToken"):
            return httpx.Response(200, json={"token": "tok-1", "expiryDate": _future_expiry_iso()})
        if request.url.path.endswith("/URLSetup/GetIpnList"):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={"status": "500"})

    bad_adapter = PesapalAdapter(http_transport=httpx.MockTransport(bad_reg))
    with pytest.raises(PesapalApiError, match="missing ipn_id"):
        bad_adapter.register_ipn(cfg, ipn_url=target_url)


def test_pesapal_redirect_url_validation_and_checkout_edge_cases() -> None:
    # Allowed hosts per environment
    assert validate_pesapal_redirect_url(
        "https://cybqa.pesapal.com/pesapalv3/ui/redirect?OrderTrackingId=abc", "SANDBOX"
    ).startswith("https://cybqa.pesapal.com/")
    assert validate_pesapal_redirect_url(
        "https://pay.pesapal.com/iframe/PesapalIframe3/Index?OrderTrackingId=abc", "PRODUCTION"
    ).startswith("https://pay.pesapal.com/")

    # Unsafe destinations rejected
    for bad_url in (
        "https://evil.example.com/phish",
        "http://cybqa.pesapal.com/insecure",
        "https://user:pass@cybqa.pesapal.com/creds",
        "https://pay.pesapal.com/prod-on-sandbox",
    ):
        with pytest.raises(ValueError):
            validate_pesapal_redirect_url(bad_url, "SANDBOX")

    # Unsafe redirect URL returned by provider -> rejected safely
    def evil_redirect_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/Auth/RequestToken"):
            return httpx.Response(200, json={"token": "tok-1", "expiryDate": _future_expiry_iso()})
        return httpx.Response(
            200,
            json={
                "order_tracking_id": "trk-evil-1",
                "merchant_reference": "WFPP-1",
                "redirect_url": "https://attacker.example.com/steal",
                "status": "200",
            },
        )

    adapter = PesapalAdapter(http_transport=httpx.MockTransport(evil_redirect_handler))
    cfg = PesapalCredentialsConfig(
        environment="SANDBOX", consumer_key="ck", consumer_secret="cs", ipn_id="ipn-1"
    )
    res = adapter.initiate_checkout(
        cfg,
        CheckoutInitiationRequest(
            amount=Decimal("500.00"),
            currency_code="KES",
            internal_reference="WFPP-1",
            description="WiFi Pass",
            payer_email="user@example.com",
            callback_url="https://app.example.com/return",
        ),
    )
    assert res.accepted is False
    assert res.redirect_url is None
    assert "Unsafe" in (res.error_message or "")

    # Invalid merchant reference (spaces / >50 chars) rejected before HTTP
    with pytest.raises(ValueError, match="internal_reference"):
        adapter.validate_checkout_request(
            CheckoutInitiationRequest(
                amount=Decimal("500.00"),
                currency_code="KES",
                internal_reference="BAD REF WITH SPACES",
                description="WiFi",
                payer_email="user@example.com",
                callback_url="https://app.example.com/return",
            )
        )


# ---------------------------------------------------------------------------
# 2. Full PostgreSQL + RLS + FastAPI end-to-end integration tests
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def m132_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=2, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M13.2 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m132_env(m132_engine: Engine) -> Iterator[M132Env]:
    session_factory = create_session_factory(m132_engine)
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M13.2 Pesapal Verification",
        app_env="test",
        database_url=base.database_url,
        redis_url=base.redis_url,
        login_max_attempts_per_window=100,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        cookie_secure=False,
        auth_expose_dev_tokens=True,
        pesapal_allowed_return_origins="https://app.wiflow.test,https://dashboard.wiflow.test",
    )
    app = create_app(settings)
    app.dependency_overrides[get_db_session_factory] = lambda: session_factory
    app.dependency_overrides[get_login_throttler] = lambda: LoginThrottler(settings)
    client = TestClient(app)

    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m132-admin-{suffix}@example.com"
    owner_a_email = f"m132-a-{suffix}@example.com"
    owner_b_email = f"m132-b-{suffix}@example.com"
    plan_code = f"m132-plan-{suffix}"

    with session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M13.2 Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        session.add(admin)
        session.flush()
        admin_id = admin.id

    admin_tok = client.post(
        "/api/v1/auth/token", json={"email": admin_email, "password": password}
    ).json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    plan_id = UUID(
        client.post(
            "/api/v1/platform/saas-plans",
            headers=admin_hdr,
            json={
                "code": plan_code,
                "name": "M13.2 Plan",
                "monthly_price": "5000.00",
                "currency_code": "KES",
            },
        ).json()["id"]
    )

    def _onboard(name: str, slug: str, email: str) -> UUID:
        resp = client.post(
            "/api/v1/platform/tenants",
            headers=admin_hdr,
            json={
                "name": name,
                "slug": slug,
                "saas_plan_code": plan_code,
                "subscription_status": "ACTIVE",
                "owner_email": email,
                "owner_full_name": f"{name} Owner",
                "owner_password": password,
            },
        )
        assert resp.status_code == 201, resp.text
        return UUID(resp.json()["tenant"]["id"])

    tenant_a_id = _onboard("M13.2 ISP A", f"m132-a-{suffix}", owner_a_email)
    tenant_b_id = _onboard("M13.2 ISP B", f"m132-b-{suffix}", owner_b_email)

    tok_a = client.post(
        "/api/v1/auth/token", json={"email": owner_a_email, "password": password}
    ).json()["access_token"]
    tok_b = client.post(
        "/api/v1/auth/token", json={"email": owner_b_email, "password": password}
    ).json()["access_token"]

    ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M13.2 setup")
    with platform_admin_transaction(session_factory, ctx, record_audit=False) as session:
        ua = session.execute(select(User).where(User.email == owner_a_email)).scalar_one()
        ub = session.execute(select(User).where(User.email == owner_b_email)).scalar_one()
        ma = session.execute(
            select(TenantMembership).where(
                TenantMembership.tenant_id == tenant_a_id,
                TenantMembership.user_id == ua.id,
            )
        ).scalar_one()
        mb = session.execute(
            select(TenantMembership).where(
                TenantMembership.tenant_id == tenant_b_id,
                TenantMembership.user_id == ub.id,
            )
        ).scalar_one()
        owner_a_id, owner_a_mem_id = ua.id, ma.id
        owner_b_id, owner_b_mem_id = ub.id, mb.id

    yield {
        "app": app,
        "client": client,
        "session_factory": session_factory,
        "settings": settings,
        "tenant_a_id": tenant_a_id,
        "tenant_b_id": tenant_b_id,
        "owner_a_id": owner_a_id,
        "owner_a_mem_id": owner_a_mem_id,
        "owner_b_id": owner_b_id,
        "owner_b_mem_id": owner_b_mem_id,
        "owner_a_hdr": {"Authorization": f"Bearer {tok_a}"},
        "owner_b_hdr": {"Authorization": f"Bearer {tok_b}"},
    }

    cleanup_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M13.2 cleanup")
    with platform_admin_transaction(session_factory, cleanup_ctx, record_audit=False) as session:
        for tid in (tenant_a_id, tenant_b_id):
            for stmt in [
                "DELETE FROM public.payment_verification_jobs WHERE tenant_id = :tid",
                "DELETE FROM public.outbox_events WHERE tenant_id = :tid",
                "DELETE FROM public.receipts WHERE tenant_id = :tid",
                "DELETE FROM public.payment_refunds WHERE tenant_id = :tid",
                "DELETE FROM public.payment_reconciliations WHERE tenant_id = :tid",
                "DELETE FROM public.payment_allocations WHERE tenant_id = :tid",
                "DELETE FROM public.payments WHERE tenant_id = :tid",
                "DELETE FROM public.payment_callbacks WHERE tenant_id = :tid",
                "DELETE FROM public.payment_intents WHERE tenant_id = :tid",
                "DELETE FROM public.payment_gateway_accounts WHERE tenant_id = :tid",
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
        uids = [
            row[0]
            for row in session.execute(
                select(User.id).where(User.email.in_([admin_email, owner_a_email, owner_b_email]))
            ).all()
        ]
        if uids:
            for stmt in [
                "DELETE FROM public.refresh_tokens WHERE user_id = ANY(:uids)",
                "DELETE FROM public.auth_sessions WHERE user_id = ANY(:uids)",
                "DELETE FROM audit.audit_logs WHERE actor_user_id = ANY(:uids)",
                "DELETE FROM public.users WHERE id = ANY(:uids)",
            ]:
                session.execute(text(stmt), {"uids": uids})


def test_pesapal_end_to_end_checkout_ipn_dedup_verification_and_idempotent_settlement(
    m132_env: M132Env,
) -> None:
    app = m132_env["app"]
    client = m132_env["client"]
    session_factory = m132_env["session_factory"]
    settings = m132_env["settings"]
    tenant_a_id = m132_env["tenant_a_id"]
    tenant_b_id = m132_env["tenant_b_id"]
    hdr_a = m132_env["owner_a_hdr"]
    hdr_b = m132_env["owner_b_hdr"]

    status_responses: dict[str, dict[str, Any]] = {}
    outbound_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        outbound_calls.append(f"{request.method} {request.url.path}")
        if request.url.path.endswith("/Auth/RequestToken"):
            return httpx.Response(
                200,
                json={"token": "tok-live", "expiryDate": _future_expiry_iso()},
            )
        if request.url.path.endswith("/URLSetup/GetIpnList"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/URLSetup/RegisterIPN"):
            body = json.loads(request.content.decode())
            return httpx.Response(
                200,
                json={
                    "ipn_id": "ipn-a-guid-1",
                    "url": body["url"],
                    "ipn_notification_type": body["ipn_notification_type"],
                },
            )
        if request.url.path.endswith("/Transactions/SubmitOrderRequest"):
            body = json.loads(request.content.decode())
            trk = f"trk-{uuid4().hex[:12]}"
            return httpx.Response(
                200,
                json={
                    "order_tracking_id": trk,
                    "merchant_reference": body["id"],
                    "redirect_url": f"https://cybqa.pesapal.com/pesapalv3/ui/redirect?OrderTrackingId={trk}",
                    "status": "200",
                },
            )
        if request.url.path.endswith("/Transactions/GetTransactionStatus"):
            trk = request.url.params.get("orderTrackingId", "")
            return httpx.Response(200, json=status_responses[trk])
        return httpx.Response(404)

    adapter = PesapalAdapter(http_transport=httpx.MockTransport(handler))
    app.dependency_overrides[get_pesapal_adapter] = lambda: adapter

    # 1. Register Pesapal gateway + IPN for Tenant A
    gw_resp = client.post(
        "/api/v1/payments/pesapal/gateways",
        headers=hdr_a,
        json={
            "environment": "SANDBOX",
            "consumer_key": "isp-a-ck",
            "consumer_secret": "isp-a-cs",
            "callback_base_url": "https://api.wiflow.test",
            "ipn_notification_type": "GET",
            "branch": "Westlands",
        },
    )
    assert gw_resp.status_code == 201, gw_resp.text
    gw_body = gw_resp.json()
    gw_id = gw_body["id"]
    assert gw_body["provider_code"] == "PESAPAL"
    assert gw_body["is_active"] is True
    assert gw_body["provider_config_json"]["ipn_id"] == "ipn-a-guid-1"
    callback_secret = gw_body["callback_url"].rsplit("/", 1)[-1]

    # 2. Hosted checkout (email-only billing contact)
    checkout_resp = client.post(
        "/api/v1/payments/pesapal/checkout",
        headers={**hdr_a, "Idempotency-Key": "pp-idem-1"},
        json={
            "gateway_account_id": gw_id,
            "expected_amount": "1500.00",
            "currency_code": "KES",
            "payer_email": "amina@example.com",
            "description": "Monthly 20Mbps",
            "callback_url": "https://dashboard.wiflow.test/payments/return",
            "cancellation_url": "https://dashboard.wiflow.test/payments/cancel",
        },
    )
    assert checkout_resp.status_code == 201, checkout_resp.text
    chk = checkout_resp.json()
    assert chk["accepted"] is True
    assert chk["redirect_url"].startswith("https://cybqa.pesapal.com/")
    intent_id = UUID(chk["intent"]["id"])
    tracking_id = chk["intent"]["provider_checkout_request_id"]
    merchant_ref = chk["intent"]["internal_reference"]
    assert chk["intent"]["status"] == "PENDING_CONFIRMATION"
    assert tracking_id

    # Checkout acceptance MUST NOT settle payment or create activation outbox.
    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id,
        user_id=m132_env["owner_a_id"],
        membership_id=m132_env["owner_a_mem_id"],
    )
    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        assert session.scalars(select(Payment)).all() == []
        assert session.scalars(select(OutboxEvent)).all() == []

    # 3. Browser cancellation return is informational only (does NOT mark intent FAILED).
    cancel_ret = client.get(
        f"/api/v1/payments/pesapal/intents/{intent_id}/status?cancelled=true",
        headers=hdr_a,
    )
    assert cancel_ret.status_code == 200
    assert cancel_ret.json()["status"] == "PENDING_CONFIRMATION"
    assert cancel_ret.json()["browser_cancelled_hint"] is True

    # Cross-tenant isolation: Tenant B cannot read Tenant A's intent status.
    cross_status = client.get(
        f"/api/v1/payments/pesapal/intents/{intent_id}/status",
        headers=hdr_b,
    )
    assert cross_status.status_code == 404

    # 4. IPN security checks (zero outbound HTTP calls during IPN ingestion!)
    calls_before_ipn = len(outbound_calls)

    # Forged secret -> 403
    forged_resp = client.get(
        f"/api/v1/payments/callbacks/pesapal/{gw_id}/forged-secret",
        params={
            "OrderTrackingId": tracking_id,
            "OrderMerchantReference": merchant_ref,
            "OrderNotificationType": "IPNCHANGE",
        },
    )
    assert forged_resp.status_code == 403

    # Unknown tracking ID -> rejected safely
    unknown_resp = client.get(
        f"/api/v1/payments/callbacks/pesapal/{gw_id}/{callback_secret}",
        params={
            "OrderTrackingId": "trk-unknown-999",
            "OrderMerchantReference": merchant_ref,
            "OrderNotificationType": "IPNCHANGE",
        },
    )
    assert unknown_resp.status_code == 200
    assert unknown_resp.json()["accepted"] is False
    assert unknown_resp.json()["reason"] == "unknown_tracking_id"

    # Mismatched merchant reference -> rejected safely
    mismatch_resp = client.get(
        f"/api/v1/payments/callbacks/pesapal/{gw_id}/{callback_secret}",
        params={
            "OrderTrackingId": tracking_id,
            "OrderMerchantReference": "WRONG-REF",
            "OrderNotificationType": "IPNCHANGE",
        },
    )
    assert mismatch_resp.status_code == 200
    assert mismatch_resp.json()["accepted"] is False
    assert mismatch_resp.json()["reason"] == "merchant_reference_mismatch"

    # Valid IPN (GET) + duplicate IPN (POST) -> deduplicated, single job, zero outbound HTTP!
    ipn_1 = client.get(
        f"/api/v1/payments/callbacks/pesapal/{gw_id}/{callback_secret}",
        params={
            "OrderTrackingId": tracking_id,
            "OrderMerchantReference": merchant_ref,
            "OrderNotificationType": "IPNCHANGE",
        },
    )
    assert ipn_1.status_code == 200
    assert ipn_1.json()["accepted"] is True
    assert ipn_1.json()["status"] == 200
    assert ipn_1.json()["already_processed"] is False

    ipn_2 = client.post(
        f"/api/v1/payments/callbacks/pesapal/{gw_id}/{callback_secret}",
        json={
            "OrderTrackingId": tracking_id,
            "OrderMerchantReference": merchant_ref,
            "OrderNotificationType": "IPNCHANGE",
        },
    )
    assert ipn_2.status_code == 200
    assert ipn_2.json()["accepted"] is True
    assert ipn_2.json()["already_processed"] is True

    # Crucial invariant: zero outbound Pesapal HTTP calls occurred during any IPN call.
    assert len(outbound_calls) == calls_before_ipn

    # RLS check: Tenant B sees zero verification jobs for Tenant A.
    ctx_b = VerifiedTenantContext(
        tenant_id=tenant_b_id,
        user_id=m132_env["owner_b_id"],
        membership_id=m132_env["owner_b_mem_id"],
    )
    with tenant_scoped_transaction(session_factory, ctx_b) as session:
        assert session.scalars(select(PaymentVerificationJob)).all() == []

    # 5. Authoritative verification via sweeper -> COMPLETED settles once + 1 outbox event.
    status_responses[tracking_id] = {
        "status_code": 1,
        "payment_status_description": "Completed",
        "amount": 1500.00,
        "currency": "KES",
        "merchant_reference": merchant_ref,
        "confirmation_code": "PSP-CONF-001",
        "payment_method": "Mpesa",
        "payment_account": "+254712345678",
    }
    sweep = process_due_pesapal_verification_jobs(
        session_factory, settings=settings, adapter=adapter
    )
    assert sweep["discovered"] == 1
    assert sweep["completed"] == 1

    # Duplicate verification call is strictly idempotent (zero duplicate payment/outbox).
    dup_outcome = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=intent_id,
        settings=settings,
        adapter=adapter,
    )
    assert dup_outcome.already_settled is True
    assert dup_outcome.intent_status == "CONFIRMED"

    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        payments = session.scalars(select(Payment)).all()
        outbox = session.scalars(select(OutboxEvent)).all()
        callbacks = session.scalars(select(PaymentCallback)).all()
        assert len(payments) == 1
        assert payments[0].provider_code == "PESAPAL"
        assert payments[0].provider_transaction_ref == "PSP-CONF-001"
        assert payments[0].settlement_status == "CONFIRMED"
        assert payments[0].amount == Decimal("1500.00")
        assert len(outbox) == 1
        assert len(callbacks) == 1
        assert callbacks[0].processed_at is not None


def test_pesapal_verification_statuses_mismatches_and_bounded_retries(
    m132_env: M132Env,
) -> None:
    app = m132_env["app"]
    client = m132_env["client"]
    session_factory = m132_env["session_factory"]
    settings = m132_env["settings"]
    tenant_a_id = m132_env["tenant_a_id"]
    hdr_a = m132_env["owner_a_hdr"]

    next_status: dict[str, Any] = {"mode": "ok", "body": {}}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/Auth/RequestToken"):
            return httpx.Response(200, json={"token": "tok-2", "expiryDate": _future_expiry_iso()})
        if request.url.path.endswith("/URLSetup/GetIpnList"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/URLSetup/RegisterIPN"):
            body = json.loads(request.content.decode())
            return httpx.Response(
                200,
                json={"ipn_id": "ipn-status-1", "url": body["url"], "ipn_notification_type": "GET"},
            )
        if request.url.path.endswith("/Transactions/SubmitOrderRequest"):
            if next_status.get("checkout_timeout"):
                raise httpx.ReadTimeout("checkout timed out")
            body = json.loads(request.content.decode())
            trk = f"trk-{uuid4().hex[:10]}"
            return httpx.Response(
                200,
                json={
                    "order_tracking_id": trk,
                    "merchant_reference": body["id"],
                    "redirect_url": f"https://cybqa.pesapal.com/pesapalv3/ui/redirect?id={trk}",
                    "status": "200",
                },
            )
        if request.url.path.endswith("/Transactions/GetTransactionStatus"):
            if next_status["mode"] == "timeout":
                raise httpx.ReadTimeout("status timeout")
            return httpx.Response(200, json=next_status["body"])
        return httpx.Response(404)

    adapter = PesapalAdapter(http_transport=httpx.MockTransport(handler))
    app.dependency_overrides[get_pesapal_adapter] = lambda: adapter

    gw_id = client.post(
        "/api/v1/payments/pesapal/gateways",
        headers=hdr_a,
        json={
            "environment": "SANDBOX",
            "consumer_key": "ck-2",
            "consumer_secret": "cs-2",
            "callback_base_url": "https://api.wiflow.test",
        },
    ).json()["id"]

    def _new_intent(idem: str, amount: str = "500.00") -> tuple[UUID, str]:
        resp = client.post(
            "/api/v1/payments/pesapal/checkout",
            headers={**hdr_a, "Idempotency-Key": idem},
            json={
                "gateway_account_id": gw_id,
                "expected_amount": amount,
                "currency_code": "KES",
                "payer_phone_e164": "+254712345678",
                "description": "Pass",
                "callback_url": "https://app.wiflow.test/cb",
            },
        )
        assert resp.status_code == 201, resp.text
        intent = resp.json()["intent"]
        return UUID(intent["id"]), intent["internal_reference"]

    # A. Checkout timeout -> ambiguous RECONCILIATION_REQUIRED, no false confirmation
    next_status["checkout_timeout"] = True
    to_resp = client.post(
        "/api/v1/payments/pesapal/checkout",
        headers={**hdr_a, "Idempotency-Key": "idem-timeout"},
        json={
            "gateway_account_id": gw_id,
            "expected_amount": "500.00",
            "currency_code": "KES",
            "payer_phone_e164": "+254712345678",
            "description": "Pass",
            "callback_url": "https://app.wiflow.test/cb",
        },
    )
    assert to_resp.status_code == 201
    assert to_resp.json()["accepted"] is False
    assert to_resp.json()["ambiguous"] is True
    assert to_resp.json()["intent"]["status"] == "RECONCILIATION_REQUIRED"
    next_status["checkout_timeout"] = False

    # B. FAILED (status_code=2) -> FAILED, no payment/outbox
    id_fail, ref_fail = _new_intent("idem-fail")
    next_status["mode"] = "ok"
    next_status["body"] = {
        "status_code": 2,
        "payment_status_description": "Failed",
        "amount": 500.00,
        "currency": "KES",
        "merchant_reference": ref_fail,
    }
    res_fail = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=id_fail,
        settings=settings,
        adapter=adapter,
    )
    assert res_fail.intent_status == "FAILED"
    assert res_fail.settled is False

    # C. REVERSED (status_code=3) -> RECONCILIATION_REQUIRED + reconciliation finding, NOT settled
    id_rev, ref_rev = _new_intent("idem-rev")
    next_status["body"] = {
        "status_code": 3,
        "payment_status_description": "Reversed",
        "amount": 500.00,
        "currency": "KES",
        "merchant_reference": ref_rev,
    }
    res_rev = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=id_rev,
        settings=settings,
        adapter=adapter,
    )
    assert res_rev.intent_status == "RECONCILIATION_REQUIRED"
    assert res_rev.settled is False
    assert res_rev.reconciliation_opened is True

    # D. Currency mismatch -> RECONCILIATION_REQUIRED, NOT settled
    id_curr, ref_curr = _new_intent("idem-curr")
    next_status["body"] = {
        "status_code": 1,
        "amount": 500.00,
        "currency": "USD",
        "merchant_reference": ref_curr,
        "confirmation_code": "CONF-USD",
    }
    res_curr = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=id_curr,
        settings=settings,
        adapter=adapter,
    )
    assert res_curr.intent_status == "RECONCILIATION_REQUIRED"
    assert res_curr.settled is False
    assert res_curr.reconciliation_opened is True

    # E. Underpayment (amount < expected) + long card payment_account -> settles UNDERPAID cleanly
    #    without overflowing Payment.payer_phone_e164 (VARCHAR 20) and without payment.confirmed.
    id_under, ref_under = _new_intent("idem-under", amount="500.00")
    next_status["body"] = {
        "status_code": 1,
        "amount": 300.00,
        "currency": "KES",
        "merchant_reference": ref_under,
        "confirmation_code": "CONF-UNDER",
        "payment_account": "VISA-411111******1111-CARDHOLDER",
    }
    res_under = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=id_under,
        settings=settings,
        adapter=adapter,
    )
    assert res_under.settled is True
    assert res_under.payment_id is not None

    # E2. COMPLETED missing merchant_reference or currency MUST fail closed (never settle).
    id_missing_ref, _ = _new_intent("idem-missing-ref")
    next_status["body"] = {
        "status_code": 1,
        "amount": 500.00,
        "currency": "KES",
        "confirmation_code": "CONF-NO-REF",
    }
    res_no_ref = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=id_missing_ref,
        settings=settings,
        adapter=adapter,
    )
    assert res_no_ref.settled is False
    assert res_no_ref.intent_status == "RECONCILIATION_REQUIRED"

    id_missing_curr, ref_missing_curr = _new_intent("idem-missing-curr")
    next_status["body"] = {
        "status_code": 1,
        "amount": 500.00,
        "merchant_reference": ref_missing_curr,
        "confirmation_code": "CONF-NO-CURR",
    }
    res_no_curr = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=id_missing_curr,
        settings=settings,
        adapter=adapter,
    )
    assert res_no_curr.settled is False
    assert res_no_curr.intent_status == "RECONCILIATION_REQUIRED"

    # F. INVALID (0) & Timeout -> bounded retries culminating in DEAD_LETTER
    id_retry, ref_retry = _new_intent("idem-retry")
    next_status["mode"] = "ok"
    next_status["body"] = {
        "status_code": 0,
        "payment_status_description": "Invalid",
        "merchant_reference": ref_retry,
    }
    r1 = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=id_retry,
        settings=settings,
        adapter=adapter,
    )
    assert r1.job_status == "PENDING"
    assert r1.intent_status == "PENDING_CONFIRMATION"

    next_status["mode"] = "timeout"
    for expected_attempt in range(2, 6):
        out = verify_pesapal_payment_intent(
            session_factory,
            tenant_id=tenant_a_id,
            payment_intent_id=id_retry,
            settings=settings,
            adapter=adapter,
        )
        if expected_attempt < 5:
            assert out.job_status == "PENDING"
        else:
            assert out.job_status == "DEAD_LETTER"

    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id,
        user_id=m132_env["owner_a_id"],
        membership_id=m132_env["owner_a_mem_id"],
    )
    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        payments = session.scalars(select(Payment)).all()
        assert len(payments) == 1
        assert payments[0].settlement_status == "UNDERPAID"
        outbox_events = session.scalars(select(OutboxEvent)).all()
        # Underpayment must NEVER emit a payment.confirmed subscription-activation outbox event.
        assert all(e.event_type != "payment.confirmed" for e in outbox_events)
        recons = session.scalars(select(PaymentReconciliation)).all()
        assert any(
            r.reason.startswith("PESAPAL_PROVIDER_REVERSAL")
            and r.reconciliation_type == "PROVIDER_REVERSAL"
            for r in recons
        )
        assert any(r.reason.startswith("PESAPAL_CURRENCY_MISMATCH") for r in recons)
