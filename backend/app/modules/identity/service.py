import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.tenant_context import (
    PLATFORM_ADMIN_SETTING_KEY,
    TENANT_SETTING_KEY,
    VerifiedTenantContext,
    tenant_scoped_transaction,
)
from app.modules.audit.models import AuditLog
from app.modules.identity.models import (
    AuthActionToken,
    AuthSession,
    Permission,
    RefreshToken,
    Role,
    RolePermission,
    TenantInvitation,
    TenantMembership,
    User,
    UserRole,
)
from app.modules.identity.security import (
    create_access_token,
    generate_opaque_token,
    hash_opaque_token,
    hash_password,
    password_needs_rehash,
    verify_password,
)
from app.modules.tenants.models import Tenant

logger = logging.getLogger(__name__)


class AuthError(Exception):
    """Base authentication/authorization domain error."""

    def __init__(self, message: str, status_code: int = 400, code: str = "AUTH_ERROR") -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


class AuthenticationFailedError(AuthError):
    def __init__(self, message: str = "Invalid credentials.") -> None:
        super().__init__(message, status_code=401, code="AUTHENTICATION_FAILED")


class AccountLockedError(AuthError):
    def __init__(self, message: str = "Too many failed attempts. Please try again later.") -> None:
        super().__init__(message, status_code=429, code="ACCOUNT_LOCKED")


class TokenReuseDetectedError(AuthError):
    def __init__(
        self,
        message: str = "Refresh token reuse detected. Session has been revoked.",
    ) -> None:
        super().__init__(message, status_code=401, code="REFRESH_TOKEN_REUSE_DETECTED")


class ForbiddenError(AuthError):
    def __init__(self, message: str = "You do not have permission to perform this action.") -> None:
        super().__init__(message, status_code=403, code="FORBIDDEN")


class ConflictError(AuthError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=409, code="CONFLICT")


@dataclass(frozen=True, slots=True)
class LoginResult:
    user: User
    session_id: UUID
    access_token: str
    refresh_token: str
    active_tenant_id: UUID | None
    active_membership_id: UUID | None


@dataclass(frozen=True, slots=True)
class MembershipInfo:
    membership_id: UUID
    tenant_id: UUID
    tenant_name: str
    tenant_slug: str
    status: str
    roles: list[str]


@contextmanager
def _internal_auth_system_tx(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """Narrow transaction-local system context strictly for internal auth lookups.

    Used only inside `identity.service` for cross-tenant membership discovery,
    pre-tenant invitation token lookup, and global auth audit events where no
    single tenant context exists yet. Never exposed outside this module.
    """
    with session_factory() as session, session.begin():
        session.execute(
            text("SELECT set_config(:key, '', true)"),
            {"key": TENANT_SETTING_KEY},
        )
        session.execute(
            text("SELECT set_config(:key, 'true', true)"),
            {"key": PLATFORM_ADMIN_SETTING_KEY},
        )
        yield session


def _record_global_audit(
    session: Session,
    *,
    action: str,
    resource_type: str,
    actor_user_id: UUID | None = None,
    tenant_id: UUID | None = None,
    resource_id: str | None = None,
    request_id: str | None = None,
    ip_address: str | None = None,
    metadata: dict[str, object] | None = None,
) -> None:
    session.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            request_id=request_id,
            ip_address=ip_address,
            metadata_json=metadata or {},
        )
    )


def register_user(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    email: str,
    full_name: str,
    password: str,
    phone_e164: str | None = None,
    request_id: str | None = None,
    ip_address: str | None = None,
) -> tuple[User, str]:
    normalized_email = email.strip().lower()
    raw_verify_token = generate_opaque_token(32)
    token_hash = hash_opaque_token(raw_verify_token)
    expires_at = datetime.now(UTC) + timedelta(hours=settings.email_verify_token_expire_hours)

    with _internal_auth_system_tx(session_factory) as session:
        existing = session.scalar(select(User).where(User.email == normalized_email))
        if existing is not None:
            raise ConflictError("An account with this email already exists.")

        user = User(
            email=normalized_email,
            full_name=full_name.strip(),
            phone_e164=phone_e164.strip() if phone_e164 else None,
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=False,
        )
        session.add(user)
        session.flush()

        session.add(
            AuthActionToken(
                user_id=user.id,
                purpose="EMAIL_VERIFY",
                token_hash=token_hash,
                expires_at=expires_at,
            )
        )
        _record_global_audit(
            session,
            action="auth.user_registered",
            resource_type="user",
            actor_user_id=user.id,
            resource_id=str(user.id),
            request_id=request_id,
            ip_address=ip_address,
        )
        return user, raw_verify_token


def verify_email(
    session_factory: sessionmaker[Session],
    *,
    raw_token: str,
    request_id: str | None = None,
    ip_address: str | None = None,
) -> User:
    token_hash = hash_opaque_token(raw_token)
    now = datetime.now(UTC)

    with _internal_auth_system_tx(session_factory) as session:
        action_token = session.scalar(
            select(AuthActionToken)
            .where(
                AuthActionToken.token_hash == token_hash,
                AuthActionToken.purpose == "EMAIL_VERIFY",
            )
            .with_for_update()
        )
        if action_token is None or action_token.used_at is not None:
            raise AuthError("Invalid or already used verification token.", status_code=400)
        if action_token.expires_at <= now:
            raise AuthError("Verification token has expired.", status_code=400)

        user = session.scalar(select(User).where(User.id == action_token.user_id))
        if user is None:
            raise AuthError("User not found.", status_code=404)

        action_token.used_at = now
        user.email_verified_at = now
        _record_global_audit(
            session,
            action="auth.email_verified",
            resource_type="user",
            actor_user_id=user.id,
            resource_id=str(user.id),
            request_id=request_id,
            ip_address=ip_address,
        )
        return user


def _find_active_memberships_in_tx(session: Session, user_id: UUID) -> list[MembershipInfo]:
    rows = session.execute(
        select(TenantMembership, Tenant)
        .join(Tenant, Tenant.id == TenantMembership.tenant_id)
        .where(
            TenantMembership.user_id == user_id,
            TenantMembership.status == "ACTIVE",
            Tenant.status == "ACTIVE",
        )
        .order_by(Tenant.name.asc())
    ).all()

    results: list[MembershipInfo] = []
    for membership, tenant in rows:
        role_codes = list(
            session.scalars(
                select(Role.code)
                .join(UserRole, UserRole.role_id == Role.id)
                .where(
                    UserRole.tenant_id == tenant.id,
                    UserRole.membership_id == membership.id,
                )
            ).all()
        )
        results.append(
            MembershipInfo(
                membership_id=membership.id,
                tenant_id=tenant.id,
                tenant_name=tenant.name,
                tenant_slug=tenant.slug,
                status=membership.status,
                roles=sorted(set(role_codes)),
            )
        )
    return results


def list_user_memberships(
    session_factory: sessionmaker[Session],
    *,
    user_id: UUID,
) -> list[MembershipInfo]:
    with _internal_auth_system_tx(session_factory) as session:
        return _find_active_memberships_in_tx(session, user_id)


def authenticate_user(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    email: str,
    password: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
    request_id: str | None = None,
) -> LoginResult:
    normalized_email = email.strip().lower()
    now = datetime.now(UTC)

    with _internal_auth_system_tx(session_factory) as session:
        user = session.scalar(
            select(User).where(User.email == normalized_email).with_for_update()
        )
        if user is None:
            raise AuthenticationFailedError()

        if user.locked_until is not None and user.locked_until > now:
            raise AccountLockedError()

        if not user.is_active:
            raise AuthenticationFailedError("Account is disabled.")

        if not verify_password(password, user.password_hash):
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= settings.login_max_attempts_per_window:
                user.locked_until = now + timedelta(minutes=settings.account_lockout_minutes)
            _record_global_audit(
                session,
                action="auth.login_failed",
                resource_type="user",
                actor_user_id=user.id,
                resource_id=str(user.id),
                request_id=request_id,
                ip_address=ip_address,
            )
            # Commit failed-attempt counter before raising 401.
            session.flush()
            raise AuthenticationFailedError()

        # Successful login: reset lockout counters & rehash if Argon2 params upgraded.
        user.failed_login_attempts = 0
        user.locked_until = None
        if password_needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)

        memberships = _find_active_memberships_in_tx(session, user.id)
        active_tenant_id: UUID | None = None
        active_membership_id: UUID | None = None
        if len(memberships) == 1:
            active_tenant_id = memberships[0].tenant_id
            active_membership_id = memberships[0].membership_id

        auth_session = AuthSession(
            user_id=user.id,
            active_tenant_id=active_tenant_id,
            ip_address=ip_address,
            user_agent=(user_agent or "")[:512] or None,
            last_seen_at=now,
        )
        session.add(auth_session)
        session.flush()

        raw_refresh = generate_opaque_token(48)
        refresh_expires = now + timedelta(days=settings.refresh_token_expire_days)
        session.add(
            RefreshToken(
                session_id=auth_session.id,
                user_id=user.id,
                token_hash=hash_opaque_token(raw_refresh),
                expires_at=refresh_expires,
            )
        )

        access_token = create_access_token(
            settings,
            user_id=user.id,
            session_id=auth_session.id,
            tenant_id=active_tenant_id,
            membership_id=active_membership_id,
            is_platform_admin=user.is_platform_admin,
        )

        _record_global_audit(
            session,
            action="auth.login_succeeded",
            resource_type="auth_session",
            actor_user_id=user.id,
            tenant_id=active_tenant_id,
            resource_id=str(auth_session.id),
            request_id=request_id,
            ip_address=ip_address,
        )

        return LoginResult(
            user=user,
            session_id=auth_session.id,
            access_token=access_token,
            refresh_token=raw_refresh,
            active_tenant_id=active_tenant_id,
            active_membership_id=active_membership_id,
        )


def _revoke_session_family(
    session: Session,
    *,
    session_id: UUID,
    reason: str,
    now: datetime,
) -> None:
    session.execute(
        update(AuthSession)
        .where(AuthSession.id == session_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now, revocation_reason=reason)
    )
    session.execute(
        update(RefreshToken)
        .where(RefreshToken.session_id == session_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def rotate_refresh_token(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    raw_refresh_token: str,
    ip_address: str | None = None,
    request_id: str | None = None,
) -> LoginResult:
    """Atomically rotate a refresh token with reuse/replay detection.

    Locks the refresh token row via `FOR UPDATE`. If an already-used or revoked
    token is presented, revokes the entire session family, writes a security
    audit event, commits the revocation, and raises `TokenReuseDetectedError`.
    """
    token_hash = hash_opaque_token(raw_refresh_token)
    now = datetime.now(UTC)

    reuse_detected = False
    with _internal_auth_system_tx(session_factory) as session:
        token_row = session.scalar(
            select(RefreshToken)
            .where(RefreshToken.token_hash == token_hash)
            .with_for_update()
        )
        if token_row is None:
            raise AuthenticationFailedError("Invalid refresh token.")

        auth_session = session.scalar(
            select(AuthSession)
            .where(AuthSession.id == token_row.session_id)
            .with_for_update()
        )
        if auth_session is None:
            raise AuthenticationFailedError("Session not found.")

        # Reuse / replay detection: token was already used or revoked, or session was revoked.
        if (
            token_row.used_at is not None
            or token_row.revoked_at is not None
            or auth_session.revoked_at is not None
        ):
            _revoke_session_family(
                session,
                session_id=auth_session.id,
                reason="refresh_token_reuse_detected",
                now=now,
            )
            _record_global_audit(
                session,
                action="auth.refresh_token_reuse_detected",
                resource_type="auth_session",
                actor_user_id=token_row.user_id,
                tenant_id=auth_session.active_tenant_id,
                resource_id=str(auth_session.id),
                request_id=request_id,
                ip_address=ip_address,
                metadata={"reused_token_id": str(token_row.id)},
            )
            reuse_detected = True
        else:
            if token_row.expires_at <= now:
                token_row.revoked_at = now
                raise AuthenticationFailedError("Refresh token has expired.")

            user = session.scalar(select(User).where(User.id == token_row.user_id))
            if user is None or not user.is_active:
                _revoke_session_family(
                    session,
                    session_id=auth_session.id,
                    reason="user_inactive",
                    now=now,
                )
                raise AuthenticationFailedError("Account is disabled.")

            # Re-verify active tenant membership if a tenant is bound to the session.
            active_tenant_id: UUID | None = auth_session.active_tenant_id
            active_membership_id: UUID | None = None
            if active_tenant_id is not None:
                membership = session.scalar(
                    select(TenantMembership)
                    .join(Tenant, Tenant.id == TenantMembership.tenant_id)
                    .where(
                        TenantMembership.tenant_id == active_tenant_id,
                        TenantMembership.user_id == user.id,
                        TenantMembership.status == "ACTIVE",
                        Tenant.status == "ACTIVE",
                    )
                )
                if membership is None:
                    auth_session.active_tenant_id = None
                    active_tenant_id = None
                else:
                    active_membership_id = membership.id

            new_raw_refresh = generate_opaque_token(48)
            new_token_row = RefreshToken(
                session_id=auth_session.id,
                user_id=user.id,
                token_hash=hash_opaque_token(new_raw_refresh),
                expires_at=now + timedelta(days=settings.refresh_token_expire_days),
            )
            session.add(new_token_row)
            session.flush()

            token_row.used_at = now
            token_row.replaced_by_token_id = new_token_row.id
            auth_session.last_seen_at = now

            new_access = create_access_token(
                settings,
                user_id=user.id,
                session_id=auth_session.id,
                tenant_id=active_tenant_id,
                membership_id=active_membership_id,
                is_platform_admin=user.is_platform_admin,
            )

            result = LoginResult(
                user=user,
                session_id=auth_session.id,
                access_token=new_access,
                refresh_token=new_raw_refresh,
                active_tenant_id=active_tenant_id,
                active_membership_id=active_membership_id,
            )

    # Raised AFTER committing the session-family revocation transaction!
    if reuse_detected:
        raise TokenReuseDetectedError()

    return result


def revoke_session(
    session_factory: sessionmaker[Session],
    *,
    user_id: UUID,
    session_id: UUID,
    reason: str = "user_logout",
    request_id: str | None = None,
    ip_address: str | None = None,
) -> bool:
    now = datetime.now(UTC)
    with _internal_auth_system_tx(session_factory) as session:
        auth_session = session.scalar(
            select(AuthSession).where(
                AuthSession.id == session_id,
                AuthSession.user_id == user_id,
            )
        )
        if auth_session is None:
            return False

        _revoke_session_family(session, session_id=session_id, reason=reason, now=now)
        _record_global_audit(
            session,
            action="auth.session_revoked",
            resource_type="auth_session",
            actor_user_id=user_id,
            tenant_id=auth_session.active_tenant_id,
            resource_id=str(session_id),
            request_id=request_id,
            ip_address=ip_address,
            metadata={"reason": reason},
        )
        return True


def revoke_all_user_sessions(
    session_factory: sessionmaker[Session],
    *,
    user_id: UUID,
    reason: str = "revoke_all",
    request_id: str | None = None,
    ip_address: str | None = None,
) -> int:
    now = datetime.now(UTC)
    with _internal_auth_system_tx(session_factory) as session:
        active_ids = list(
            session.scalars(
                select(AuthSession.id).where(
                    AuthSession.user_id == user_id,
                    AuthSession.revoked_at.is_(None),
                )
            ).all()
        )
        for sid in active_ids:
            _revoke_session_family(session, session_id=sid, reason=reason, now=now)

        _record_global_audit(
            session,
            action="auth.all_sessions_revoked",
            resource_type="user",
            actor_user_id=user_id,
            resource_id=str(user_id),
            request_id=request_id,
            ip_address=ip_address,
            metadata={"reason": reason, "revoked_count": len(active_ids)},
        )
        return len(active_ids)


def list_active_sessions(
    session_factory: sessionmaker[Session],
    *,
    user_id: UUID,
) -> list[AuthSession]:
    with _internal_auth_system_tx(session_factory) as session:
        return list(
            session.scalars(
                select(AuthSession)
                .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
                .order_by(AuthSession.last_seen_at.desc())
            ).all()
        )


def switch_active_tenant(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    user_id: UUID,
    session_id: UUID,
    target_tenant_id: UUID,
    request_id: str | None = None,
    ip_address: str | None = None,
) -> tuple[str, VerifiedTenantContext]:
    """Validate active membership in target tenant and issue a fresh tenant-bound access token."""
    with _internal_auth_system_tx(session_factory) as session:
        auth_session = session.scalar(
            select(AuthSession)
            .where(
                AuthSession.id == session_id,
                AuthSession.user_id == user_id,
                AuthSession.revoked_at.is_(None),
            )
            .with_for_update()
        )
        if auth_session is None:
            raise AuthenticationFailedError("Session is no longer active.")

        user = session.scalar(select(User).where(User.id == user_id, User.is_active.is_(True)))
        if user is None:
            raise AuthenticationFailedError("Account is disabled.")

        membership = session.scalar(
            select(TenantMembership)
            .join(Tenant, Tenant.id == TenantMembership.tenant_id)
            .where(
                TenantMembership.tenant_id == target_tenant_id,
                TenantMembership.user_id == user_id,
                TenantMembership.status == "ACTIVE",
                Tenant.status == "ACTIVE",
            )
        )
        if membership is None:
            raise ForbiddenError("You do not have an active membership in the requested tenant.")

        auth_session.active_tenant_id = target_tenant_id
        auth_session.last_seen_at = datetime.now(UTC)

        access_token = create_access_token(
            settings,
            user_id=user.id,
            session_id=auth_session.id,
            tenant_id=target_tenant_id,
            membership_id=membership.id,
            is_platform_admin=user.is_platform_admin,
        )
        _record_global_audit(
            session,
            action="auth.tenant_switched",
            resource_type="tenant_membership",
            actor_user_id=user.id,
            tenant_id=target_tenant_id,
            resource_id=str(membership.id),
            request_id=request_id,
            ip_address=ip_address,
        )
        return access_token, VerifiedTenantContext(
            tenant_id=target_tenant_id,
            user_id=user.id,
            membership_id=membership.id,
        )


def resolve_tenant_permissions(
    session_factory: sessionmaker[Session],
    context: VerifiedTenantContext,
) -> list[str]:
    """Resolve effective RBAC permission codes inside a tenant-scoped RLS transaction."""
    with tenant_scoped_transaction(session_factory, context) as session:
        codes = session.scalars(
            select(Permission.code)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .join(Role, Role.id == RolePermission.role_id)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(
                UserRole.tenant_id == context.tenant_id,
                UserRole.membership_id == context.membership_id,
            )
        ).all()
        return sorted(set(codes))


def request_password_reset(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    email: str,
    request_id: str | None = None,
    ip_address: str | None = None,
) -> str | None:
    normalized_email = email.strip().lower()
    now = datetime.now(UTC)

    with _internal_auth_system_tx(session_factory) as session:
        user = session.scalar(
            select(User).where(User.email == normalized_email, User.is_active.is_(True))
        )
        if user is None:
            return None

        raw_token = generate_opaque_token(32)
        session.add(
            AuthActionToken(
                user_id=user.id,
                purpose="PASSWORD_RESET",
                token_hash=hash_opaque_token(raw_token),
                expires_at=now + timedelta(minutes=settings.password_reset_token_expire_minutes),
            )
        )
        _record_global_audit(
            session,
            action="auth.password_reset_requested",
            resource_type="user",
            actor_user_id=user.id,
            resource_id=str(user.id),
            request_id=request_id,
            ip_address=ip_address,
        )
        return raw_token


def confirm_password_reset(
    session_factory: sessionmaker[Session],
    *,
    raw_token: str,
    new_password: str,
    request_id: str | None = None,
    ip_address: str | None = None,
) -> User:
    token_hash = hash_opaque_token(raw_token)
    now = datetime.now(UTC)

    with _internal_auth_system_tx(session_factory) as session:
        action_token = session.scalar(
            select(AuthActionToken)
            .where(
                AuthActionToken.token_hash == token_hash,
                AuthActionToken.purpose == "PASSWORD_RESET",
            )
            .with_for_update()
        )
        if action_token is None or action_token.used_at is not None:
            raise AuthError("Invalid or already used password reset token.", status_code=400)
        if action_token.expires_at <= now:
            raise AuthError("Password reset token has expired.", status_code=400)

        user = session.scalar(select(User).where(User.id == action_token.user_id).with_for_update())
        if user is None:
            raise AuthError("User not found.", status_code=404)

        action_token.used_at = now
        user.password_hash = hash_password(new_password)
        user.failed_login_attempts = 0
        user.locked_until = None

        # Revoke all existing sessions on password reset!
        active_ids = list(
            session.scalars(
                select(AuthSession.id).where(
                    AuthSession.user_id == user.id,
                    AuthSession.revoked_at.is_(None),
                )
            ).all()
        )
        for sid in active_ids:
            _revoke_session_family(session, session_id=sid, reason="password_reset", now=now)

        _record_global_audit(
            session,
            action="auth.password_reset_completed",
            resource_type="user",
            actor_user_id=user.id,
            resource_id=str(user.id),
            request_id=request_id,
            ip_address=ip_address,
            metadata={"revoked_sessions": len(active_ids)},
        )
        return user


def create_tenant_invitation(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    context: VerifiedTenantContext,
    email: str,
    role_code: str,
    request_id: str | None = None,
    ip_address: str | None = None,
) -> tuple[TenantInvitation, str]:
    """Create a tenant-scoped invitation inside an RLS-protected transaction."""
    normalized_email = email.strip().lower()
    raw_token = generate_opaque_token(32)
    expires_at = datetime.now(UTC) + timedelta(days=settings.invitation_token_expire_days)

    with tenant_scoped_transaction(session_factory, context) as session:
        # RLS on `roles` automatically ensures only global system roles or this tenant's
        # custom roles are visible here.
        role = session.scalar(
            select(Role).where(
                Role.code == role_code,
                (Role.tenant_id == context.tenant_id) | (Role.tenant_id.is_(None)),
            )
        )
        if role is None:
            raise AuthError(f"Role '{role_code}' is not available in this tenant.", status_code=404)

        invitation = TenantInvitation(
            tenant_id=context.tenant_id,
            email=normalized_email,
            role_id=role.id,
            invited_by_user_id=context.user_id,
            token_hash=hash_opaque_token(raw_token),
            status="PENDING",
            expires_at=expires_at,
        )
        session.add(invitation)
        session.flush()

        session.add(
            AuditLog(
                tenant_id=context.tenant_id,
                actor_user_id=context.user_id,
                action="tenant.invitation_created",
                resource_type="tenant_invitation",
                resource_id=str(invitation.id),
                request_id=request_id,
                ip_address=ip_address,
                metadata_json={"invited_email": normalized_email, "role_code": role_code},
            )
        )
        return invitation, raw_token


def accept_tenant_invitation(
    session_factory: sessionmaker[Session],
    *,
    raw_token: str,
    full_name: str | None = None,
    password: str | None = None,
    request_id: str | None = None,
    ip_address: str | None = None,
) -> tuple[User, TenantMembership]:
    token_hash = hash_opaque_token(raw_token)
    now = datetime.now(UTC)

    with _internal_auth_system_tx(session_factory) as session:
        invitation = session.scalar(
            select(TenantInvitation)
            .where(TenantInvitation.token_hash == token_hash)
            .with_for_update()
        )
        if invitation is None or invitation.status != "PENDING":
            raise AuthError("Invalid or already used invitation token.", status_code=400)
        if invitation.expires_at <= now:
            invitation.status = "EXPIRED"
            raise AuthError("Invitation token has expired.", status_code=400)

        user = session.scalar(select(User).where(User.email == invitation.email))
        if user is None:
            if not full_name or not password:
                raise AuthError(
                    "New users accepting an invitation must provide full_name and password.",
                    status_code=400,
                )
            user = User(
                email=invitation.email,
                full_name=full_name.strip(),
                password_hash=hash_password(password),
                is_active=True,
                is_platform_admin=False,
                email_verified_at=now,
            )
            session.add(user)
            session.flush()
        elif user.email_verified_at is None:
            user.email_verified_at = now

        membership = session.scalar(
            select(TenantMembership).where(
                TenantMembership.tenant_id == invitation.tenant_id,
                TenantMembership.user_id == user.id,
            )
        )
        if membership is None:
            membership = TenantMembership(
                tenant_id=invitation.tenant_id,
                user_id=user.id,
                status="ACTIVE",
            )
            session.add(membership)
            session.flush()
        else:
            membership.status = "ACTIVE"

        existing_role = session.scalar(
            select(UserRole).where(
                UserRole.tenant_id == invitation.tenant_id,
                UserRole.membership_id == membership.id,
                UserRole.role_id == invitation.role_id,
            )
        )
        if existing_role is None:
            session.add(
                UserRole(
                    tenant_id=invitation.tenant_id,
                    membership_id=membership.id,
                    role_id=invitation.role_id,
                )
            )

        invitation.status = "ACCEPTED"
        invitation.accepted_at = now

        _record_global_audit(
            session,
            action="tenant.invitation_accepted",
            resource_type="tenant_invitation",
            actor_user_id=user.id,
            tenant_id=invitation.tenant_id,
            resource_id=str(invitation.id),
            request_id=request_id,
            ip_address=ip_address,
        )
        return user, membership
