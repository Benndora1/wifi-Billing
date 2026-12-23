"""Milestone 12.10.1: Focused FastAPI CORS preflight tests for captive-portal and dashboard."""

from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def _make_client() -> TestClient:
    # Instantiate with explicit default Settings (ignoring any local .env overrides)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    return TestClient(create_app(settings=settings))


def test_captive_portal_cors_preflight_allows_stk_status_claim_and_voucher() -> None:
    client = _make_client()
    intent_id = str(uuid4())

    cases = [
        (
            "http://localhost:3001",
            "/api/v1/portal/acme-wifi/payments/stk-push",
            "POST",
            "Content-Type, Idempotency-Key",
        ),
        (
            "http://127.0.0.1:3001",
            f"/api/v1/portal/acme-wifi/payments/intents/{intent_id}/status",
            "GET",
            "X-Portal-Status-Token",
        ),
        (
            "http://localhost:3001",
            f"/api/v1/portal/acme-wifi/payments/intents/{intent_id}/claim-credentials",
            "POST",
            "X-Portal-Claim-Token, X-Claim-Idempotency-Key",
        ),
        (
            "http://localhost:3001",
            "/api/v1/portal/acme-wifi/vouchers/redeem",
            "POST",
            "Content-Type",
        ),
    ]

    for origin, path, method, req_headers in cases:
        resp = client.options(
            path,
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": method,
                "Access-Control-Request-Headers": req_headers,
            },
        )
        assert resp.status_code == 200, (
            f"Preflight failed for {origin} {method} {path}: {resp.text}"
        )
        assert resp.headers.get("access-control-allow-origin") == origin
        allowed = {
            h.strip().lower()
            for h in (resp.headers.get("access-control-allow-headers") or "").split(",")
            if h.strip()
        }
        for expected_hdr in req_headers.split(","):
            assert expected_hdr.strip().lower() in allowed


def test_dashboard_cors_preflight_remains_intact_and_untrusted_origin_is_rejected() -> None:
    client = _make_client()

    dash_resp = client.options(
        "/api/v1/auth/login",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type, X-CSRF-Token, Authorization",
        },
    )
    assert dash_resp.status_code == 200
    assert dash_resp.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert dash_resp.headers.get("access-control-allow-credentials") == "true"

    evil_resp = client.options(
        "/api/v1/portal/acme-wifi/payments/stk-push",
        headers={
            "Origin": "https://attacker.evil",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type, Idempotency-Key",
        },
    )
    assert evil_resp.status_code == 400
    assert "access-control-allow-origin" not in evil_resp.headers
