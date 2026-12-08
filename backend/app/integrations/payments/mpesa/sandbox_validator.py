"""M19.7 Safaricom M-Pesa Daraja Sandbox Validation Harness.

Strictly sandbox-only (`https://sandbox.safaricom.co.ke`):
  - Reads `DARAJA_SANDBOX_CONSUMER_KEY`, `DARAJA_SANDBOX_CONSUMER_SECRET`,
    `DARAJA_SANDBOX_SHORTCODE`, `DARAJA_SANDBOX_PASSKEY` (plus optional
    `DARAJA_SANDBOX_SHORTCODE_TYPE`, `DARAJA_SANDBOX_PARTY_B`,
    `DARAJA_SANDBOX_CALLBACK_URL`) from process env or Git-ignored `.env`.
  - NEVER logs, prints, or includes consumer keys, consumer secrets, passkeys,
    OAuth access tokens, or callback secrets in any return value or exception.
  - Refuses to run against PRODUCTION or non-sandbox endpoints.
  - Zero production credential fallback.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from app.integrations.payments.base import GatewayCredentialsConfig
from app.integrations.payments.mpesa.daraja import (
    DARAJA_BASE_URLS,
    DarajaApiError,
    DarajaMpesaAdapter,
)

DarajaLoadState = Literal["CONFIGURED", "UNCONFIGURED", "INVALID"]

_REQUIRED_ENV_VARS: tuple[str, ...] = (
    "DARAJA_SANDBOX_CONSUMER_KEY",
    "DARAJA_SANDBOX_CONSUMER_SECRET",
    "DARAJA_SANDBOX_SHORTCODE",
    "DARAJA_SANDBOX_PASSKEY",
)

_PLACEHOLDER_MARKERS = frozenset(
    {"change_me", "changeme", "placeholder", "your_key", "your_secret", "your_passkey"}
)


@dataclass(slots=True)
class StepResult:
    name: str
    passed: bool
    detail: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DarajaCredentialStatus:
    """Safe, non-secret status summary for local Daraja sandbox credentials."""

    status: DarajaLoadState
    config: GatewayCredentialsConfig | None = field(default=None, repr=False)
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


def load_daraja_sandbox_credential_status(
    *,
    env_file: Path | None = None,
) -> DarajaCredentialStatus:
    """Load and validate sandbox-only Daraja credentials without leaking secrets."""
    env_map = _read_dotenv_map(env_file)
    values = {var: _get_env_value(var, env_map) for var in _REQUIRED_ENV_VARS}

    present_vars = [var for var, val in values.items() if val]
    missing_vars = [var for var, val in values.items() if not val]

    if not present_vars:
        return DarajaCredentialStatus(
            status="UNCONFIGURED",
            error=f"Missing required Daraja sandbox variables: {', '.join(_REQUIRED_ENV_VARS)}.",
        )

    if missing_vars:
        return DarajaCredentialStatus(
            status="INVALID",
            error=f"Incomplete Daraja sandbox credentials; missing: {', '.join(missing_vars)}.",
        )

    for var, val in values.items():
        if _is_placeholder(val):
            return DarajaCredentialStatus(
                status="INVALID",
                error=f"Placeholder value detected in {var}.",
            )

    raw_type = (_get_env_value("DARAJA_SANDBOX_SHORTCODE_TYPE", env_map) or "PAYBILL").upper()
    if raw_type not in ("PAYBILL", "TILL"):
        return DarajaCredentialStatus(
            status="INVALID",
            error="DARAJA_SANDBOX_SHORTCODE_TYPE must be PAYBILL or TILL.",
        )
    shortcode_type: Literal["PAYBILL", "TILL"] = "PAYBILL" if raw_type == "PAYBILL" else "TILL"

    party_b_raw = _get_env_value("DARAJA_SANDBOX_PARTY_B", env_map)
    if party_b_raw and _is_placeholder(party_b_raw):
        return DarajaCredentialStatus(
            status="INVALID",
            error="Placeholder value detected in DARAJA_SANDBOX_PARTY_B.",
        )
    party_b = party_b_raw or None

    callback_url = (
        _get_env_value("DARAJA_SANDBOX_CALLBACK_URL", env_map)
        or "https://sandbox.wiflow.test/api/v1/payments/callbacks/mpesa/stage-a-placeholder"
    )
    if not callback_url.startswith("https://"):
        return DarajaCredentialStatus(
            status="INVALID",
            error="DARAJA_SANDBOX_CALLBACK_URL must use HTTPS.",
        )

    if DARAJA_BASE_URLS.get("SANDBOX") != "https://sandbox.safaricom.co.ke":
        return DarajaCredentialStatus(
            status="INVALID",
            error="Daraja sandbox base URL verification failed.",
        )

    cfg = GatewayCredentialsConfig(
        environment="SANDBOX",
        shortcode=values["DARAJA_SANDBOX_SHORTCODE"],
        shortcode_type=shortcode_type,
        consumer_key=values["DARAJA_SANDBOX_CONSUMER_KEY"],
        consumer_secret=values["DARAJA_SANDBOX_CONSUMER_SECRET"],
        passkey=values["DARAJA_SANDBOX_PASSKEY"],
        callback_url=callback_url,
        party_b=party_b,
        timeout_seconds=15.0,
    )
    return DarajaCredentialStatus(status="CONFIGURED", config=cfg)


def load_daraja_sandbox_credentials(
    env_file: Path | None = None,
) -> GatewayCredentialsConfig:
    """Return validated Daraja SANDBOX credentials or raise RuntimeError (fail closed)."""
    st = load_daraja_sandbox_credential_status(env_file=env_file)
    if st.is_configured and st.config is not None:
        return st.config
    raise RuntimeError(
        st.error or "Daraja sandbox credentials must be configured locally in Git-ignored .env."
    )


def run_stage_a(
    config: GatewayCredentialsConfig,
    *,
    adapter: DarajaMpesaAdapter | None = None,
) -> dict[str, Any]:
    """Execute Stage A direct Daraja sandbox API validation (no public tunnel required)."""
    if config.environment != "SANDBOX":
        raise ValueError("M19.7 Daraja validator is strictly restricted to environment='SANDBOX'.")

    client_adapter = adapter or DarajaMpesaAdapter()
    steps: list[StepResult] = []

    # 1. OAuth token acquisition & cache reuse
    try:
        tok1 = client_adapter.get_access_token(config)
        tok2 = client_adapter.get_access_token(config)
        steps.append(
            StepResult(
                name="oauth_token_acquisition_and_cache",
                passed=bool(tok1) and tok1 == tok2,
                detail="Acquired Daraja sandbox OAuth token and verified cache reuse.",
                metadata={
                    "token_length": len(tok1),
                    "cache_hit": tok1 == tok2,
                    "base_url": DARAJA_BASE_URLS["SANDBOX"],
                },
            )
        )
    except DarajaApiError as exc:
        steps.append(
            StepResult(
                name="oauth_token_acquisition_and_cache",
                passed=False,
                detail=f"OAuth token acquisition failed: {exc}",
                metadata={"transient": exc.transient, "status_code": exc.status_code},
            )
        )
        return {
            "stage": "A",
            "environment": "SANDBOX",
            "all_passed": False,
            "steps": [asdict(s) for s in steps],
        }

    # 2. Forced OAuth token renewal
    try:
        tok_refreshed = client_adapter.get_access_token(config, force_refresh=True)
        steps.append(
            StepResult(
                name="oauth_token_renewal",
                passed=bool(tok_refreshed),
                detail="Forced Daraja token refresh succeeded.",
                metadata={
                    "token_length": len(tok_refreshed),
                    "changed_from_initial": tok_refreshed != tok1,
                },
            )
        )
    except DarajaApiError as exc:
        steps.append(
            StepResult(
                name="oauth_token_renewal",
                passed=False,
                detail=f"Forced token refresh failed: {exc}",
                metadata={"transient": exc.transient, "status_code": exc.status_code},
            )
        )

    # 3. Negative auth check with synthetic invalid secret (must fail cleanly without leaking)
    bad_secret = "synthetic-invalid-daraja-secret-never-logged"
    bad_cfg = GatewayCredentialsConfig(
        environment="SANDBOX",
        shortcode=config.shortcode,
        shortcode_type=config.shortcode_type,
        consumer_key=config.consumer_key,
        consumer_secret=bad_secret,
        passkey=config.passkey,
        callback_url=config.callback_url,
        party_b=config.party_b,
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
    except DarajaApiError as exc:
        err_msg = str(exc)
        leaked = (
            bad_secret in err_msg
            or config.consumer_key in err_msg
            or config.passkey in err_msg
        )
        steps.append(
            StepResult(
                name="negative_auth_error_handling",
                passed=(not exc.transient and not leaked),
                detail="Invalid credentials rejected cleanly as non-transient without secret leak.",
                metadata={"status_code": exc.status_code, "secret_leaked": leaked},
            )
        )

    # 4. STK status query on synthetic unknown CheckoutRequestID (must never report settled)
    unknown_id = f"ws_CO_UNKNOWN_{uuid4().hex[:12]}"
    status_res = client_adapter.query_transaction_status(config, unknown_id)
    steps.append(
        StepResult(
            name="status_query_unknown_checkout_id",
            passed=(status_res.reachable and not status_res.settled),
            detail="Unknown CheckoutRequestID reached sandbox and never reported as settled.",
            metadata={
                "reachable": status_res.reachable,
                "settled": status_res.settled,
                "failed": status_res.failed,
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WiFlow M19.7 Daraja Sandbox Validator")
    parser.add_argument("--stage", choices=("a",), default="a")
    parser.parse_args(argv)

    cfg = load_daraja_sandbox_credentials()
    report = run_stage_a(cfg)
    print(json.dumps(report, indent=2))
    return 0 if report.get("all_passed") else 1


if __name__ == "__main__":
    sys.exit(main())
