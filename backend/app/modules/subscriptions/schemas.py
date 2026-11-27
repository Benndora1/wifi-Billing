from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SubscriptionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    customer_id: UUID
    network_account_id: UUID
    package_snapshot_id: UUID
    status: str
    validity_start_policy: str
    scheduled_start_at: datetime | None
    starts_at: datetime | None
    expires_at: datetime | None
    activation_deadline_at: datetime | None
    data_allowance_bytes: int | None
    data_used_bytes: int
    suspended_at: datetime | None
    expired_at: datetime | None
    revoked_at: datetime | None
    status_reason: str | None
    created_at: datetime


class ProvisioningJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    subscription_id: UUID
    network_session_id: UUID | None
    job_type: str
    status: str
    idempotency_key: str
    step_state_json: dict[str, Any]
    attempts: int
    max_attempts: int
    next_retry_at: datetime | None
    last_error: str | None
    result_json: dict[str, Any]
    created_at: datetime


class DisconnectAttemptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    provisioning_job_id: UUID | None
    subscription_id: UUID
    router_id: UUID
    acct_session_id: str
    framed_ip_address: str | None
    outcome: str
    latency_ms: int | None
    error_code: str | None
    created_at: datetime


class AccountingAnomalyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    router_id: UUID
    subscription_id: UUID | None
    network_session_id: UUID | None
    anomaly_type: str
    resolution_status: str
    details_json: dict[str, Any]
    resolution_notes: str | None
    resolved_by_user_id: UUID | None
    resolved_at: datetime | None
    created_at: datetime


class AnomalyResolveRequest(BaseModel):
    resolution_status: Literal["RESOLVED", "DISMISSED"] = "RESOLVED"
    resolution_notes: str = Field(min_length=3, max_length=1000)


class RefundAllocationItem(BaseModel):
    payment_allocation_id: UUID
    amount: Decimal = Field(gt=Decimal("0"))


class AllocatedRefundCreateRequest(BaseModel):
    refund_type: Literal["FULL_REFUND", "PARTIAL_REFUND", "PROVIDER_REVERSAL"]
    reason: str = Field(min_length=3, max_length=1000)
    provider_reference: str | None = Field(default=None, max_length=128)
    allocations: list[RefundAllocationItem] = Field(min_length=1)


class AllocatedRefundResponse(BaseModel):
    refund_id: UUID
    payment_id: UUID
    refund_type: str
    total_amount: Decimal
    currency_code: str
    status: str
    affected_subscription_ids: list[UUID]


class SubscriptionAccountingEventRequest(BaseModel):
    nas_ip_address: str = Field(min_length=3, max_length=64)
    nas_secret: str = Field(min_length=1, max_length=255)
    acct_status_type: Literal["Start", "Interim-Update", "Stop", "Accounting-On", "Accounting-Off"]
    username: str = Field(min_length=1, max_length=128)
    acct_session_id: str = Field(min_length=1, max_length=128)
    acct_unique_id: str | None = Field(default=None, max_length=128)
    calling_station_id: str | None = Field(default=None, max_length=64)
    framed_ip_address: str | None = Field(default=None, max_length=64)
    event_timestamp: int | None = Field(default=None, ge=0)
    acct_delay_time: int | None = Field(default=None, ge=0)
    acct_session_time: int | None = Field(default=None, ge=0)
    input_octets: int = Field(default=0, ge=0)
    output_octets: int = Field(default=0, ge=0)
    input_gigawords: int = Field(default=0, ge=0)
    output_gigawords: int = Field(default=0, ge=0)


class AccountingProcessResponse(BaseModel):
    processing_status: str
    tier: str
    confidence_level: str
    session_id: UUID | None = None
    subscription_id: UUID | None = None
    delta_bytes_applied: int = 0
    anomaly_type: str | None = None


class SuspendSubscriptionRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)
