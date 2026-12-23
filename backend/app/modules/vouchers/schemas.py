from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class VoucherBatchCreateRequest(BaseModel):
    internet_package_id: UUID
    name: str = Field(min_length=2, max_length=200)
    code_prefix: str = Field(default="", max_length=12, pattern=r"^[A-Za-z0-9]*$")
    quantity: int = Field(ge=1, le=500)
    code_length: int = Field(default=10, ge=8, le=24)
    expires_at: datetime | None = None


class VoucherSummaryResponse(BaseModel):
    """Masked voucher status — never exposes raw codes or code_hash."""

    id: UUID
    batch_id: UUID
    code_hint: str
    status: str
    expires_at: datetime | None
    redeemed_at: datetime | None
    redeemed_network_account_id: UUID | None
    created_at: datetime


class VoucherBatchResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    internet_package_id: UUID
    package_snapshot_id: UUID
    name: str
    code_prefix: str
    quantity: int
    code_length: int
    expires_at: datetime | None
    status: str
    created_at: datetime


class VoucherBatchCreateResponse(BaseModel):
    batch: VoucherBatchResponse
    # One-time printable codes returned ONLY at creation time (not retrievable later).
    printable_codes: list[str]


class PublicPortalPackageResponse(BaseModel):
    id: UUID
    code: str
    name: str
    description: str | None
    package_type: str
    price: Decimal
    currency_code: str
    validity_minutes: int | None
    data_allowance_mb: int | None
    is_unlimited: bool
    fair_usage_policy: str | None
    concurrent_session_limit: int
    download_kbps: int
    upload_kbps: int


class PublicPortalConfigResponse(BaseModel):
    tenant_slug: str
    brand_name: str
    primary_color: str
    logo_url: str | None
    portal_welcome_message: str | None
    support_email: str | None
    support_phone_e164: str | None
    currency_code: str
    mpesa_enabled: bool = True
    pesapal_enabled: bool = False
    packages: list[PublicPortalPackageResponse]


class VoucherRedeemRequest(BaseModel):
    code: str = Field(min_length=6, max_length=64)
    phone_e164: str | None = Field(default=None, max_length=20, pattern=r"^\+[1-9]\d{6,14}$")
    mac_address: str | None = Field(default=None, max_length=32)


class VoucherRedeemResponse(BaseModel):
    """One-time hotspot login handoff payload returned to the redeeming browser."""

    hotspot_username: str
    hotspot_password: str
    package_name: str
    rate_limit: str
    session_timeout_seconds: int | None
    expires_at: datetime | None
    message: str


class PortalStkPushRequest(BaseModel):
    """Public captive-portal M-Pesa STK Push request.

    Strictly forbids extra fields so client-supplied price, currency, gateway_account_id,
    or customer_id can never be accepted.
    """

    model_config = ConfigDict(extra="forbid")

    internet_package_id: UUID
    payer_phone_e164: str = Field(max_length=20, pattern=r"^\+[1-9]\d{6,14}$")
    mac_address: str | None = Field(
        default=None,
        max_length=32,
        pattern=r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$",
    )


class PortalStkPushResponse(BaseModel):
    """Minimal safe public response for captive-portal STK Push initiation.

    Never exposes customer_id, gateway_account_id, Daraja credentials, or internal metadata.
    `status_token` and `claim_token` are two distinct opaque bearer tokens returned ONLY on
    initial creation (omitted on Idempotency-Key replays).
    """

    payment_intent_id: UUID
    internal_reference: str
    status: str
    package_name: str
    expected_amount: Decimal
    currency_code: str
    expires_at: datetime
    message: str
    status_token: str | None = None
    claim_token: str | None = None


class PortalPaymentStatusResponse(BaseModel):
    """Authoritative public payment & provisioning status (NEVER includes hotspot password)."""

    payment_intent_id: UUID
    portal_status: str
    package_name: str
    expected_amount: Decimal
    currency_code: str
    rate_limit: str | None = None
    session_timeout_seconds: int | None = None
    expires_at: datetime | None = None
    credentials_ready: bool
    credentials_claimed: bool
    status_token_expires_at: datetime
    message: str


class PortalCredentialClaimResponse(BaseModel):
    """One-time / bounded-recovery hotspot credential handoff payload (Cache-Control: no-store)."""

    hotspot_username: str
    hotspot_password: str
    package_name: str
    rate_limit: str
    session_timeout_seconds: int | None = None
    expires_at: datetime | None = None
    message: str


class PortalPesapalCheckoutRequest(BaseModel):
    """Public captive-portal Pesapal hosted checkout request.

    Strictly forbids extra fields so client-supplied price, currency, gateway_account_id,
    tenant_id, customer_id, callback_url, or cancellation_url can never be accepted.
    Return URLs are constructed exclusively server-side from trusted configuration.
    """

    model_config = ConfigDict(extra="forbid")

    internet_package_id: UUID
    payer_phone_e164: str | None = Field(
        default=None, max_length=20, pattern=r"^\+[1-9]\d{6,14}$"
    )
    payer_email: str | None = Field(default=None, min_length=5, max_length=320)
    mac_address: str | None = Field(
        default=None,
        max_length=32,
        pattern=r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$",
    )
    link_login_only: str | None = Field(default=None, max_length=500)
    dst_url: str | None = Field(default=None, max_length=500)


class PortalPesapalCheckoutResponse(BaseModel):
    """Minimal safe public response for captive-portal Pesapal checkout initiation.

    Never exposes customer_id, gateway_account_id, Pesapal credentials, callback secrets,
    or access tokens. `status_token` and `claim_token` are returned ONLY on initial creation.
    """

    payment_intent_id: UUID
    internal_reference: str
    status: str
    package_name: str
    expected_amount: Decimal
    currency_code: str
    redirect_url: str | None = None
    accepted: bool
    ambiguous: bool = False
    expires_at: datetime
    message: str
    status_token: str | None = None
    claim_token: str | None = None
