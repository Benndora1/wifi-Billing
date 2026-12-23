import logging
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import redis
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool, QueuePool

from app.core.config import Settings

logger = logging.getLogger(__name__)

HealthClassification = Literal["HEALTHY", "DEGRADED", "UNAVAILABLE"]

_PROCESS_STARTED_AT = datetime.now(UTC)
_SECRET_URL_RE = re.compile(r"[a-zA-Z0-9+.-]+://[^\s\"']+")
_HOST_PORT_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b")


def sanitize_infra_error(exc: BaseException | str, *, component: str) -> str:
    """Return a sanitized error summary that never leaks DSNs, passwords, or internal IPs."""
    if isinstance(exc, FuturesTimeoutError | TimeoutError):
        return f"{component} check timed out."
    if isinstance(exc, BaseException):
        exc_name = type(exc).__name__
        return f"{component} check failed ({exc_name})."
    cleaned = _SECRET_URL_RE.sub("[REDACTED_URI]", str(exc))
    cleaned = _HOST_PORT_RE.sub("[REDACTED_HOST]", cleaned)
    return cleaned[:160]


class HealthStateTracker:
    """Thread-safe in-process tracker for last successful component check timestamps."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_success: dict[str, datetime] = {}

    def record_success(self, component: str, at: datetime) -> datetime:
        with self._lock:
            self._last_success[component] = at
            return at

    def get_last_success(self, component: str) -> datetime | None:
        with self._lock:
            return self._last_success.get(component)


_GLOBAL_TRACKER = HealthStateTracker()
# Bounded process-wide probe executor + admission semaphore prevents thread/connection exhaustion
# if a dependency hangs repeatedly under concurrent health-check load.
_MAX_CONCURRENT_PROBES = 4
_HEALTH_PROBE_EXECUTOR = ThreadPoolExecutor(
    max_workers=_MAX_CONCURRENT_PROBES,
    thread_name_prefix="health-probe",
)
_HEALTH_PROBE_SEMAPHORE = threading.BoundedSemaphore(_MAX_CONCURRENT_PROBES)


def get_health_tracker() -> HealthStateTracker:
    return _GLOBAL_TRACKER


@dataclass(frozen=True, slots=True)
class ComponentHealth:
    name: str
    status: HealthClassification
    latency_ms: float | None
    last_successful_check: datetime | None
    error: str | None = None
    details: dict[str, Any] | None = None


def _run_bounded(
    fn: Callable[[], ComponentHealth], *, timeout_seconds: float, name: str
) -> ComponentHealth:
    """Run a dependency probe with strict wall-clock and concurrency bounds."""
    if not _HEALTH_PROBE_SEMAPHORE.acquire(blocking=False):
        logger.warning("Health probe pool saturated for component=%s", name)
        return ComponentHealth(
            name=name,
            status="UNAVAILABLE",
            latency_ms=0.0,
            last_successful_check=_GLOBAL_TRACKER.get_last_success(name),
            error=f"{name} probe skipped (probe pool saturated).",
        )

    def _wrapped() -> ComponentHealth:
        try:
            return fn()
        finally:
            _HEALTH_PROBE_SEMAPHORE.release()

    started = time.monotonic()
    try:
        future = _HEALTH_PROBE_EXECUTOR.submit(_wrapped)
    except Exception:
        _HEALTH_PROBE_SEMAPHORE.release()
        raise
    try:
        return future.result(timeout=timeout_seconds)
    except FuturesTimeoutError:
        # Intentionally do NOT release `_HEALTH_PROBE_SEMAPHORE` here: the permit stays held
        # until `_wrapped()` actually finishes, preventing unbounded queue/thread growth.
        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        logger.warning("Health check timed out for component=%s after %.1fms", name, elapsed_ms)
        return ComponentHealth(
            name=name,
            status="UNAVAILABLE",
            latency_ms=elapsed_ms,
            last_successful_check=_GLOBAL_TRACKER.get_last_success(name),
            error=f"{name} check timed out.",
        )


def check_application_health(settings: Settings) -> ComponentHealth:
    now = datetime.now(UTC)
    uptime_sec = round((now - _PROCESS_STARTED_AT).total_seconds(), 2)
    _GLOBAL_TRACKER.record_success("application", now)
    return ComponentHealth(
        name="application",
        status="HEALTHY",
        latency_ms=0.0,
        last_successful_check=now,
        details={
            "version": settings.app_version,
            "environment": settings.app_env,
            "uptime_seconds": uptime_sec,
        },
    )


def probe_postgresql(settings: Settings, *, engine: Engine | None = None) -> ComponentHealth:
    def _probe() -> ComponentHealth:
        started = time.monotonic()
        owns_engine = engine is None
        active_engine = engine or create_engine(
            settings.database_url,
            poolclass=NullPool,
            connect_args={"connect_timeout": int(max(1, settings.healthcheck_timeout_seconds))},
        )
        try:
            stmt_timeout_ms = int(max(500, settings.healthcheck_timeout_seconds * 1000))
            with active_engine.connect() as conn, conn.begin():
                conn.execute(
                    text("SELECT set_config('statement_timeout', :ms, true)"),
                    {"ms": str(stmt_timeout_ms)},
                )
                conn.execute(text("SELECT 1"))
            latency_ms = round((time.monotonic() - started) * 1000.0, 2)
            now = datetime.now(UTC)
            _GLOBAL_TRACKER.record_success("postgresql", now)
            status: HealthClassification = (
                "DEGRADED"
                if latency_ms > (settings.healthcheck_timeout_seconds * 750.0)
                else "HEALTHY"
            )
            return ComponentHealth(
                name="postgresql",
                status=status,
                latency_ms=latency_ms,
                last_successful_check=now,
            )
        except SQLAlchemyError as exc:
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            logger.warning("PostgreSQL health probe failed: %s", type(exc).__name__)
            return ComponentHealth(
                name="postgresql",
                status="UNAVAILABLE",
                latency_ms=elapsed_ms,
                last_successful_check=_GLOBAL_TRACKER.get_last_success("postgresql"),
                error=sanitize_infra_error(exc, component="postgresql"),
            )
        finally:
            if owns_engine:
                active_engine.dispose()

    return _run_bounded(
        _probe,
        timeout_seconds=settings.healthcheck_timeout_seconds,
        name="postgresql",
    )


def inspect_sqlalchemy_pool(engine: Engine) -> ComponentHealth:
    now = datetime.now(UTC)
    pool = engine.pool
    if not isinstance(pool, QueuePool):
        _GLOBAL_TRACKER.record_success("sqlalchemy_pool", now)
        return ComponentHealth(
            name="sqlalchemy_pool",
            status="HEALTHY",
            latency_ms=0.0,
            last_successful_check=now,
            details={"pool_type": type(pool).__name__},
        )

    pool_size = pool.size()
    checked_in = pool.checkedin()
    checked_out = pool.checkedout()
    overflow = pool.overflow()
    max_overflow = getattr(pool, "_max_overflow", 0)
    total_capacity = max(1, pool_size + max(0, max_overflow))
    utilization_pct = round((checked_out / total_capacity) * 100.0, 1)

    if checked_out >= total_capacity:
        pool_status: HealthClassification = "UNAVAILABLE"
        error_msg: str | None = "SQLAlchemy connection pool exhausted."
    elif utilization_pct >= 80.0:
        pool_status = "DEGRADED"
        error_msg = "SQLAlchemy connection pool utilization above 80%."
    else:
        pool_status = "HEALTHY"
        error_msg = None
        _GLOBAL_TRACKER.record_success("sqlalchemy_pool", now)

    return ComponentHealth(
        name="sqlalchemy_pool",
        status=pool_status,
        latency_ms=0.0,
        last_successful_check=_GLOBAL_TRACKER.get_last_success("sqlalchemy_pool"),
        error=error_msg,
        details={
            "pool_size": pool_size,
            "checked_in": checked_in,
            "checked_out": checked_out,
            "overflow": overflow,
            "max_overflow": max_overflow,
            "total_capacity": total_capacity,
            "utilization_pct": utilization_pct,
        },
    )


def probe_redis(settings: Settings) -> ComponentHealth:
    def _probe() -> ComponentHealth:
        started = time.monotonic()
        client = redis.Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=settings.healthcheck_timeout_seconds,
            socket_timeout=settings.healthcheck_timeout_seconds,
        )
        try:
            if client.ping():
                latency_ms = round((time.monotonic() - started) * 1000.0, 2)
                now = datetime.now(UTC)
                _GLOBAL_TRACKER.record_success("redis", now)
                status: HealthClassification = (
                    "DEGRADED"
                    if latency_ms > (settings.healthcheck_timeout_seconds * 750.0)
                    else "HEALTHY"
                )
                return ComponentHealth(
                    name="redis",
                    status=status,
                    latency_ms=latency_ms,
                    last_successful_check=now,
                )
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            return ComponentHealth(
                name="redis",
                status="UNAVAILABLE",
                latency_ms=elapsed_ms,
                last_successful_check=_GLOBAL_TRACKER.get_last_success("redis"),
                error="redis PING returned false.",
            )
        except redis.RedisError as exc:
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            logger.warning("Redis health probe failed: %s", type(exc).__name__)
            return ComponentHealth(
                name="redis",
                status="UNAVAILABLE",
                latency_ms=elapsed_ms,
                last_successful_check=_GLOBAL_TRACKER.get_last_success("redis"),
                error=sanitize_infra_error(exc, component="redis"),
            )
        finally:
            client.close()  # type: ignore[no-untyped-call]

    return _run_bounded(
        _probe,
        timeout_seconds=settings.healthcheck_timeout_seconds,
        name="redis",
    )


def probe_background_infrastructure(
    settings: Settings,
    *,
    db_health: ComponentHealth,
    redis_health: ComponentHealth,
    engine: Engine | None = None,
) -> ComponentHealth:
    """Verify Redis broker and PostgreSQL scheduler discovery availability (no BYPASSRLS)."""
    if redis_health.status == "UNAVAILABLE" and db_health.status == "UNAVAILABLE":
        return ComponentHealth(
            name="background_infrastructure",
            status="UNAVAILABLE",
            latency_ms=0.0,
            last_successful_check=_GLOBAL_TRACKER.get_last_success("background_infrastructure"),
            error="Both Redis broker and PostgreSQL scheduler queue are unavailable.",
        )

    def _probe() -> ComponentHealth:
        started = time.monotonic()
        owns_engine = engine is None
        active_engine = engine or create_engine(
            settings.database_url,
            poolclass=NullPool,
            connect_args={"connect_timeout": int(max(1, settings.healthcheck_timeout_seconds))},
        )
        try:
            with active_engine.connect() as conn:
                conn.execute(
                    text("SELECT tenant_id FROM public.app_list_tenants_with_pending_outbox(1)")
                ).all()
            latency_ms = round((time.monotonic() - started) * 1000.0, 2)
            now = datetime.now(UTC)
            if redis_health.status == "UNAVAILABLE":
                return ComponentHealth(
                    name="background_infrastructure",
                    status="DEGRADED",
                    latency_ms=latency_ms,
                    last_successful_check=_GLOBAL_TRACKER.get_last_success(
                        "background_infrastructure"
                    ),
                    error="Redis broker unavailable; PostgreSQL scheduler queue reachable.",
                )
            _GLOBAL_TRACKER.record_success("background_infrastructure", now)
            return ComponentHealth(
                name="background_infrastructure",
                status="HEALTHY",
                latency_ms=latency_ms,
                last_successful_check=now,
                details={"broker": "redis", "scheduler_discovery": "ok"},
            )
        except SQLAlchemyError as exc:
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            return ComponentHealth(
                name="background_infrastructure",
                status="UNAVAILABLE",
                latency_ms=elapsed_ms,
                last_successful_check=_GLOBAL_TRACKER.get_last_success("background_infrastructure"),
                error=sanitize_infra_error(exc, component="background_infrastructure"),
            )
        finally:
            if owns_engine:
                active_engine.dispose()

    return _run_bounded(
        _probe,
        timeout_seconds=settings.healthcheck_timeout_seconds,
        name="background_infrastructure",
    )


def classify_overall_health(components: list[ComponentHealth]) -> HealthClassification:
    statuses = {c.status for c in components}
    if "UNAVAILABLE" in statuses:
        # PostgreSQL or pool exhaustion makes the service UNAVAILABLE; Redis alone is DEGRADED.
        for comp in components:
            if comp.name in ("postgresql", "sqlalchemy_pool") and comp.status == "UNAVAILABLE":
                return "UNAVAILABLE"
        return "DEGRADED"
    if "DEGRADED" in statuses:
        return "DEGRADED"
    return "HEALTHY"
