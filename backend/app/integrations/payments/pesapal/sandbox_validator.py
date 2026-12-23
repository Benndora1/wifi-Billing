"""M19.3 Pesapal API 3.0 Sandbox Validation Harness (Stage A & Stage B).

Strictly sandbox-only (`cybqa.pesapal.com`):
  - Reads `PESAPAL_SANDBOX_CONSUMER_KEY` and `PESAPAL_SANDBOX_CONSUMER_SECRET` from
    environment / Git-ignored `.env`.
  - NEVER logs, prints, or includes consumer keys, consumer secrets, Bearer JWTs,
    or callback secrets in any return value or exception.
  - Refuses to run against PRODUCTION or non-HTTPS tunnel URLs.

Usage:
  Stage A (direct sandbox API validation, no public tunnel):
      python -m app.integrations.payments.pesapal.sandbox_validator --stage a
  Stage B (end-to-end with temporary HTTPS tunnel IPN URL):
      python -m app.integrations.payments.pesapal.sandbox_validator --stage b \
          --ipn-url https://<tunnel>/api/v1/payments/callbacks/pesapal/<tid>/<secret> \
          --callback-url https://<tunnel>/checkout/return
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse
from uuid import uuid4

import httpx

from app.core.logging import redact_sensitive_urls
from app.integrations.payments.base import CheckoutInitiationRequest, PesapalCredentialsConfig
from app.integrations.payments.pesapal.adapter import (
    PESAPAL_BASE_URLS,
    PesapalAdapter,
    PesapalApiError,
    validate_pesapal_redirect_url,
)

_EXTERNAL_URL_RE = re.compile(
    r"""(?:src|href|action)=["'](https?://[^"'<> ]+)["']""",
    re.IGNORECASE,
)


SUPPORTED_SANDBOX_COUNTRIES: tuple[str, ...] = ("KE", "UG", "TZ", "MW", "RW", "ZM", "ZW")

SANDBOX_COUNTRY_NAMES: dict[str, str] = {
    "KE": "Kenya",
    "UG": "Uganda",
    "TZ": "Tanzania",
    "MW": "Malawi",
    "RW": "Rwanda",
    "ZM": "Zambia",
    "ZW": "Zimbabwe",
}

CredentialLoadState = Literal["CONFIGURED", "UNCONFIGURED", "INVALID"]
CredentialSource = Literal["COUNTRY_SPECIFIC", "GENERIC_FALLBACK", "NONE"]

_PLACEHOLDER_MARKERS = frozenset(
    {"change_me", "changeme", "placeholder", "your_key", "your_secret"}
)


@dataclass(slots=True)
class StepResult:
    name: str
    passed: bool
    detail: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CountryCredentialStatus:
    """Safe, non-secret status summary for a single country's sandbox credentials."""

    country_code: str
    country_name: str
    status: CredentialLoadState
    source: CredentialSource
    config: PesapalCredentialsConfig | None = field(default=None, repr=False)
    error: str | None = None

    @property
    def is_configured(self) -> bool:
        return self.status == "CONFIGURED" and self.config is not None


def _read_dotenv_map(env_file: Path | None = None) -> dict[str, str]:
    env_map: dict[str, str] = {}
    target_env = env_file or (Path(__file__).resolve().parents[5] / ".env")
    if target_env.is_file():
        for raw_line in target_env.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env_map[k.strip()] = v.strip().strip('"').strip("'")
    return env_map


def _get_env_value(name: str, env_map: dict[str, str]) -> str:
    raw = os.environ.get(name)
    if raw is not None and raw.strip():
        return raw.strip()
    return (env_map.get(name) or "").strip()


def _is_placeholder(value: str) -> bool:
    cleaned = value.strip()
    if not cleaned:
        return False
    return (
        (cleaned.startswith("<") and cleaned.endswith(">"))
        or cleaned.lower() in _PLACEHOLDER_MARKERS
    )


def _normalize_country_code(country_code: str) -> str:
    code = (country_code or "").strip().upper()
    if code not in SUPPORTED_SANDBOX_COUNTRIES:
        supported = ", ".join(SUPPORTED_SANDBOX_COUNTRIES)
        raise ValueError(
            f"Unsupported Pesapal sandbox country_code {code!r}. Supported: {supported}."
        )
    return code


def load_sandbox_country_credentials(
    country_code: str,
    *,
    env_file: Path | None = None,
) -> CountryCredentialStatus:
    """Load sandbox-only Pesapal credentials for a specific supported country.

    Reads `PESAPAL_SANDBOX_{COUNTRY}_CONSUMER_KEY` and
    `PESAPAL_SANDBOX_{COUNTRY}_CONSUMER_SECRET` from process env or Git-ignored `.env`.
    For Kenya (`KE`) only, falls back to generic `PESAPAL_SANDBOX_CONSUMER_KEY` /
    `PESAPAL_SANDBOX_CONSUMER_SECRET` when no explicit `KE`-specific variable is set.
    Never logs or includes secret values in returned errors or exceptions.
    """
    code = _normalize_country_code(country_code)
    country_name = SANDBOX_COUNTRY_NAMES[code]
    env_map = _read_dotenv_map(env_file)

    key_var = f"PESAPAL_SANDBOX_{code}_CONSUMER_KEY"
    secret_var = f"PESAPAL_SANDBOX_{code}_CONSUMER_SECRET"
    country_key = _get_env_value(key_var, env_map)
    country_secret = _get_env_value(secret_var, env_map)

    if country_key or country_secret:
        source: CredentialSource = "COUNTRY_SPECIFIC"
        consumer_key, consumer_secret = country_key, country_secret
        active_key_var, active_secret_var = key_var, secret_var
    elif code == "KE":
        generic_key = _get_env_value("PESAPAL_SANDBOX_CONSUMER_KEY", env_map)
        generic_secret = _get_env_value("PESAPAL_SANDBOX_CONSUMER_SECRET", env_map)
        if not generic_key and not generic_secret:
            return CountryCredentialStatus(
                country_code=code,
                country_name=country_name,
                status="UNCONFIGURED",
                source="NONE",
                error=(
                    f"Missing {key_var}/{secret_var} (and generic "
                    "PESAPAL_SANDBOX_CONSUMER_KEY/PESAPAL_SANDBOX_CONSUMER_SECRET)."
                ),
            )
        source = "GENERIC_FALLBACK"
        consumer_key, consumer_secret = generic_key, generic_secret
        active_key_var = "PESAPAL_SANDBOX_CONSUMER_KEY"
        active_secret_var = "PESAPAL_SANDBOX_CONSUMER_SECRET"
    else:
        return CountryCredentialStatus(
            country_code=code,
            country_name=country_name,
            status="UNCONFIGURED",
            source="NONE",
            error=f"Missing {key_var} and {secret_var}.",
        )

    if not consumer_key or not consumer_secret:
        missing_var = active_key_var if not consumer_key else active_secret_var
        return CountryCredentialStatus(
            country_code=code,
            country_name=country_name,
            status="INVALID",
            source=source,
            error=f"Incomplete sandbox credential pair for {code}: missing {missing_var}.",
        )

    if _is_placeholder(consumer_key) or _is_placeholder(consumer_secret):
        return CountryCredentialStatus(
            country_code=code,
            country_name=country_name,
            status="INVALID",
            source=source,
            error=(
                f"Placeholder value detected in {active_key_var} or {active_secret_var} "
                f"for {code}."
            ),
        )

    cfg = PesapalCredentialsConfig(
        environment="SANDBOX",
        consumer_key=consumer_key,
        consumer_secret=consumer_secret,
        timeout_seconds=15.0,
    )
    if PESAPAL_BASE_URLS.get(cfg.environment) != "https://cybqa.pesapal.com/pesapalv3/api":
        return CountryCredentialStatus(
            country_code=code,
            country_name=country_name,
            status="INVALID",
            source=source,
            error="Sandbox base URL verification failed.",
        )

    return CountryCredentialStatus(
        country_code=code,
        country_name=country_name,
        status="CONFIGURED",
        source=source,
        config=cfg,
    )


def load_all_sandbox_country_credentials(
    *,
    env_file: Path | None = None,
) -> dict[str, CountryCredentialStatus]:
    """Load and validate independent sandbox credential statuses for all 7 countries."""
    return {
        code: load_sandbox_country_credentials(code, env_file=env_file)
        for code in SUPPORTED_SANDBOX_COUNTRIES
    }


def load_sandbox_credentials(
    env_file: Path | None = None,
    *,
    country_code: str = "KE",
) -> PesapalCredentialsConfig:
    """Load sandbox-only Pesapal credentials (defaults to KE with generic-pair fallback)."""
    result = load_sandbox_country_credentials(country_code, env_file=env_file)
    if result.is_configured and result.config is not None:
        return result.config
    raise RuntimeError(
        result.error
        or (
            "PESAPAL_SANDBOX_CONSUMER_KEY and PESAPAL_SANDBOX_CONSUMER_SECRET must be set "
            "in the local Git-ignored .env file or environment before running live sandbox checks."
        )
    )


def extract_walled_garden_hosts(html: str, *, initial_url: str = "") -> list[str]:
    """Extract unique HTTPS/HTTP hostnames referenced by hosted checkout HTML/redirects."""
    hosts: set[str] = set()
    if initial_url:
        parsed_init = urlparse(initial_url)
        if parsed_init.hostname:
            hosts.add(parsed_init.hostname.lower())
    for match in _EXTERNAL_URL_RE.findall(html or ""):
        parsed = urlparse(match)
        if parsed.hostname:
            hosts.add(parsed.hostname.lower())
    return sorted(hosts)


def run_stage_a(
    config: PesapalCredentialsConfig,
    *,
    adapter: PesapalAdapter | None = None,
) -> dict[str, Any]:
    """Execute Stage A direct sandbox API validation (no public tunnel required)."""
    if config.environment != "SANDBOX":
        raise ValueError("M19.3 sandbox validator is strictly restricted to environment='SANDBOX'.")

    client_adapter = adapter or PesapalAdapter()
    steps: list[StepResult] = []

    # 1. OAuth token acquisition & caching
    try:
        tok1 = client_adapter.get_access_token(config)
        tok2 = client_adapter.get_access_token(config)
        cached_ok = bool(tok1) and tok1 == tok2
        steps.append(
            StepResult(
                name="oauth_token_acquisition_and_cache",
                passed=cached_ok,
                detail="Acquired sandbox Bearer token and verified cache reuse.",
                metadata={
                    "token_length": len(tok1),
                    "cache_hit": tok1 == tok2,
                    "base_url": PESAPAL_BASE_URLS["SANDBOX"],
                },
            )
        )
    except PesapalApiError as exc:
        steps.append(
            StepResult(
                name="oauth_token_acquisition_and_cache",
                passed=False,
                detail=f"OAuth token acquisition failed: {exc}",
                metadata={"transient": exc.transient, "status_code": exc.status_code},
            )
        )
        return {"stage": "A", "all_passed": False, "steps": [asdict(s) for s in steps]}

    # 2. Forced OAuth token renewal
    try:
        tok_refreshed = client_adapter.get_access_token(config, force_refresh=True)
        steps.append(
            StepResult(
                name="oauth_token_renewal",
                passed=bool(tok_refreshed),
                detail="Forced token refresh succeeded against Pesapal sandbox.",
                metadata={
                    "token_length": len(tok_refreshed),
                    "changed_from_initial": tok_refreshed != tok1,
                },
            )
        )
    except PesapalApiError as exc:
        steps.append(
            StepResult(
                name="oauth_token_renewal",
                passed=False,
                detail=f"Forced token refresh failed: {exc}",
                metadata={"transient": exc.transient, "status_code": exc.status_code},
            )
        )

    # 3. Inspect existing IPN registrations (GET /URLSetup/GetIpnList)
    try:
        ipns = client_adapter.list_ipns(config)
        redacted_ipns = [
            {
                "ipn_id": reg.ipn_id,
                "url": redact_sensitive_urls(reg.url),
                "notification_type": reg.notification_type,
            }
            for reg in ipns
        ]
        steps.append(
            StepResult(
                name="ipn_list_inspection",
                passed=True,
                detail=f"Retrieved {len(redacted_ipns)} active sandbox IPN registration(s).",
                metadata={"count": len(redacted_ipns), "registrations": redacted_ipns[:10]},
            )
        )
    except PesapalApiError as exc:
        steps.append(
            StepResult(
                name="ipn_list_inspection",
                passed=False,
                detail=f"GetIpnList failed: {exc}",
                metadata={"transient": exc.transient, "status_code": exc.status_code},
            )
        )

    # 4. Negative auth check with synthetic invalid secret (must fail cleanly without leaking)
    bad_secret = "synthetic-invalid-secret-never-logged"
    bad_cfg = PesapalCredentialsConfig(
        environment="SANDBOX",
        consumer_key=config.consumer_key,
        consumer_secret=bad_secret,
        timeout_seconds=config.timeout_seconds,
    )
    try:
        client_adapter.get_access_token(bad_cfg, force_refresh=True)
        steps.append(
            StepResult(
                name="negative_auth_error_handling",
                passed=False,
                detail="Unexpectedly obtained a token using an invalid synthetic secret.",
            )
        )
    except PesapalApiError as exc:
        err_msg = str(exc)
        leaked = bad_secret in err_msg or config.consumer_key in err_msg
        steps.append(
            StepResult(
                name="negative_auth_error_handling",
                passed=(not exc.transient and not leaked),
                detail="Invalid credentials rejected cleanly as non-transient without secret leak.",
                metadata={"status_code": exc.status_code, "secret_leaked": leaked},
            )
        )

    # 5. Status-query error handling on unknown tracking ID
    synthetic_tracking_id = f"00000000-0000-0000-0000-{uuid4().hex[:12]}"
    status_res = client_adapter.query_transaction_status(config, synthetic_tracking_id)
    steps.append(
        StepResult(
            name="status_query_unknown_tracking_id",
            passed=(not status_res.settled),
            detail="Unknown orderTrackingId never reported as settled.",
            metadata={
                "reachable": status_res.reachable,
                "settled": status_res.settled,
                "failed": status_res.failed,
                "provider_status_label": status_res.provider_status_label,
                "result_code": status_res.result_code,
            },
        )
    )

    return {
        "stage": "A",
        "environment": "SANDBOX",
        "all_passed": all(s.passed for s in steps),
        "steps": [asdict(s) for s in steps],
    }


def run_stage_b(
    config: PesapalCredentialsConfig,
    *,
    ipn_url: str,
    callback_url: str,
    amount: Decimal = Decimal("10.00"),
    currency_code: str = "KES",
    adapter: PesapalAdapter | None = None,
    inspect_checkout_hosts: bool = True,
) -> dict[str, Any]:
    """Execute Stage B sandbox validation with a temporary HTTPS tunnel URL."""
    if config.environment != "SANDBOX":
        raise ValueError("M19.3 sandbox validator is strictly restricted to environment='SANDBOX'.")
    if not ipn_url.startswith("https://") or not callback_url.startswith("https://"):
        raise ValueError("Stage B requires HTTPS-only temporary tunnel ipn_url and callback_url.")

    client_adapter = adapter or PesapalAdapter()
    steps: list[StepResult] = []

    # 1. Register reachable HTTPS IPN URL
    try:
        reg = client_adapter.register_ipn(config, ipn_url=ipn_url, notification_type="GET")
        steps.append(
            StepResult(
                name="ipn_registration",
                passed=bool(reg.ipn_id),
                detail="Registered (or reused) sandbox IPN URL.",
                metadata={
                    "ipn_id": reg.ipn_id,
                    "url": redact_sensitive_urls(reg.url),
                    "notification_type": reg.notification_type,
                    "already_registered": reg.already_registered,
                },
            )
        )
    except (PesapalApiError, ValueError) as exc:
        steps.append(
            StepResult(
                name="ipn_registration",
                passed=False,
                detail=f"RegisterIPN failed: {exc}",
            )
        )
        return {"stage": "B", "all_passed": False, "steps": [asdict(s) for s in steps]}

    # 2. SubmitOrderRequest & hosted checkout redirect validation
    authed_cfg = PesapalCredentialsConfig(
        environment="SANDBOX",
        consumer_key=config.consumer_key,
        consumer_secret=config.consumer_secret,
        ipn_id=reg.ipn_id,
        timeout_seconds=config.timeout_seconds,
    )
    merchant_ref = f"WIFLOW-M193-{uuid4().hex[:12].upper()}"
    checkout_req = CheckoutInitiationRequest(
        internal_reference=merchant_ref,
        amount=amount,
        currency_code=currency_code,
        description="WiFlow M19.3 Sandbox Validation Order",
        callback_url=callback_url,
        payer_email="sandbox-validator@wiflow.test",
        payer_phone_e164="+254700000001",
    )
    checkout_res = client_adapter.initiate_checkout(authed_cfg, checkout_req)
    redirect_valid = False
    if checkout_res.accepted and checkout_res.redirect_url:
        validate_pesapal_redirect_url(checkout_res.redirect_url, "SANDBOX")
        redirect_valid = True

    steps.append(
        StepResult(
            name="submit_order_and_redirect_validation",
            passed=(checkout_res.accepted and redirect_valid),
            detail=(
                "Sandbox order accepted and redirect_url passed strict HTTPS:443 allowlist check."
                if (checkout_res.accepted and redirect_valid)
                else f"Order submission failed: {checkout_res.error_message}"
            ),
            metadata={
                "merchant_reference": merchant_ref,
                "order_tracking_id": checkout_res.provider_checkout_id,
                "redirect_url": checkout_res.redirect_url,
                "response_code": checkout_res.response_code,
            },
        )
    )

    if not checkout_res.accepted or not checkout_res.provider_checkout_id:
        return {"stage": "B", "all_passed": False, "steps": [asdict(s) for s in steps]}

    # 3. Inspect hosted checkout page for walled-garden / CDN hostnames
    if inspect_checkout_hosts and checkout_res.redirect_url:
        try:
            with httpx.Client(timeout=15.0, follow_redirects=True) as client:
                page_resp = client.get(checkout_res.redirect_url)
            hosts = extract_walled_garden_hosts(page_resp.text, initial_url=str(page_resp.url))
            steps.append(
                StepResult(
                    name="hosted_checkout_walled_garden_inspection",
                    passed=(page_resp.status_code == 200),
                    detail=f"Inspected hosted checkout page (HTTP {page_resp.status_code}).",
                    metadata={
                        "http_status": page_resp.status_code,
                        "final_host": urlparse(str(page_resp.url)).hostname,
                        "discovered_hosts": hosts,
                    },
                )
            )
        except httpx.HTTPError as exc:
            steps.append(
                StepResult(
                    name="hosted_checkout_walled_garden_inspection",
                    passed=False,
                    detail=f"Hosted checkout inspection failed: {type(exc).__name__}",
                )
            )

    # 4. Initial server-side GetTransactionStatus verification (must be pending/unsettled initially)
    status_res = client_adapter.query_transaction_status(
        authed_cfg, checkout_res.provider_checkout_id
    )
    steps.append(
        StepResult(
            name="initial_transaction_status_verification",
            passed=(status_res.reachable and not status_res.settled),
            detail="Queried authoritative GetTransactionStatus before payer completion.",
            metadata={
                "reachable": status_res.reachable,
                "settled": status_res.settled,
                "failed": status_res.failed,
                "reversed": status_res.reversed,
                "provider_status_label": status_res.provider_status_label,
                "result_code": status_res.result_code,
                "amount": str(status_res.amount) if status_res.amount is not None else None,
                "currency_code": status_res.currency_code,
            },
        )
    )

    return {
        "stage": "B",
        "environment": "SANDBOX",
        "all_passed": all(s.passed for s in steps),
        "steps": [asdict(s) for s in steps],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WiFlow M19.6 Pesapal Sandbox Validator")
    parser.add_argument("--stage", choices=("a", "b"), required=True)
    parser.add_argument(
        "--country",
        default="KE",
        help="ISO country code (KE, UG, TZ, MW, RW, ZM, ZW) or ALL for Stage A.",
    )
    parser.add_argument("--ipn-url", default="")
    parser.add_argument("--callback-url", default="")
    args = parser.parse_args(argv)

    if args.stage == "a" and args.country.strip().upper() == "ALL":
        statuses = load_all_sandbox_country_credentials()
        per_country: dict[str, Any] = {}
        configured_count = 0
        all_ok = True
        for code, st in statuses.items():
            if not st.is_configured or st.config is None:
                per_country[code] = {
                    "country_name": st.country_name,
                    "credential_status": st.status,
                    "detail": st.error,
                }
                if st.status == "INVALID":
                    all_ok = False
                continue
            configured_count += 1
            res = run_stage_a(st.config)
            per_country[code] = {
                "country_name": st.country_name,
                "credential_status": st.status,
                "source": st.source,
                **res,
            }
            if not res.get("all_passed"):
                all_ok = False
        if configured_count == 0:
            all_ok = False
        report: dict[str, Any] = {
            "stage": "A",
            "environment": "SANDBOX",
            "configured_countries": configured_count,
            "all_passed": all_ok,
            "countries": per_country,
        }
    else:
        cfg = load_sandbox_credentials(country_code=args.country)
        if args.stage == "a":
            report = run_stage_a(cfg)
        else:
            report = run_stage_b(cfg, ipn_url=args.ipn_url, callback_url=args.callback_url)

    print(json.dumps(report, indent=2))
    return 0 if report.get("all_passed") else 1


if __name__ == "__main__":
    sys.exit(main())
