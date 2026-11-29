import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.analytics import analytics_router
from app.api.v1.auth import platform_router, rbac_router
from app.api.v1.auth import router as auth_router
from app.api.v1.catalog import (
    bandwidth_profiles_router,
    customers_router,
    internet_packages_router,
    network_sites_router,
)
from app.api.v1.health import router as health_router
from app.api.v1.incidents import incidents_router
from app.api.v1.ops import ops_router
from app.api.v1.payments import payments_router
from app.api.v1.radius import network_sessions_router, radius_router
from app.api.v1.routers import routers_router
from app.api.v1.subscriptions import subscriptions_router
from app.api.v1.tenants import platform_tenants_router, tenants_router
from app.api.v1.vouchers import portal_router, vouchers_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or get_settings()
    configure_logging(app_settings.log_level)

    app = FastAPI(
        title=app_settings.app_name,
        version=app_settings.app_version,
        openapi_url=f"{app_settings.api_v1_prefix}/openapi.json",
        docs_url=f"{app_settings.api_v1_prefix}/docs",
        redoc_url=f"{app_settings.api_v1_prefix}/redoc",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-Request-ID",
            "Idempotency-Key",
            "X-CSRF-Token",
            "X-Portal-Status-Token",
            "X-Portal-Claim-Token",
            "X-Claim-Idempotency-Key",
        ],
    )

    @app.middleware("http")
    async def request_id_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    app.include_router(health_router, prefix=app_settings.api_v1_prefix)
    app.include_router(auth_router, prefix=app_settings.api_v1_prefix)
    app.include_router(rbac_router, prefix=app_settings.api_v1_prefix)
    app.include_router(platform_router, prefix=app_settings.api_v1_prefix)
    app.include_router(tenants_router, prefix=app_settings.api_v1_prefix)
    app.include_router(platform_tenants_router, prefix=app_settings.api_v1_prefix)
    app.include_router(network_sites_router, prefix=app_settings.api_v1_prefix)
    app.include_router(customers_router, prefix=app_settings.api_v1_prefix)
    app.include_router(bandwidth_profiles_router, prefix=app_settings.api_v1_prefix)
    app.include_router(internet_packages_router, prefix=app_settings.api_v1_prefix)
    app.include_router(routers_router, prefix=app_settings.api_v1_prefix)
    app.include_router(radius_router, prefix=app_settings.api_v1_prefix)
    app.include_router(network_sessions_router, prefix=app_settings.api_v1_prefix)
    app.include_router(vouchers_router, prefix=app_settings.api_v1_prefix)
    app.include_router(portal_router, prefix=app_settings.api_v1_prefix)
    app.include_router(payments_router, prefix=app_settings.api_v1_prefix)
    app.include_router(subscriptions_router, prefix=app_settings.api_v1_prefix)
    app.include_router(ops_router, prefix=app_settings.api_v1_prefix)
    app.include_router(incidents_router, prefix=app_settings.api_v1_prefix)
    app.include_router(analytics_router, prefix=app_settings.api_v1_prefix)

    if settings is not None:
        app.dependency_overrides[get_settings] = lambda: app_settings

    return app


app = create_app()
