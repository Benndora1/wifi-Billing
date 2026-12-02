"""Milestone 13.5: Pesapal Pre-Production Security Hardening Regression Tests.

Proves against real PostgreSQL, FastAPI, and RLS (zero live Pesapal calls):
  1. Unauthenticated callers cannot supply an arbitrary callback_url origin.
  2. Unauthenticated callers cannot supply an arbitrary cancellation_url origin.
  3. Unexpected schemes and embedded credentials are rejected.
  4. Unapproved origins are rejected.
  5. Tenant A cannot construct return URLs for Tenant B.
  6. Query parameters cannot inject status/claim tokens or secrets into return URLs.
  7. Valid captive portal handoff parameters (link_login_only, mac_address, dst_url) work.
  8. Authenticated ISP checkout enforces the exact same trusted-origin policy.
  9. Browser return parameters cannot confirm payment.
  10. Payment confirmation still requires authoritative provider verification.
  11. Credential claims still require the claim token and ACTIVE provisioning state.
  12. Existing Daraja and Pesapal checkout behavior remains intact.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.v1.auth import get_login_throttler
from app.api.v1.payments import get_payment_adapter, get_pesapal_adapter
from app.api.v1.vouchers import get_portal_payment_throttler
from app.core.config import Settings, get_settings
from app.db.session import get_session_factory
from app.integrations.payments.base import ProviderInitiationResult
from app.integrations.payments.pesapal.adapter import PesapalAdapter
from app.integrations.radius.coa import RadclientCoaAdapter
from app.main import create_app
from app.modules.identity.models import User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.payments.pesapal_service import verify_pesapal_payment_intent
from app.modules.subscriptions.service import process_tenant_outbox_events


def _future_expiry_iso(seconds: int = 300) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


class _AllowAllPortalThrottler:
    def is_throttled(self, **_kwargs: Any) -> bool:
        return False


class _StubDarajaAdapter:
    def initiate_stk_push(self, *args: Any, **kwargs: Any) -> ProviderInitiationResult:
        return ProviderInitiationResult(
            accepted=True,
            checkout_request_id=f"ws_CO_m135_{uuid4().hex[:8]}",
            merchant_request_id=f"mr_m135_{uuid4().hex[:8]}",
            response_code="0",
            response_description="Success",
        )


@pytest.fixture()
def m135_env() -> Iterator[dict[str, Any]]:
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M13.5 Security Hardening",
        app_env="test",
        database_url=base.database_url,
        redis_url=base.redis_url,
        login_max_attempts_per_window=100,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        cookie_secure=False,
        auth_expose_dev_tokens=True,
        portal_public_base_url="https://portal.wiflow.test",
        pesapal_allowed_return_origins="https://dashboard.wiflow.test",
    )
    session_factory = get_session_factory()
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_login_throttler] = lambda: LoginThrottler(settings)
    app.dependency_overrides[get_portal_payment_throttler] = lambda: _AllowAllPortalThrottler()
    client = TestClient(app)

    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m135-admin-{suffix}@example.com"
    owner_a_email = f"m135-a-{suffix}@example.com"
    owner_b_email = f"m135-b-{suffix}@example.com"
    slug_a = f"m135-a-{suffix}"
    slug_b = f"m135-b-{suffix}"
    plan_code = f"m135-plan-{suffix}"

    with session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M13.5 Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        session.add(admin)
        session.flush()

    admin_tok = client.post(
        "/api/v1/auth/token", json={"email": admin_email, "password": password}
    ).json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    plan_resp = client.post(
        "/api/v1/platform/saas-plans",
        headers=admin_hdr,
        json={
            "code": plan_code,
            "name": "M13.5 Plan",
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

    tenant_a_id = _onboard("M13.5 ISP A", slug_a, owner_a_email)
    tenant_b_id = _onboard("M13.5 ISP B", slug_b, owner_b_email)

    tok_a = client.post(
        "/api/v1/auth/token", json={"email": owner_a_email, "password": password}
    ).json()["access_token"]
    tok_b = client.post(
        "/api/v1/auth/token", json={"email": owner_b_email, "password": password}
    ).json()["access_token"]
    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    hdr_b = {"Authorization": f"Bearer {tok_b}"}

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
                "fair_usage_policy": "Standard FUP",
                "status": "ACTIVE",
            },
        )
        assert pkg.status_code == 201, pkg.text
        return str(pkg.json()["id"])

    pkg_a_id = _create_package(hdr_a, f"SEC-A-{suffix}", "100.00")
    pkg_b_id = _create_package(hdr_b, f"SEC-B-{suffix}", "200.00")

    yield {
        "app": app,
        "client": client,
        "session_factory": session_factory,
        "settings": settings,
        "tenant_a_id": tenant_a_id,
        "tenant_b_id": tenant_b_id,
        "slug_a": slug_a,
        "slug_b": slug_b,
        "hdr_a": hdr_a,
        "hdr_b": hdr_b,
        "pkg_a_id": pkg_a_id,
        "pkg_b_id": pkg_b_id,
    }
    app.dependency_overrides.clear()


def test_m135_server_controlled_return_urls_and_trusted_origin_hardening(
    m135_env: dict[str, Any],
) -> None:
    app = m135_env["app"]
    client = m135_env["client"]
    session_factory = m135_env["session_factory"]
    settings = m135_env["settings"]
    tenant_a_id = m135_env["tenant_a_id"]
    slug_a = m135_env["slug_a"]
    slug_b = m135_env["slug_b"]
    hdr_a = m135_env["hdr_a"]
    pkg_a_id = m135_env["pkg_a_id"]

    submitted_orders: list[dict[str, Any]] = []
    status_body: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/Auth/RequestToken"):
            return httpx.Response(
                200, json={"token": "tok-m135", "expiryDate": _future_expiry_iso()}
            )
        if path.endswith("/URLSetup/GetIpnList"):
            return httpx.Response(200, json=[])
        if path.endswith("/URLSetup/RegisterIPN"):
            body = json.loads(request.content.decode())
            return httpx.Response(
                200,
                json={
                    "ipn_id": f"ipn-{uuid4().hex[:8]}",
                    "url": body["url"],
                    "ipn_notification_type": "GET",
                },
            )
        if path.endswith("/Transactions/SubmitOrderRequest"):
            body = json.loads(request.content.decode())
            submitted_orders.append(body)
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
        if path.endswith("/Transactions/GetTransactionStatus"):
            return httpx.Response(200, json=status_body)
        return httpx.Response(404)

    adapter = PesapalAdapter(http_transport=httpx.MockTransport(handler))
    app.dependency_overrides[get_pesapal_adapter] = lambda: adapter
    app.dependency_overrides[get_payment_adapter] = lambda: _StubDarajaAdapter()

    # Register Pesapal SANDBOX + Daraja SANDBOX gateways for Tenant A.
    pp_gw = client.post(
        "/api/v1/payments/pesapal/gateways",
        headers=hdr_a,
        json={
            "environment": "SANDBOX",
            "consumer_key": "ck-m135-1",
            "consumer_secret": "cs-m135-1",
            "callback_base_url": "https://api.wiflow.test",
        },
    )
    assert pp_gw.status_code == 201
    gw_a_id = pp_gw.json()["id"]
    cb_secret = pp_gw.json()["callback_url"].rstrip("/").split("/")[-1]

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

    # 1 & 2. Unauthenticated caller CANNOT supply callback_url or cancellation_url (422).
    r_cb_spoof = client.post(
        f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
        headers={"Idempotency-Key": "m135-cb-spoof"},
        json={
            "internet_package_id": pkg_a_id,
            "payer_phone_e164": "+254712345678",
            "callback_url": "https://attacker.evil/steal",
        },
    )
    assert r_cb_spoof.status_code == 422

    r_cancel_spoof = client.post(
        f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
        headers={"Idempotency-Key": "m135-cancel-spoof"},
        json={
            "internet_package_id": pkg_a_id,
            "payer_phone_e164": "+254712345678",
            "cancellation_url": "https://attacker.evil/cancel",
        },
    )
    assert r_cancel_spoof.status_code == 422

    # 3. Unsafe schemes, embedded credentials, and external hosts in handoff params rejected (400).
    for bad_login in [
        "javascript:alert(1)",
        "http://user:pass@192.168.88.1/login",
        "https://attacker.evil/login",
    ]:
        r_bad_login = client.post(
            f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
            headers={"Idempotency-Key": f"m135-bad-login-{uuid4().hex[:6]}"},
            json={
                "internet_package_id": pkg_a_id,
                "payer_phone_e164": "+254712345678",
                "link_login_only": bad_login,
            },
        )
        assert r_bad_login.status_code == 400, f"Expected 400 for {bad_login}"

    for bad_dst in ["javascript:alert(1)", "data:text/html,xss", "https://u:p@example.com"]:
        r_bad_dst = client.post(
            f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
            headers={"Idempotency-Key": f"m135-bad-dst-{uuid4().hex[:6]}"},
            json={
                "internet_package_id": pkg_a_id,
                "payer_phone_e164": "+254712345678",
                "dst_url": bad_dst,
            },
        )
        assert r_bad_dst.status_code == 400, f"Expected 400 for {bad_dst}"

    # 4 & 8. Authenticated ISP checkout enforces the exact same trusted-origin policy.
    for bad_isp_cb in [
        "https://attacker.evil/return",
        "javascript:alert(1)",
        "https://user:pass@dashboard.wiflow.test/cb",
        "https://dashboard.wiflow.test/../etc/passwd",
    ]:
        r_isp_bad = client.post(
            "/api/v1/payments/pesapal/checkout",
            headers={**hdr_a, "Idempotency-Key": f"m135-isp-bad-{uuid4().hex[:6]}"},
            json={
                "gateway_account_id": gw_a_id,
                "expected_amount": "100.00",
                "currency_code": "KES",
                "payer_phone_e164": "+254712345678",
                "description": "Test",
                "callback_url": bad_isp_cb,
            },
        )
        assert r_isp_bad.status_code == 400, f"Expected 400 for ISP callback {bad_isp_cb}"

    # Unapproved cancellation_url on authenticated ISP checkout is also rejected.
    r_isp_bad_cancel = client.post(
        "/api/v1/payments/pesapal/checkout",
        headers={**hdr_a, "Idempotency-Key": "m135-isp-bad-cancel"},
        json={
            "gateway_account_id": gw_a_id,
            "expected_amount": "100.00",
            "currency_code": "KES",
            "payer_phone_e164": "+254712345678",
            "description": "Test",
            "callback_url": "https://dashboard.wiflow.test/payments/return",
            "cancellation_url": "https://attacker.evil/cancel",
        },
    )
    assert r_isp_bad_cancel.status_code == 400

    # Approved origin on authenticated ISP checkout succeeds.
    r_isp_ok = client.post(
        "/api/v1/payments/pesapal/checkout",
        headers={**hdr_a, "Idempotency-Key": "m135-isp-ok"},
        json={
            "gateway_account_id": gw_a_id,
            "expected_amount": "100.00",
            "currency_code": "KES",
            "payer_phone_e164": "+254712345678",
            "description": "Approved ISP",
            "callback_url": "https://dashboard.wiflow.test/payments/return",
            "cancellation_url": "https://dashboard.wiflow.test/payments/cancel",
        },
    )
    assert r_isp_ok.status_code == 201, r_isp_ok.text

    # 5, 6, 7. Public captive portal checkout constructs return URLs strictly server-side from
    #          trusted portal_public_base_url + /p/{tenant_slug}, preserves valid handoff params,
    #          and NEVER embeds tokens/secrets or another tenant's slug.
    submitted_orders.clear()
    ok_portal = client.post(
        f"/api/v1/portal/{slug_a}/payments/pesapal/checkout",
        headers={"Idempotency-Key": "m135-portal-valid"},
        json={
            "internet_package_id": pkg_a_id,
            "payer_email": "guest@example.com",
            "mac_address": "AA:BB:CC:DD:EE:FF",
            "link_login_only": "http://192.168.88.1/login",
            "dst_url": "https://example.com/welcome",
        },
    )
    assert ok_portal.status_code == 201, ok_portal.text
    portal_body = ok_portal.json()
    assert len(submitted_orders) == 1
    sent_cb = submitted_orders[0]["callback_url"]
    sent_cancel = submitted_orders[0]["cancellation_url"]

    parsed_cb = urlparse(sent_cb)
    parsed_cancel = urlparse(sent_cancel)
    assert f"{parsed_cb.scheme}://{parsed_cb.netloc}" == "https://portal.wiflow.test"
    assert f"{parsed_cancel.scheme}://{parsed_cancel.netloc}" == "https://portal.wiflow.test"
    assert parsed_cb.path == f"/p/{slug_a}"
    assert parsed_cancel.path == f"/p/{slug_a}"
    assert slug_b not in sent_cb and slug_b not in sent_cancel

    cb_qs = parse_qs(parsed_cb.query)
    assert cb_qs["pesapal_return"] == ["1"]
    assert cb_qs["link-login-only"] == ["http://192.168.88.1/login"]
    assert cb_qs["mac"] == ["AA:BB:CC:DD:EE:FF"]
    assert cb_qs["dst"] == ["https://example.com/welcome"]

    # Zero tokens or secrets in constructed return URLs.
    for forbidden in (
        portal_body["status_token"],
        portal_body["claim_token"],
        cb_secret,
        "ck-m135-1",
        "cs-m135-1",
    ):
        assert forbidden not in sent_cb
        assert forbidden not in sent_cancel

    # 9, 10, 11. Browser return alone cannot confirm payment; claim requires ACTIVE + claim_token.
    intent_id = portal_body["payment_intent_id"]
    status_token = portal_body["status_token"]
    claim_token = portal_body["claim_token"]

    st1 = client.get(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/status",
        headers={"X-Portal-Status-Token": status_token},
    )
    assert st1.status_code == 200 and st1.json()["portal_status"] == "PENDING"
    assert (
        client.post(
            f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/claim-credentials",
            headers={
                "X-Portal-Claim-Token": claim_token,
                "X-Claim-Idempotency-Key": "claim-premature",
            },
        ).status_code
        == 409
    )

    # Authoritative verification -> outbox -> RADIUS provisioning -> ACTIVE -> claim succeeds.
    status_body.update(
        {
            "status_code": 1,
            "amount": 100.00,
            "currency": "KES",
            "merchant_reference": portal_body["internal_reference"],
            "confirmation_code": "CONF-M135-1",
        }
    )
    ver = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=UUID(intent_id),
        settings=settings,
        adapter=adapter,
    )
    assert ver.settled is True
    process_tenant_outbox_events(
        session_factory,
        settings=settings,
        coa_adapter=RadclientCoaAdapter(),
        tenant_id=tenant_a_id,
    )
    st_active = client.get(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/status",
        headers={"X-Portal-Status-Token": status_token},
    )
    assert st_active.json()["portal_status"] == "ACTIVE"
    assert st_active.json()["credentials_ready"] is True

    # Cross-tenant claim rejected (401); valid tenant claim succeeds (200).
    assert (
        client.post(
            f"/api/v1/portal/{slug_b}/payments/intents/{intent_id}/claim-credentials",
            headers={
                "X-Portal-Claim-Token": claim_token,
                "X-Claim-Idempotency-Key": "claim-cross-tenant",
            },
        ).status_code
        == 401
    )
    claim_ok = client.post(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/claim-credentials",
        headers={
            "X-Portal-Claim-Token": claim_token,
            "X-Claim-Idempotency-Key": "claim-ok-m135",
        },
    )
    assert claim_ok.status_code == 200
    assert claim_ok.json()["hotspot_username"] and claim_ok.json()["hotspot_password"]

    # 12. Existing Daraja STK Push captive portal behavior remains intact.
    stk = client.post(
        f"/api/v1/portal/{slug_a}/payments/stk-push",
        headers={"Idempotency-Key": "m135-daraja-reg"},
        json={"internet_package_id": pkg_a_id, "payer_phone_e164": "+254712345679"},
    )
    assert stk.status_code == 201 and stk.json()["status"] == "PENDING_CONFIRMATION"

    # 13. Audit hardening regressions:
    #     - DNS hotspot allowlist (`portal_allowed_hotspot_hosts`) parity with frontend
    #     - Percent-encoded traversal (`%2e%2e`) and ASCII control chars (`\t`) rejected
    #     - PRODUCTION HTTPS enforcement for both public portal and authenticated ISP checkout
    from app.modules.identity.service import AuthError
    from app.modules.payments.pesapal_service import (
        _build_trusted_portal_return_url,
        _validate_hotspot_login_handoff_url,
        _validate_trusted_return_url,
    )

    dns_settings = settings.model_copy(
        update={"portal_allowed_hotspot_hosts": "hotspot.acme.example"}
    )
    assert (
        _validate_hotspot_login_handoff_url(
            "https://hotspot.acme.example/login",
            settings=dns_settings,
            allow_loopback=False,
        )
        == "https://hotspot.acme.example/login"
    )
    with pytest.raises(AuthError):
        _validate_hotspot_login_handoff_url(
            "http://127.0.0.1/login",
            settings=dns_settings,
            allow_loopback=False,
        )

    for bad_encoded in [
        "https://dashboard.wiflow.test/%2e%2e/secret",
        "https://dashboard.wiflow.test/\t/cb",
        "https://@dashboard.wiflow.test/cb",
    ]:
        with pytest.raises(AuthError):
            _validate_trusted_return_url(
                bad_encoded,
                settings=settings,
                require_https=True,
                field_name="callback_url",
            )

    http_prod_settings = settings.model_copy(
        update={
            "portal_public_base_url": "http://portal.wiflow.test",
            "pesapal_allowed_return_origins": "http://dashboard.wiflow.test",
        }
    )
    with pytest.raises(AuthError):
        _build_trusted_portal_return_url(
            settings=http_prod_settings,
            tenant_slug=slug_a,
            require_https=True,
            cancelled=False,
            link_login_only=None,
            mac_address=None,
            dst_url=None,
        )
    with pytest.raises(AuthError):
        _validate_trusted_return_url(
            "http://dashboard.wiflow.test/return",
            settings=http_prod_settings,
            require_https=True,
            field_name="callback_url",
        )
