import ipaddress
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class RouterRegisterRequest(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    vendor: Literal["MIKROTIK"] = "MIKROTIK"
    site_id: UUID | None = None
    model: str | None = Field(default=None, max_length=120)
    management_host: str = Field(min_length=3, max_length=255)
    management_port: int = Field(default=8729, ge=1, le=65535)
    use_tls: bool = True
    identity_name: str | None = Field(default=None, max_length=128)
    nas_identifier: str = Field(min_length=3, max_length=128, pattern=r"^[a-zA-Z0-9._-]+$")
    nas_ip_address: str | None = None
    coa_port: int = Field(default=3799, ge=1, le=65535)
    api_username: str = Field(min_length=2, max_length=128)
    api_password: str = Field(min_length=8, max_length=256)
    radius_shared_secret: str = Field(min_length=12, max_length=256)

    @field_validator("nas_ip_address")
    @classmethod
    def validate_ip(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return str(ipaddress.ip_address(value.strip()))


class RouterCredentialMetadataResponse(BaseModel):
    """Redacted credential metadata — NEVER includes ciphertext, nonce, or plaintext secrets."""

    id: UUID
    credential_type: str
    username: str | None
    key_version: int
    is_active: bool
    rotated_at: datetime | None
    created_at: datetime


class RouterResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    site_id: UUID | None
    name: str
    vendor: str
    model: str | None
    routeros_version: str | None
    management_host: str
    management_port: int
    use_tls: bool
    identity_name: str | None
    nas_identifier: str
    nas_ip_address: str | None
    coa_port: int
    status: str
    last_seen_at: datetime | None
    last_health_check_at: datetime | None
    last_health_error: str | None
    created_at: datetime
    active_credentials: list[RouterCredentialMetadataResponse] = []


class RotateCredentialRequest(BaseModel):
    credential_type: Literal["ROUTER_API", "RADIUS_NAS_SECRET"]
    username: str | None = Field(default=None, min_length=2, max_length=128)
    new_secret: str = Field(min_length=8, max_length=256)


class RouterHealthMetricResponse(BaseModel):
    id: UUID
    router_id: UUID
    status: str
    latency_ms: int | None
    cpu_load_pct: int | None
    memory_used_pct: int | None
    uptime_seconds: int | None
    reported_identity: str | None
    reported_version: str | None
    error_message: str | None
    checked_at: datetime
