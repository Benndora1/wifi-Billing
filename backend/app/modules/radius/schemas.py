from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class RadiusNasSyncResponse(BaseModel):
    nas_id: int
    router_id: UUID
    tenant_id: UUID
    nasname: str
    shortname: str
    description: str | None


class RadiusAccountSyncRequest(BaseModel):
    network_password: str = Field(min_length=6, max_length=128)
    password_attribute: Literal["Cleartext-Password", "NT-Password"] = "Cleartext-Password"
    bandwidth_profile_id: UUID | None = None
    session_timeout_seconds: int | None = Field(default=None, gt=0)
    idle_timeout_seconds: int | None = Field(default=None, gt=0)
    simultaneous_use: int = Field(default=1, ge=1, le=100)
    expires_at: datetime | None = None
    framed_ip_address: str | None = None


class RadiusAccountSyncResponse(BaseModel):
    network_account_id: UUID
    username: str
    authorized: bool
    rate_limit: str | None
    check_attributes_count: int
    reply_attributes_count: int


class NetworkSessionResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    router_id: UUID
    network_account_id: UUID | None
    acct_unique_id: str
    acct_session_id: str
    username: str
    nas_ip_address: str
    framed_ip_address: str | None
    mac_address: str | None
    status: str
    started_at: datetime | None
    last_interim_at: datetime | None
    stopped_at: datetime | None
    session_duration_seconds: int
    input_octets: int
    output_octets: int
    termination_cause: str | None


class UsageAggregateResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    network_account_id: UUID
    period_date: date
    total_input_octets: int
    total_output_octets: int
    total_session_seconds: int
    session_count: int
