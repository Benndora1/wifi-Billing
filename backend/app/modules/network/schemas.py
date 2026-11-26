from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class NetworkSiteCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    code: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    location_description: str | None = Field(default=None, max_length=500)
    timezone: str | None = Field(default=None, max_length=64)


class NetworkSiteResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    name: str
    code: str
    location_description: str | None
    timezone: str | None
    status: Literal["ACTIVE", "INACTIVE", "MAINTENANCE"]
    created_at: datetime
