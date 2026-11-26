from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator


class BandwidthProfileCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    code: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    download_kbps: int = Field(gt=0)
    upload_kbps: int = Field(gt=0)
    burst_download_kbps: int | None = Field(default=None, gt=0)
    burst_upload_kbps: int | None = Field(default=None, gt=0)
    priority: int = Field(default=8, ge=1, le=8)

    @model_validator(mode="after")
    def validate_burst(self) -> "BandwidthProfileCreateRequest":
        if self.burst_download_kbps is not None and self.burst_download_kbps < self.download_kbps:
            raise ValueError("burst_download_kbps must be >= download_kbps.")
        if self.burst_upload_kbps is not None and self.burst_upload_kbps < self.upload_kbps:
            raise ValueError("burst_upload_kbps must be >= upload_kbps.")
        return self


class BandwidthProfileUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    download_kbps: int | None = Field(default=None, gt=0)
    upload_kbps: int | None = Field(default=None, gt=0)
    burst_download_kbps: int | None = Field(default=None, gt=0)
    burst_upload_kbps: int | None = Field(default=None, gt=0)
    priority: int | None = Field(default=None, ge=1, le=8)
    status: Literal["ACTIVE", "ARCHIVED"] | None = None


class BandwidthProfileResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    name: str
    code: str
    download_kbps: int
    upload_kbps: int
    burst_download_kbps: int | None
    burst_upload_kbps: int | None
    priority: int
    status: str
    created_at: datetime


class InternetPackageCreateRequest(BaseModel):
    bandwidth_profile_id: UUID
    name: str = Field(min_length=2, max_length=200)
    code: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    description: str | None = Field(default=None, max_length=2000)
    package_type: Literal["TIME_BASED", "DATA_BASED", "RECURRING", "UNLIMITED"]
    price: Decimal = Field(ge=Decimal("0.00"), decimal_places=2)
    currency_code: str = Field(default="KES", min_length=3, max_length=3)
    validity_minutes: int | None = Field(default=None, gt=0)
    validity_start_policy: Literal[
        "PAYMENT_CONFIRMATION",
        "FIRST_AUTHENTICATION",
        "SCHEDULED_START",
    ] = "PAYMENT_CONFIRMATION"
    data_allowance_mb: int | None = Field(default=None, gt=0)
    is_unlimited: bool = False
    fair_usage_policy: str | None = Field(default=None, max_length=2000)
    concurrent_session_limit: int = Field(default=1, ge=1, le=100)
    renewal_policy: Literal["MANUAL", "AUTO_RENEW", "NON_RENEWABLE"] = "MANUAL"
    status: Literal["DRAFT", "ACTIVE", "ARCHIVED"] = "ACTIVE"

    @field_validator("currency_code")
    @classmethod
    def upper_currency(cls, value: str) -> str:
        return value.strip().upper()

    @model_validator(mode="after")
    def validate_business_rules(self) -> "InternetPackageCreateRequest":
        if self.package_type in ("TIME_BASED", "RECURRING") and self.validity_minutes is None:
            raise ValueError(f"{self.package_type} packages require validity_minutes.")
        if self.package_type == "DATA_BASED":
            if self.data_allowance_mb is None:
                raise ValueError("DATA_BASED packages require data_allowance_mb.")
            if self.is_unlimited:
                raise ValueError("DATA_BASED packages cannot set is_unlimited=true.")
        if self.package_type == "UNLIMITED" and not self.is_unlimited:
            raise ValueError("UNLIMITED packages must set is_unlimited=true.")
        if self.is_unlimited:
            if self.data_allowance_mb is not None:
                raise ValueError("Unlimited packages must not set data_allowance_mb.")
            if not self.fair_usage_policy or not self.fair_usage_policy.strip():
                raise ValueError(
                    "Unlimited packages require an explicit fair_usage_policy."
                )
        return self


class InternetPackageUpdateRequest(BaseModel):
    bandwidth_profile_id: UUID | None = None
    name: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    price: Decimal | None = Field(default=None, ge=Decimal("0.00"), decimal_places=2)
    validity_minutes: int | None = Field(default=None, gt=0)
    validity_start_policy: Literal[
        "PAYMENT_CONFIRMATION",
        "FIRST_AUTHENTICATION",
        "SCHEDULED_START",
    ] | None = None
    data_allowance_mb: int | None = Field(default=None, gt=0)
    fair_usage_policy: str | None = Field(default=None, max_length=2000)
    concurrent_session_limit: int | None = Field(default=None, ge=1, le=100)
    renewal_policy: Literal["MANUAL", "AUTO_RENEW", "NON_RENEWABLE"] | None = None
    status: Literal["DRAFT", "ACTIVE", "ARCHIVED"] | None = None


class InternetPackageResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    bandwidth_profile_id: UUID
    name: str
    code: str
    description: str | None
    package_type: str
    price: Decimal
    currency_code: str
    validity_minutes: int | None
    validity_start_policy: str
    data_allowance_mb: int | None
    is_unlimited: bool
    fair_usage_policy: str | None
    concurrent_session_limit: int
    renewal_policy: str
    version: int
    status: str
    created_at: datetime
    updated_at: datetime


class PackageSnapshotResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    internet_package_id: UUID
    package_version: int
    package_name: str
    package_code: str
    package_type: str
    price: Decimal
    currency_code: str
    validity_minutes: int | None
    validity_start_policy: str
    data_allowance_mb: int | None
    is_unlimited: bool
    fair_usage_policy: str | None
    concurrent_session_limit: int
    renewal_policy: str
    bandwidth_profile_id: UUID
    bandwidth_profile_code: str
    download_kbps: int
    upload_kbps: int
    burst_download_kbps: int | None
    burst_upload_kbps: int | None
    snapshot_json: dict[str, Any]
    created_at: datetime
