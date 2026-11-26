import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Response

from app.core.config import Settings

ACCESS_COOKIE_NAME = "wiflow_access_token"
REFRESH_COOKIE_NAME = "wiflow_refresh_token"
CSRF_COOKIE_NAME = "wiflow_csrf_token"
CSRF_HEADER_NAME = "X-CSRF-Token"

_PASSWORD_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
)


class TokenError(Exception):
    """Raised when an access or refresh token is invalid or expired."""


@dataclass(frozen=True, slots=True)
class AccessTokenClaims:
    user_id: UUID
    session_id: UUID
    jti: str
    tenant_id: UUID | None
    membership_id: UUID | None
    is_platform_admin: bool


def hash_password(password: str) -> str:
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bool(_PASSWORD_HASHER.verify(password_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    try:
        return bool(_PASSWORD_HASHER.check_needs_rehash(password_hash))
    except InvalidHashError:
        return True


def generate_opaque_token(num_bytes: int = 48) -> str:
    return secrets.token_urlsafe(num_bytes)


def hash_opaque_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_access_token(
    settings: Settings,
    *,
    user_id: UUID,
    session_id: UUID,
    tenant_id: UUID | None = None,
    membership_id: UUID | None = None,
    is_platform_admin: bool = False,
) -> str:
    now = datetime.now(UTC)
    expires = now + timedelta(minutes=settings.access_token_expire_minutes)
    payload: dict[str, object] = {
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "sub": str(user_id),
        "sid": str(session_id),
        "jti": str(uuid4()),
        "typ": "access",
        "adm": is_platform_admin,
        "iat": int(now.timestamp()),
        "exp": int(expires.timestamp()),
    }
    if tenant_id is not None:
        payload["tid"] = str(tenant_id)
    if membership_id is not None:
        payload["mid"] = str(membership_id)

    return jwt.encode(payload, settings.app_secret_key, algorithm="HS256")


def decode_access_token(settings: Settings, token: str) -> AccessTokenClaims:
    try:
        payload = jwt.decode(
            token,
            settings.app_secret_key,
            algorithms=["HS256"],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "sid", "jti", "exp", "iat", "typ"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenError("Invalid or expired access token.") from exc

    if payload.get("typ") != "access":
        raise TokenError("Unexpected token type.")

    try:
        user_id = UUID(str(payload["sub"]))
        session_id = UUID(str(payload["sid"]))
        tenant_id = UUID(str(payload["tid"])) if payload.get("tid") else None
        membership_id = UUID(str(payload["mid"])) if payload.get("mid") else None
    except ValueError as exc:
        raise TokenError("Malformed token claims.") from exc

    return AccessTokenClaims(
        user_id=user_id,
        session_id=session_id,
        jti=str(payload["jti"]),
        tenant_id=tenant_id,
        membership_id=membership_id,
        is_platform_admin=bool(payload.get("adm", False)),
    )


def set_auth_cookies(
    response: Response,
    settings: Settings,
    *,
    access_token: str,
    refresh_token: str | None = None,
    csrf_token: str | None = None,
) -> str:
    """Attach Secure HttpOnly access/refresh cookies and double-submit CSRF cookie."""
    secure = settings.cookie_secure or settings.is_production
    samesite = settings.cookie_samesite
    domain = settings.cookie_domain

    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_token,
        max_age=settings.access_token_expire_minutes * 60,
        httponly=True,
        secure=secure,
        samesite=samesite,
        path="/",
        domain=domain,
    )

    if refresh_token is not None:
        response.set_cookie(
            key=REFRESH_COOKIE_NAME,
            value=refresh_token,
            max_age=settings.refresh_token_expire_days * 86400,
            httponly=True,
            secure=secure,
            samesite=samesite,
            path=f"{settings.api_v1_prefix}/auth",
            domain=domain,
        )

    csrf_value = csrf_token or generate_opaque_token(32)
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_value,
        max_age=settings.refresh_token_expire_days * 86400,
        httponly=False,
        secure=secure,
        samesite=samesite,
        path="/",
        domain=domain,
    )
    return csrf_value


def clear_auth_cookies(response: Response, settings: Settings) -> None:
    domain = settings.cookie_domain
    response.delete_cookie(key=ACCESS_COOKIE_NAME, path="/", domain=domain)
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=f"{settings.api_v1_prefix}/auth",
        domain=domain,
    )
    response.delete_cookie(key=CSRF_COOKIE_NAME, path="/", domain=domain)


def verify_csrf_double_submit(cookie_token: str | None, header_token: str | None) -> bool:
    if not cookie_token or not header_token:
        return False
    return hmac.compare_digest(cookie_token, header_token)
