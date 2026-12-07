"""Unit tests for M19.3 Pesapal Sandbox Validation Harness (synthetic credentials only)."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from app.integrations.payments.base import PesapalCredentialsConfig
from app.integrations.payments.pesapal.adapter import PesapalAdapter, _credential_cache_key
from app.integrations.payments.pesapal.sandbox_validator import (
    SUPPORTED_SANDBOX_COUNTRIES,
    extract_walled_garden_hosts,
    load_all_sandbox_country_credentials,
    load_sandbox_country_credentials,
    load_sandbox_credentials,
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


def _clear_pesapal_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PESAPAL_SANDBOX_CONSUMER_KEY", raising=False)
    monkeypatch.delenv("PESAPAL_SANDBOX_CONSUMER_SECRET", raising=False)
    for code in SUPPORTED_SANDBOX_COUNTRIES:
        monkeypatch.delenv(f"PESAPAL_SANDBOX_{code}_CONSUMER_KEY", raising=False)
        monkeypatch.delenv(f"PESAPAL_SANDBOX_{code}_CONSUMER_SECRET", raising=False)


def test_seven_country_sandbox_credentials_loaded_independently(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_pesapal_env(monkeypatch)
    lines = []
    for idx, code in enumerate(SUPPORTED_SANDBOX_COUNTRIES, start=1):
        lines.append(f"PESAPAL_SANDBOX_{code}_CONSUMER_KEY=synthetic_key_{code}_{idx}")
        lines.append(f"PESAPAL_SANDBOX_{code}_CONSUMER_SECRET=synthetic_secret_{code}_{idx}")
    env_file = tmp_path / ".env"
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    results = load_all_sandbox_country_credentials(env_file=env_file)
    assert tuple(results.keys()) == SUPPORTED_SANDBOX_COUNTRIES

    seen_cache_keys: set[str] = set()
    for idx, code in enumerate(SUPPORTED_SANDBOX_COUNTRIES, start=1):
        st = results[code]
        assert st.is_configured is True
        assert st.status == "CONFIGURED"
        assert st.source == "COUNTRY_SPECIFIC"
        assert st.config is not None
        assert st.config.environment == "SANDBOX"
        assert st.config.consumer_key == f"synthetic_key_{code}_{idx}"
        assert st.config.consumer_secret == f"synthetic_secret_{code}_{idx}"
        # repr() must never expose credential values
        rep = repr(st)
        assert f"synthetic_key_{code}_{idx}" not in rep
        assert f"synthetic_secret_{code}_{idx}" not in rep
        seen_cache_keys.add(_credential_cache_key(st.config))

    # Every country must hash to an independent OAuth token cache entry.
    assert len(seen_cache_keys) == 7


def test_kenya_generic_fallback_and_explicit_ke_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_pesapal_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "PESAPAL_SANDBOX_CONSUMER_KEY=generic_ke_key\n"
        "PESAPAL_SANDBOX_CONSUMER_SECRET=generic_ke_secret\n",
        encoding="utf-8",
    )

    all_res = load_all_sandbox_country_credentials(env_file=env_file)
    # KE falls back to generic pair when no KE-specific vars exist
    assert all_res["KE"].status == "CONFIGURED"
    assert all_res["KE"].source == "GENERIC_FALLBACK"
    assert all_res["KE"].config is not None
    assert all_res["KE"].config.consumer_key == "generic_ke_key"
    assert load_sandbox_credentials(env_file=env_file).consumer_key == "generic_ke_key"

    # Generic pair MUST NEVER be substituted for any non-KE country
    for code in ("UG", "TZ", "MW", "RW", "ZM", "ZW"):
        assert all_res[code].status == "UNCONFIGURED"
        assert all_res[code].config is None

    # Explicit KE-specific pair takes precedence over generic pair
    env_file.write_text(
        "PESAPAL_SANDBOX_CONSUMER_KEY=generic_ke_key\n"
        "PESAPAL_SANDBOX_CONSUMER_SECRET=generic_ke_secret\n"
        "PESAPAL_SANDBOX_KE_CONSUMER_KEY=explicit_ke_key\n"
        "PESAPAL_SANDBOX_KE_CONSUMER_SECRET=explicit_ke_secret\n",
        encoding="utf-8",
    )
    ke_explicit = load_sandbox_country_credentials("KE", env_file=env_file)
    assert ke_explicit.status == "CONFIGURED"
    assert ke_explicit.source == "COUNTRY_SPECIFIC"
    assert ke_explicit.config is not None
    assert ke_explicit.config.consumer_key == "explicit_ke_key"
    assert load_sandbox_credentials(env_file=env_file).consumer_key == "explicit_ke_key"


def test_missing_incomplete_placeholder_invalid_country_and_no_secret_leak(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _clear_pesapal_env(monkeypatch)
    secret_val = "ultra_secret_never_leak_98765"
    env_file = tmp_path / ".env"
    env_file.write_text(
        # Generic KE present, but KE-specific is INCOMPLETE -> must be INVALID, not silent fallback
        "PESAPAL_SANDBOX_CONSUMER_KEY=generic_key\n"
        "PESAPAL_SANDBOX_CONSUMER_SECRET=generic_secret\n"
        f"PESAPAL_SANDBOX_KE_CONSUMER_KEY={secret_val}\n"
        # UG configured cleanly
        "PESAPAL_SANDBOX_UG_CONSUMER_KEY=ug_valid_key\n"
        "PESAPAL_SANDBOX_UG_CONSUMER_SECRET=ug_valid_secret\n"
        # TZ incomplete (secret only)
        f"PESAPAL_SANDBOX_TZ_CONSUMER_SECRET={secret_val}\n"
        # MW placeholder value -> INVALID
        "PESAPAL_SANDBOX_MW_CONSUMER_KEY=<mw-sandbox-key>\n"
        "PESAPAL_SANDBOX_MW_CONSUMER_SECRET=mw_secret_val\n",
        encoding="utf-8",
    )

    with caplog.at_level(logging.DEBUG):
        all_res = load_all_sandbox_country_credentials(env_file=env_file)

        assert all_res["KE"].status == "INVALID"
        assert all_res["KE"].config is None
        assert all_res["UG"].status == "CONFIGURED"
        assert all_res["TZ"].status == "INVALID"
        assert all_res["TZ"].config is None
        assert all_res["MW"].status == "INVALID"
        assert all_res["MW"].config is None
        # RW, ZM, ZW unconfigured (no cross-country substitution from UG)
        for missing_code in ("RW", "ZM", "ZW"):
            assert all_res[missing_code].status == "UNCONFIGURED"
            assert all_res[missing_code].config is None

        # load_sandbox_credentials raises RuntimeError on incomplete KE pair without leaking secret
        with pytest.raises(RuntimeError) as exc_info:
            load_sandbox_credentials(env_file=env_file, country_code="KE")
        assert secret_val not in str(exc_info.value)

        # Invalid country codes raise ValueError
        for bad_code in ("US", "", "KEN", "XX"):
            with pytest.raises(ValueError, match="Unsupported Pesapal sandbox country_code"):
                load_sandbox_country_credentials(bad_code, env_file=env_file)

    # Zero secret leakage in status errors, reprs, or logs
    combined = " ".join(
        f"{st.error or ''} {repr(st)}" for st in all_res.values()
    ) + " " + caplog.text
    assert secret_val not in combined
    assert "ug_valid_secret" not in combined
    assert "generic_secret" not in combined
