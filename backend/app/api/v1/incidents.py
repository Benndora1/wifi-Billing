"""Milestone 11.7.6: Tenant & Platform Incident Management, Alerting & NOC Inbox HTTP API.

Strict architectural & security boundaries:
- Tenant routes use `require_tenant_permission(...)` with independent RBAC checks:
  * `ops.read` for read-only inspection (incidents, events, channel metadata, inbox, deliveries)
  * `ops.incidents.manage` for incident lifecycle transitions, comments, scoped maintenance
    suppression, and marking shared tenant in-app notifications read
  * `ops.alerts.manage` for creating/updating tenant alert channels and rotating secrets
- Platform routes use `require_platform_admin` and operate strictly on PLATFORM-scoped
  resources (`scope='PLATFORM'`, `tenant_id IS NULL`), never impersonating tenant users.
- Alert channel secrets are strictly write-only; GET/POST/PATCH responses expose `has_secret`
  and `secret_key_version` only, never plaintext or encrypted secret material.
- Incident lifecycle endpoints NEVER trigger M11.6 automated recovery.
- Notification enqueueing happens atomically inside DB transactions; external delivery
  remains asynchronous outside DB transactions.
"""

from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.tenant_context import VerifiedTenantContext
from app.modules.identity.dependencies import (
    AuthenticatedPrincipal,
    get_db_session_factory,
    require_platform_admin,
    require_tenant_permission,
)
from app.modules.identity.service import AuthError
from app.modules.monitoring.alerting_service import (
    AlertConfigurationError,
    create_platform_alert_channel,
    create_tenant_alert_channel,
    get_platform_alert_channel,
    get_tenant_alert_channel,
    list_platform_alert_channels,
    list_platform_in_app_notifications,
    list_platform_incident_notifications,
    list_tenant_alert_channels,
    list_tenant_in_app_notifications,
    list_tenant_incident_notifications,
    mark_platform_in_app_notification_read,
    mark_tenant_in_app_notification_read,
    update_platform_alert_channel,
    update_tenant_alert_channel,
)
from app.modules.monitoring.incident_service import (
    IncidentTransitionError,
    acknowledge_incident,
    add_incident_comment,
    close_incident,
    get_tenant_incident,
    list_tenant_incident_events,
    list_tenant_incidents,
    reopen_incident,
    resolve_incident,
    start_investigating_incident,
    suppress_incident,
    suppress_scoped_tenant_incidents,
    unsuppress_incident,
)
from app.modules.monitoring.models import AlertChannel
from app.modules.monitoring.schemas import (
    AlertChannelCreateRequest,
    AlertChannelResponse,
    AlertChannelUpdateRequest,
    IncidentAcknowledgeRequest,
    IncidentCommentRequest,
    IncidentEventResponse,
    IncidentInvestigateRequest,
    IncidentNotificationResponse,
    IncidentReasonRequest,
    IncidentResponse,
    IncidentSuppressRequest,
    ScopedIncidentSuppressRequest,
    ScopedIncidentSuppressResponse,
)

incidents_router = APIRouter(prefix="/ops", tags=["ops-incidents-alerting"])


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None) or request.headers.get("X-Request-ID")


def _raise_incident_alert_http(exc: Exception) -> NoReturn:
    if isinstance(exc, AuthError):
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    if isinstance(exc, IncidentTransitionError):
        raise HTTPException(
            status_code=409,
            detail={"code": "incident_transition_error", "message": str(exc)},
        ) from exc
    if isinstance(exc, AlertConfigurationError):
        raise HTTPException(
            status_code=422,
            detail={"code": "alert_configuration_error", "message": str(exc)},
        ) from exc
    if isinstance(exc, IntegrityError):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "alert_channel_conflict",
                "message": "An alert channel with this name already exists in this scope.",
            },
        ) from exc
    raise exc


def _to_alert_channel_response(ch: AlertChannel) -> AlertChannelResponse:
    return AlertChannelResponse.model_validate(
        {
            "id": ch.id,
            "scope": ch.scope,
            "tenant_id": ch.tenant_id,
            "name": ch.name,
            "channel_type": ch.channel_type,
            "is_enabled": ch.is_enabled,
            "min_severity": ch.min_severity,
            "subsystems_json": list(ch.subsystems_json),
            "config_json": dict(ch.config_json),
            "has_secret": ch.secret_ciphertext is not None,
            "secret_key_version": ch.secret_key_version,
            "secret_purpose": ch.secret_purpose,
            "created_by_user_id": ch.created_by_user_id,
            "created_at": ch.created_at,
            "updated_at": ch.updated_at,
        }
    )


# ---------------------------------------------------------------------------
# Tenant Incident Listing, Detail, Timeline & Lifecycle Endpoints
# ---------------------------------------------------------------------------
@incidents_router.get("/incidents", response_model=list[IncidentResponse])
def list_tenant_incidents_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    status: str | None = None,
    severity: str | None = None,
    source_subsystem: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[IncidentResponse]:
    """List tenant-scoped operational incidents (requires ops.read)."""
    rows = list_tenant_incidents(
        session_factory,
        tenant_ctx=tenant_ctx,
        status=status,
        severity=severity,
        source_subsystem=source_subsystem,
        limit=limit,
        offset=offset,
    )
    return [IncidentResponse.model_validate(r) for r in rows]


@incidents_router.post(
    "/incidents/suppress-scoped", response_model=ScopedIncidentSuppressResponse
)
def suppress_scoped_tenant_incidents_endpoint(
    payload: ScopedIncidentSuppressRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.incidents.manage"))
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> ScopedIncidentSuppressResponse:
    """Atomically suppress matching active tenant incidents for planned maintenance."""
    try:
        report = suppress_scoped_tenant_incidents(
            session_factory,
            tenant_ctx=tenant_ctx,
            source_subsystem=payload.source_subsystem,
            suppressed_until=payload.suppressed_until,
            reason=payload.reason,
            resource_type=payload.resource_type,
            resource_id=payload.resource_id,
            max_items=payload.max_items,
            actor_type="TENANT_USER",
            request_id=_request_id(request),
            settings=settings,
        )
    except (AuthError, IncidentTransitionError) as exc:
        _raise_incident_alert_http(exc)
    return ScopedIncidentSuppressResponse.model_validate(report)


@incidents_router.get("/incidents/{incident_id}", response_model=IncidentResponse)
def get_tenant_incident_endpoint(
    incident_id: UUID,
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> IncidentResponse:
    """Fetch a single tenant-scoped operational incident (requires ops.read)."""
    try:
        inc = get_tenant_incident(
            session_factory, tenant_ctx=tenant_ctx, incident_id=incident_id
        )
    except AuthError as exc:
        _raise_incident_alert_http(exc)
    return IncidentResponse.model_validate(inc)


@incidents_router.get(
    "/incidents/{incident_id}/events", response_model=list[IncidentEventResponse]
)
def list_tenant_incident_events_endpoint(
    incident_id: UUID,
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[IncidentEventResponse]:
    """List append-only timeline events for a tenant incident (requires ops.read)."""
    try:
        get_tenant_incident(session_factory, tenant_ctx=tenant_ctx, incident_id=incident_id)
    except AuthError as exc:
        _raise_incident_alert_http(exc)
    rows = list_tenant_incident_events(
        session_factory,
        tenant_ctx=tenant_ctx,
        incident_id=incident_id,
        limit=limit,
        offset=offset,
    )
    return [IncidentEventResponse.model_validate(r) for r in rows]


@incidents_router.post("/incidents/{incident_id}/acknowledge", response_model=IncidentResponse)
def acknowledge_incident_endpoint(
    incident_id: UUID,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.incidents.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    payload: IncidentAcknowledgeRequest | None = None,
) -> IncidentResponse:
    """Acknowledge an OPEN tenant incident (requires ops.incidents.manage)."""
    req = payload or IncidentAcknowledgeRequest()
    try:
        inc = acknowledge_incident(
            session_factory,
            tenant_ctx=tenant_ctx,
            incident_id=incident_id,
            reason=req.reason,
            actor_type="TENANT_USER",
            request_id=_request_id(request),
        )
    except (AuthError, IncidentTransitionError) as exc:
        _raise_incident_alert_http(exc)
    return IncidentResponse.model_validate(inc)


@incidents_router.post("/incidents/{incident_id}/investigate", response_model=IncidentResponse)
def investigate_incident_endpoint(
    incident_id: UUID,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.incidents.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    payload: IncidentInvestigateRequest | None = None,
) -> IncidentResponse:
    """Move an OPEN/ACKNOWLEDGED tenant incident to INVESTIGATING."""
    req = payload or IncidentInvestigateRequest()
    try:
        inc = start_investigating_incident(
            session_factory,
            tenant_ctx=tenant_ctx,
            incident_id=incident_id,
            assigned_to_user_id=req.assigned_to_user_id,
            reason=req.reason,
            actor_type="TENANT_USER",
            request_id=_request_id(request),
        )
    except (AuthError, IncidentTransitionError) as exc:
        _raise_incident_alert_http(exc)
    return IncidentResponse.model_validate(inc)


@incidents_router.post("/incidents/{incident_id}/suppress", response_model=IncidentResponse)
def suppress_incident_endpoint(
    incident_id: UUID,
    payload: IncidentSuppressRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.incidents.manage"))
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> IncidentResponse:
    """Suppress an active tenant incident for a bounded maintenance window."""
    try:
        inc = suppress_incident(
            session_factory,
            tenant_ctx=tenant_ctx,
            incident_id=incident_id,
            suppressed_until=payload.suppressed_until,
            reason=payload.reason,
            actor_type="TENANT_USER",
            request_id=_request_id(request),
            settings=settings,
        )
    except (AuthError, IncidentTransitionError) as exc:
        _raise_incident_alert_http(exc)
    return IncidentResponse.model_validate(inc)


@incidents_router.post("/incidents/{incident_id}/unsuppress", response_model=IncidentResponse)
def unsuppress_incident_endpoint(
    incident_id: UUID,
    payload: IncidentReasonRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.incidents.manage"))
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> IncidentResponse:
    """Manually lift suppression (SUPPRESSED -> OPEN) with fresh SLA deadlines."""
    try:
        inc = unsuppress_incident(
            session_factory,
            tenant_ctx=tenant_ctx,
            incident_id=incident_id,
            reason=payload.reason,
            actor_type="TENANT_USER",
            request_id=_request_id(request),
            settings=settings,
        )
    except (AuthError, IncidentTransitionError) as exc:
        _raise_incident_alert_http(exc)
    return IncidentResponse.model_validate(inc)


@incidents_router.post("/incidents/{incident_id}/resolve", response_model=IncidentResponse)
def resolve_incident_endpoint(
    incident_id: UUID,
    payload: IncidentReasonRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.incidents.manage"))
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> IncidentResponse:
    """Resolve an active tenant incident with mandatory resolution notes."""
    try:
        inc = resolve_incident(
            session_factory,
            tenant_ctx=tenant_ctx,
            incident_id=incident_id,
            reason=payload.reason,
            actor_type="TENANT_USER",
            request_id=_request_id(request),
            settings=settings,
        )
    except (AuthError, IncidentTransitionError) as exc:
        _raise_incident_alert_http(exc)
    return IncidentResponse.model_validate(inc)


@incidents_router.post("/incidents/{incident_id}/reopen", response_model=IncidentResponse)
def reopen_incident_endpoint(
    incident_id: UUID,
    payload: IncidentReasonRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.incidents.manage"))
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> IncidentResponse:
    """Reopen a RESOLVED tenant incident with fresh SLA deadlines."""
    try:
        inc = reopen_incident(
            session_factory,
            tenant_ctx=tenant_ctx,
            incident_id=incident_id,
            reason=payload.reason,
            actor_type="TENANT_USER",
            request_id=_request_id(request),
            settings=settings,
        )
    except (AuthError, IncidentTransitionError) as exc:
        _raise_incident_alert_http(exc)
    return IncidentResponse.model_validate(inc)


@incidents_router.post("/incidents/{incident_id}/close", response_model=IncidentResponse)
def close_incident_endpoint(
    incident_id: UUID,
    payload: IncidentReasonRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.incidents.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> IncidentResponse:
    """Close a RESOLVED tenant incident (terminal state)."""
    try:
        inc = close_incident(
            session_factory,
            tenant_ctx=tenant_ctx,
            incident_id=incident_id,
            reason=payload.reason,
            actor_type="TENANT_USER",
            request_id=_request_id(request),
        )
    except (AuthError, IncidentTransitionError) as exc:
        _raise_incident_alert_http(exc)
    return IncidentResponse.model_validate(inc)


@incidents_router.post(
    "/incidents/{incident_id}/comments",
    response_model=IncidentEventResponse,
    status_code=201,
)
def add_incident_comment_endpoint(
    incident_id: UUID,
    payload: IncidentCommentRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.incidents.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> IncidentEventResponse:
    """Append an operator comment to a non-CLOSED tenant incident timeline."""
    try:
        evt = add_incident_comment(
            session_factory,
            tenant_ctx=tenant_ctx,
            incident_id=incident_id,
            comment=payload.comment,
            actor_type="TENANT_USER",
            request_id=_request_id(request),
        )
    except (AuthError, IncidentTransitionError) as exc:
        _raise_incident_alert_http(exc)
    return IncidentEventResponse.model_validate(evt)


# ---------------------------------------------------------------------------
# Tenant Alert Channel CRUD, Shared NOC Inbox & Notification Delivery Audit
# ---------------------------------------------------------------------------
@incidents_router.get("/alerts/channels", response_model=list[AlertChannelResponse])
def list_tenant_alert_channels_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    enabled_only: bool = False,
) -> list[AlertChannelResponse]:
    """List tenant alert channels (metadata only; secrets are never returned)."""
    rows = list_tenant_alert_channels(
        session_factory, tenant_ctx=tenant_ctx, enabled_only=enabled_only
    )
    return [_to_alert_channel_response(ch) for ch in rows]


@incidents_router.get("/alerts/channels/{channel_id}", response_model=AlertChannelResponse)
def get_tenant_alert_channel_endpoint(
    channel_id: UUID,
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> AlertChannelResponse:
    """Get a single tenant alert channel (metadata only; secrets are never returned)."""
    try:
        ch = get_tenant_alert_channel(
            session_factory, tenant_ctx=tenant_ctx, channel_id=channel_id
        )
    except AuthError as exc:
        _raise_incident_alert_http(exc)
    return _to_alert_channel_response(ch)


@incidents_router.post(
    "/alerts/channels", response_model=AlertChannelResponse, status_code=201
)
def create_tenant_alert_channel_endpoint(
    payload: AlertChannelCreateRequest,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.alerts.manage"))
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> AlertChannelResponse:
    """Create a tenant alert channel with optional write-only encrypted secret."""
    try:
        ch = create_tenant_alert_channel(
            session_factory,
            settings=settings,
            tenant_ctx=tenant_ctx,
            name=payload.name,
            channel_type=payload.channel_type,
            min_severity=payload.min_severity,
            subsystems=list(payload.subsystems) if payload.subsystems is not None else None,
            config_json=payload.config_json,
            secret_plaintext=payload.secret,
            is_enabled=payload.is_enabled,
        )
    except (AuthError, AlertConfigurationError, IntegrityError) as exc:
        _raise_incident_alert_http(exc)
    return _to_alert_channel_response(ch)


@incidents_router.patch("/alerts/channels/{channel_id}", response_model=AlertChannelResponse)
def update_tenant_alert_channel_endpoint(
    channel_id: UUID,
    payload: AlertChannelUpdateRequest,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.alerts.manage"))
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> AlertChannelResponse:
    """Update a tenant alert channel or rotate its write-only AES-256-GCM AAD-bound secret."""
    try:
        ch = update_tenant_alert_channel(
            session_factory,
            settings=settings,
            tenant_ctx=tenant_ctx,
            channel_id=channel_id,
            name=payload.name,
            min_severity=payload.min_severity,
            subsystems=list(payload.subsystems) if payload.subsystems is not None else None,
            config_json=payload.config_json,
            secret_plaintext=payload.secret,
            is_enabled=payload.is_enabled,
        )
    except (AuthError, AlertConfigurationError, IntegrityError) as exc:
        _raise_incident_alert_http(exc)
    return _to_alert_channel_response(ch)


@incidents_router.get("/alerts/inbox", response_model=list[IncidentNotificationResponse])
def list_tenant_in_app_inbox_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    unread_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[IncidentNotificationResponse]:
    """List published IN_APP notifications in the tenant's shared NOC inbox."""
    rows = list_tenant_in_app_notifications(
        session_factory,
        tenant_ctx=tenant_ctx,
        unread_only=unread_only,
        limit=limit,
        offset=offset,
    )
    return [IncidentNotificationResponse.model_validate(r) for r in rows]


@incidents_router.post(
    "/alerts/inbox/{notification_id}/read", response_model=IncidentNotificationResponse
)
def mark_tenant_in_app_inbox_read_endpoint(
    notification_id: UUID,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.incidents.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> IncidentNotificationResponse:
    """Idempotently mark a published tenant IN_APP notification read."""
    try:
        notif = mark_tenant_in_app_notification_read(
            session_factory, tenant_ctx=tenant_ctx, notification_id=notification_id
        )
    except AuthError as exc:
        _raise_incident_alert_http(exc)
    return IncidentNotificationResponse.model_validate(notif)


@incidents_router.get("/alerts/notifications", response_model=list[IncidentNotificationResponse])
def list_tenant_incident_notifications_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    incident_id: UUID | None = None,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[IncidentNotificationResponse]:
    """List tenant notification delivery audit ledger entries."""
    rows = list_tenant_incident_notifications(
        session_factory,
        tenant_ctx=tenant_ctx,
        incident_id=incident_id,
        status=status,
        limit=limit,
        offset=offset,
    )
    return [IncidentNotificationResponse.model_validate(r) for r in rows]


# ---------------------------------------------------------------------------
# Platform Alert Channel CRUD, Platform NOC Inbox & Delivery Audit
# (Strictly PLATFORM scope — never impersonates tenant users)
# ---------------------------------------------------------------------------
@incidents_router.get("/platform/alerts/channels", response_model=list[AlertChannelResponse])
def list_platform_alert_channels_endpoint(
    _admin: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    enabled_only: bool = False,
) -> list[AlertChannelResponse]:
    """List PLATFORM-scoped alert channels (requires platform admin)."""
    rows = list_platform_alert_channels(session_factory, enabled_only=enabled_only)
    return [_to_alert_channel_response(ch) for ch in rows]


@incidents_router.get(
    "/platform/alerts/channels/{channel_id}", response_model=AlertChannelResponse
)
def get_platform_alert_channel_endpoint(
    channel_id: UUID,
    _admin: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> AlertChannelResponse:
    """Get a single PLATFORM-scoped alert channel (never returns tenant channels or secrets)."""
    try:
        ch = get_platform_alert_channel(session_factory, channel_id=channel_id)
    except AuthError as exc:
        _raise_incident_alert_http(exc)
    return _to_alert_channel_response(ch)


@incidents_router.post(
    "/platform/alerts/channels", response_model=AlertChannelResponse, status_code=201
)
def create_platform_alert_channel_endpoint(
    payload: AlertChannelCreateRequest,
    admin: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> AlertChannelResponse:
    """Create a PLATFORM-scoped alert channel with optional write-only encrypted secret."""
    try:
        ch = create_platform_alert_channel(
            session_factory,
            settings=settings,
            name=payload.name,
            channel_type=payload.channel_type,
            min_severity=payload.min_severity,
            subsystems=list(payload.subsystems) if payload.subsystems is not None else None,
            config_json=payload.config_json,
            secret_plaintext=payload.secret,
            is_enabled=payload.is_enabled,
            created_by_user_id=admin.user_id,
        )
    except (AuthError, AlertConfigurationError, IntegrityError) as exc:
        _raise_incident_alert_http(exc)
    return _to_alert_channel_response(ch)


@incidents_router.patch(
    "/platform/alerts/channels/{channel_id}", response_model=AlertChannelResponse
)
def update_platform_alert_channel_endpoint(
    channel_id: UUID,
    payload: AlertChannelUpdateRequest,
    _admin: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> AlertChannelResponse:
    """Update a PLATFORM-scoped alert channel or rotate its write-only secret."""
    try:
        ch = update_platform_alert_channel(
            session_factory,
            settings=settings,
            channel_id=channel_id,
            name=payload.name,
            min_severity=payload.min_severity,
            subsystems=list(payload.subsystems) if payload.subsystems is not None else None,
            config_json=payload.config_json,
            secret_plaintext=payload.secret,
            is_enabled=payload.is_enabled,
        )
    except (AuthError, AlertConfigurationError, IntegrityError) as exc:
        _raise_incident_alert_http(exc)
    return _to_alert_channel_response(ch)


@incidents_router.get(
    "/platform/alerts/inbox", response_model=list[IncidentNotificationResponse]
)
def list_platform_in_app_inbox_endpoint(
    _admin: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    unread_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[IncidentNotificationResponse]:
    """List published PLATFORM IN_APP notifications (never returns tenant notifications)."""
    rows = list_platform_in_app_notifications(
        session_factory, unread_only=unread_only, limit=limit, offset=offset
    )
    return [IncidentNotificationResponse.model_validate(r) for r in rows]


@incidents_router.post(
    "/platform/alerts/inbox/{notification_id}/read",
    response_model=IncidentNotificationResponse,
)
def mark_platform_in_app_inbox_read_endpoint(
    notification_id: UUID,
    admin: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> IncidentNotificationResponse:
    """Idempotently mark a published PLATFORM IN_APP notification read."""
    try:
        notif = mark_platform_in_app_notification_read(
            session_factory, notification_id=notification_id, actor_user_id=admin.user_id
        )
    except AuthError as exc:
        _raise_incident_alert_http(exc)
    return IncidentNotificationResponse.model_validate(notif)


@incidents_router.get(
    "/platform/alerts/notifications", response_model=list[IncidentNotificationResponse]
)
def list_platform_incident_notifications_endpoint(
    _admin: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    incident_id: UUID | None = None,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[IncidentNotificationResponse]:
    """List PLATFORM notification delivery audit history (never returns tenant rows)."""
    rows = list_platform_incident_notifications(
        session_factory, incident_id=incident_id, status=status, limit=limit, offset=offset
    )
    return [IncidentNotificationResponse.model_validate(r) for r in rows]
