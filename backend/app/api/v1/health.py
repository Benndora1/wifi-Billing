import logging
from datetime import UTC, datetime
from typing import Annotated, Literal

import redis
from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/health", tags=["health"])

ComponentState = Literal["ok", "unavailable"]


class HealthChecks(BaseModel):
    database: ComponentState
    redis: ComponentState


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    service: str
    version: str
    environment: str
    timestamp: datetime
    checks: HealthChecks


class LivenessResponse(BaseModel):
    status: Literal["ok"]
    service: str
    timestamp: datetime


def check_database(settings: Settings) -> ComponentState:
    engine = create_engine(
        settings.database_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": int(max(1, settings.healthcheck_timeout_seconds))},
    )
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return "ok"
    except SQLAlchemyError:
        logger.warning("Database health check failed")
        return "unavailable"
    finally:
        engine.dispose()


def check_redis(settings: Settings) -> ComponentState:
    client = redis.Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=settings.healthcheck_timeout_seconds,
        socket_timeout=settings.healthcheck_timeout_seconds,
    )
    try:
        if client.ping():
            return "ok"
        return "unavailable"
    except redis.RedisError:
        logger.warning("Redis health check failed")
        return "unavailable"
    finally:
        client.close()  # type: ignore[no-untyped-call]


@router.get("/live", response_model=LivenessResponse)
def liveness(settings: Annotated[Settings, Depends(get_settings)]) -> LivenessResponse:
    return LivenessResponse(
        status="ok",
        service=settings.app_name,
        timestamp=datetime.now(UTC),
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

    if overall != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return HealthResponse(
        status=overall,
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        timestamp=datetime.now(UTC),
        checks=HealthChecks(database=db_status, redis=redis_status),
    )
