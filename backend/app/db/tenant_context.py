import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.modules.audit.models import AuditLog
from app.modules.identity.models import User

logger = logging.getLogger(__name__)

TENANT_SETTING_KEY = "app.current_tenant_id"
PLATFORM_ADMIN_SETTING_KEY = "app.platform_admin_mode"
PLATFORM_WORKER_SETTING_KEY = "app.platform_worker_mode"


@dataclass(frozen=True, slots=True)
class VerifiedTenantContext:
    """Trusted tenant context derived from verified authentication & membership.

    Must only be constructed after backend authentication and membership
    verification — never directly from a browser-supplied tenant ID header.
    """

    tenant_id: UUID
    user_id: UUID
    membership_id: UUID


@dataclass(frozen=True, slots=True)
class PublicPortalTenantContext:
    """Unauthenticated captive-portal tenant context derived from an active public tenant slug.

    Intentionally omits `user_id` and `membership_id` so staff-only services requiring
    `VerifiedTenantContext` can never accidentally accept a public portal context.
    """

    tenant_id: UUID
    tenant_slug: str

    def __post_init__(self) -> None:
        if not self.tenant_slug.strip():
            raise ValueError("tenant_slug is required for PublicPortalTenantContext.")


@dataclass(frozen=True, slots=True)
class VerifiedPlatformAdminContext:
    """Trusted context for explicit, audited platform-wide administrative operations."""

    actor_user_id: UUID
    reason: str
    request_id: str | None = None

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("A non-empty reason is required for platform admin database context.")


@dataclass(frozen=True, slots=True)
class VerifiedPlatformWorkerContext:
    """Trusted system-worker context restricted strictly to platform-scoped (non-tenant) records.

    Sets `app.platform_worker_mode = 'true'` while keeping `app.platform_admin_mode = 'false'`
    and `app.current_tenant_id = ''`. PostgreSQL RLS physically prevents this context from
    reading or mutating any tenant-owned (`scope = 'TENANT'`) records.
    """

    worker_name: str
    task_name: str
    request_id: str | None = None

    def __post_init__(self) -> None:
        if not self.worker_name.strip() or not self.task_name.strip():
            raise ValueError("worker_name and task_name are required for platform worker context.")


def set_tenant_context(session: Session, context: VerifiedTenantContext) -> None:
    """Set transaction-local tenant context for PostgreSQL RLS.

    Uses PostgreSQL set_config(..., is_local=true) so the setting is strictly
    scoped to the active transaction and automatically cleared on commit or
    rollback before the connection returns to the pool.
    """
    session.execute(
        text("SELECT set_config(:key, :value, true)"),
        {"key": PLATFORM_ADMIN_SETTING_KEY, "value": "false"},
    )
    session.execute(
        text("SELECT set_config(:key, :value, true)"),
        {"key": PLATFORM_WORKER_SETTING_KEY, "value": "false"},
    )
    session.execute(
        text("SELECT set_config(:key, :value, true)"),
        {"key": TENANT_SETTING_KEY, "value": str(context.tenant_id)},
    )


def clear_tenant_context(session: Session) -> None:
    """Clear transaction-local tenant, platform admin, and platform worker context."""
    session.execute(
        text("SELECT set_config(:key, '', true)"),
        {"key": TENANT_SETTING_KEY},
    )
    session.execute(
        text("SELECT set_config(:key, 'false', true)"),
        {"key": PLATFORM_ADMIN_SETTING_KEY},
    )
    session.execute(
        text("SELECT set_config(:key, 'false', true)"),
        {"key": PLATFORM_WORKER_SETTING_KEY},
    )


def _enable_platform_admin_guc(session: Session) -> None:
    session.execute(
        text("SELECT set_config(:key, '', true)"),
        {"key": TENANT_SETTING_KEY},
    )
    session.execute(
        text("SELECT set_config(:key, 'false', true)"),
        {"key": PLATFORM_WORKER_SETTING_KEY},
    )
    session.execute(
        text("SELECT set_config(:key, 'true', true)"),
        {"key": PLATFORM_ADMIN_SETTING_KEY},
    )


def _enable_platform_worker_guc(session: Session) -> None:
    session.execute(
        text("SELECT set_config(:key, '', true)"),
        {"key": TENANT_SETTING_KEY},
    )
    session.execute(
        text("SELECT set_config(:key, 'false', true)"),
        {"key": PLATFORM_ADMIN_SETTING_KEY},
    )
    session.execute(
        text("SELECT set_config(:key, 'true', true)"),
        {"key": PLATFORM_WORKER_SETTING_KEY},
    )


@contextmanager
def tenant_scoped_transaction(
    session_factory: sessionmaker[Session],
    context: VerifiedTenantContext,
) -> Iterator[Session]:
    """Open an explicit transaction with transaction-local tenant RLS context."""
    with session_factory() as session, session.begin():
        set_tenant_context(session, context)
        yield session


@contextmanager
def public_portal_tenant_transaction(
    session_factory: sessionmaker[Session],
    context: PublicPortalTenantContext,
) -> Iterator[Session]:
    """Open an explicit transaction with tenant RLS context for public portal flows.

    Explicitly disables platform-admin and platform-worker modes and binds PostgreSQL RLS
    strictly to `context.tenant_id` without fabricating staff user or membership UUIDs.
    """
    with session_factory() as session, session.begin():
        session.execute(
            text("SELECT set_config(:key, :value, true)"),
            {"key": PLATFORM_ADMIN_SETTING_KEY, "value": "false"},
        )
        session.execute(
            text("SELECT set_config(:key, :value, true)"),
            {"key": PLATFORM_WORKER_SETTING_KEY, "value": "false"},
        )
        session.execute(
            text("SELECT set_config(:key, :value, true)"),
            {"key": TENANT_SETTING_KEY, "value": str(context.tenant_id)},
        )
        yield session


@contextmanager
def platform_worker_transaction(
    session_factory: sessionmaker[Session],
    context: VerifiedPlatformWorkerContext,
) -> Iterator[Session]:
    """Open an explicit transaction restricted to platform-scoped background worker records."""
    with session_factory() as session, session.begin():
        logger.debug(
            "Enabling transaction-local platform worker DB context for worker=%s task=%s",
            context.worker_name,
            context.task_name,
        )
        _enable_platform_worker_guc(session)
        yield session


@contextmanager
def platform_admin_transaction(
    session_factory: sessionmaker[Session],
    context: VerifiedPlatformAdminContext,
    *,
    verify_actor: bool = True,
    record_audit: bool = True,
) -> Iterator[Session]:
    """Open an explicit transaction for narrow, verified, audited platform admin operations.

    When `verify_actor=True` (default), verifies in `public.users` that `actor_user_id`
    exists, is active, and has `is_platform_admin = true` before enabling
    `app.platform_admin_mode`.
    When `record_audit=True` (default), persists a durable `audit.audit_logs` record
    with the explicit reason in the same transaction.
    """
    with session_factory() as session, session.begin():
        if verify_actor:
            actor = session.scalar(select(User).where(User.id == context.actor_user_id))
            if actor is None or not actor.is_active or not actor.is_platform_admin:
                raise PermissionError(
                    "Platform admin database context denied: actor is not an active platform admin."
                )

        logger.info(
            "Enabling transaction-local platform admin DB context for actor=%s reason=%s",
            context.actor_user_id,
            context.reason,
        )
        _enable_platform_admin_guc(session)

        if record_audit:
            session.add(
                AuditLog(
                    tenant_id=None,
                    actor_user_id=context.actor_user_id if verify_actor else None,
                    action="platform_admin.context_opened",
                    resource_type="platform_admin_context",
                    resource_id=str(context.actor_user_id),
                    request_id=context.request_id,
                    metadata_json={"reason": context.reason},
                )
            )
            session.flush()

        yield session
