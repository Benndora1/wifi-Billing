"""Pesapal API 3.0 adapter boundary (M13.1).

Defines provider-specific credential validation, checkout request validation, and status-code
mapping behind `UnifiedPaymentProvider`. Live Pesapal HTTP operations (`RequestToken`,
`RegisterIPN`, `SubmitOrderRequest`, `GetTransactionStatus`) are intentionally deferred to M13.2
so M13.1 performs zero external network calls.
"""

from typing import Literal

from app.integrations.payments.base import (
    CheckoutInitiationRequest,
    CheckoutInitiationResult,
    CheckoutMode,
    ProviderCode,
    ProviderCredentialsConfig,
    ProviderStatusResult,
    validate_pesapal_credentials_config,
)

PESAPAL_BASE_URLS: dict[str, str] = {
    "SANDBOX": "https://cybqa.pesapal.com/pesapalv3/api",
    "PRODUCTION": "https://pay.pesapal.com/v3/api",
}

# Official Pesapal API 3.0 tokens expire after a maximum of 5 minutes (300 seconds).
PESAPAL_TOKEN_MAX_LIFETIME_SECONDS = 300

PesapalStatusLabel = Literal["INVALID", "COMPLETED", "FAILED", "REVERSED"]

_STATUS_CODE_MAP: dict[int, PesapalStatusLabel] = {
    0: "INVALID",
    1: "COMPLETED",
    2: "FAILED",
    3: "REVERSED",
}


def map_pesapal_status_code(status_code: int) -> PesapalStatusLabel:
    """Map Pesapal API 3.0 GetTransactionStatus `status_code` to canonical label."""
    if status_code not in _STATUS_CODE_MAP:
        raise ValueError(f"Unsupported Pesapal status_code: {status_code}")
    return _STATUS_CODE_MAP[status_code]


class PesapalAdapter:
    """Pesapal API 3.0 provider adapter implementing `UnifiedPaymentProvider`.

    Uses `HOSTED_REDIRECT` checkout mode. Never logs consumer keys, consumer secrets, or JWTs.
    Live HTTP calls are intentionally unimplemented in M13.1 and will be added in M13.2.
    """

    provider_code: ProviderCode = "PESAPAL"
    checkout_mode: CheckoutMode = "HOSTED_REDIRECT"

    def _base_url(self, environment: str) -> str:
        return PESAPAL_BASE_URLS.get(environment, PESAPAL_BASE_URLS["SANDBOX"])

    def validate_credentials(self, config: ProviderCredentialsConfig) -> None:
        validate_pesapal_credentials_config(config)

    def validate_checkout_request(self, request: CheckoutInitiationRequest) -> None:
        """Validate Pesapal checkout invariants without making external calls."""
        if request.amount <= 0:
            raise ValueError("Pesapal checkout amount must be positive.")
        if not request.currency_code or len(request.currency_code.strip()) != 3:
            raise ValueError("Pesapal checkout currency_code must be a 3-letter ISO code.")
        if not request.internal_reference or not request.internal_reference.strip():
            raise ValueError("Pesapal checkout internal_reference is required.")
        has_phone = bool(request.payer_phone_e164 and request.payer_phone_e164.strip())
        has_email = bool(request.payer_email and request.payer_email.strip())
        if not has_phone and not has_email:
            raise ValueError("Pesapal checkout requires at least payer_phone_e164 or payer_email.")

    def initiate_checkout(
        self,
        config: ProviderCredentialsConfig,
        request: CheckoutInitiationRequest,
    ) -> CheckoutInitiationResult:
        self.validate_credentials(config)
        self.validate_checkout_request(request)
        raise NotImplementedError(
            "Pesapal live HTTP SubmitOrderRequest is deferred to M13.2."
        )

    def query_transaction_status(
        self,
        config: ProviderCredentialsConfig,
        provider_checkout_id: str,
    ) -> ProviderStatusResult:
        self.validate_credentials(config)
        if not provider_checkout_id or not provider_checkout_id.strip():
            raise ValueError("Pesapal order_tracking_id is required.")
        raise NotImplementedError(
            "Pesapal live HTTP GetTransactionStatus is deferred to M13.2."
        )
