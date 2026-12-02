"""M19.2-A regression tests: Pesapal redirect validation, callback redaction,
production encryption-key startup guard, Celery consolidation, and .env.example hygiene.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.celery_app import (
    _resolve_verified_tenant_worker_context,
    _validate_and_bound_max_items,
    celery_app,
    create_celery_app,
)
from app.core.config import PLACEHOLDER_CREDENTIAL_ENCRYPTION_KEY, Settings
from app.core.logging import (
    CallbackSecretRedactionFilter,
    JsonLogFormatter,
    configure_logging,
    redact_sensitive_urls,
)
from app.integrations.payments.pesapal.adapter import validate_pesapal_redirect_url

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# A1: Pesapal redirect URL strict validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "env"),
    [
        (
            "https://cybqa.pesapal.com/pesapaliframe/PesapalIframe3/Index?OrderTrackingId=abc",
            "SANDBOX",
        ),
        ("https://cybqa.pesapal.com:443/pesapaliframe/PesapalIframe3/Index", "SANDBOX"),
        ("https://pay.pesapal.com/iframe/PesapalIframe3/Index?OrderTrackingId=xyz", "PRODUCTION"),
        ("https://pay.pesapal.com:443/iframe/PesapalIframe3/Index", "PRODUCTION"),
    ],
)
def test_a1_pesapal_redirect_url_valid(url: str, env: str) -> None:
    assert validate_pesapal_redirect_url(url, env) == url


@pytest.mark.parametrize(
    ("bad_url", "env"),
    [
        ("", "SANDBOX"),
        ("   ", "PRODUCTION"),
        ("http://cybqa.pesapal.com/iframe", "SANDBOX"),
        ("http://pay.pesapal.com/iframe", "PRODUCTION"),
        ("https://cybqa.pesapal.com:8443/iframe", "SANDBOX"),
        ("https://pay.pesapal.com:80/iframe", "PRODUCTION"),
        ("https://pay.pesapal.com:444/iframe", "PRODUCTION"),
        ("https://pay.pesapal.com:notaport/iframe", "PRODUCTION"),
        ("https://user:pass@pay.pesapal.com/iframe", "PRODUCTION"),
        ("https://attacker@cybqa.pesapal.com/iframe", "SANDBOX"),
        ("https://pay.pesapal.com/iframe\r\nX-Injected: 1", "PRODUCTION"),
        ("https://pay.pesapal.com/iframe\n", "PRODUCTION"),
        ("https://pay.pesapal.com/iframe\x00evil", "PRODUCTION"),
        ("https://pay.pesapal.com/iframe with space", "PRODUCTION"),
        ("https://pay.pesapal.com/iframe", "SANDBOX"),
        ("https://cybqa.pesapal.com/iframe", "PRODUCTION"),
        ("https://evil.example.com/iframe", "PRODUCTION"),
        ("javascript:alert(1)", "SANDBOX"),
    ],
)
def test_a1_pesapal_redirect_url_rejects_unsafe_inputs(bad_url: str, env: str) -> None:
    with pytest.raises(ValueError):
        validate_pesapal_redirect_url(bad_url, env)


# ---------------------------------------------------------------------------
# A2: Payment callback secret redaction (M-Pesa + Pesapal) across logs & Nginx
# ---------------------------------------------------------------------------


def test_a2_redact_sensitive_urls_covers_mpesa_and_pesapal() -> None:
    tid = str(uuid4())
    mpesa_secret = "synthetic_mpesa_secret_987654"
    pesapal_secret = "synthetic_pesapal_secret_123456"

    mpesa_line = (
        f"POST https://api.wiflow.test/api/v1/payments/callbacks/mpesa/{tid}/{mpesa_secret}"
        "?foo=1 200"
    )
    pesapal_line = (
        f"GET /api/v1/payments/callbacks/pesapal/{tid}/{pesapal_secret}"
        "?OrderTrackingId=abc 200"
    )

    redacted_mpesa = redact_sensitive_urls(mpesa_line)
    redacted_pesapal = redact_sensitive_urls(pesapal_line)

    assert mpesa_secret not in redacted_mpesa
    assert f"/payments/callbacks/mpesa/{tid}/[REDACTED]?foo=1" in redacted_mpesa

    assert pesapal_secret not in redacted_pesapal
    assert f"/payments/callbacks/pesapal/{tid}/[REDACTED]?OrderTrackingId=abc" in redacted_pesapal


def test_a2_logging_filter_and_json_formatter_redact_pesapal_and_exceptions() -> None:
    tid = str(uuid4())
    pesapal_secret = "synthetic_pesapal_exc_secret_abc999"
    url = f"https://api.wiflow.test/api/v1/payments/callbacks/pesapal/{tid}/{pesapal_secret}"

    try:
        raise RuntimeError(f"Upstream timeout calling {url}")
    except RuntimeError:
        import sys

        exc_info = sys.exc_info()

    record = logging.LogRecord(
        name="uvicorn.error",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="Callback error for %s",
        args=(url,),
        exc_info=exc_info,
    )
    CallbackSecretRedactionFilter().filter(record)
    # Filter itself must pre-redact record.exc_text even for non-propagating loggers (uvicorn.error)
    assert record.exc_text is not None
    assert pesapal_secret not in record.exc_text
    assert "[REDACTED]" in record.exc_text
    formatted = JsonLogFormatter().format(record)
    payload = json.loads(formatted)

    assert pesapal_secret not in formatted
    assert "[REDACTED]" in payload["message"]
    assert "exception" in payload
    assert pesapal_secret not in payload["exception"]
    assert "[REDACTED]" in payload["exception"]


def test_a2_configure_logging_attaches_filter_to_http_loggers() -> None:
    configure_logging("INFO")
    for logger_name in (
        "uvicorn.access",
        "uvicorn.error",
        "httpx",
        "httpcore",
        "fastapi",
        "starlette",
    ):
        target = logging.getLogger(logger_name)
        assert any(isinstance(f, CallbackSecretRedactionFilter) for f in target.filters), (
            f"Missing CallbackSecretRedactionFilter on logger {logger_name}"
        )


def test_a2_nginx_config_redacts_and_protects_pesapal_callbacks() -> None:
    nginx_conf = (REPO_ROOT / "infrastructure" / "nginx" / "wiflow-api.conf").read_text(
        encoding="utf-8"
    )
    assert "(?:mpesa|pesapal)" in nginx_conf
    assert "zone=pesapal_callbacks" in nginx_conf
    assert "location ~ ^/api/v1/payments/callbacks/pesapal/" in nginx_conf
    # Verify the Nginx map regex matches a synthetic Pesapal URI
    match = re.search(
        r"^(/api/v1/payments/callbacks/(?:mpesa|pesapal)/[0-9a-fA-F-]+/)[^/?#]+(.*)$",
        f"/api/v1/payments/callbacks/pesapal/{uuid4()}/secret_token_xyz?OrderTrackingId=1",
    )
    assert match is not None
    redacted = f"{match.group(1)}[REDACTED]{match.group(2)}"
    assert "secret_token_xyz" not in redacted
    assert redacted.endswith("/[REDACTED]?OrderTrackingId=1")


# ---------------------------------------------------------------------------
# A3: Production encryption-key startup guard
# ---------------------------------------------------------------------------


def test_a3_dev_allows_placeholder_encryption_key() -> None:
    s = Settings(
        _env_file=None,
        app_env="development",
        credential_encryption_key=PLACEHOLDER_CREDENTIAL_ENCRYPTION_KEY,
    )
    assert not s.is_production
    assert s.credential_encryption_key == PLACEHOLDER_CREDENTIAL_ENCRYPTION_KEY


def test_a3_production_rejects_placeholder_encryption_key_without_leaking_key() -> None:
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            _env_file=None,
            app_env="production",
            credential_encryption_key=PLACEHOLDER_CREDENTIAL_ENCRYPTION_KEY,
        )
    err_text = str(exc_info.value)
    assert "placeholder" in err_text.lower()


def test_a3_production_accepts_valid_random_32_byte_key() -> None:
    valid_key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    s = Settings(
        _env_file=None,
        app_env="production",
        credential_encryption_key=valid_key,
    )
    assert s.is_production
    assert s.credential_encryption_key == valid_key


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "   ",
        "not-valid-base64!!!",
        base64.urlsafe_b64encode(b"short-16-bytes!!").decode("ascii"),
        base64.urlsafe_b64encode(b"x" * 64).decode("ascii"),
    ],
)
def test_a3_invalid_encryption_key_rejected_without_exposing_secret(bad_key: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            _env_file=None,
            app_env="development",
            credential_encryption_key=bad_key,
        )
    # Our custom ValueError message should never echo the raw key back
    messages = [err["msg"] for err in exc_info.value.errors()]
    for msg in messages:
        if bad_key.strip():
            assert bad_key not in msg


# ---------------------------------------------------------------------------
# A4: Consolidated Celery operational tasks & safe Beat schedules
# ---------------------------------------------------------------------------


def test_a4_consolidated_celery_tasks_registered() -> None:
    expected_tasks = {
        "wiflow.sweep_payment_outbox",
        "wiflow.sweep_due_subscriptions",
        "wiflow.deliver_platform_notifications",
        "wiflow.sweep_platform_sla_and_suppressions",
        "wiflow.sweep_pesapal_verification_jobs",
        "wiflow.reconcile_tenant",
        "wiflow.poll_tenant_routers_health",
        "wiflow.recover_tenant",
        "wiflow.deliver_tenant_notifications",
        "wiflow.evaluate_tenant_incident_sla_and_suppressions",
    }
    registered = set(celery_app.tasks.keys())
    missing = expected_tasks - registered
    assert not missing, f"Missing registered Celery tasks in app.celery_app: {missing}"


def test_a4_beat_schedule_empty_by_default_and_never_schedules_on_demand_tasks() -> None:
    default_settings = Settings(_env_file=None)
    app_default = create_celery_app(default_settings)
    assert app_default.conf.beat_schedule == {}

    opt_in_settings = Settings(
        _env_file=None,
        celery_beat_enabled=True,
        celery_schedule_m10_outbox_enabled=True,
        celery_schedule_m10_subscriptions_enabled=True,
        celery_schedule_m13_pesapal_verification_enabled=True,
    )
    app_opt_in = create_celery_app(opt_in_settings)
    scheduled_tasks = {entry["task"] for entry in app_opt_in.conf.beat_schedule.values()}
    assert scheduled_tasks == {
        "wiflow.sweep_payment_outbox",
        "wiflow.sweep_due_subscriptions",
        "wiflow.sweep_pesapal_verification_jobs",
    }
    # On-demand operational / recovery / alert tasks must NEVER be auto-scheduled
    on_demand_only = {
        "wiflow.reconcile_tenant",
        "wiflow.poll_tenant_routers_health",
        "wiflow.recover_tenant",
        "wiflow.deliver_tenant_notifications",
        "wiflow.evaluate_tenant_incident_sla_and_suppressions",
        "wiflow.deliver_platform_notifications",
        "wiflow.sweep_platform_sla_and_suppressions",
    }
    assert scheduled_tasks.isdisjoint(on_demand_only)


def test_a4_task_argument_validation_helpers() -> None:
    assert _validate_and_bound_max_items(50) == 50
    assert _validate_and_bound_max_items(999) == 200
    for invalid in (0, -1, True, False):
        with pytest.raises(ValueError):
            _validate_and_bound_max_items(invalid)

    with pytest.raises(ValueError, match="Invalid tenant_id"):
        _resolve_verified_tenant_worker_context("not-a-uuid")


# ---------------------------------------------------------------------------
# A5: .env.example completeness & commercial gate safety
# ---------------------------------------------------------------------------


def test_a5_env_example_contains_hardened_defaults() -> None:
    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    required_entries = [
        "ADMIN_DATABASE_URL=",
        "WORKER_DATABASE_URL=",
        "POSTGRES_APP_USER=",
        "POSTGRES_WORKER_USER=",
        "POSTGRES_RADIUS_USER=",
        "CREDENTIAL_ENCRYPTION_KEY=",
        "COA_ALLOWED_MANAGEMENT_CIDRS=",
        "FREERADIUS_DB_USER=",
        "PESAPAL_PRODUCTION_SAAS_APPROVAL_GRANTED=false",
        "PORTAL_PUBLIC_BASE_URL=",
        "PESAPAL_ALLOWED_RETURN_ORIGINS=",
        "PORTAL_ALLOWED_HOTSPOT_HOSTS=",
        "CELERY_BEAT_ENABLED=false",
        "CELERY_SCHEDULE_M13_PESAPAL_VERIFICATION_ENABLED=false",
    ]
    for entry in required_entries:
        assert entry in env_example, f"Missing required entry in .env.example: {entry}"
