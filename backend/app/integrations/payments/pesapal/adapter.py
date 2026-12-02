"""Pesapal API 3.0 HTTP adapter (M13.2).

Implements official Pesapal API 3.0 JSON endpoints:
  - POST /Auth/RequestToken          (max 5-minute token lifetime, short-lived cache)
  - GET  /URLSetup/GetIpnList        (inspect existing IPN registrations)
  - POST /URLSetup/RegisterIPN       (register IPN URL and return ipn_id)
  - POST /Transactions/SubmitOrderRequest    (hosted checkout -> order_tracking_id + redirect_url)
  - GET  /Transactions/GetTransactionStatus  (authoritative server-side payment verification)

Security invariants:
  - Never logs consumer keys, consumer secrets, JWT tokens, or Authorization headers.
  - Validates redirect_url host strictly against the configured Pesapal environment host.
  - Explicit connect and read timeouts on every HTTP call.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from urllib.parse import urlparse

import httpx

from app.integrations.payments.base import (
    CheckoutInitiationRequest,
    CheckoutInitiationResult,
    CheckoutMode,
    PesapalCredentialsConfig,
    ProviderCode,
    ProviderCredentialsConfig,
    ProviderStatusResult,
    validate_pesapal_credentials_config,
)

logger = logging.getLogger(__name__)

PESAPAL_BASE_URLS: dict[str, str] = {
    "SANDBOX": "https://cybqa.pesapal.com/pesapalv3/api",
    "PRODUCTION": "https://pay.pesapal.com/v3/api",
}

PESAPAL_ALLOWED_REDIRECT_HOSTS: dict[str, frozenset[str]] = {
    "SANDBOX": frozenset({"cybqa.pesapal.com"}),
    "PRODUCTION": frozenset({"pay.pesapal.com"}),
}

# Official Pesapal API 3.0 tokens expire after a maximum of 5 minutes (300 seconds).
PESAPAL_TOKEN_MAX_LIFETIME_SECONDS = 300
PESAPAL_TOKEN_REFRESH_MARGIN_SECONDS = 30

# Pesapal merchant reference (`id`) constraints: max 50 chars, safe alphanumeric/delimiter charset.
_MERCHANT_REF_RE = re.compile(r"^[A-Za-z0-9._:-]{1,50}$")

PesapalStatusLabel = Literal["INVALID", "COMPLETED", "FAILED", "REVERSED"]
PesapalIpnMethod = Literal["GET", "POST"]

_STATUS_CODE_MAP: dict[int, PesapalStatusLabel] = {
    0: "INVALID",
    1: "COMPLETED",
    2: "FAILED",
    3: "REVERSED",
}


class PesapalApiError(RuntimeError):
    """Structured Pesapal HTTP/protocol error with explicit transience classification."""

    def __init__(
        self,
        message: str,
        *,
        transient: bool = False,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.transient = transient
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class PesapalIpnRegistration:
    ipn_id: str
    url: str
    notification_type: str
    already_registered: bool = False


@dataclass(slots=True)
class _CachedToken:
    token: str
    expires_at_mono: float


def map_pesapal_status_code(status_code: int) -> PesapalStatusLabel:
    """Map Pesapal API 3.0 GetTransactionStatus `status_code` to canonical label."""
    if status_code not in _STATUS_CODE_MAP:
        raise ValueError(f"Unsupported Pesapal status_code: {status_code}")
    return _STATUS_CODE_MAP[status_code]


def validate_pesapal_redirect_url(redirect_url: str, environment: str) -> str:
    """Ensure redirect_url is HTTPS (port 443/default) with no credentials on Pesapal's host."""
    raw = redirect_url or ""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise ValueError("Pesapal redirect_url contains invalid control characters.")
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("Pesapal redirect_url is empty.")
    if any(ch.isspace() for ch in cleaned):
        raise ValueError("Pesapal redirect_url contains invalid whitespace characters.")
    try:
        parsed = urlparse(cleaned)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Pesapal redirect_url is malformed.") from exc
    if parsed.scheme != "https":
        raise ValueError("Pesapal redirect_url must use HTTPS.")
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise ValueError("Pesapal redirect_url must not contain embedded credentials.")
    if port not in (None, 443):
        raise ValueError("Pesapal redirect_url must use the default HTTPS port (443).")
    host = (parsed.hostname or "").lower()
    allowed = PESAPAL_ALLOWED_REDIRECT_HOSTS.get(environment, frozenset())
    if host not in allowed:
        raise ValueError(
            f"Pesapal redirect_url host {host!r} is not allowed for environment {environment!r}."
        )
    return cleaned


def _parse_token_ttl_seconds(expiry_raw: Any) -> float:
    """Parse Pesapal `expiryDate` ISO timestamp and clamp strictly to <= 300s."""
    if not isinstance(expiry_raw, str) or not expiry_raw.strip():
        return float(PESAPAL_TOKEN_MAX_LIFETIME_SECONDS)
    try:
        iso_str = expiry_raw.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        remaining = (dt - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            return 0.0
        return min(remaining, float(PESAPAL_TOKEN_MAX_LIFETIME_SECONDS))
    except ValueError:
        return float(PESAPAL_TOKEN_MAX_LIFETIME_SECONDS)


def _credential_cache_key(config: PesapalCredentialsConfig) -> str:
    digest = hashlib.sha256(
        f"{config.environment}:{config.consumer_key}:{config.consumer_secret}".encode()
    ).hexdigest()
    return f"{config.environment}:{digest}"


def _parse_decimal_safe(raw: Any) -> Decimal | None:
    if raw is None or raw == "":
        return None
    try:
        return Decimal(str(raw)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None


class PesapalAdapter:
    """Pesapal API 3.0 provider adapter implementing `UnifiedPaymentProvider`.

    Uses `HOSTED_REDIRECT` checkout mode. Supports injectable `http_transport` and `clock`
    for deterministic mocked tests without external network calls.
    """

    provider_code: ProviderCode = "PESAPAL"
    checkout_mode: CheckoutMode = "HOSTED_REDIRECT"

    def __init__(
        self,
        *,
        http_transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._http_transport = http_transport
        self._clock = clock
        self._cache_lock = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}
        self._token_cache: dict[str, _CachedToken] = {}

    def _base_url(self, environment: str) -> str:
        return PESAPAL_BASE_URLS.get(environment, PESAPAL_BASE_URLS["SANDBOX"])

    def _get_key_lock(self, cache_key: str) -> threading.Lock:
        with self._cache_lock:
            lock = self._key_locks.get(cache_key)
            if lock is None:
                lock = threading.Lock()
                self._key_locks[cache_key] = lock
            return lock

    def _build_client(self, timeout_seconds: float) -> httpx.Client:
        connect_timeout = min(5.0, max(1.0, timeout_seconds / 2.0))
        timeout = httpx.Timeout(timeout_seconds, connect=connect_timeout)
        return httpx.Client(timeout=timeout, transport=self._http_transport)

    def clear_token_cache(self) -> None:
        with self._cache_lock:
            self._token_cache.clear()

    def validate_credentials(self, config: ProviderCredentialsConfig) -> None:
        validate_pesapal_credentials_config(config)

    def validate_checkout_request(self, request: CheckoutInitiationRequest) -> None:
        """Validate Pesapal checkout invariants before issuing any outbound HTTP call."""
        if request.amount <= 0:
            raise ValueError("Pesapal checkout amount must be positive.")
        if not request.currency_code or len(request.currency_code.strip()) != 3:
            raise ValueError("Pesapal checkout currency_code must be a 3-letter ISO code.")
        ref = (request.internal_reference or "").strip()
        if not ref or not _MERCHANT_REF_RE.match(ref):
            raise ValueError(
                "Pesapal internal_reference must be 1-50 chars of [A-Za-z0-9._:-]."
            )
        if not request.description or not request.description.strip():
            raise ValueError("Pesapal checkout description is required.")
        if not request.callback_url or not request.callback_url.strip():
            raise ValueError("Pesapal checkout callback_url is required.")
        has_phone = bool(request.payer_phone_e164 and request.payer_phone_e164.strip())
        has_email = bool(request.payer_email and request.payer_email.strip())
        if not has_phone and not has_email:
            raise ValueError("Pesapal checkout requires at least payer_phone_e164 or payer_email.")

    def get_access_token(
        self,
        config: PesapalCredentialsConfig,
        *,
        force_refresh: bool = False,
    ) -> str:
        """Obtain a short-lived Pesapal Bearer token (max 5-minute TTL, stampede-safe)."""
        cfg = validate_pesapal_credentials_config(config)
        cache_key = _credential_cache_key(cfg)
        now_mono = self._clock()

        if not force_refresh:
            with self._cache_lock:
                entry = self._token_cache.get(cache_key)
                if entry is not None and entry.expires_at_mono > now_mono:
                    return entry.token

        key_lock = self._get_key_lock(cache_key)
        with key_lock:
            now_mono = self._clock()
            if not force_refresh:
                with self._cache_lock:
                    entry = self._token_cache.get(cache_key)
                    if entry is not None and entry.expires_at_mono > now_mono:
                        return entry.token

            url = f"{self._base_url(cfg.environment)}/Auth/RequestToken"
            try:
                with self._build_client(cfg.timeout_seconds) as client:
                    resp = client.post(
                        url,
                        json={
                            "consumer_key": cfg.consumer_key,
                            "consumer_secret": cfg.consumer_secret,
                        },
                        headers={"Accept": "application/json", "Content-Type": "application/json"},
                    )
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                logger.warning("Pesapal RequestToken network/timeout error env=%s", cfg.environment)
                raise PesapalApiError(
                    "Pesapal authentication timed out or failed to connect.",
                    transient=True,
                ) from exc

            if resp.status_code in (429, 500, 502, 503, 504):
                raise PesapalApiError(
                    f"Pesapal authentication transient HTTP {resp.status_code}.",
                    transient=True,
                    status_code=resp.status_code,
                )
            if resp.status_code != 200:
                raise PesapalApiError(
                    f"Pesapal authentication rejected with HTTP {resp.status_code}.",
                    transient=False,
                    status_code=resp.status_code,
                )

            try:
                body = resp.json()
            except ValueError as exc:
                raise PesapalApiError(
                    "Pesapal authentication returned non-JSON body.",
                    transient=False,
                    status_code=resp.status_code,
                ) from exc

            if not isinstance(body, dict):
                raise PesapalApiError("Pesapal authentication returned malformed JSON.")

            token = body.get("token")
            if not isinstance(token, str) or not token.strip():
                err_obj = body.get("error")
                err_code = err_obj.get("code") if isinstance(err_obj, dict) else None
                raise PesapalApiError(
                    f"Pesapal auth did not return a token (error={err_code or 'unknown'}).",
                    transient=False,
                    status_code=resp.status_code,
                )

            raw_ttl = _parse_token_ttl_seconds(body.get("expiryDate"))
            effective_ttl = max(0.0, raw_ttl - PESAPAL_TOKEN_REFRESH_MARGIN_SECONDS)
            with self._cache_lock:
                self._token_cache[cache_key] = _CachedToken(
                    token=token.strip(),
                    expires_at_mono=self._clock() + effective_ttl,
                )
            return token.strip()

    def _authed_headers(self, token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def list_ipns(self, config: PesapalCredentialsConfig) -> list[PesapalIpnRegistration]:
        """Inspect existing IPN registrations via GET /URLSetup/GetIpnList."""
        cfg = validate_pesapal_credentials_config(config)
        token = self.get_access_token(cfg)
        url = f"{self._base_url(cfg.environment)}/URLSetup/GetIpnList"
        try:
            with self._build_client(cfg.timeout_seconds) as client:
                resp = client.get(url, headers=self._authed_headers(token))
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise PesapalApiError(
                "Pesapal GetIpnList timed out or failed to connect.",
                transient=True,
            ) from exc

        if resp.status_code in (429, 500, 502, 503, 504):
            raise PesapalApiError(
                f"Pesapal GetIpnList transient HTTP {resp.status_code}.",
                transient=True,
                status_code=resp.status_code,
            )
        if resp.status_code != 200:
            raise PesapalApiError(
                f"Pesapal GetIpnList failed with HTTP {resp.status_code}.",
                transient=False,
                status_code=resp.status_code,
            )
        try:
            items = resp.json()
        except ValueError as exc:
            raise PesapalApiError("Pesapal GetIpnList returned non-JSON body.") from exc

        if not isinstance(items, list):
            return []
        results: list[PesapalIpnRegistration] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            ipn_id = item.get("ipn_id")
            item_url = item.get("url")
            item_status = item.get("ipn_status")
            # Pesapal ipn_status 1 = Active (ignore explicitly inactive registrations if flagged 0).
            if item_status in (0, "0", "INACTIVE"):
                continue
            if isinstance(ipn_id, str) and ipn_id.strip() and isinstance(item_url, str):
                notif_type = str(item.get("ipn_notification_type") or "GET").upper()
                results.append(
                    PesapalIpnRegistration(
                        ipn_id=ipn_id.strip(),
                        url=item_url.strip(),
                        notification_type=notif_type,
                        already_registered=True,
                    )
                )
        return results

    def register_ipn(
        self,
        config: PesapalCredentialsConfig,
        *,
        ipn_url: str,
        notification_type: PesapalIpnMethod = "GET",
    ) -> PesapalIpnRegistration:
        """Register an IPN URL with Pesapal, reusing an existing active registration if found."""
        cfg = validate_pesapal_credentials_config(config)
        cleaned_url = (ipn_url or "").strip()
        if not cleaned_url:
            raise ValueError("Pesapal ipn_url is required.")
        if cfg.environment == "PRODUCTION" and not cleaned_url.startswith("https://"):
            raise ValueError("Pesapal production ipn_url must use HTTPS.")
        method = notification_type.upper()
        if method not in ("GET", "POST"):
            raise ValueError("Pesapal ipn_notification_type must be GET or POST.")

        # Inspect existing registrations first to avoid unnecessary duplicates.
        try:
            existing = self.list_ipns(cfg)
        except PesapalApiError as exc:
            # If listing fails with transient error, surface it; otherwise proceed to RegisterIPN.
            if exc.transient:
                raise
            existing = []

        for reg in existing:
            if reg.url == cleaned_url and reg.notification_type == method:
                return reg

        token = self.get_access_token(cfg)
        url = f"{self._base_url(cfg.environment)}/URLSetup/RegisterIPN"
        try:
            with self._build_client(cfg.timeout_seconds) as client:
                resp = client.post(
                    url,
                    json={"url": cleaned_url, "ipn_notification_type": method},
                    headers=self._authed_headers(token),
                )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise PesapalApiError(
                "Pesapal RegisterIPN timed out or failed to connect.",
                transient=True,
            ) from exc

        if resp.status_code in (429, 500, 502, 503, 504):
            raise PesapalApiError(
                f"Pesapal RegisterIPN transient HTTP {resp.status_code}.",
                transient=True,
                status_code=resp.status_code,
            )
        if resp.status_code != 200:
            raise PesapalApiError(
                f"Pesapal RegisterIPN failed with HTTP {resp.status_code}.",
                transient=False,
                status_code=resp.status_code,
            )
        try:
            body = resp.json()
        except ValueError as exc:
            raise PesapalApiError("Pesapal RegisterIPN returned non-JSON body.") from exc

        if not isinstance(body, dict):
            raise PesapalApiError("Pesapal RegisterIPN returned malformed JSON.")
        ipn_id = body.get("ipn_id")
        if not isinstance(ipn_id, str) or not ipn_id.strip():
            raise PesapalApiError("Pesapal RegisterIPN response missing ipn_id.")
        return PesapalIpnRegistration(
            ipn_id=ipn_id.strip(),
            url=str(body.get("url") or cleaned_url).strip(),
            notification_type=str(body.get("ipn_notification_type") or method).upper(),
            already_registered=False,
        )

    def initiate_checkout(
        self,
        config: ProviderCredentialsConfig,
        request: CheckoutInitiationRequest,
    ) -> CheckoutInitiationResult:
        """Submit a hosted checkout order via POST /Transactions/SubmitOrderRequest."""
        cfg = validate_pesapal_credentials_config(config)
        self.validate_checkout_request(request)
        if not cfg.ipn_id or not cfg.ipn_id.strip():
            raise ValueError("Pesapal gateway requires a registered ipn_id before checkout.")

        try:
            token = self.get_access_token(cfg)
        except PesapalApiError as exc:
            return CheckoutInitiationResult(
                accepted=False,
                checkout_mode="HOSTED_REDIRECT",
                error_message=str(exc),
                ambiguous=exc.transient,
            )

        billing_address: dict[str, str] = {"country_code": "KE"}
        if request.payer_email and request.payer_email.strip():
            billing_address["email_address"] = request.payer_email.strip()
        if request.payer_phone_e164 and request.payer_phone_e164.strip():
            billing_address["phone_number"] = request.payer_phone_e164.strip()

        payload: dict[str, Any] = {
            "id": request.internal_reference.strip(),
            "currency": request.currency_code.strip().upper(),
            "amount": float(request.amount.quantize(Decimal("0.01"))),
            "description": request.description.strip()[:100],
            "callback_url": (request.callback_url or "").strip(),
            "notification_id": cfg.ipn_id.strip(),
            "billing_address": billing_address,
        }
        if request.cancellation_url and request.cancellation_url.strip():
            payload["cancellation_url"] = request.cancellation_url.strip()
        if cfg.branch and cfg.branch.strip():
            payload["branch"] = cfg.branch.strip()
        if request.account_reference and request.account_reference.strip():
            payload["account_number"] = request.account_reference.strip()

        url = f"{self._base_url(cfg.environment)}/Transactions/SubmitOrderRequest"
        try:
            with self._build_client(cfg.timeout_seconds) as client:
                resp = client.post(url, json=payload, headers=self._authed_headers(token))
        except (httpx.TimeoutException, httpx.NetworkError):
            logger.warning(
                "Pesapal SubmitOrderRequest timeout/network error ref=%s",
                request.internal_reference,
            )
            return CheckoutInitiationResult(
                accepted=False,
                checkout_mode="HOSTED_REDIRECT",
                error_message="Pesapal checkout request timed out; status unknown.",
                ambiguous=True,
            )

        if resp.status_code in (429, 500, 502, 503, 504):
            return CheckoutInitiationResult(
                accepted=False,
                checkout_mode="HOSTED_REDIRECT",
                response_code=str(resp.status_code),
                error_message=f"Pesapal checkout transient HTTP {resp.status_code}.",
                ambiguous=True,
            )

        try:
            body = resp.json()
        except ValueError:
            return CheckoutInitiationResult(
                accepted=False,
                checkout_mode="HOSTED_REDIRECT",
                response_code=str(resp.status_code),
                error_message="Pesapal checkout returned non-JSON response.",
                ambiguous=False,
            )

        if resp.status_code != 200 or not isinstance(body, dict):
            return CheckoutInitiationResult(
                accepted=False,
                checkout_mode="HOSTED_REDIRECT",
                response_code=str(resp.status_code),
                error_message="Pesapal checkout rejected order request.",
                ambiguous=False,
            )

        order_tracking_id = body.get("order_tracking_id")
        raw_redirect_url = body.get("redirect_url")
        merchant_ref = body.get("merchant_reference") or request.internal_reference.strip()

        if not isinstance(order_tracking_id, str) or not order_tracking_id.strip():
            return CheckoutInitiationResult(
                accepted=False,
                checkout_mode="HOSTED_REDIRECT",
                response_code=str(body.get("status") or resp.status_code),
                error_message="Pesapal checkout response missing order_tracking_id.",
                ambiguous=False,
            )

        try:
            safe_redirect = validate_pesapal_redirect_url(
                str(raw_redirect_url or ""),
                cfg.environment,
            )
        except ValueError as exc:
            return CheckoutInitiationResult(
                accepted=False,
                checkout_mode="HOSTED_REDIRECT",
                provider_checkout_id=order_tracking_id.strip(),
                provider_merchant_ref=str(merchant_ref).strip(),
                error_message=f"Unsafe or invalid Pesapal redirect_url: {exc}",
                ambiguous=False,
            )

        return CheckoutInitiationResult(
            accepted=True,
            checkout_mode="HOSTED_REDIRECT",
            provider_checkout_id=order_tracking_id.strip(),
            provider_merchant_ref=str(merchant_ref).strip(),
            redirect_url=safe_redirect,
            response_code=str(body.get("status") or "200"),
            response_description=str(body.get("message") or "Accepted"),
        )

    def query_transaction_status(
        self,
        config: ProviderCredentialsConfig,
        provider_checkout_id: str,
    ) -> ProviderStatusResult:
        """Authoritative server-side status check via GET /Transactions/GetTransactionStatus."""
        cfg = validate_pesapal_credentials_config(config)
        tracking_id = (provider_checkout_id or "").strip()
        if not tracking_id:
            raise ValueError("Pesapal order_tracking_id is required.")

        try:
            token = self.get_access_token(cfg)
        except PesapalApiError as exc:
            return ProviderStatusResult(
                reachable=False,
                settled=False,
                failed=False,
                result_desc=str(exc),
            )

        url = f"{self._base_url(cfg.environment)}/Transactions/GetTransactionStatus"
        try:
            with self._build_client(cfg.timeout_seconds) as client:
                resp = client.get(
                    url,
                    params={"orderTrackingId": tracking_id},
                    headers=self._authed_headers(token),
                )
        except (httpx.TimeoutException, httpx.NetworkError):
            logger.warning("Pesapal GetTransactionStatus timeout tracking_id=%s", tracking_id)
            return ProviderStatusResult(
                reachable=False,
                settled=False,
                failed=False,
                result_desc="Pesapal status query timed out.",
            )

        if resp.status_code in (429, 500, 502, 503, 504):
            return ProviderStatusResult(
                reachable=False,
                settled=False,
                failed=False,
                result_desc=f"Pesapal status query transient HTTP {resp.status_code}.",
            )
        if resp.status_code != 200:
            return ProviderStatusResult(
                reachable=False,
                settled=False,
                failed=False,
                result_desc=f"Pesapal status query HTTP {resp.status_code}.",
            )

        try:
            body = resp.json()
        except ValueError:
            return ProviderStatusResult(
                reachable=False,
                settled=False,
                failed=False,
                result_desc="Pesapal status query returned non-JSON body.",
            )

        if not isinstance(body, dict):
            return ProviderStatusResult(
                reachable=False,
                settled=False,
                failed=False,
                result_desc="Pesapal status query returned malformed JSON.",
            )

        raw_code = body.get("status_code")
        try:
            status_code = int(raw_code) if raw_code is not None else -1
        except (TypeError, ValueError):
            status_code = -1

        status_label: str
        try:
            status_label = map_pesapal_status_code(status_code)
        except ValueError:
            status_label = "UNKNOWN"

        amount = _parse_decimal_safe(body.get("amount"))
        currency = str(body.get("currency") or "").strip().upper() or None
        merchant_ref = str(body.get("merchant_reference") or "").strip() or None
        confirmation_code = str(body.get("confirmation_code") or "").strip() or None
        desc = str(body.get("payment_status_description") or body.get("message") or "").strip()
        payment_method = str(body.get("payment_method") or "").strip() or None
        payment_account = str(body.get("payment_account") or "").strip() or None

        return ProviderStatusResult(
            reachable=True,
            settled=(status_label == "COMPLETED"),
            failed=(status_label == "FAILED"),
            reversed=(status_label == "REVERSED"),
            result_code=status_code if status_code >= 0 else None,
            result_desc=desc or status_label,
            merchant_request_id=merchant_ref,
            provider_transaction_ref=confirmation_code or tracking_id,
            amount=amount,
            currency_code=currency,
            payer_phone_e164=payment_account,
            payment_method=payment_method,
            provider_status_label=status_label,
        )
