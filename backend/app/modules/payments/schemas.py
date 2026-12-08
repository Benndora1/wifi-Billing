from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class GatewayAccountCreateRequest(BaseModel):
    provider_code: Literal["MPESA_DARAJA"] = "MPESA_DARAJA"
    environment: Literal["SANDBOX", "PRODUCTION"] = "SANDBOX"
    shortcode: str = Field(min_length=4, max_length=32)
    shortcode_type: Literal["PAYBILL", "TILL"] = "PAYBILL"
    party_b: str | None = Field(default=None, min_length=4, max_length=32)
    callback_base_url: str = Field(min_length=8, max_length=500)
    consumer_key: str = Field(min_length=4, max_length=255)
    consumer_secret: str = Field(min_length=4, max_length=255)
    passkey: str = Field(min_length=4, max_length=255)


class GatewayAccountResponse(BaseModel):
    """Redacted gateway metadata; never includes credentials or callback secret hash."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    provider_code: str
    environment: str
    shortcode: str | None
    shortcode_type: str | None
    callback_base_url: str
    provider_config_json: dict[str, Any] | None = None
    key_version: int
    is_active: bool
    created_at: datetime


class GatewayAccountCreatedResponse(GatewayAccountResponse):
    """Returned once at creation time so the operator can register the callback URL."""

    callback_url: str


class StkPushInitiateRequest(BaseModel):
    gateway_account_id: UUID
    customer_id: UUID | None = None
    internet_package_id: UUID | None = None
    expected_amount: Decimal = Field(gt=Decimal("0"))
    currency_code: str = Field(default="KES", min_length=3, max_length=3)
    payer_phone_e164: str = Field(min_length=9, max_length=20)
    description: str = Field(default="WiFiFlow Package", min_length=1, max_length=120)


class PaymentIntentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    gateway_account_id: UUID
    customer_id: UUID | None
    package_snapshot_id: UUID | None
    idempotency_key: str
    internal_reference: str
    expected_amount: Decimal
    currency_code: str
    payer_phone_e164: str | None
    payer_email: str | None = None
    provider_code: str
    provider_checkout_request_id: str | None
    provider_merchant_request_id: str | None
    status: str
    failure_reason: str | None
    expires_at: datetime
    created_at: datetime


class CallbackAckResponse(BaseModel):
    ResultCode: int = 0
    ResultDesc: str = "Accepted"
    already_processed: bool = False
    intent_status: str | None = None
    payment_id: UUID | None = None
    settlement_status: str | None = None
    verification_status: str | None = None


class PaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    payment_intent_id: UUID | None
    gateway_account_id: UUID
    customer_id: UUID | None
    provider_code: str
    provider_transaction_ref: str
    callback_receipt_number: str | None = None
    receipt_verification_status: str = "UNVERIFIED_CALLBACK_METADATA"
    amount: Decimal
    currency_code: str
    payer_phone_e164: str | None
    settlement_status: str
    received_at: datetime
    created_at: datetime


class PaymentAllocationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    payment_id: UUID
    customer_id: UUID | None
    allocation_type: str
    amount: Decimal
    currency_code: str
    target_resource_type: str | None
    target_resource_id: str | None
    notes: str | None
    created_at: datetime


class ReceiptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    payment_id: UUID
    receipt_number: str
    amount: Decimal
    currency_code: str
    issued_at: datetime
    metadata_json: dict[str, Any]


class PaymentReconciliationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    payment_intent_id: UUID | None
    payment_id: UUID | None
    reconciliation_type: str
    status: str
    discrepancy_amount: Decimal | None
    currency_code: str
    reason: str
    dedup_key: str | None = None
    resolution_notes: str | None = None
    resolved_by_user_id: UUID | None
    resolved_at: datetime | None
    created_at: datetime


class ReconciliationUpdateRequest(BaseModel):
    status: Literal["INVESTIGATING", "RESOLVED", "DISMISSED", "DISPUTED"]
    resolution_notes: str | None = Field(default=None, max_length=2000)


class ManualReconciliationRequest(BaseModel):
    reconciliation_id: UUID | None = None
    payment_intent_id: UUID | None = None
    payment_id: UUID | None = None
    status: Literal["OPEN", "RESOLVED", "DISPUTED"] = "RESOLVED"
    discrepancy_amount: Decimal | None = None
    currency_code: str = Field(default="KES", min_length=3, max_length=3)
    reason: str = Field(min_length=3, max_length=1000)


class PaymentRefundCreateRequest(BaseModel):
    refund_type: Literal["FULL_REFUND", "PARTIAL_REFUND", "PROVIDER_REVERSAL"]
    amount: Decimal = Field(gt=Decimal("0"))
    reason: str = Field(min_length=3, max_length=1000)
    provider_reference: str | None = Field(default=None, max_length=128)


class PaymentRefundResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    payment_id: UUID
    refund_type: str
    amount: Decimal
    currency_code: str
    reason: str
    status: str
    provider_reference: str | None
    approved_by_user_id: UUID | None
    created_at: datetime


class OutboxEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    event_type: str
    aggregate_type: str
    aggregate_id: str
    payload_json: dict[str, Any]
    status: str
    attempts: int
    next_attempt_at: datetime | None
    published_at: datetime | None
    created_at: datetime


class PesapalGatewayCreateRequest(BaseModel):
    environment: Literal["SANDBOX", "PRODUCTION"] = "SANDBOX"
    consumer_key: str = Field(min_length=4, max_length=256)
    consumer_secret: str = Field(min_length=4, max_length=256)
    callback_base_url: str = Field(min_length=8, max_length=500)
    ipn_notification_type: Literal["GET", "POST"] = "GET"
    branch: str | None = Field(default=None, max_length=120)
    register_ipn_immediately: bool = True


class PesapalCheckoutRequest(BaseModel):
    gateway_account_id: UUID
    customer_id: UUID | None = None
    package_snapshot_id: UUID | None = None
    expected_amount: Decimal = Field(gt=Decimal("0"))
    currency_code: str = Field(default="KES", min_length=3, max_length=3)
    payer_phone_e164: str | None = Field(default=None, min_length=9, max_length=20)
    payer_email: str | None = Field(default=None, min_length=5, max_length=320)
    description: str = Field(default="WiFiFlow Package", min_length=1, max_length=100)
    callback_url: str = Field(min_length=8, max_length=500)
    cancellation_url: str | None = Field(default=None, max_length=500)


class PesapalCheckoutResponse(BaseModel):
    intent: PaymentIntentResponse
    redirect_url: str | None = None
    accepted: bool
    ambiguous: bool = False
    error_message: str | None = None


class PesapalIpnAckResponse(BaseModel):
    orderNotificationType: str
    orderTrackingId: str
    orderMerchantReference: str
    status: int
    accepted: bool
    already_processed: bool = False
    reason: str | None = None


class PesapalIntentReturnStatusResponse(BaseModel):
    payment_intent_id: str
    internal_reference: str
    provider_code: str
    order_tracking_id: str | None
    status: str
    expected_amount: str
    currency_code: str
    browser_cancelled_hint: bool
    authoritative: bool
    message: str


class PesapalGatewayReadinessResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    gateway_account_id: UUID
    environment: str
    status: Literal[
        "CONFIGURATION_INCOMPLETE",
        "CREDENTIALS_INVALID",
        "IPN_REGISTRATION_MISSING",
        "IPN_REGISTRATION_FAILED",
        "SANDBOX_READY",
        "PRODUCTION_PENDING_APPROVAL",
        "PRODUCTION_READY",
    ]
    checkout_allowed: bool
    is_active: bool
    has_ipn_id: bool
    ipn_id: str | None
    ipn_notification_type: str | None
    ipn_last_error: str | None
    production_approval_granted: bool
    key_version: int
    reason: str


class PesapalCredentialRotateRequest(BaseModel):
    consumer_key: str = Field(min_length=4, max_length=256)
    consumer_secret: str = Field(min_length=4, max_length=256)
    validate_with_provider: bool = False


class PesapalVerificationJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    gateway_account_id: UUID
    payment_intent_id: UUID
    provider_code: str
    provider_checkout_id: str
    status: str
    attempts: int
    max_attempts: int
    next_attempt_at: datetime
    claimed_at: datetime | None = None
    claimed_by: str | None = None
    lease_expires_at: datetime | None = None
    last_error: str | None = None
    last_provider_status: str | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class PesapalVerificationJobCountsResponse(BaseModel):
    PENDING: int
    RUNNING: int
    COMPLETED: int
    FAILED: int
    DEAD_LETTER: int
    stale_running: int
    last_completed_at: datetime | None = None


class PesapalReconciliationCountsResponse(BaseModel):
    OPEN: int
    INVESTIGATING: int
    RESOLVED: int
    DISMISSED: int
    DISPUTED: int


class PesapalOperationsSummaryResponse(BaseModel):
    gateways: list[PesapalGatewayReadinessResponse]
    verification_jobs: PesapalVerificationJobCountsResponse
    reconciliations: PesapalReconciliationCountsResponse
    provider_reversals_count: int
    last_reversal_at: datetime | None = None
    production_approval_granted: bool
    verification_schedule_enabled: bool
