from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session, sessionmaker

from app.db.tenant_context import VerifiedPlatformAdminContext, VerifiedTenantContext
from app.modules.identity.dependencies import (
    AuthenticatedPrincipal,
    get_db_session_factory,
    require_platform_admin,
    require_tenant_permission,
)
from app.modules.identity.service import AuthError
from app.modules.tenants.models import SaasPlan, Tenant, TenantSettings, TenantSubscription
from app.modules.tenants.schemas import (
    OnboardTenantRequest,
    SaasPlanCreateRequest,
    SaasPlanResponse,
    TenantSettingsResponse,
    TenantSettingsUpdateRequest,
    TenantSubscriptionResponse,
    TenantSummaryResponse,
    TenantWorkspaceResponse,
    UpdateTenantStatusRequest,
    UpdateTenantSubscriptionRequest,
)
from app.modules.tenants.service import (
    create_saas_plan,
    get_current_tenant_workspace,
    list_all_tenants,
    list_saas_plans,
    onboard_tenant,
    update_current_tenant_settings,
    update_tenant_status,
    update_tenant_subscription,
)

tenants_router = APIRouter(prefix="/tenants", tags=["tenants"])
platform_tenants_router = APIRouter(prefix="/platform", tags=["platform-tenants"])


def _raise_http(exc: AuthError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    ) from exc


def _to_sub_response(
    sub_tuple: tuple[TenantSubscription, SaasPlan] | None,
) -> TenantSubscriptionResponse | None:
    if sub_tuple is None:
        return None
    sub, plan = sub_tuple
    return TenantSubscriptionResponse(
        id=sub.id,
        saas_plan_id=plan.id,
        plan_code=plan.code,
        plan_name=plan.name,
        status=sub.status,
        starts_at=sub.starts_at,
        ends_at=sub.ends_at,
    )


def _to_settings_response(settings: TenantSettings) -> TenantSettingsResponse:
    return TenantSettingsResponse(
        brand_name=settings.brand_name,
        support_email=settings.support_email,
        support_phone_e164=settings.support_phone_e164,
        primary_color=settings.primary_color,
        logo_url=settings.logo_url,
        portal_welcome_message=settings.portal_welcome_message,
    )


def _to_tenant_summary(
    tenant: Tenant,
    sub_tuple: tuple[TenantSubscription, SaasPlan] | None,
) -> TenantSummaryResponse:
    return TenantSummaryResponse(
        id=tenant.id,
        name=tenant.name,
        slug=tenant.slug,
        country_code=tenant.country_code,
        currency_code=tenant.currency_code,
        timezone=tenant.timezone,
        status=tenant.status,
        created_at=tenant.created_at,
        subscription=_to_sub_response(sub_tuple),
    )


@platform_tenants_router.post(
    "/saas-plans",
    response_model=SaasPlanResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_saas_plan_endpoint(
    payload: SaasPlanCreateRequest,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> SaasPlanResponse:
    admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=principal.user_id,
        reason=f"create_saas_plan:{payload.code}",
        request_id=request.headers.get("X-Request-ID"),
    )
    try:
        plan = create_saas_plan(
            session_factory,
            admin_ctx=admin_ctx,
            code=payload.code,
            name=payload.name,
            description=payload.description,
            monthly_price=payload.monthly_price,
            currency_code=payload.currency_code,
            max_routers=payload.max_routers,
            max_sites=payload.max_sites,
            max_active_subscribers=payload.max_active_subscribers,
            features_json=payload.features_json,
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    return SaasPlanResponse(
        id=plan.id,
        code=plan.code,
        name=plan.name,
        description=plan.description,
        monthly_price=plan.monthly_price,
        currency_code=plan.currency_code,
        max_routers=plan.max_routers,
        max_sites=plan.max_sites,
        max_active_subscribers=plan.max_active_subscribers,
        features_json=plan.features_json,
        is_active=plan.is_active,
    )


@platform_tenants_router.get("/saas-plans", response_model=list[SaasPlanResponse])
def list_saas_plans_endpoint(
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[SaasPlanResponse]:
    admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=principal.user_id,
        reason="list_saas_plans",
        request_id=request.headers.get("X-Request-ID"),
    )
    plans = list_saas_plans(session_factory, admin_ctx=admin_ctx)
    return [
        SaasPlanResponse(
            id=p.id,
            code=p.code,
            name=p.name,
            description=p.description,
            monthly_price=p.monthly_price,
            currency_code=p.currency_code,
            max_routers=p.max_routers,
            max_sites=p.max_sites,
            max_active_subscribers=p.max_active_subscribers,
            features_json=p.features_json,
            is_active=p.is_active,
        )
        for p in plans
    ]


@platform_tenants_router.post(
    "/tenants",
    response_model=TenantWorkspaceResponse,
    status_code=status.HTTP_201_CREATED,
)
def onboard_tenant_endpoint(
    payload: OnboardTenantRequest,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> TenantWorkspaceResponse:
    admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=principal.user_id,
        reason=f"onboard_tenant:{payload.slug}",
        request_id=request.headers.get("X-Request-ID"),
    )
    try:
        tenant, settings, sub, plan = onboard_tenant(
            session_factory,
            admin_ctx=admin_ctx,
            name=payload.name,
            slug=payload.slug,
            country_code=payload.country_code,
            currency_code=payload.currency_code,
            timezone=payload.timezone,
            saas_plan_code=payload.saas_plan_code,
            subscription_status=payload.subscription_status,
            owner_email=str(payload.owner_email),
            owner_full_name=payload.owner_full_name,
            owner_password=payload.owner_password,
            support_email=str(payload.support_email) if payload.support_email else None,
            support_phone_e164=payload.support_phone_e164,
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    sub_resp = _to_sub_response((sub, plan))
    return TenantWorkspaceResponse(
        tenant=_to_tenant_summary(tenant, (sub, plan)),
        settings=_to_settings_response(settings),
        subscription=sub_resp,
    )


@platform_tenants_router.get("/tenants", response_model=list[TenantSummaryResponse])
def list_tenants_endpoint(
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[TenantSummaryResponse]:
    admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=principal.user_id,
        reason="list_all_tenants",
        request_id=request.headers.get("X-Request-ID"),
    )
    rows = list_all_tenants(session_factory, admin_ctx=admin_ctx)
    return [_to_tenant_summary(t, sub_tuple) for t, sub_tuple in rows]


@platform_tenants_router.patch(
    "/tenants/{tenant_id}/status",
    response_model=TenantSummaryResponse,
)
def update_tenant_status_endpoint(
    tenant_id: UUID,
    payload: UpdateTenantStatusRequest,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> TenantSummaryResponse:
    admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=principal.user_id,
        reason=payload.reason,
        request_id=request.headers.get("X-Request-ID"),
    )
    try:
        tenant, sub_tuple = update_tenant_status(
            session_factory,
            admin_ctx=admin_ctx,
            tenant_id=tenant_id,
            new_status=payload.status,
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    return _to_tenant_summary(tenant, sub_tuple)


@platform_tenants_router.put(
    "/tenants/{tenant_id}/subscription",
    response_model=TenantSubscriptionResponse,
)
def update_tenant_subscription_endpoint(
    tenant_id: UUID,
    payload: UpdateTenantSubscriptionRequest,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> TenantSubscriptionResponse:
    admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=principal.user_id,
        reason=payload.reason,
        request_id=request.headers.get("X-Request-ID"),
    )
    try:
        sub, plan = update_tenant_subscription(
            session_factory,
            admin_ctx=admin_ctx,
            tenant_id=tenant_id,
            saas_plan_code=payload.saas_plan_code,
            new_status=payload.status,
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    resp = _to_sub_response((sub, plan))
    assert resp is not None
    return resp


@tenants_router.get("/me", response_model=TenantWorkspaceResponse)
def get_my_tenant(
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("tenants.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> TenantWorkspaceResponse:
    try:
        tenant, settings, sub_tuple = get_current_tenant_workspace(
            session_factory,
            tenant_ctx=tenant_ctx,
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    return TenantWorkspaceResponse(
        tenant=_to_tenant_summary(tenant, sub_tuple),
        settings=_to_settings_response(settings),
        subscription=_to_sub_response(sub_tuple),
    )


@tenants_router.patch("/me/settings", response_model=TenantSettingsResponse)
def patch_my_tenant_settings(
    payload: TenantSettingsUpdateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("tenants.manage")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> TenantSettingsResponse:
    updates = payload.model_dump(exclude_unset=True)
    if "support_email" in updates and updates["support_email"] is not None:
        updates["support_email"] = str(updates["support_email"])

    settings = update_current_tenant_settings(
        session_factory,
        tenant_ctx=tenant_ctx,
        updates=updates,
        request_id=request.headers.get("X-Request-ID"),
    )
    return _to_settings_response(settings)
