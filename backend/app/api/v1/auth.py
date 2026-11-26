import ipaddress
from functools import lru_cache
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.tenant_context import VerifiedTenantContext
from app.modules.identity.dependencies import (
    AuthenticatedPrincipal,
    get_current_principal,
    get_db_session_factory,
    require_platform_admin,
    require_tenant_permission,
    require_verified_tenant_context,
    verify_csrf_if_cookie_auth,
)
from app.modules.identity.schemas import (
    AcceptInvitationRequest,
    AuthStateResponse,
    BearerRefreshRequest,
    BearerTokenResponse,
    CreateInvitationRequest,
    InvitationResponse,
    LoginRequest,
    MembershipSummaryResponse,
    MessageResponse,
    PasswordResetConfirmRequest,
    PasswordResetRequest,
    PasswordResetRequestResponse,
    RegisterRequest,
    RegisterResponse,
    SessionSummaryResponse,
    SwitchTenantRequest,
    UserProfileResponse,
    VerifyEmailRequest,
)
from app.modules.identity.security import (
    CSRF_COOKIE_NAME,
    REFRESH_COOKIE_NAME,
    clear_auth_cookies,
    set_auth_cookies,
)
from app.modules.identity.service import (
    AuthError,
    accept_tenant_invitation,
    authenticate_user,
    confirm_password_reset,
    create_tenant_invitation,
    list_active_sessions,
    list_user_memberships,
    register_user,
    request_password_reset,
    resolve_tenant_permissions,
    revoke_all_user_sessions,
    revoke_session,
    rotate_refresh_token,
    switch_active_tenant,
    verify_email,
)
from app.modules.identity.throttling import LoginThrottler

router = APIRouter(prefix="/auth", tags=["auth"])
rbac_router = APIRouter(prefix="/rbac", tags=["rbac"])
platform_router = APIRouter(prefix="/platform", tags=["platform"])


@lru_cache
def _get_default_throttler() -> LoginThrottler:
    return LoginThrottler(get_settings())


def get_login_throttler() -> LoginThrottler:
    return _get_default_throttler()


def _client_ip(request: Request) -> str | None:
    raw = request.client.host if request.client else None
    if not raw:
        return None
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return None


def _throttle_ip_key(request: Request) -> str:
    return _client_ip(request) or (request.client.host if request.client else "unknown")


def _request_id(request: Request) -> str | None:
    return request.headers.get("X-Request-ID")


def _raise_http(exc: AuthError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    ) from exc


def _build_auth_state(
    session_factory: sessionmaker[Session],
    *,
    user_id: UUID,
    email: str,
    full_name: str,
    is_active: bool,
    is_platform_admin: bool,
    email_verified: bool,
    session_id: UUID,
    active_tenant_id: UUID | None,
) -> AuthStateResponse:
    memberships = list_user_memberships(session_factory, user_id=user_id)
    active_membership = next(
        (m for m in memberships if m.tenant_id == active_tenant_id),
        None,
    )
    permissions: list[str] = []
    if active_membership is not None:
        permissions = resolve_tenant_permissions(
            session_factory,
            VerifiedTenantContext(
                tenant_id=active_membership.tenant_id,
                user_id=user_id,
                membership_id=active_membership.membership_id,
            ),
        )

    return AuthStateResponse(
        user=UserProfileResponse(
            id=user_id,
            email=email,
            full_name=full_name,
            is_active=is_active,
            is_platform_admin=is_platform_admin,
            email_verified=email_verified,
        ),
        session_id=session_id,
        active_tenant_id=active_membership.tenant_id if active_membership else None,
        active_membership_id=active_membership.membership_id if active_membership else None,
        permissions=permissions,
        memberships=[
            MembershipSummaryResponse(
                membership_id=m.membership_id,
                tenant_id=m.tenant_id,
                tenant_name=m.tenant_name,
                tenant_slug=m.tenant_slug,
                status=m.status,
                roles=m.roles,
            )
            for m in memberships
        ],
    )


@router.post("/register", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED)
def register(
    payload: RegisterRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> RegisterResponse:
    try:
        user, raw_token = register_user(
            session_factory,
            settings,
            email=str(payload.email),
            full_name=payload.full_name,
            password=payload.password,
            phone_e164=payload.phone_e164,
            request_id=_request_id(request),
            ip_address=_client_ip(request),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    expose_token = settings.auth_expose_dev_tokens and not settings.is_production
    return RegisterResponse(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        email_verified=user.email_verified_at is not None,
        message="Account created. Please verify your email address.",
        dev_verification_token=raw_token if expose_token else None,
    )


@router.post("/verify-email", response_model=MessageResponse)
def verify_email_endpoint(
    payload: VerifyEmailRequest,
    request: Request,
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> MessageResponse:
    try:
        verify_email(
            session_factory,
            raw_token=payload.token,
            request_id=_request_id(request),
            ip_address=_client_ip(request),
        )
    except AuthError as exc:
        _raise_http(exc)
    return MessageResponse(message="Email address verified successfully.")


@router.post("/login", response_model=AuthStateResponse)
def login_cookie(
    payload: LoginRequest,
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    throttler: Annotated[LoginThrottler, Depends(get_login_throttler)],
) -> AuthStateResponse:
    """Browser login: sets Secure HttpOnly access/refresh cookies + CSRF cookie.

    Never returns raw access or refresh tokens in the JSON response body.
    """
    client_ip = _client_ip(request)
    if throttler.is_throttled(client_ip=_throttle_ip_key(request), email=str(payload.email)):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "LOGIN_THROTTLED",
                "message": "Too many login attempts. Please try again later.",
            },
        )

    try:
        result = authenticate_user(
            session_factory,
            settings,
            email=str(payload.email),
            password=payload.password,
            ip_address=client_ip,
            user_agent=request.headers.get("User-Agent"),
            request_id=_request_id(request),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    throttler.reset_for_email(str(payload.email))
    set_auth_cookies(
        response,
        settings,
        access_token=result.access_token,
        refresh_token=result.refresh_token,
    )
    return _build_auth_state(
        session_factory,
        user_id=result.user.id,
        email=result.user.email,
        full_name=result.user.full_name,
        is_active=result.user.is_active,
        is_platform_admin=result.user.is_platform_admin,
        email_verified=result.user.email_verified_at is not None,
        session_id=result.session_id,
        active_tenant_id=result.active_tenant_id,
    )


@router.post("/token", response_model=BearerTokenResponse)
def login_bearer(
    payload: LoginRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    throttler: Annotated[LoginThrottler, Depends(get_login_throttler)],
) -> BearerTokenResponse:
    """External API client login: returns short-lived Bearer access + rotating refresh token."""
    client_ip = _client_ip(request)
    if throttler.is_throttled(client_ip=_throttle_ip_key(request), email=str(payload.email)):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "LOGIN_THROTTLED",
                "message": "Too many login attempts. Please try again later.",
            },
        )

    try:
        result = authenticate_user(
            session_factory,
            settings,
            email=str(payload.email),
            password=payload.password,
            ip_address=client_ip,
            user_agent=request.headers.get("User-Agent"),
            request_id=_request_id(request),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    throttler.reset_for_email(str(payload.email))
    return BearerTokenResponse(
        access_token=result.access_token,
        refresh_token=result.refresh_token,
        expires_in=settings.access_token_expire_minutes * 60,
        user=UserProfileResponse(
            id=result.user.id,
            email=result.user.email,
            full_name=result.user.full_name,
            is_active=result.user.is_active,
            is_platform_admin=result.user.is_platform_admin,
            email_verified=result.user.email_verified_at is not None,
        ),
        session_id=result.session_id,
        active_tenant_id=result.active_tenant_id,
    )


@router.post("/refresh", response_model=AuthStateResponse)
def refresh_cookie(
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> AuthStateResponse:
    """Atomically rotate HttpOnly refresh cookie; revokes session family on replay."""
    verify_csrf_if_cookie_auth(request, auth_transport="cookie")
    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw_refresh:
        clear_auth_cookies(response, settings)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "MISSING_REFRESH_TOKEN", "message": "Refresh token is required."},
        )

    try:
        result = rotate_refresh_token(
            session_factory,
            settings,
            raw_refresh_token=raw_refresh,
            ip_address=_client_ip(request),
            request_id=_request_id(request),
        )
    except AuthError as exc:
        clear_auth_cookies(response, settings)
        _raise_http(exc)
        raise  # pragma: no cover

    set_auth_cookies(
        response,
        settings,
        access_token=result.access_token,
        refresh_token=result.refresh_token,
        csrf_token=request.cookies.get(CSRF_COOKIE_NAME),
    )
    return _build_auth_state(
        session_factory,
        user_id=result.user.id,
        email=result.user.email,
        full_name=result.user.full_name,
        is_active=result.user.is_active,
        is_platform_admin=result.user.is_platform_admin,
        email_verified=result.user.email_verified_at is not None,
        session_id=result.session_id,
        active_tenant_id=result.active_tenant_id,
    )


@router.post("/token/refresh", response_model=BearerTokenResponse)
def refresh_bearer(
    payload: BearerRefreshRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> BearerTokenResponse:
    """External API client atomic refresh-token rotation with replay detection."""
    if not payload.refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "MISSING_REFRESH_TOKEN", "message": "Refresh token is required."},
        )

    try:
        result = rotate_refresh_token(
            session_factory,
            settings,
            raw_refresh_token=payload.refresh_token,
            ip_address=_client_ip(request),
            request_id=_request_id(request),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    return BearerTokenResponse(
        access_token=result.access_token,
        refresh_token=result.refresh_token,
        expires_in=settings.access_token_expire_minutes * 60,
        user=UserProfileResponse(
            id=result.user.id,
            email=result.user.email,
            full_name=result.user.full_name,
            is_active=result.user.is_active,
            is_platform_admin=result.user.is_platform_admin,
            email_verified=result.user.email_verified_at is not None,
        ),
        session_id=result.session_id,
        active_tenant_id=result.active_tenant_id,
    )


@router.post("/logout", response_model=MessageResponse)
def logout(
    request: Request,
    response: Response,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> MessageResponse:
    revoke_session(
        session_factory,
        user_id=principal.user_id,
        session_id=principal.session_id,
        reason="user_logout",
        request_id=_request_id(request),
        ip_address=_client_ip(request),
    )
    clear_auth_cookies(response, settings)
    return MessageResponse(message="Logged out successfully.")


@router.get("/me", response_model=AuthStateResponse)
def me(
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> AuthStateResponse:
    return _build_auth_state(
        session_factory,
        user_id=principal.user_id,
        email=principal.email,
        full_name=principal.full_name,
        is_active=principal.is_active,
        is_platform_admin=principal.is_platform_admin,
        email_verified=principal.email_verified,
        session_id=principal.session_id,
        active_tenant_id=principal.active_tenant_id,
    )


@router.get("/memberships", response_model=list[MembershipSummaryResponse])
def get_memberships(
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[MembershipSummaryResponse]:
    memberships = list_user_memberships(session_factory, user_id=principal.user_id)
    return [
        MembershipSummaryResponse(
            membership_id=m.membership_id,
            tenant_id=m.tenant_id,
            tenant_name=m.tenant_name,
            tenant_slug=m.tenant_slug,
            status=m.status,
            roles=m.roles,
        )
        for m in memberships
    ]


@router.post("/switch-tenant", response_model=AuthStateResponse)
def switch_tenant(
    payload: SwitchTenantRequest,
    request: Request,
    response: Response,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> AuthStateResponse:
    try:
        new_access_token, verified_ctx = switch_active_tenant(
            session_factory,
            settings,
            user_id=principal.user_id,
            session_id=principal.session_id,
            target_tenant_id=payload.tenant_id,
            request_id=_request_id(request),
            ip_address=_client_ip(request),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    if principal.auth_transport == "cookie":
        set_auth_cookies(
            response,
            settings,
            access_token=new_access_token,
            csrf_token=request.cookies.get(CSRF_COOKIE_NAME),
        )

    return _build_auth_state(
        session_factory,
        user_id=principal.user_id,
        email=principal.email,
        full_name=principal.full_name,
        is_active=principal.is_active,
        is_platform_admin=principal.is_platform_admin,
        email_verified=principal.email_verified,
        session_id=principal.session_id,
        active_tenant_id=verified_ctx.tenant_id,
    )


@router.get("/sessions", response_model=list[SessionSummaryResponse])
def get_sessions(
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[SessionSummaryResponse]:
    sessions = list_active_sessions(session_factory, user_id=principal.user_id)
    return [
        SessionSummaryResponse(
            id=s.id,
            active_tenant_id=s.active_tenant_id,
            ip_address=str(s.ip_address) if s.ip_address else None,
            user_agent=s.user_agent,
            last_seen_at=s.last_seen_at,
            created_at=s.created_at,
            is_current=s.id == principal.session_id,
        )
        for s in sessions
    ]


@router.delete("/sessions/{session_id}", response_model=MessageResponse)
def revoke_session_endpoint(
    session_id: UUID,
    request: Request,
    response: Response,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> MessageResponse:
    revoked = revoke_session(
        session_factory,
        user_id=principal.user_id,
        session_id=session_id,
        reason="user_revoked_session",
        request_id=_request_id(request),
        ip_address=_client_ip(request),
    )
    if not revoked:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "SESSION_NOT_FOUND", "message": "Session not found."},
        )
    if session_id == principal.session_id and principal.auth_transport == "cookie":
        clear_auth_cookies(response, settings)
    return MessageResponse(message="Session revoked.")


@router.post("/sessions/revoke-all", response_model=MessageResponse)
def revoke_all_sessions_endpoint(
    request: Request,
    response: Response,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> MessageResponse:
    count = revoke_all_user_sessions(
        session_factory,
        user_id=principal.user_id,
        reason="user_revoked_all_sessions",
        request_id=_request_id(request),
        ip_address=_client_ip(request),
    )
    if principal.auth_transport == "cookie":
        clear_auth_cookies(response, settings)
    return MessageResponse(message=f"Revoked {count} active session(s).")


@router.post("/password-reset/request", response_model=PasswordResetRequestResponse)
def password_reset_request_endpoint(
    payload: PasswordResetRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> PasswordResetRequestResponse:
    raw_token = request_password_reset(
        session_factory,
        settings,
        email=str(payload.email),
        request_id=_request_id(request),
        ip_address=_client_ip(request),
    )
    expose_token = settings.auth_expose_dev_tokens and not settings.is_production
    return PasswordResetRequestResponse(
        message="If an account with that email exists, password reset instructions have been sent.",
        dev_reset_token=raw_token if expose_token else None,
    )


@router.post("/password-reset/confirm", response_model=MessageResponse)
def password_reset_confirm_endpoint(
    payload: PasswordResetConfirmRequest,
    request: Request,
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> MessageResponse:
    try:
        confirm_password_reset(
            session_factory,
            raw_token=payload.token,
            new_password=payload.new_password,
            request_id=_request_id(request),
            ip_address=_client_ip(request),
        )
    except AuthError as exc:
        _raise_http(exc)
    return MessageResponse(
        message="Password updated successfully. All previous sessions have been revoked."
    )


@router.post(
    "/invitations",
    response_model=InvitationResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_invitation_endpoint(
    payload: CreateInvitationRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("members.invite")),
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> InvitationResponse:
    try:
        invitation, raw_token = create_tenant_invitation(
            session_factory,
            settings,
            context=tenant_ctx,
            email=str(payload.email),
            role_code=payload.role_code,
            request_id=_request_id(request),
            ip_address=_client_ip(request),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    expose_token = settings.auth_expose_dev_tokens and not settings.is_production
    return InvitationResponse(
        id=invitation.id,
        tenant_id=invitation.tenant_id,
        email=invitation.email,
        role_id=invitation.role_id,
        status=invitation.status,
        expires_at=invitation.expires_at,
        dev_invitation_token=raw_token if expose_token else None,
    )


@router.post("/invitations/accept", response_model=MessageResponse)
def accept_invitation_endpoint(
    payload: AcceptInvitationRequest,
    request: Request,
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> MessageResponse:
    try:
        accept_tenant_invitation(
            session_factory,
            raw_token=payload.token,
            full_name=payload.full_name,
            password=payload.password,
            request_id=_request_id(request),
            ip_address=_client_ip(request),
        )
    except AuthError as exc:
        _raise_http(exc)
    return MessageResponse(message="Invitation accepted. You may now sign in.")


@rbac_router.get("/me/permissions")
def my_tenant_permissions(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_verified_tenant_context)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> dict[str, object]:
    return {
        "tenant_id": str(tenant_ctx.tenant_id),
        "membership_id": str(tenant_ctx.membership_id),
        "permissions": resolve_tenant_permissions(session_factory, tenant_ctx),
    }


@platform_router.get("/status")
def platform_admin_status(
    principal: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
) -> dict[str, object]:
    return {
        "status": "ok",
        "actor_user_id": str(principal.user_id),
        "is_platform_admin": True,
    }
