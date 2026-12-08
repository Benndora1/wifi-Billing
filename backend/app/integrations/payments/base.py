from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal, Protocol

ProviderCode = Literal["MPESA_DARAJA", "PESAPAL"]
CheckoutMode = Literal["PUSH_PROMPT", "HOSTED_REDIRECT"]


@dataclass(frozen=True, slots=True)
class GatewayCredentialsConfig:
    """In-memory decrypted Daraja M-Pesa provider config. Never log or serialize."""

    environment: Literal["SANDBOX", "PRODUCTION"]
    shortcode: str
    shortcode_type: Literal["PAYBILL", "TILL"]
    consumer_key: str
    consumer_secret: str
    passkey: str
    callback_url: str
    party_b: str | None = None
    timeout_seconds: float = 15.0


@dataclass(frozen=True, slots=True)
class PesapalCredentialsConfig:
    """In-memory decrypted Pesapal API 3.0 provider config. Never log or serialize."""

    environment: Literal["SANDBOX", "PRODUCTION"]
    consumer_key: str
    consumer_secret: str
    ipn_id: str | None = None
    ipn_url: str | None = None
    branch: str | None = None
    timeout_seconds: float = 15.0


ProviderCredentialsConfig = GatewayCredentialsConfig | PesapalCredentialsConfig


def validate_daraja_credentials_config(
    config: ProviderCredentialsConfig,
) -> GatewayCredentialsConfig:
    """Validate that credentials are a complete Daraja M-Pesa config."""
    if not isinstance(config, GatewayCredentialsConfig):
        raise TypeError("MPESA_DARAJA requires GatewayCredentialsConfig.")
    if config.environment not in ("SANDBOX", "PRODUCTION"):
        raise ValueError("Daraja environment must be SANDBOX or PRODUCTION.")
    if not config.shortcode or not config.shortcode.strip():
        raise ValueError("Daraja shortcode is required.")
    if config.shortcode_type not in ("PAYBILL", "TILL"):
        raise ValueError("Daraja shortcode_type must be PAYBILL or TILL.")
    if not config.consumer_key or not config.consumer_key.strip():
        raise ValueError("Daraja consumer_key is required.")
    if not config.consumer_secret or not config.consumer_secret.strip():
        raise ValueError("Daraja consumer_secret is required.")
    if not config.passkey or not config.passkey.strip():
        raise ValueError("Daraja passkey is required.")
    if not config.callback_url or not config.callback_url.strip():
        raise ValueError("Daraja callback_url is required.")
    if config.environment == "PRODUCTION" and not config.callback_url.strip().startswith(
        "https://"
    ):
        raise ValueError("Daraja production callback_url must use HTTPS.")
    if config.party_b is not None and not config.party_b.strip():
        raise ValueError("Daraja party_b cannot be blank when provided.")
    if config.timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive.")
    return config


def validate_pesapal_credentials_config(
    config: ProviderCredentialsConfig,
) -> PesapalCredentialsConfig:
    """Validate that credentials are a complete Pesapal API 3.0 config."""
    if not isinstance(config, PesapalCredentialsConfig):
        raise TypeError("PESAPAL requires PesapalCredentialsConfig.")
    if config.environment not in ("SANDBOX", "PRODUCTION"):
        raise ValueError("Pesapal environment must be SANDBOX or PRODUCTION.")
    if not config.consumer_key or not config.consumer_key.strip():
        raise ValueError("Pesapal consumer_key is required.")
    if not config.consumer_secret or not config.consumer_secret.strip():
        raise ValueError("Pesapal consumer_secret is required.")
    if config.ipn_url is not None:
        cleaned_ipn = config.ipn_url.strip()
        if not cleaned_ipn:
            raise ValueError("Pesapal ipn_url cannot be blank when provided.")
        if config.environment == "PRODUCTION" and not cleaned_ipn.startswith("https://"):
            raise ValueError("Pesapal production ipn_url must use HTTPS.")
    if config.timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive.")
    return config


@dataclass(frozen=True, slots=True)
class StkPushRequest:
    amount: Decimal
    currency_code: str
    payer_phone_e164: str
    account_reference: str
    transaction_desc: str


@dataclass(frozen=True, slots=True)
class CheckoutInitiationRequest:
    """Provider-neutral checkout initiation request (PUSH_PROMPT or HOSTED_REDIRECT)."""

    amount: Decimal
    currency_code: str
    internal_reference: str
    description: str
    payer_phone_e164: str | None = None
    payer_email: str | None = None
    callback_url: str | None = None
    cancellation_url: str | None = None
    account_reference: str | None = None


@dataclass(frozen=True, slots=True)
class CheckoutInitiationResult:
    """Provider-neutral checkout initiation result."""

    accepted: bool
    checkout_mode: CheckoutMode
    provider_checkout_id: str | None = None
    provider_merchant_ref: str | None = None
    redirect_url: str | None = None
    response_code: str | None = None
    response_description: str | None = None
    error_message: str | None = None
    ambiguous: bool = False


@dataclass(frozen=True, slots=True)
class ProviderInitiationResult:
    accepted: bool
    checkout_request_id: str | None = None
    merchant_request_id: str | None = None
    response_code: str | None = None
    response_description: str | None = None
    error_message: str | None = None
    ambiguous: bool = False


@dataclass(frozen=True, slots=True)
class ProviderStatusResult:
    reachable: bool
    settled: bool
    failed: bool
    reversed: bool = False
    result_code: int | None = None
    result_desc: str | None = None
    merchant_request_id: str | None = None
    provider_transaction_ref: str | None = None
    amount: Decimal | None = None
    currency_code: str | None = None
    payer_phone_e164: str | None = None
    payment_method: str | None = None
    provider_status_label: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedPaymentCallback:
    checkout_request_id: str
    merchant_request_id: str | None
    result_code: int
    result_desc: str
    provider_transaction_ref: str | None
    paid_amount: Decimal | None
    payer_phone_e164: str | None
    sanitized_payload: dict[str, Any]


class PaymentProviderAdapter(Protocol):
    """Daraja STK Push adapter protocol (preserved for backward compatibility)."""

    def initiate_stk_push(
        self,
        config: GatewayCredentialsConfig,
        request: StkPushRequest,
    ) -> ProviderInitiationResult: ...

    def query_transaction_status(
        self,
        config: GatewayCredentialsConfig,
        checkout_request_id: str,
    ) -> ProviderStatusResult: ...

    def parse_stk_callback(self, raw_payload: dict[str, Any]) -> ParsedPaymentCallback: ...


class UnifiedPaymentProvider(Protocol):
    """Provider-neutral payment adapter contract for multi-provider dispatch."""

    provider_code: ProviderCode
    checkout_mode: CheckoutMode

    def validate_credentials(self, config: ProviderCredentialsConfig) -> None: ...

    def initiate_checkout(
        self,
        config: ProviderCredentialsConfig,
        request: CheckoutInitiationRequest,
    ) -> CheckoutInitiationResult: ...

    def query_transaction_status(
        self,
        config: ProviderCredentialsConfig,
        provider_checkout_id: str,
    ) -> ProviderStatusResult: ...
