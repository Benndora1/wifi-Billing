from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.tenant_context import VerifiedTenantContext
from app.integrations.routers.base import RouterAdapter
from app.integrations.routers.mikrotik.adapter import MikroTikRouterAdapter
from app.modules.identity.dependencies import (
    get_db_session_factory,
    require_tenant_permission,
)
from app.modules.identity.service import AuthError
from app.modules.network.models import Router, RouterCredential, RouterHealthMetric
from app.modules.network.router_schemas import (
    RotateCredentialRequest,
    RouterCredentialMetadataResponse,
    RouterHealthMetricResponse,
    RouterRegisterRequest,
    RouterResponse,
)
from app.modules.network.router_service import (
    get_router,
    list_router_health_metrics,
    list_routers,
    register_router,
    rotate_router_credential,
    run_router_health_check,
)

routers_router = APIRouter(prefix="/routers", tags=["routers"])


def get_router_adapter() -> RouterAdapter:
    return MikroTikRouterAdapter()


def _raise_http(exc: AuthError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    ) from exc


def _to_cred_meta(cred: RouterCredential) -> RouterCredentialMetadataResponse:
    return RouterCredentialMetadataResponse(
        id=cred.id,
        credential_type=cred.credential_type,
        username=cred.username,
        key_version=cred.key_version,
        is_active=cred.is_active,
        rotated_at=cred.rotated_at,
        created_at=cred.created_at,
    )


def _to_router_response(router: Router, creds: list[RouterCredential]) -> RouterResponse:
    return RouterResponse(
        id=router.id,
        tenant_id=router.tenant_id,
        site_id=router.site_id,
        name=router.name,
        vendor=router.vendor,
        model=router.model,
        routeros_version=router.routeros_version,
        management_host=router.management_host,
        management_port=router.management_port,
        use_tls=router.use_tls,
        identity_name=router.identity_name,
        nas_identifier=router.nas_identifier,
        nas_ip_address=str(router.nas_ip_address) if router.nas_ip_address else None,
        coa_port=router.coa_port,
        status=router.status,
        last_seen_at=router.last_seen_at,
        last_health_check_at=router.last_health_check_at,
        last_health_error=router.last_health_error,
        created_at=router.created_at,
        active_credentials=[_to_cred_meta(c) for c in creds],
    )


def _to_metric(m: RouterHealthMetric) -> RouterHealthMetricResponse:
    return RouterHealthMetricResponse(
        id=m.id,
        router_id=m.router_id,
        status=m.status,
        latency_ms=m.latency_ms,
        cpu_load_pct=m.cpu_load_pct,
        memory_used_pct=m.memory_used_pct,
        uptime_seconds=m.uptime_seconds,
        reported_identity=m.reported_identity,
        reported_version=m.reported_version,
        error_message=m.error_message,
        checked_at=m.checked_at,
    )


@routers_router.post("", response_model=RouterResponse, status_code=status.HTTP_201_CREATED)
def register_router_endpoint(
    payload: RouterRegisterRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("network.routers.manage")),
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> RouterResponse:
    try:
        router, creds = register_router(
            session_factory,
            settings,
            tenant_ctx=tenant_ctx,
            name=payload.name,
            vendor=payload.vendor,
            site_id=payload.site_id,
            model=payload.model,
            management_host=payload.management_host,
            management_port=payload.management_port,
            use_tls=payload.use_tls,
            identity_name=payload.identity_name,
            nas_identifier=payload.nas_identifier,
            nas_ip_address=payload.nas_ip_address,
            coa_port=payload.coa_port,
            api_username=payload.api_username,
            api_password=payload.api_password,
            radius_shared_secret=payload.radius_shared_secret,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_router_response(router, creds)


@routers_router.get("", response_model=list[RouterResponse])
def list_routers_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("network.routers.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[RouterResponse]:
    rows = list_routers(session_factory, tenant_ctx=tenant_ctx)
    return [_to_router_response(r, creds) for r, creds in rows]


@routers_router.get("/{router_id}", response_model=RouterResponse)
def get_router_endpoint(
    router_id: UUID,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("network.routers.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> RouterResponse:
    try:
        router, creds = get_router(session_factory, tenant_ctx=tenant_ctx, router_id=router_id)
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_router_response(router, creds)


@routers_router.post(
    "/{router_id}/credentials/rotate",
    response_model=RouterCredentialMetadataResponse,
)
def rotate_credential_endpoint(
    router_id: UUID,
    payload: RotateCredentialRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("network.routers.manage")),
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> RouterCredentialMetadataResponse:
    try:
        cred = rotate_router_credential(
            session_factory,
            settings,
            tenant_ctx=tenant_ctx,
            router_id=router_id,
            credential_type=payload.credential_type,
            new_secret=payload.new_secret,
            username=payload.username,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_cred_meta(cred)


@routers_router.post("/{router_id}/health-check", response_model=RouterHealthMetricResponse)
def health_check_endpoint(
    router_id: UUID,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("network.routers.check")),
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    adapter: Annotated[RouterAdapter, Depends(get_router_adapter)],
) -> RouterHealthMetricResponse:
    try:
        _router, metric = run_router_health_check(
            session_factory,
            settings,
            adapter,
            tenant_ctx=tenant_ctx,
            router_id=router_id,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_metric(metric)


@routers_router.get("/{router_id}/health-metrics", response_model=list[RouterHealthMetricResponse])
def list_health_metrics_endpoint(
    router_id: UUID,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("network.routers.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[RouterHealthMetricResponse]:
    try:
        metrics = list_router_health_metrics(
            session_factory,
            tenant_ctx=tenant_ctx,
            router_id=router_id,
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return [_to_metric(m) for m in metrics]
