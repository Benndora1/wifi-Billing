from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal, Protocol


@dataclass(frozen=True, slots=True)
class GatewayCredentialsConfig:
    """In-memory decrypted provider config. Never log or serialize."""

    environment: Literal["SANDBOX", "PRODUCTION"]
    shortcode: str
    shortcode_type: Literal["PAYBILL", "TILL"]
    consumer_key: str
    consumer_secret: str
    passkey: str
    callback_url: str
    timeout_seconds: float = 15.0


@dataclass(frozen=True, slots=True)
class StkPushRequest:
    amount: Decimal
    currency_code: str
    payer_phone_e164: str
    account_reference: str
    transaction_desc: str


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
    result_code: int | None = None
    result_desc: str | None = None
    merchant_request_id: str | None = None
    provider_transaction_ref: str | None = None
    amount: Decimal | None = None
    payer_phone_e164: str | None = None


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
    """Vendor-neutral payment provider interface."""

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
