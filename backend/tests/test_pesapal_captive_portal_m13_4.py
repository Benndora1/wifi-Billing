"""Milestone 13.4: Pesapal Captive Portal, Authoritative Provisioning & Walled-Garden Tests.

All DB, RLS, captive portal checkout, status/claim token isolation, outbox/RADIUS
provisioning, and Daraja regression tests run against real PostgreSQL with zero live
Pesapal network calls (mocked via `httpx.MockTransport`).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.v1.auth import get_login_throttler
from app.api.v1.payments import get_payment_adapter, get_pesapal_adapter
from app.api.v1.vouchers import get_portal_payment_throttler
from app.core.config import Settings, get_settings
from app.db.session import get_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.integrations.payments.base import ProviderInitiationResult
from app.integrations.payments.pesapal.adapter import PesapalAdapter
from app.integrations.radius.coa import RadclientCoaAdapter
from app.main import create_app
from app.modules.identity.models import TenantMembership, User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.payments.models import OutboxEvent, Payment, PaymentVerificationJob
from app.modules.payments.pesapal_service import verify_pesapal_payment_intent
from app.modules.subscriptions.service import process_tenant_outbox_events


class _AllowAllPortalThrottler:
    def is_throttled(self, **_kwargs: Any) -> bool:
        return False


def _future_expiry_iso(seconds: int = 300) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


class _StubDarajaAdapter:
    def initiate_stk_push(self, *args: Any, **kwargs: Any) -> ProviderInitiationResult:
        return ProviderInitiationResult(
            accepted=True,
            checkout_request_id=f"ws_CO_m134_{uuid4().hex[:8]}",
            merchant_request_id=f"mr_m134_{uuid4().hex[:8]}",
            response_code="0",
            response_description="Success. Request accepted for processing",
        )


def _make_mock_pesapal_adapter(state: dict[str, Any]) -> PesapalAdapter:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/Auth/RequestToken"):
            return httpx.Response(
                200, json={"token": "tok-m134", "expiryDate": _future_expiry_iso()}
            )
        if path.endswith("/URLSetup/GetIpnList"):
            return httpx.Response(200, json=[])
        if path.endswith("/URLSetup/RegisterIPN"):
            body = json.loads(request.content.decode())
            return httpx.Response(
                200,
                json={
                    "ipn_id": state.get("ipn_id", f"ipn-{uuid4().hex[:8]}"),
                    "url": body["url"],
                    "ipn_notification_type": body.get("ipn_notification_type", "GET"),
                },
            )
        if path.endswith("/Transactions/SubmitOrderRequest"):
            if state.get("checkout_timeout"):
                raise httpx.ReadTimeout("Simulated Pesapal checkout timeout")
            body = json.loads(request.content.decode())
            trk = f"trk-{uuid4().hex[:10]}"
            host = (
                "pay.pesapal.com"
                if "pay.pesapal.com" in str(request.url)
                else "cybqa.pesapal.com"
            )
            return httpx.Response(
                200,
                json={
                    "order_tracking_id": trk,
                    "merchant_reference": body["id"],
                    "redirect_url": f"https://{host}/pesapalv3/ui/redirect?id={trk}",
                    "status": "200",
                },
            )
        if path.endswith("/Transactions/GetTransactionStatus"):
            return httpx.Response(200, json=state["status_body"])
        return httpx.Response(404)

    return PesapalAdapter(http_transport=httpx.MockTransport(handler))


@pytest.fixture()
def m134_env() -> Iterator[dict[str, Any]]:
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M13.4 Captive Portal Pesapal",
        app_env="test",
        database_url=base.database_url,
        redis_url=base.redis_url,
        login_max_attempts_per_window=100,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        cookie_secure=False,
        auth_expose_dev_tokens=True,
    )
    session_factory = get_session_factory()
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_login_throttler] = lambda: LoginThrottler(settings)
    app.dependency_overrides[get_portal_payment_throttler] = lambda: _AllowAllPortalThrottler()
    client = TestClient(app)

    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m134-admin-{suffix}@example.com"
    owner_a_email = f"m134-a-{suffix}@example.com"
    owner_b_email = f"m134-b-{suffix}@example.com"
    slug_a = f"m134-a-{suffix}"
    slug_b = f"m134-b-{suffix}"
    plan_code = f"m134-plan-{suffix}"

    with session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M13.4 Admin",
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

    plan_resp = client.post(
        "/api/v1/platform/saas-plans",
        headers=admin_hdr,
        json={
            "code": plan_code,
            "name": "M13.4 Plan",
            "monthly_price": "5000.00",
            "currency_code": "KES",
        },
    )
    assert plan_resp.status_code == 201, plan_resp.text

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

    tenant_a_id = _onboard("M13.4 ISP A", slug_a, owner_a_email)
    tenant_b_id = _onboard("M13.4 ISP B", slug_b, owner_b_email)

    tok_a = client.post(
        "/api/v1/auth/token", json={"email": owner_a_email, "password": password}
    ).json()["access_token"]
    tok_b = client.post(
        "/api/v1/auth/token", json={"email": owner_b_email, "password": password}
    ).json()["access_token"]
    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    hdr_b = {"Authorization": f"Bearer {tok_b}"}

    # Create bandwidth profile + ACTIVE package for Tenant A and Tenant B
    def _create_package(hdr: dict[str, str], code: str, price: str) -> str:
        bw = client.post(
            "/api/v1/bandwidth-profiles",
            headers=hdr,
            json={
                "code": f"BW-{code}",
                "name": f"BW-{code}",
                "download_kbps": 10000,
                "upload_kbps": 5000,
            },
        )
        assert bw.status_code == 201, bw.text
        pkg = client.post(
            "/api/v1/internet-packages",
            headers=hdr,
            json={
                "code": code,
                "name": f"Hotspot {code}",
                "package_type": "TIME_BASED",
                "bandwidth_profile_id": bw.json()["id"],
                "price": price,
                "currency_code": "KES",
                "validity_minutes": 60,
                "is_unlimited": True,
                "fair_usage_policy": "Standard hotspot fair usage policy",
                "status": "ACTIVE",
            },
        )
        assert pkg.status_code == 201, pkg.text
        return str(pkg.json()["id"])

    pkg_a_id = _create_package(hdr_a, f"H1-{suffix}", "150.00")
    pkg_b_id = _create_package(hdr_b, f"H2-{suffix}", "250.00")

    ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M13.4 setup")
    with platform_admin_transaction(session_factory, ctx, record_audit=False) as session:
        ua = session.execute(select(User).where(User.email == owner_a_email)).scalar_one()
        ma = session.execute(
            select(TenantMembership).where(
                TenantMembership.tenant_id == tenant_a_id,
                TenantMembership.user_id == ua.id,
            )
        ).scalar_one()
        owner_a_id, owner_a_mem_id = ua.id, ma.id

    yield {
        "app": app,
        "client": client,
        "session_factory": session_factory,
        "settings": settings,
        "tenant_a_id": tenant_a_id,
        "tenant_b_id": tenant_b_id,
        "slug_a": slug_a,
        "slug_b": slug_b,
        "owner_a_id": owner_a_id,
        "owner_a_mem_id": owner_a_mem_id,
        "hdr_a": hdr_a,
        "hdr_b": hdr_b,
        "pkg_a_id": pkg_a_id,
        "pkg_b_id": pkg_b_id,
    }
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 1. Gateway readiness, production gate, validation, spoofing & idempotency
# ---------------------------------------------------------------------------


def test_portal_pesapal_readiness_production_gate_validation_and_idempotency(
    m134_env: dict[str, Any],
) -> None:
    app = m134_env["app"]
    client = m134_env["client"]
    slug_a = m134_env["slug_a"]
    slug_b = m134_env["slug_b"]
    hdr_a = m134_env["hdr_a"]
    pkg_a_id = m134_env["pkg_a_id"]
    pkg_b_id = m134_env["pkg_b_id"]

    state: dict[str, Any] = {"status_body": {}}
    adapter = _make_mock_pesapal_adapter(state)
    app.dependency_overrides[get_pesapal_adapter] = lambda: adapter

    # A. No Pesapal gateway yet -> config says pesapal_enabled=False, checkout blocked (400).
    cfg_none = client.get(f"/api/v1/portal/{slug_a}/config").json()
    assert cfg_none["pesapal_enabled"] is False
    blocked_no_gw = client.post(
        f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
        headers={"Idempotency-Key": "portal-no-gw"},
        json={
            "internet_package_id": pkg_a_id,
            "payer_phone_e164": "+254712345678",
            "callback_url": "https://portal.wiflow.test/p/ret",
        },
    )
    assert blocked_no_gw.status_code == 400

    # B. PRODUCTION gateway without SaaS approval -> pesapal_enabled=False, checkout blocked (403).
    prod_gw = client.post(
        "/api/v1/payments/pesapal/gateways",
        headers=hdr_a,
        json={
            "environment": "PRODUCTION",
            "consumer_key": "ck-prod-portal",
            "consumer_secret": "cs-prod-portal",
            "callback_base_url": "https://api.wiflow.test",
        },
    )
    assert prod_gw.status_code == 201
    assert client.get(f"/api/v1/portal/{slug_a}/config").json()["pesapal_enabled"] is False
    blocked_prod = client.post(
        f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
        headers={"Idempotency-Key": "portal-prod-blocked"},
        json={
            "internet_package_id": pkg_a_id,
            "payer_phone_e164": "+254712345678",
            "callback_url": "https://portal.wiflow.test/p/ret",
        },
    )
    assert blocked_prod.status_code == 403

    # C. Add ready SANDBOX gateway -> pesapal_enabled=True for Tenant A, False for Tenant B.
    secret_key = "PORTAL-SECRET-KEY-9999"
    secret_val = "PORTAL-SECRET-VAL-9999"
    sb_gw = client.post(
        "/api/v1/payments/pesapal/gateways",
        headers=hdr_a,
        json={
            "environment": "SANDBOX",
            "consumer_key": secret_key,
            "consumer_secret": secret_val,
            "callback_base_url": "https://api.wiflow.test",
        },
    )
    assert sb_gw.status_code == 201
    cb_secret = sb_gw.json()["callback_url"].rstrip("/").split("/")[-1]

    assert client.get(f"/api/v1/portal/{slug_a}/config").json()["pesapal_enabled"] is True
    assert client.get(f"/api/v1/portal/{slug_b}/config").json()["pesapal_enabled"] is False

    # D. Price/currency/tenant spoofing via extra fields is strictly rejected (422).
    spoof_resp = client.post(
        f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
        headers={"Idempotency-Key": "portal-spoof"},
        json={
            "internet_package_id": pkg_a_id,
            "payer_phone_e164": "+254712345678",
            "callback_url": "https://portal.wiflow.test/p/ret",
            "expected_amount": "1.00",
        },
    )
    assert spoof_resp.status_code == 422

    # E. Tenant B's package cannot be purchased on Tenant A's portal (404).
    cross_pkg = client.post(
        f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
        headers={"Idempotency-Key": "portal-cross-pkg"},
        json={
            "internet_package_id": pkg_b_id,
            "payer_phone_e164": "+254712345678",
            "callback_url": "https://portal.wiflow.test/p/ret",
        },
    )
    assert cross_pkg.status_code == 404

    # F. Missing billing contact rejected (400).
    no_contact = client.post(
        f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
        headers={"Idempotency-Key": "portal-no-contact"},
        json={
            "internet_package_id": pkg_a_id,
            "callback_url": "https://portal.wiflow.test/p/ret",
        },
    )
    assert no_contact.status_code == 400

    # G. Valid checkout -> returns validated redirect URL + tokens, Cache-Control: no-store,
    #    server-side price (150.00 KES), and zero secrets.
    ok_resp = client.post(
        f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
        headers={"Idempotency-Key": "portal-idem-1"},
        json={
            "internet_package_id": pkg_a_id,
            "payer_email": "guest@example.com",
            "callback_url": "https://portal.wiflow.test/p/ret",
            "cancellation_url": "https://portal.wiflow.test/p/cancel",
        },
    )
    assert ok_resp.status_code == 201, ok_resp.text
    assert "no-store" in ok_resp.headers.get("cache-control", "")
    body = ok_resp.json()
    assert body["accepted"] is True
    assert body["status"] == "PENDING_CONFIRMATION"
    assert Decimal(body["expected_amount"]) == Decimal("150.00")
    assert body["currency_code"] == "KES"
    assert body["redirect_url"].startswith("https://cybqa.pesapal.com/")
    assert body["status_token"] is not None
    assert body["claim_token"] is not None
    assert body["status_token"] != body["claim_token"]
    assert secret_key not in ok_resp.text
    assert secret_val not in ok_resp.text
    assert cb_secret not in ok_resp.text

    # H. Idempotency replay returns same intent without re-issuing plaintext tokens;
    #    mismatched params return 409.
    replay = client.post(
        f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
        headers={"Idempotency-Key": "portal-idem-1"},
        json={
            "internet_package_id": pkg_a_id,
            "payer_email": "guest@example.com",
            "callback_url": "https://portal.wiflow.test/p/ret",
            "cancellation_url": "https://portal.wiflow.test/p/cancel",
        },
    )
    assert replay.status_code == 201
    assert replay.json()["payment_intent_id"] == body["payment_intent_id"]
    assert replay.json()["status_token"] is None
    assert replay.json()["claim_token"] is None

    conflict = client.post(
        f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
        headers={"Idempotency-Key": "portal-idem-1"},
        json={
            "internet_package_id": pkg_a_id,
            "payer_email": "other@example.com",
            "callback_url": "https://portal.wiflow.test/p/ret",
        },
    )
    assert conflict.status_code == 409

    # I. Provider timeout -> RECONCILIATION_REQUIRED (never false confirmation).
    state["checkout_timeout"] = True
    to_resp = client.post(
        f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
        headers={"Idempotency-Key": "portal-timeout-1"},
        json={
            "internet_package_id": pkg_a_id,
            "payer_phone_e164": "+254712345678",
            "callback_url": "https://portal.wiflow.test/p/ret",
        },
    )
    assert to_resp.status_code == 201
    assert to_resp.json()["accepted"] is False
    assert to_resp.json()["ambiguous"] is True
    assert to_resp.json()["status"] == "RECONCILIATION_REQUIRED"


# ---------------------------------------------------------------------------
# 2. Full authoritative verification -> outbox -> RADIUS provisioning -> claim
#    + Daraja captive-portal regression
# ---------------------------------------------------------------------------


def test_portal_pesapal_end_to_end_authoritative_provisioning_and_daraja_regression(
    m134_env: dict[str, Any],
) -> None:
    app = m134_env["app"]
    client = m134_env["client"]
    session_factory = m134_env["session_factory"]
    settings = m134_env["settings"]
    tenant_a_id = m134_env["tenant_a_id"]
    slug_a = m134_env["slug_a"]
    slug_b = m134_env["slug_b"]
    hdr_a = m134_env["hdr_a"]
    pkg_a_id = m134_env["pkg_a_id"]
    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id,
        user_id=m134_env["owner_a_id"],
        membership_id=m134_env["owner_a_mem_id"],
    )

    state: dict[str, Any] = {"status_body": {}}
    adapter = _make_mock_pesapal_adapter(state)
    app.dependency_overrides[get_pesapal_adapter] = lambda: adapter
    app.dependency_overrides[get_payment_adapter] = lambda: _StubDarajaAdapter()

    # Register both Pesapal SANDBOX and Daraja SANDBOX gateways for Tenant A.
    pp_gw = client.post(
        "/api/v1/payments/pesapal/gateways",
        headers=hdr_a,
        json={
            "environment": "SANDBOX",
            "consumer_key": "ck-e2e-1",
            "consumer_secret": "cs-e2e-1",
            "callback_base_url": "https://api.wiflow.test",
        },
    )
    assert pp_gw.status_code == 201
    mp_gw = client.post(
        "/api/v1/payments/gateways",
        headers=hdr_a,
        json={
            "provider_code": "MPESA_DARAJA",
            "environment": "SANDBOX",
            "shortcode": "174379",
            "shortcode_type": "PAYBILL",
            "callback_base_url": "https://api.wiflow.test",
            "consumer_key": "daraja-ck",
            "consumer_secret": "daraja-cs",
            "passkey": "daraja-passkey",
        },
    )
    assert mp_gw.status_code == 201

    cfg = client.get(f"/api/v1/portal/{slug_a}/config").json()
    assert cfg["mpesa_enabled"] is True
    assert cfg["pesapal_enabled"] is True

    # 1. Start Pesapal captive portal checkout.
    ck = client.post(
        f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
        headers={"Idempotency-Key": "portal-e2e-pesapal"},
        json={
            "internet_package_id": pkg_a_id,
            "payer_phone_e164": "+254711111222",
            "callback_url": "https://portal.wiflow.test/p/ret",
        },
    )
    assert ck.status_code == 201
    ck_body = ck.json()
    intent_id = ck_body["payment_intent_id"]
    internal_ref = ck_body["internal_reference"]
    status_token = ck_body["status_token"]
    claim_token = ck_body["claim_token"]

    # 2. Before authoritative verification: status is PENDING, credentials NOT ready,
    #    claim rejected (409), and cross-tenant status lookup rejected (401).
    st_pending = client.get(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/status",
        headers={"X-Portal-Status-Token": status_token},
    )
    assert st_pending.status_code == 200
    assert st_pending.json()["portal_status"] == "PENDING"
    assert st_pending.json()["credentials_ready"] is False

    # Polling status for a pending Pesapal intent ensures a durable verification job exists.
    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        vjob = session.scalar(
            select(PaymentVerificationJob).where(
                PaymentVerificationJob.payment_intent_id == UUID(intent_id)
            )
        )
        assert vjob is not None

    # Cross-tenant / wrong-token status check rejected.
    assert (
        client.get(
            f"/api/v1/portal/{slug_b}/payments/intents/{intent_id}/status",
            headers={"X-Portal-Status-Token": status_token},
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/claim-credentials",
            headers={
                "X-Portal-Claim-Token": claim_token,
                "X-Claim-Idempotency-Key": "claim-early",
            },
        ).status_code
        == 409
    )

    # 3. Authoritative server-side verification settles payment & publishes outbox event,
    #    but BEFORE outbox/RADIUS provisioning runs, portal_status is CONFIRMED (NOT ACTIVE!).
    state["status_body"] = {
        "status_code": 1,
        "amount": 150.00,
        "currency": "KES",
        "merchant_reference": internal_ref,
        "confirmation_code": "CONF-PORTAL-E2E",
        "payment_account": "+254711111222",
    }
    ver = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=UUID(intent_id),
        settings=settings,
        adapter=adapter,
    )
    assert ver.settled is True

    st_confirmed = client.get(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/status",
        headers={"X-Portal-Status-Token": status_token},
    )
    assert st_confirmed.status_code == 200
    assert st_confirmed.json()["portal_status"] == "CONFIRMED"
    assert st_confirmed.json()["credentials_ready"] is False

    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        assert session.scalar(select(Payment)) is not None
        outbox = session.scalar(
            select(OutboxEvent).where(OutboxEvent.event_type == "payment.confirmed")
        )
        assert outbox is not None and outbox.status == "PENDING"

    # 4. Run existing subscription outbox + RADIUS provisioning worker.
    outbox_res = process_tenant_outbox_events(
        session_factory,
        settings=settings,
        coa_adapter=RadclientCoaAdapter(),
        tenant_id=tenant_a_id,
    )
    assert outbox_res["processed"] >= 1

    # 5. Now portal_status is ACTIVE & credentials_ready=True -> customer can claim credentials.
    st_active = client.get(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/status",
        headers={"X-Portal-Status-Token": status_token},
    )
    assert st_active.status_code == 200
    assert st_active.json()["portal_status"] == "ACTIVE"
    assert st_active.json()["credentials_ready"] is True

    claim_resp = client.post(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/claim-credentials",
        headers={
            "X-Portal-Claim-Token": claim_token,
            "X-Claim-Idempotency-Key": "claim-ok-1",
        },
    )
    assert claim_resp.status_code == 200, claim_resp.text
    creds = claim_resp.json()
    assert creds["hotspot_username"]
    assert creds["hotspot_password"]
    assert creds["rate_limit"] == "5000k/10000k"

    # 6. Daraja captive-portal STK Push regression still works identically.
    stk_resp = client.post(
        f"/api/v1/portal/{slug_a}/payments/stk-push",
        headers={"Idempotency-Key": "portal-e2e-daraja"},
        json={
            "internet_package_id": pkg_a_id,
            "payer_phone_e164": "+254711111333",
        },
    )
    assert stk_resp.status_code == 201, stk_resp.text
    assert stk_resp.json()["status"] == "PENDING_CONFIRMATION"


# ---------------------------------------------------------------------------
# 3. Deterministic validation of documented walled-garden rules
#    (Validates configuration hygiene only; does NOT simulate live MikroTik)
# ---------------------------------------------------------------------------


def test_documented_walled_garden_rules_enforce_minimal_allowlist_hygiene() -> None:
    doc_path = (
        Path(__file__).resolve().parents[2]
        / "documentation"
        / "PESAPAL_CAPTIVE_PORTAL_WALLED_GARDEN.md"
    )
    assert doc_path.exists(), f"Missing walled-garden doc at {doc_path}"
    content = doc_path.read_text(encoding="utf-8")

    # Extract active RouterOS `add dst-host=...` lines (excluding commented examples).
    rule_lines = [
        line.strip()
        for line in content.splitlines()
        if line.strip().startswith("add ") and "dst-host=" in line
    ]
    assert len(rule_lines) >= 3, "Expected portal, API, and Pesapal walled-garden rules"

    for rule in rule_lines:
        host_match = re.search(r"dst-host=([^\s]+)", rule)
        port_match = re.search(r"dst-port=(\d+)", rule)
        assert host_match is not None, f"Rule missing dst-host: {rule}"
        host = host_match.group(1)
        # Never allow wildcards or raw cloud CIDRs in active walled-garden rules.
        assert "*" not in host, f"Wildcard host forbidden in walled garden: {rule}"
        assert "/" not in host, f"CIDR block forbidden in host walled garden: {rule}"
        # Strictly HTTPS (TCP 443) for portal/API/Pesapal rules.
        assert port_match is not None and port_match.group(1) == "443", (
            f"Walled-garden rule must restrict to TCP 443: {rule}"
        )
        assert "protocol=tcp" in rule and "action=allow" in rule

    # Document must distinguish backend-only APIs, sandbox inspection, and rollback.
    assert "requires sandbox/browser inspection" in content.lower()
    assert "/ip hotspot walled-garden remove" in content
    assert "cybqa.pesapal.com" in content
    assert "pay.pesapal.com" in content
