import base64
import hashlib
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.integrations.payments.base import (
    CheckoutInitiationRequest,
    CheckoutInitiationResult,
    CheckoutMode,
    GatewayCredentialsConfig,
    ParsedPaymentCallback,
    ProviderCode,
    ProviderCredentialsConfig,
    ProviderInitiationResult,
    ProviderStatusResult,
    StkPushRequest,
    validate_daraja_credentials_config,
)

logger = logging.getLogger(__name__)

DARAJA_BASE_URLS: dict[str, str] = {
    "SANDBOX": "https://sandbox.safaricom.co.ke",
    "PRODUCTION": "https://api.safaricom.co.ke",
}

DARAJA_TOKEN_MAX_LIFETIME_SECONDS = 3600
DARAJA_TOKEN_REFRESH_MARGIN_SECONDS = 60
_NAIROBI_TZ = ZoneInfo("Africa/Nairobi")


class DarajaApiError(RuntimeError):
    """Structured Daraja HTTP/protocol error with explicit transience classification."""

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


@dataclass(slots=True)
class _CachedDarajaToken:
    token: str
    expires_at_mono: float


def _credential_cache_key(config: GatewayCredentialsConfig) -> str:
    digest = hashlib.sha256(
        f"{config.environment}:{config.consumer_key}:{config.consumer_secret}".encode()
    ).hexdigest()
    return f"{config.environment}:{digest}"


def _parse_expires_in_seconds(raw: Any) -> float:
    """Parse Daraja `expires_in` (seconds, often string '3599') and clamp to <= 3600s."""
    if raw is None or raw == "":
        return float(DARAJA_TOKEN_MAX_LIFETIME_SECONDS)
    try:
        parsed = float(str(raw).strip())
        if parsed <= 0:
            return 0.0
        return min(parsed, float(DARAJA_TOKEN_MAX_LIFETIME_SECONDS))
    except ValueError:
        return float(DARAJA_TOKEN_MAX_LIFETIME_SECONDS)


def _normalize_kenya_msisdn(phone_e164: str) -> str:
    digits = "".join(ch for ch in phone_e164 if ch.isdigit())
    if digits.startswith("0") and len(digits) == 10:
        return "254" + digits[1:]
    return digits


def _msisdn_to_e164(msisdn: str | int | None) -> str | None:
    if msisdn is None:
        return None
    digits = "".join(ch for ch in str(msisdn) if ch.isdigit())
    if not digits:
        return None
    return f"+{digits}"


class DarajaMpesaAdapter:
    """Safaricom Daraja M-Pesa adapter implementing `PaymentProviderAdapter` and
    `UnifiedPaymentProvider`.

    Never logs access tokens, consumer keys/secrets, or passkeys.
    """

    provider_code: ProviderCode = "MPESA_DARAJA"
    checkout_mode: CheckoutMode = "PUSH_PROMPT"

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
        self._token_cache: dict[str, _CachedDarajaToken] = {}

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

    def _evict_cached_token(self, config: GatewayCredentialsConfig) -> None:
        cache_key = _credential_cache_key(config)
        with self._cache_lock:
            self._token_cache.pop(cache_key, None)

    def validate_credentials(self, config: ProviderCredentialsConfig) -> None:
        validate_daraja_credentials_config(config)

    def initiate_checkout(
        self,
        config: ProviderCredentialsConfig,
        request: CheckoutInitiationRequest,
    ) -> CheckoutInitiationResult:
        daraja_cfg = validate_daraja_credentials_config(config)
        if not request.payer_phone_e164 or not request.payer_phone_e164.strip():
            raise ValueError("MPESA_DARAJA checkout requires payer_phone_e164.")
        stk_res = self.initiate_stk_push(
            daraja_cfg,
            StkPushRequest(
                amount=request.amount,
                currency_code=request.currency_code,
                payer_phone_e164=request.payer_phone_e164,
                account_reference=request.account_reference or request.internal_reference,
                transaction_desc=request.description,
            ),
        )
        return CheckoutInitiationResult(
            accepted=stk_res.accepted,
            checkout_mode="PUSH_PROMPT",
            provider_checkout_id=stk_res.checkout_request_id,
            provider_merchant_ref=stk_res.merchant_request_id,
            redirect_url=None,
            response_code=stk_res.response_code,
            response_description=stk_res.response_description,
            error_message=stk_res.error_message,
            ambiguous=stk_res.ambiguous,
        )

    def _base_url(self, environment: str) -> str:
        return DARAJA_BASE_URLS.get(environment, DARAJA_BASE_URLS["SANDBOX"])

    def get_access_token(
        self,
        config: GatewayCredentialsConfig,
        *,
        force_refresh: bool = False,
    ) -> str:
        """Obtain a cached Daraja OAuth Bearer token (stampede-safe, per-credential isolated)."""
        cfg = validate_daraja_credentials_config(config)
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

            url = f"{self._base_url(cfg.environment)}/oauth/v1/generate"
            try:
                with self._build_client(cfg.timeout_seconds) as client:
                    res = client.get(
                        url,
                        params={"grant_type": "client_credentials"},
                        auth=(cfg.consumer_key, cfg.consumer_secret),
                    )
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                logger.warning("Daraja OAuth network/timeout error env=%s", cfg.environment)
                raise DarajaApiError(
                    "Daraja authentication timed out or failed to connect.",
                    transient=True,
                ) from exc

            if res.status_code in (429, 500, 502, 503, 504):
                raise DarajaApiError(
                    f"Daraja authentication transient HTTP {res.status_code}.",
                    transient=True,
                    status_code=res.status_code,
                )
            if res.status_code != 200:
                raise DarajaApiError(
                    f"Daraja authentication rejected with HTTP {res.status_code}.",
                    transient=False,
                    status_code=res.status_code,
                )

            try:
                body = res.json()
            except ValueError as exc:
                raise DarajaApiError(
                    "Daraja OAuth response returned non-JSON body.",
                    transient=False,
                    status_code=res.status_code,
                ) from exc

            if not isinstance(body, dict):
                raise DarajaApiError("Daraja OAuth response returned malformed JSON.")

            token = str(body.get("access_token") or "").strip()
            if not token:
                raise DarajaApiError(
                    "Daraja OAuth response missing access_token.",
                    transient=False,
                    status_code=res.status_code,
                )

            raw_ttl = _parse_expires_in_seconds(body.get("expires_in"))
            effective_ttl = max(0.0, raw_ttl - DARAJA_TOKEN_REFRESH_MARGIN_SECONDS)
            with self._cache_lock:
                self._token_cache[cache_key] = _CachedDarajaToken(
                    token=token,
                    expires_at_mono=self._clock() + effective_ttl,
                )
            return token

    def _fetch_oauth_token(self, config: GatewayCredentialsConfig) -> str:
        return self.get_access_token(config)

    def _build_password(self, shortcode: str, passkey: str, timestamp: str) -> str:
        raw = f"{shortcode}{passkey}{timestamp}".encode()
        return base64.b64encode(raw).decode("ascii")

    def initiate_stk_push(
        self,
        config: GatewayCredentialsConfig,
        request: StkPushRequest,
    ) -> ProviderInitiationResult:
        try:
            cfg = validate_daraja_credentials_config(config)
            token = self._fetch_oauth_token(cfg)
            timestamp = datetime.now(_NAIROBI_TZ).strftime("%Y%m%d%H%M%S")
            password = self._build_password(cfg.shortcode, cfg.passkey, timestamp)
            msisdn = _normalize_kenya_msisdn(request.payer_phone_e164)
            tx_type = (
                "CustomerPayBillOnline"
                if cfg.shortcode_type == "PAYBILL"
                else "CustomerBuyGoodsOnline"
            )
            party_b = (
                cfg.party_b.strip()
                if (cfg.shortcode_type == "TILL" and cfg.party_b and cfg.party_b.strip())
                else cfg.shortcode
            )
            payload = {
                "BusinessShortCode": cfg.shortcode,
                "Password": password,
                "Timestamp": timestamp,
                "TransactionType": tx_type,
                "Amount": int(request.amount.quantize(Decimal("1"))),
                "PartyA": msisdn,
                "PartyB": party_b,
                "PhoneNumber": msisdn,
                "CallBackURL": cfg.callback_url,
                "AccountReference": request.account_reference[:12],
                "TransactionDesc": request.transaction_desc[:13],
            }
            url = f"{self._base_url(cfg.environment)}/mpesa/stkpush/v1/processrequest"
            with self._build_client(cfg.timeout_seconds) as client:
                res = client.post(
                    url,
                    json=payload,
                    headers={"Authorization": f"Bearer {token}"},
                )
                if (
                    res.status_code == 429
                    or res.status_code >= 500
                    or res.status_code < 200
                    or (300 <= res.status_code < 400)
                ):
                    return ProviderInitiationResult(
                        accepted=False,
                        response_code=str(res.status_code),
                        error_message=f"Daraja STK initiation HTTP {res.status_code}",
                        ambiguous=True,
                    )

                body = res.json()
                if not isinstance(body, dict):
                    return ProviderInitiationResult(
                        accepted=False,
                        response_code=str(res.status_code),
                        error_message="Daraja STK initiation returned non-object JSON.",
                        ambiguous=True,
                    )

                # Explicit HTTP 4xx from Daraja is a definitive provider rejection.
                if 400 <= res.status_code < 500:
                    if res.status_code == 401:
                        self._evict_cached_token(cfg)
                    err_msg = str(
                        body.get("errorMessage")
                        or body.get("ResponseDescription")
                        or f"HTTP {res.status_code} Rejected"
                    )
                    return ProviderInitiationResult(
                        accepted=False,
                        response_code=str(body.get("errorCode") or res.status_code),
                        response_description=body.get("ResponseDescription")
                        or body.get("errorMessage"),
                        error_message=err_msg,
                        ambiguous=False,
                    )

                # HTTP 2xx: require an explicit non-blank ResponseCode.
                raw_code = body.get("ResponseCode")
                response_code = str(raw_code).strip() if raw_code is not None else ""
                if not response_code:
                    return ProviderInitiationResult(
                        accepted=False,
                        response_code=str(res.status_code),
                        error_message="Daraja HTTP 2xx response missing ResponseCode.",
                        ambiguous=True,
                    )

                if response_code == "0":
                    raw_checkout = body.get("CheckoutRequestID")
                    checkout_id = (
                        raw_checkout.strip()
                        if isinstance(raw_checkout, str) and raw_checkout.strip()
                        else None
                    )
                    if checkout_id is None:
                        return ProviderInitiationResult(
                            accepted=False,
                            response_code=response_code,
                            response_description=body.get("ResponseDescription"),
                            error_message="Daraja accepted response missing CheckoutRequestID.",
                            ambiguous=True,
                        )
                    return ProviderInitiationResult(
                        accepted=True,
                        checkout_request_id=checkout_id,
                        merchant_request_id=body.get("MerchantRequestID"),
                        response_code=response_code,
                        response_description=body.get("ResponseDescription"),
                        error_message=None,
                        ambiguous=False,
                    )

                return ProviderInitiationResult(
                    accepted=False,
                    checkout_request_id=body.get("CheckoutRequestID"),
                    merchant_request_id=body.get("MerchantRequestID"),
                    response_code=response_code,
                    response_description=body.get("ResponseDescription")
                    or body.get("errorMessage"),
                    error_message=str(
                        body.get("errorMessage")
                        or body.get("ResponseDescription")
                        or "Rejected"
                    ),
                    ambiguous=False,
                )
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            return ProviderInitiationResult(
                accepted=False,
                error_message=f"Daraja STK initiation failed: {type(exc).__name__}",
                ambiguous=True,
            )

    def query_transaction_status(
        self,
        config: ProviderCredentialsConfig,
        checkout_request_id: str,
    ) -> ProviderStatusResult:
        daraja_cfg = validate_daraja_credentials_config(config)
        config = daraja_cfg
        try:
            token = self._fetch_oauth_token(config)
            timestamp = datetime.now(_NAIROBI_TZ).strftime("%Y%m%d%H%M%S")
            password = self._build_password(config.shortcode, config.passkey, timestamp)
            url = f"{self._base_url(config.environment)}/mpesa/stkpushquery/v1/query"
            with self._build_client(config.timeout_seconds) as client:
                res = client.post(
                    url,
                    json={
                        "BusinessShortCode": config.shortcode,
                        "Password": password,
                        "Timestamp": timestamp,
                        "CheckoutRequestID": checkout_request_id,
                    },
                    headers={"Authorization": f"Bearer {token}"},
                )
                if res.status_code == 429 or res.status_code > 500:
                    return ProviderStatusResult(
                        reachable=False,
                        settled=False,
                        failed=False,
                        result_desc=f"Daraja status query HTTP {res.status_code}",
                    )
                if res.status_code == 500:
                    try:
                        err_body = res.json()
                    except ValueError:
                        err_body = None
                    if isinstance(err_body, dict) and err_body.get("errorCode") == "500.001.1001":
                        return ProviderStatusResult(
                            reachable=True,
                            settled=False,
                            failed=False,
                            result_desc=str(
                                err_body.get("errorMessage")
                                or "Daraja 500.001.1001 (Pending / Not Found)"
                            ),
                        )
                    return ProviderStatusResult(
                        reachable=False,
                        settled=False,
                        failed=False,
                        result_desc="Daraja status query HTTP 500",
                    )
                if res.status_code == 401:
                    self._evict_cached_token(config)
                body = res.json()
                echoed_checkout = body.get("CheckoutRequestID")
                if echoed_checkout and str(echoed_checkout).strip() != checkout_request_id:
                    return ProviderStatusResult(
                        reachable=True,
                        settled=False,
                        failed=True,
                        result_desc="CheckoutRequestID mismatch in Daraja status response.",
                    )
                raw_code = body.get("ResultCode")
                if raw_code is None:
                    return ProviderStatusResult(
                        reachable=True,
                        settled=False,
                        failed=False,
                        result_desc=str(body.get("errorMessage") or "Pending"),
                    )
                code = int(raw_code)
                echoed_merchant = (
                    str(body.get("MerchantRequestID")).strip()
                    if body.get("MerchantRequestID")
                    else None
                )
                return ProviderStatusResult(
                    reachable=True,
                    settled=code == 0,
                    failed=code != 0,
                    result_code=code,
                    result_desc=str(body.get("ResultDesc", "")),
                    merchant_request_id=echoed_merchant,
                )
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            return ProviderStatusResult(
                reachable=False,
                settled=False,
                failed=False,
                result_desc=f"Status query error: {type(exc).__name__}",
            )

    def parse_stk_callback(self, raw_payload: dict[str, Any]) -> ParsedPaymentCallback:
        body = raw_payload.get("Body")
        if not isinstance(body, dict):
            raise ValueError("Invalid Daraja callback: missing Body.")
        stk = body.get("stkCallback")
        if not isinstance(stk, dict):
            raise ValueError("Invalid Daraja callback: missing stkCallback.")

        checkout_id = str(stk.get("CheckoutRequestID") or "").strip()
        if not checkout_id:
            raise ValueError("Invalid Daraja callback: missing CheckoutRequestID.")

        merchant_id = str(stk.get("MerchantRequestID")) if stk.get("MerchantRequestID") else None
        raw_result_code = stk.get("ResultCode")
        if raw_result_code is None:
            raise ValueError("Invalid Daraja callback: missing ResultCode.")
        result_code = int(raw_result_code)
        result_desc = str(stk.get("ResultDesc") or "")

        receipt_number: str | None = None
        paid_amount: Decimal | None = None
        payer_phone: str | None = None

        metadata = stk.get("CallbackMetadata")
        if isinstance(metadata, dict):
            items = metadata.get("Item")
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    name = item.get("Name")
                    val = item.get("Value")
                    if name == "MpesaReceiptNumber" and val is not None:
                        receipt_number = str(val).strip()
                    elif name == "Amount" and val is not None:
                        try:
                            paid_amount = Decimal(str(val)).quantize(Decimal("0.01"))
                        except InvalidOperation as exc:
                            raise ValueError("Invalid Amount in Daraja callback.") from exc
                    elif name == "PhoneNumber" and val is not None:
                        payer_phone = _msisdn_to_e164(val)

        sanitized = {
            "CheckoutRequestID": checkout_id,
            "MerchantRequestID": merchant_id,
            "ResultCode": result_code,
            "ResultDesc": result_desc,
            "MpesaReceiptNumber": receipt_number,
            "Amount": str(paid_amount) if paid_amount is not None else None,
        }
        return ParsedPaymentCallback(
            checkout_request_id=checkout_id,
            merchant_request_id=merchant_id,
            result_code=result_code,
            result_desc=result_desc,
            provider_transaction_ref=receipt_number,
            paid_amount=paid_amount,
            payer_phone_e164=payer_phone,
            sanitized_payload=sanitized,
        )
