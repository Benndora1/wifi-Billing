from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.tenant_context import VerifiedTenantContext
from app.modules.identity.dependencies import (
    get_db_session_factory,
    require_tenant_permission,
)
from app.modules.identity.service import AuthError
from app.modules.network.models import NetworkSession, UsageAggregate
from app.modules.radius.schemas import (
    NetworkSessionResponse,
    RadiusAccountSyncRequest,
    RadiusAccountSyncResponse,
    RadiusNasSyncResponse,
    UsageAggregateResponse,
)
from app.modules.radius.service import (
    list_tenant_sessions,
    list_tenant_usage_aggregates,
    sync_network_account_to_radius,
    sync_router_to_radius_nas,
)

radius_router = APIRouter(prefix="/radius", tags=["radius"])
network_sessions_router = APIRouter(prefix="/network", tags=["network-sessions"])


def _raise_http(exc: AuthError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    ) from exc


def _to_session(s: NetworkSession) -> NetworkSessionResponse:
    return NetworkSessionResponse(
        id=s.id,
        tenant_id=s.tenant_id,
        router_id=s.router_id,
        network_account_id=s.network_account_id,
        acct_unique_id=s.acct_unique_id,
        acct_session_id=s.acct_session_id,
        username=s.username,
        nas_ip_address=str(s.nas_ip_address),
        framed_ip_address=str(s.framed_ip_address) if s.framed_ip_address else None,
        mac_address=s.mac_address,
        status=s.status,
        started_at=s.started_at,
        last_interim_at=s.last_interim_at,
        stopped_at=s.stopped_at,
        session_duration_seconds=s.session_duration_seconds,
        input_octets=s.input_octets,
        output_octets=s.output_octets,
        termination_cause=s.termination_cause,
    )


def _to_usage(u: UsageAggregate) -> UsageAggregateResponse:
    return UsageAggregateResponse(
        id=u.id,
        tenant_id=u.tenant_id,
        network_account_id=u.network_account_id,
        period_date=u.period_date,
        total_input_octets=u.total_input_octets,
        total_output_octets=u.total_output_octets,
        total_session_seconds=u.total_session_seconds,
        session_count=u.session_count,
    )


@radius_router.post("/routers/{router_id}/sync-nas", response_model=RadiusNasSyncResponse)
def sync_nas_endpoint(
    router_id: UUID,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("network.routers.manage")),
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> RadiusNasSyncResponse:
    try:
        nas = sync_router_to_radius_nas(
            session_factory,
            settings,
            tenant_ctx=tenant_ctx,
            router_id=router_id,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    return RadiusNasSyncResponse(
        nas_id=nas.id,
        router_id=nas.router_id,
        tenant_id=nas.tenant_id,
        nasname=nas.nasname,
        shortname=nas.shortname,
        description=nas.description,
    )


@radius_router.post("/accounts/{account_id}/sync", response_model=RadiusAccountSyncResponse)
def sync_account_endpoint(
    account_id: UUID,
    payload: RadiusAccountSyncRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("customers.manage")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> RadiusAccountSyncResponse:
    try:
        account, authorized, rate_limit, chk_cnt, rep_cnt = sync_network_account_to_radius(
            session_factory,
            tenant_ctx=tenant_ctx,
            account_id=account_id,
            network_password=payload.network_password,
            password_attribute=payload.password_attribute,
            bandwidth_profile_id=payload.bandwidth_profile_id,
            session_timeout_seconds=payload.session_timeout_seconds,
            idle_timeout_seconds=payload.idle_timeout_seconds,
            simultaneous_use=payload.simultaneous_use,
            expires_at=payload.expires_at,
            framed_ip_address=payload.framed_ip_address,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    return RadiusAccountSyncResponse(
        network_account_id=account.id,
        username=account.username,
        authorized=authorized,
        rate_limit=rate_limit,
        check_attributes_count=chk_cnt,
        reply_attributes_count=rep_cnt,
    )


@network_sessions_router.get("/sessions", response_model=list[NetworkSessionResponse])
def list_sessions_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("network.routers.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    limit: int = Query(default=50, ge=1, le=200),
) -> list[NetworkSessionResponse]:
    rows = list_tenant_sessions(session_factory, tenant_ctx=tenant_ctx, limit=limit)
    return [_to_session(s) for s in rows]


@network_sessions_router.get("/usage", response_model=list[UsageAggregateResponse])
def list_usage_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("network.routers.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    limit: int = Query(default=50, ge=1, le=200),
) -> list[UsageAggregateResponse]:
    rows = list_tenant_usage_aggregates(session_factory, tenant_ctx=tenant_ctx, limit=limit)
    return [_to_usage(u) for u in rows]
