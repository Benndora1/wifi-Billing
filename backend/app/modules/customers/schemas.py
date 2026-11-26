from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field


class CustomerCreateRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=200)
    customer_code: str | None = Field(default=None, max_length=64)
    primary_phone_e164: str | None = Field(
        default=None,
        max_length=20,
        pattern=r"^\+[1-9]\d{6,14}$",
    )
    email: EmailStr | None = None
    customer_type: Literal["REGISTERED", "GUEST"] = "REGISTERED"
    notes: str | None = Field(default=None, max_length=2000)


class CustomerResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    customer_code: str | None
    full_name: str
    primary_phone_e164: str | None
    email: str | None
    customer_type: str
    status: str
    notes: str | None
    created_at: datetime


class CustomerContactCreateRequest(BaseModel):
    contact_type: Literal["PHONE", "EMAIL", "WHATSAPP", "OTHER"]
    value: str = Field(min_length=3, max_length=320)
    is_primary: bool = False


class CustomerContactResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    customer_id: UUID
    contact_type: str
    value: str
    is_primary: bool
    created_at: datetime


class NetworkAccountCreateRequest(BaseModel):
    account_type: Literal["HOTSPOT", "PPPOE"] = "HOTSPOT"
    username: str = Field(min_length=3, max_length=128, pattern=r"^[a-zA-Z0-9._@-]+$")
    site_id: UUID | None = None


class NetworkAccountResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    customer_id: UUID
    site_id: UUID | None
    account_type: str
    username: str
    status: str
    created_at: datetime
