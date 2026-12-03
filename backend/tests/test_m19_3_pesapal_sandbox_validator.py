"""Unit tests for M19.3 Pesapal Sandbox Validation Harness (synthetic credentials only)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from app.integrations.payments.base import PesapalCredentialsConfig
from app.integrations.payments.pesapal.adapter import PesapalAdapter
from app.integrations.payments.pesapal.sandbox_validator import (
    extract_walled_garden_hosts,
    run_stage_a,
    run_stage_b,
)


def _synthetic_sandbox_config() -> PesapalCredentialsConfig:
    return PesapalCredentialsConfig(
        environment="SANDBOX",
        consumer_key="synthetic_sandbox_key_001",
        consumer_secret="synthetic_sandbox_secret_001",
        timeout_seconds=5.0,
    )


def test_stage_a_validator_passes_and_redacts_secrets() -> None:
    token_calls = 0
    secret_path_token = "super_secret_ipn_bearer_999"
    tid = str(uuid4())

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls
        if request.url.path.endswith("/Auth/RequestToken"):
            body = json.loads(request.content.decode("utf-8"))
            if body.get("consumer_secret") != "synthetic_sandbox_secret_001":
                return httpx.Response(
                    200,
                    json={"token": None, "error": {"code": "invalid_consumer_key_or_secret"}},
                )
            token_calls += 1
            expiry = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
            return httpx.Response(
                200,
                json={"token": f"jwt-sandbox-{token_calls}", "expiryDate": expiry},
            )

        if request.url.path.endswith("/URLSetup/GetIpnList"):
            return httpx.Response(
                200,
                json=[
                    {
                        "ipn_id": "ipn-123",
                        "url": f"https://tunnel.example/api/v1/payments/callbacks/pesapal/{tid}/{secret_path_token}",
                        "ipn_notification_type": "GET",
                        "ipn_status": 1,
                    }
                ],
            )

        if request.url.path.endswith("/Transactions/GetTransactionStatus"):
            return httpx.Response(
                200,
                json={"status_code": 0, "payment_status_description": "INVALID"},
            )

        return httpx.Response(404)

    adapter = PesapalAdapter(http_transport=httpx.MockTransport(handler))
    report = run_stage_a(_synthetic_sandbox_config(), adapter=adapter)
    serialized = json.dumps(report)

    assert report["all_passed"] is True
    assert token_calls == 2  # initial acquisition + forced renewal
    assert "synthetic_sandbox_secret_001" not in serialized
    assert "synthetic_sandbox_key_001" not in serialized
    assert "jwt-sandbox-1" not in serialized
    assert "jwt-sandbox-2" not in serialized
    assert secret_path_token not in serialized
    assert "[REDACTED]" in serialized


def test_stage_b_validator_requires_https_and_sandbox_only() -> None:
    prod_cfg = PesapalCredentialsConfig(
        environment="PRODUCTION",
        consumer_key="synthetic_key",
        consumer_secret="synthetic_secret",
    )
    with pytest.raises(ValueError, match="SANDBOX"):
        run_stage_a(prod_cfg)

    with pytest.raises(ValueError, match="HTTPS-only"):
        run_stage_b(
            _synthetic_sandbox_config(),
            ipn_url="http://insecure.example/ipn",
            callback_url="https://tunnel.example/return",
            inspect_checkout_hosts=False,
        )


def test_stage_b_validator_registers_ipn_submits_order_and_checks_status() -> None:
    tid = str(uuid4())
    ipn_secret = "synthetic_ipn_secret_abc"
    ipn_url = f"https://tunnel.example/api/v1/payments/callbacks/pesapal/{tid}/{ipn_secret}"
    callback_url = "https://tunnel.example/checkout/return"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/Auth/RequestToken"):
            expiry = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
            return httpx.Response(200, json={"token": "jwt-stage-b", "expiryDate": expiry})
        if request.url.path.endswith("/URLSetup/GetIpnList"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/URLSetup/RegisterIPN"):
            return httpx.Response(
                200,
                json={"ipn_id": "ipn-new-456", "url": ipn_url, "ipn_notification_type": "GET"},
            )
        if request.url.path.endswith("/Transactions/SubmitOrderRequest"):
            return httpx.Response(
                200,
                json={
                    "order_tracking_id": "trk-789",
                    "merchant_reference": "WIFLOW-M193-TEST",
                    "redirect_url": "https://cybqa.pesapal.com/pesapaliframe/PesapalIframe3/Index?OrderTrackingId=trk-789",
                    "status": "200",
                },
            )
        if request.url.path.endswith("/Transactions/GetTransactionStatus"):
            return httpx.Response(
                200,
                json={
                    "status_code": 0,
                    "payment_status_description": "INVALID",
                    "amount": 10.0,
                    "currency": "KES",
                },
            )
        return httpx.Response(404)

    adapter = PesapalAdapter(http_transport=httpx.MockTransport(handler))
    report = run_stage_b(
        _synthetic_sandbox_config(),
        ipn_url=ipn_url,
        callback_url=callback_url,
        amount=Decimal("10.00"),
        adapter=adapter,
        inspect_checkout_hosts=False,
    )
    serialized = json.dumps(report)

    assert report["all_passed"] is True
    assert ipn_secret not in serialized
    assert "[REDACTED]" in serialized


def test_extract_walled_garden_hosts_deduplicates_and_sorts() -> None:
    html = """
    <html>
      <head>
        <link href="https://cdn.pesapal.com/styles.css" rel="stylesheet" />
        <script src="https://js.stripe.com/v3/"></script>
        <script src="https://cdn.pesapal.com/app.js"></script>
      </head>
    </html>
    """
    hosts = extract_walled_garden_hosts(
        html,
        initial_url="https://cybqa.pesapal.com/pesapaliframe/PesapalIframe3/Index",
    )
    assert hosts == ["cdn.pesapal.com", "cybqa.pesapal.com", "js.stripe.com"]
