from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator


def _validate_strong_password(password: str) -> str:
    if len(password) < 10:
        raise ValueError("Password must be at least 10 characters long.")
    if not any(ch.islower() for ch in password):
        raise ValueError("Password must include at least one lowercase letter.")
    if not any(ch.isupper() for ch in password):
        raise ValueError("Password must include at least one uppercase letter.")
    if not any(ch.isdigit() for ch in password):
        raise ValueError("Password must include at least one digit.")
    return password


class RegisterRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=200)
    password: str = Field(min_length=10, max_length=128)
    phone_e164: str | None = Field(default=None, max_length=20)

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str) -> str:
        return _validate_strong_password(value)


class RegisterResponse(BaseModel):
    user_id: UUID
    email: EmailStr
    full_name: str
    email_verified: bool
    message: str
    dev_verification_token: str | None = None


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=16, max_length=256)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserProfileResponse(BaseModel):
    id: UUID
    email: EmailStr
    full_name: str
    is_active: bool
    is_platform_admin: bool
    email_verified: bool


class MembershipSummaryResponse(BaseModel):
    membership_id: UUID
    tenant_id: UUID
    tenant_name: str
    tenant_slug: str
    status: str
    roles: list[str]


class AuthStateResponse(BaseModel):
    user: UserProfileResponse
    session_id: UUID
    active_tenant_id: UUID | None
    active_membership_id: UUID | None
    permissions: list[str]
    memberships: list[MembershipSummaryResponse]


class BearerTokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserProfileResponse
    session_id: UUID
    active_tenant_id: UUID | None


class BearerRefreshRequest(BaseModel):
    refresh_token: str | None = Field(default=None, min_length=16, max_length=256)


class SwitchTenantRequest(BaseModel):
    tenant_id: UUID


class SessionSummaryResponse(BaseModel):
    id: UUID
    active_tenant_id: UUID | None
    ip_address: str | None
    user_agent: str | None
    last_seen_at: datetime
    created_at: datetime
    is_current: bool


class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetRequestResponse(BaseModel):
    message: str
    dev_reset_token: str | None = None


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(min_length=16, max_length=256)
    new_password: str = Field(min_length=10, max_length=128)

    @field_validator("new_password")
    @classmethod
    def check_password(cls, value: str) -> str:
        return _validate_strong_password(value)


class CreateInvitationRequest(BaseModel):
    email: EmailStr
    role_code: str = Field(min_length=2, max_length=64)


class InvitationResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    email: EmailStr
    role_id: UUID
    status: str
    expires_at: datetime
    dev_invitation_token: str | None = None


class AcceptInvitationRequest(BaseModel):
    token: str = Field(min_length=16, max_length=256)
    full_name: str | None = Field(default=None, min_length=2, max_length=200)
    password: str | None = Field(default=None, min_length=10, max_length=128)

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str | None) -> str | None:
        if value is not None:
            return _validate_strong_password(value)
        return value


class MessageResponse(BaseModel):
    message: str
