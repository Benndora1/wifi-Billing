import logging
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel
from sqlalchemy import Engine

from app.core.config import Settings, get_settings
from app.db.session import get_engine
from app.modules.identity.dependencies import AuthenticatedPrincipal, require_platform_admin
from app.modules.monitoring.health_service import (
    ComponentHealth,
    HealthClassification,
    check_application_health,
    classify_overall_health,
    inspect_sqlalchemy_pool,
    probe_background_infrastructure,
    probe_postgresql,
    probe_redis,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/health", tags=["health"])

ComponentState = Literal["ok", "unavailable"]


def get_health_db_engine() -> Engine:
    return get_engine()


class HealthChecks(BaseModel):
    database: ComponentState
    redis: ComponentState


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    classification: HealthClassification
    service: str
    version: str
    environment: str
    timestamp: datetime
    checks: HealthChecks


class LivenessResponse(BaseModel):
    status: Literal["ok"]
    classification: Literal["HEALTHY"] = "HEALTHY"
    service: str
    timestamp: datetime


class ReadinessComponentSummary(BaseModel):
    name: str
    status: HealthClassification
    latency_ms: float | None = None


class ReadinessResponse(BaseModel):
    ready: bool
    status: HealthClassification
    service: str
    timestamp: datetime
    components: list[ReadinessComponentSummary]


class DependencyHealthItem(BaseModel):
    name: str
    status: HealthClassification
    latency_ms: float | None = None
    last_successful_check: datetime | None = None
    error: str | None = None
    details: dict[str, Any] | None = None


class DependenciesHealthResponse(BaseModel):
    status: HealthClassification
    service: str
    version: str
    environment: str
    timestamp: datetime
    components: list[DependencyHealthItem]


def check_database(settings: Settings) -> ComponentState:
    result = probe_postgresql(settings)
    return "ok" if result.status != "UNAVAILABLE" else "unavailable"


def check_redis(settings: Settings) -> ComponentState:
    result = probe_redis(settings)
    return "ok" if result.status != "UNAVAILABLE" else "unavailable"


def _to_dependency_item(comp: ComponentHealth) -> DependencyHealthItem:
    return DependencyHealthItem(
        name=comp.name,
        status=comp.status,
        latency_ms=comp.latency_ms,
        last_successful_check=comp.last_successful_check,
        error=comp.error,
        details=comp.details,
    )


@router.get("/live", response_model=LivenessResponse)
def liveness(settings: Annotated[Settings, Depends(get_settings)]) -> LivenessResponse:
    """Process liveness probe; never fails due to transient external dependency outages."""
    return LivenessResponse(
        status="ok",
        classification="HEALTHY",
        service=settings.app_name,
        timestamp=datetime.now(UTC),
    )


@router.get("/ready", response_model=ReadinessResponse)
def readiness(
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    engine: Annotated[Engine, Depends(get_health_db_engine)],
) -> ReadinessResponse:
    """Public readiness probe; returns minimal sanitized component states without internals."""
    db_comp = probe_postgresql(settings, engine=engine)
    pool_comp = inspect_sqlalchemy_pool(engine)
    redis_comp = probe_redis(settings)
    components = [db_comp, pool_comp, redis_comp]
    overall = classify_overall_health(components)
    is_ready = overall == "HEALTHY"

    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessResponse(
        ready=is_ready,
        status=overall,
        service=settings.app_name,
        timestamp=datetime.now(UTC),
        components=[
            ReadinessComponentSummary(
                name=c.name,
                status=c.status,
                latency_ms=c.latency_ms,
            )
            for c in components
        ],
    )


@router.get("", response_model=HealthResponse)
def health(
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    db_status = check_database(settings)
    redis_status = check_redis(settings)
    overall: Literal["ok", "degraded"] = (
        "ok" if db_status == "ok" and redis_status == "ok" else "degraded"
    )
    if db_status == "unavailable":
        classification: HealthClassification = "UNAVAILABLE"
    elif redis_status == "unavailable":
        classification = "DEGRADED"
    else:
        classification = "HEALTHY"

    if overall != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return HealthResponse(
        status=overall,
        classification=classification,
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        timestamp=datetime.now(UTC),
        checks=HealthChecks(database=db_status, redis=redis_status),
    )


@router.get("/dependencies", response_model=DependenciesHealthResponse)
def dependencies_health(
    response: Response,
    _admin: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    settings: Annotated[Settings, Depends(get_settings)],
    engine: Annotated[Engine, Depends(get_health_db_engine)],
) -> DependenciesHealthResponse:
    """Platform-admin-only operational diagnostics with latency, pool stats & sanitized errors."""
    app_comp = check_application_health(settings)
    db_comp = probe_postgresql(settings, engine=engine)
    pool_comp = inspect_sqlalchemy_pool(engine)
    redis_comp = probe_redis(settings)
    bg_comp = probe_background_infrastructure(
        settings,
        db_health=db_comp,
        redis_health=redis_comp,
        engine=engine,
    )
    components = [app_comp, db_comp, pool_comp, redis_comp, bg_comp]
    overall = classify_overall_health(components)
    if overall == "UNAVAILABLE":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return DependenciesHealthResponse(
        status=overall,
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        timestamp=datetime.now(UTC),
        components=[_to_dependency_item(c) for c in components],
    )
