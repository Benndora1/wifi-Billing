from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import get_session_factory
from app.db.tenant_context import VerifiedTenantContext
from app.modules.identity.models import AuthSession, TenantMembership, User
from app.modules.identity.security import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    TokenError,
    decode_access_token,
    verify_csrf_double_submit,
)
from app.modules.identity.service import (
    _internal_auth_system_tx,
    resolve_tenant_permissions,
)
from app.modules.tenants.models import Tenant, TenantSubscription

STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    user_id: UUID
    email: str
    full_name: str
    is_active: bool
    is_platform_admin: bool
    email_verified: bool
    session_id: UUID
    active_tenant_id: UUID | None
    auth_transport: Literal["cookie", "bearer"]


def get_db_session_factory() -> sessionmaker[Session]:
    return get_session_factory()


def verify_csrf_if_cookie_auth(
    request: Request,
    *,
    auth_transport: Literal["cookie", "bearer"],
) -> None:
    if auth_transport != "cookie":
        return
    if request.method.upper() not in STATE_CHANGING_METHODS:
        return

    cookie_csrf = request.cookies.get(CSRF_COOKIE_NAME)
    header_csrf = request.headers.get(CSRF_HEADER_NAME)
    if not verify_csrf_double_submit(cookie_csrf, header_csrf):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "CSRF_VALIDATION_FAILED", "message": "Invalid or missing CSRF token."},
        )


def get_current_principal(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> AuthenticatedPrincipal:
    auth_header = request.headers.get("Authorization")
    raw_token: str | None = None
    transport: Literal["cookie", "bearer"] = "cookie"

    if auth_header and auth_header.lower().startswith("bearer "):
        raw_token = auth_header[7:].strip()
        transport = "bearer"
    else:
        raw_token = request.cookies.get(ACCESS_COOKIE_NAME)
        transport = "cookie"

    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "UNAUTHENTICATED", "message": "Authentication required."},
        )

    verify_csrf_if_cookie_auth(request, auth_transport=transport)

    try:
        claims = decode_access_token(settings, raw_token)
    except TokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": str(exc)},
        ) from exc

    # Re-verify user and session revocation state in DB so revocations apply immediately.
    with _internal_auth_system_tx(session_factory) as session:
        user = session.scalar(select(User).where(User.id == claims.user_id))
        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "ACCOUNT_INACTIVE", "message": "Account is inactive."},
            )

        auth_session = session.scalar(
            select(AuthSession).where(
                AuthSession.id == claims.session_id,
                AuthSession.user_id == user.id,
                AuthSession.revoked_at.is_(None),
            )
        )
        if auth_session is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "SESSION_REVOKED", "message": "Session has been revoked."},
            )

        return AuthenticatedPrincipal(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            is_active=user.is_active,
            is_platform_admin=user.is_platform_admin,
            email_verified=user.email_verified_at is not None,
            session_id=auth_session.id,
            active_tenant_id=auth_session.active_tenant_id,
            auth_transport=transport,
        )


def require_verified_tenant_context(
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> VerifiedTenantContext:
    """Resolve and verify active tenant membership strictly from authenticated session state."""
    if principal.active_tenant_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "NO_ACTIVE_TENANT",
                "message": "No active tenant selected for this session.",
            },
        )

    with _internal_auth_system_tx(session_factory) as session:
        membership = session.scalar(
            select(TenantMembership)
            .join(Tenant, Tenant.id == TenantMembership.tenant_id)
            .where(
                TenantMembership.tenant_id == principal.active_tenant_id,
                TenantMembership.user_id == principal.user_id,
                TenantMembership.status == "ACTIVE",
                Tenant.status == "ACTIVE",
            )
        )
        if membership is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "TENANT_MEMBERSHIP_INACTIVE",
                    "message": "Active membership in the selected tenant is required.",
                },
            )

        # Enforce SaaS subscription status when a tenant has a subscription record.
        latest_sub = session.scalar(
            select(TenantSubscription)
            .where(TenantSubscription.tenant_id == membership.tenant_id)
            .order_by(TenantSubscription.created_at.desc())
            .limit(1)
        )
        if latest_sub is not None and latest_sub.status not in ("TRIAL", "ACTIVE"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "TENANT_SUBSCRIPTION_INACTIVE",
                    "message": (
                        f"Tenant SaaS subscription is currently {latest_sub.status}. "
                        "Access is restricted."
                    ),
                },
            )

        return VerifiedTenantContext(
            tenant_id=membership.tenant_id,
            user_id=principal.user_id,
            membership_id=membership.id,
        )


def require_tenant_permission(permission_code: str) -> Callable[..., VerifiedTenantContext]:
    """Dependency factory enforcing granular tenant-scoped RBAC permissions."""

    def _dependency(
        tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_verified_tenant_context)],
        session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    ) -> VerifiedTenantContext:
        permissions = resolve_tenant_permissions(session_factory, tenant_ctx)
        if permission_code not in permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": f"Missing required permission: {permission_code}",
                },
            )
        return tenant_ctx

    return _dependency


def require_platform_admin(
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
) -> AuthenticatedPrincipal:
    if not principal.is_platform_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "PLATFORM_ADMIN_REQUIRED",
                "message": "Platform administrator authorization is required.",
            },
        )
    return principal
