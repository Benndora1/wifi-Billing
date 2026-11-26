from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator


class SaasPlanCreateRequest(BaseModel):
    code: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9_-]+$")
    name: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    monthly_price: Decimal = Field(ge=Decimal("0.00"), decimal_places=2)
    currency_code: str = Field(default="KES", min_length=3, max_length=3)
    max_routers: int = Field(default=5, ge=1)
    max_sites: int = Field(default=2, ge=1)
    max_active_subscribers: int = Field(default=500, ge=1)
    features_json: dict[str, Any] = Field(default_factory=dict)

    @field_validator("currency_code")
    @classmethod
    def upper_currency(cls, value: str) -> str:
        return value.strip().upper()


class SaasPlanResponse(BaseModel):
    id: UUID
    code: str
    name: str
    description: str | None
    monthly_price: Decimal
    currency_code: str
    max_routers: int
    max_sites: int
    max_active_subscribers: int
    features_json: dict[str, Any]
    is_active: bool


class TenantSettingsResponse(BaseModel):
    brand_name: str | None
    support_email: str | None
    support_phone_e164: str | None
    primary_color: str | None
    logo_url: str | None
    portal_welcome_message: str | None


class TenantSettingsUpdateRequest(BaseModel):
    brand_name: str | None = Field(default=None, max_length=200)
    support_email: EmailStr | None = None
    support_phone_e164: str | None = Field(default=None, max_length=20)
    primary_color: str | None = Field(default=None, max_length=32, pattern=r"^#[0-9A-Fa-f]{6}$")
    logo_url: str | None = Field(default=None, max_length=500)
    portal_welcome_message: str | None = Field(default=None, max_length=500)


class TenantSubscriptionResponse(BaseModel):
    id: UUID
    saas_plan_id: UUID
    plan_code: str
    plan_name: str
    status: str
    starts_at: datetime
    ends_at: datetime | None


class TenantSummaryResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    country_code: str
    currency_code: str
    timezone: str
    status: str
    created_at: datetime
    subscription: TenantSubscriptionResponse | None = None


class TenantWorkspaceResponse(BaseModel):
    tenant: TenantSummaryResponse
    settings: TenantSettingsResponse
    subscription: TenantSubscriptionResponse | None


class OnboardTenantRequest(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    slug: str = Field(min_length=2, max_length=100, pattern=r"^[a-z0-9-]+$")
    country_code: str = Field(default="KE", min_length=2, max_length=2)
    currency_code: str = Field(default="KES", min_length=3, max_length=3)
    timezone: str = Field(default="Africa/Nairobi", min_length=2, max_length=64)
    saas_plan_code: str = Field(min_length=2, max_length=64)
    subscription_status: Literal["TRIAL", "ACTIVE"] = "TRIAL"
    owner_email: EmailStr
    owner_full_name: str | None = Field(default=None, min_length=2, max_length=200)
    owner_password: str | None = Field(default=None, min_length=10, max_length=128)
    support_email: EmailStr | None = None
    support_phone_e164: str | None = Field(default=None, max_length=20)

    @field_validator("country_code", "currency_code")
    @classmethod
    def upper_iso(cls, value: str) -> str:
        return value.strip().upper()


class UpdateTenantStatusRequest(BaseModel):
    status: Literal["PENDING", "ACTIVE", "SUSPENDED", "CLOSED"]
    reason: str = Field(min_length=3, max_length=200)


class UpdateTenantSubscriptionRequest(BaseModel):
    saas_plan_code: str = Field(min_length=2, max_length=64)
    status: Literal["TRIAL", "ACTIVE", "PAST_DUE", "SUSPENDED", "CANCELLED"]
    reason: str = Field(min_length=3, max_length=200)
