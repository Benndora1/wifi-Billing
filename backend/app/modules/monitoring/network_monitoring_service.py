"""Read-only network infrastructure monitoring and bounded router health polling (M11.5).

Architecture & security guarantees:
- Passive monitoring endpoints are strictly read-only against existing tables
  (`network.routers`, `network.network_sites`, `network.router_health_metrics`,
  `network.router_credentials`, `network.network_sessions`, `radius.nas`,
  `public.disconnect_attempts`, `public.accounting_event_receipts`,
  `public.accounting_anomalies`). Zero duplicate tables.
- Every tenant data query executes inside `tenant_scoped_transaction` under
  PostgreSQL RLS + FORCE ROW LEVEL SECURITY. Zero routine BYPASSRLS.
- Zero N+1 queries: all fleet & page queries use batched `IN (...)` / `GROUP BY` /
  window-function queries.
- Never exposes credentials, ciphertext, nonces, passwords, or shared secrets.
  All errors pass through `sanitize_infra_error(...)`.
- Active router polling is bounded by `batch_size`, `max_routers`, `max_concurrency`,
  and per-check timeout, reuses `run_router_health_check(...)` (network I/O strictly
  outside DB transactions), and prevents overlapping checks for the same router via
  non-blocking Redis NX lock with in-process fallback.
- Never performs router configuration mutations, restarts, disconnections, or alerts.
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

import redis
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.integrations.routers.base import RouterAdapter
from app.modules.identity.service import AuthError
from app.modules.monitoring.health_service import sanitize_infra_error
from app.modules.network.models import (
    NetworkSession,
    NetworkSite,
    Router,
    RouterCredential,
    RouterHealthMetric,
)
from app.modules.network.router_service import (
    RouterPollLeaseLostError,
    run_router_health_check,
)
from app.modules.radius.models import RadiusNas
from app.modules.subscriptions.models import (
    AccountingAnomaly,
    AccountingEventReceipt,
    DisconnectAttempt,
)

logger = logging.getLogger(__name__)

_POLL_LOCK_GUARD = threading.Lock()
_INFLIGHT_ROUTER_POLLS: set[tuple[UUID, UUID]] = set()
_LUA_RENEW_LOCK = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('expire', KEYS[1], tonumber(ARGV[2]))
else
    return 0
end
"""
_LUA_RELEASE_LOCK = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
else
    return 0
end
"""


def _sanitize_opt_error(raw: str | None, *, component: str = "router") -> str | None:
    if raw is None or not raw.strip():
        return None
    return sanitize_infra_error(raw, component=component)


def _close_redis_client(client: redis.Redis | None) -> None:
    if client is not None:
        close_fn: Any = getattr(client, "close", None)
        if callable(close_fn):
            with suppress(Exception):
                close_fn()


LockAcquireStatus = Literal["ACQUIRED", "IN_PROGRESS", "LOCK_UNAVAILABLE"]
LockRenewStatus = Literal["RENEWED", "OWNERSHIP_LOST", "TRANSIENT_ERROR"]


def _renew_router_poll_lock(
    *,
    redis_url: str,
    tenant_id: UUID,
    router_id: UUID,
    token: str,
    ttl_seconds: int,
) -> LockRenewStatus:
    """Atomically renew Redis lock TTL ONLY if the ownership token still matches.

    Distinguishes:
    - RENEWED: token verified and TTL extended.
    - OWNERSHIP_LOST: Redis confirmed our token no longer owns the key.
    - TRANSIENT_ERROR: Redis unavailable/timeout (eligible for bounded retry within TTL).
    """
    redis_key = f"wiflow:router_poll_lock:{tenant_id}:{router_id}"
    client: redis.Redis | None = None
    try:
        client = redis.Redis.from_url(
            redis_url,
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
            decode_responses=True,
        )
        res: Any = client.eval(_LUA_RENEW_LOCK, 1, redis_key, token, str(max(1, ttl_seconds)))
        return "RENEWED" if res == 1 else "OWNERSHIP_LOST"
    except Exception:
        return "TRANSIENT_ERROR"
    finally:
        _close_redis_client(client)


class _RouterPollLockLease:
    """Manages a distributed Redis router poll lock with ownership-verified background renewal.

    - Retries transient Redis errors while within the remaining TTL headroom.
    - Marks `is_lost = True` immediately on explicit OWNERSHIP_LOST or once TTL expires
      without a successful renewal, allowing the active health check to abort safely before
      persisting stale results.
    """

    def __init__(
        self,
        *,
        redis_url: str,
        tenant_id: UUID,
        router_id: UUID,
        token: str,
        ttl_seconds: int,
        client: redis.Redis,
    ) -> None:
        self.redis_url = redis_url
        self.tenant_id = tenant_id
        self.router_id = router_id
        self.token = token
        self.ttl_seconds = max(1, ttl_seconds)
        self._client = client
        self._stop_event = threading.Event()
        self._lost_event = threading.Event()
        self._last_renewed_mono = time.monotonic()
        self._renew_thread: threading.Thread | None = None

    @property
    def is_lost(self) -> bool:
        return self._lost_event.is_set()

    def verify_owned_now(self) -> bool:
        """Synchronously verify & extend Redis lock ownership immediately before TX2 commit.

        Fail-closed: returns True ONLY if Redis confirms our token still owns the lock.
        On OWNERSHIP_LOST or TRANSIENT_ERROR, marks the lease lost and returns False so TX2
        rolls back cleanly without persisting stale state.
        """
        if self._lost_event.is_set():
            return False
        outcome = _renew_router_poll_lock(
            redis_url=self.redis_url,
            tenant_id=self.tenant_id,
            router_id=self.router_id,
            token=self.token,
            ttl_seconds=self.ttl_seconds,
        )
        if outcome == "RENEWED":
            self._last_renewed_mono = time.monotonic()
            return True
        self._lost_event.set()
        logger.warning(
            "Pre-commit lease verification failed (%s) for tenant=%s router=%s; aborting TX2.",
            outcome,
            self.tenant_id,
            self.router_id,
        )
        return False

    def start_renewal(self) -> None:
        normal_interval = max(0.2, self.ttl_seconds / 3.0)
        retry_interval = min(normal_interval, 0.2)

        def _loop() -> None:
            wait_sec = normal_interval
            while not self._stop_event.wait(timeout=wait_sec):
                outcome = _renew_router_poll_lock(
                    redis_url=self.redis_url,
                    tenant_id=self.tenant_id,
                    router_id=self.router_id,
                    token=self.token,
                    ttl_seconds=self.ttl_seconds,
                )
                if outcome == "RENEWED":
                    self._last_renewed_mono = time.monotonic()
                    wait_sec = normal_interval
                elif outcome == "OWNERSHIP_LOST":
                    self._lost_event.set()
                    logger.warning(
                        "Router poll lock ownership lost for tenant=%s router=%s; marking lost.",
                        self.tenant_id,
                        self.router_id,
                    )
                    break
                else:
                    # TRANSIENT_ERROR: retry within remaining TTL headroom; mark lost if expired.
                    elapsed = time.monotonic() - self._last_renewed_mono
                    if elapsed >= self.ttl_seconds:
                        self._lost_event.set()
                        logger.warning(
                            "Router poll lock renewal failed past TTL (%.2fs >= %ds) "
                            "for tenant=%s router=%s; marking lease lost.",
                            elapsed,
                            self.ttl_seconds,
                            self.tenant_id,
                            self.router_id,
                        )
                        break
                    logger.warning(
                        "Transient Redis error renewing router poll lock for tenant=%s router=%s; "
                        "retrying within TTL headroom.",
                        self.tenant_id,
                        self.router_id,
                    )
                    wait_sec = retry_interval

        self._renew_thread = threading.Thread(
            target=_loop,
            name=f"wiflow-poll-lock-renew-{str(self.router_id)[:8]}",
            daemon=True,
        )
        self._renew_thread.start()

    def release(self) -> None:
        self._stop_event.set()
        if self._renew_thread is not None:
            self._renew_thread.join(timeout=2.0)
            self._renew_thread = None
        _release_router_poll_lock(
            tenant_id=self.tenant_id,
            router_id=self.router_id,
            token=self.token,
            client=self._client,
        )


def _acquire_router_poll_lock(
    settings: Settings,
    *,
    tenant_id: UUID,
    router_id: UUID,
) -> tuple[LockAcquireStatus, _RouterPollLockLease | None]:
    """Acquire non-blocking distributed Redis NX lock (fail-closed if Redis is unavailable).

    Prevents cross-process and in-process overlapping health checks for the same router.
    Starts ownership-verified background TTL renewal so long-running health checks never
    lose their lock prematurely. Never falls back to uncoordinated in-process-only polling.
    """
    key_tuple = (tenant_id, router_id)
    with _POLL_LOCK_GUARD:
        if key_tuple in _INFLIGHT_ROUTER_POLLS:
            return "IN_PROGRESS", None
        _INFLIGHT_ROUTER_POLLS.add(key_tuple)

    token = uuid4().hex
    ttl_seconds = max(1, settings.router_poll_lock_ttl_seconds)
    redis_key = f"wiflow:router_poll_lock:{tenant_id}:{router_id}"
    client: redis.Redis | None = None
    try:
        client = redis.Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
            decode_responses=True,
        )
        acquired = client.set(
            redis_key,
            token,
            nx=True,
            ex=ttl_seconds,
        )
        if not acquired:
            _close_redis_client(client)
            with _POLL_LOCK_GUARD:
                _INFLIGHT_ROUTER_POLLS.discard(key_tuple)
            return "IN_PROGRESS", None
        lease = _RouterPollLockLease(
            redis_url=settings.redis_url,
            tenant_id=tenant_id,
            router_id=router_id,
            token=token,
            ttl_seconds=ttl_seconds,
            client=client,
        )
        lease.start_renewal()
        return "ACQUIRED", lease
    except Exception:
        # Fail-closed: do NOT proceed with uncoordinated polling when distributed lock is down.
        _close_redis_client(client)
        with _POLL_LOCK_GUARD:
            _INFLIGHT_ROUTER_POLLS.discard(key_tuple)
        logger.warning(
            "Distributed router poll lock unavailable for tenant=%s router=%s; failing closed.",
            tenant_id,
            router_id,
        )
        return "LOCK_UNAVAILABLE", None


def _release_router_poll_lock(
    *,
    tenant_id: UUID,
    router_id: UUID,
    token: str | None,
    client: redis.Redis | None,
) -> None:
    key_tuple = (tenant_id, router_id)
    redis_key = f"wiflow:router_poll_lock:{tenant_id}:{router_id}"
    try:
        if client is not None and token is not None:
            with suppress(Exception):
                client.eval(_LUA_RELEASE_LOCK, 1, redis_key, token)
            _close_redis_client(client)
    finally:
        with _POLL_LOCK_GUARD:
            _INFLIGHT_ROUTER_POLLS.discard(key_tuple)


def _is_health_check_stale(
    router: Router,
    *,
    stale_cutoff: datetime,
) -> bool:
    if router.status == "MAINTENANCE":
        return False
    if router.last_health_check_at is None:
        return True
    return router.last_health_check_at < stale_cutoff


def _resource_pressure_flags(
    metric: RouterHealthMetric | None,
    *,
    settings: Settings,
) -> tuple[bool, bool, bool]:
    if metric is None:
        return False, False, False
    cpu_p = (
        metric.cpu_load_pct is not None and metric.cpu_load_pct >= settings.router_cpu_warning_pct
    )
    mem_p = (
        metric.memory_used_pct is not None
        and metric.memory_used_pct >= settings.router_memory_warning_pct
    )
    lat_p = (
        metric.latency_ms is not None and metric.latency_ms >= settings.router_latency_warning_ms
    )
    return cpu_p, mem_p, lat_p


def _build_coa_window_summary(
    session: Session,
    *,
    tenant_id: UUID,
    window_hours: int,
    now: datetime,
    router_id: UUID | None = None,
) -> dict[str, Any]:
    window_start = now - timedelta(hours=max(1, window_hours))
    stmt = (
        select(
            DisconnectAttempt.outcome,
            func.count(DisconnectAttempt.id),
            func.avg(DisconnectAttempt.latency_ms),
        )
        .where(
            DisconnectAttempt.tenant_id == tenant_id,
            DisconnectAttempt.created_at >= window_start,
        )
        .group_by(DisconnectAttempt.outcome)
    )
    if router_id is not None:
        stmt = stmt.where(DisconnectAttempt.router_id == router_id)

    counts = {
        "ACKED": 0,
        "NAKED": 0,
        "TIMED_OUT": 0,
        "NETWORK_BLOCKED": 0,
        "ERROR": 0,
    }
    weighted_latency_sum = 0.0
    latency_weight = 0
    for outcome, cnt, avg_lat in session.execute(stmt).all():
        n = int(cnt)
        if outcome in counts:
            counts[outcome] = n
        if avg_lat is not None and n > 0:
            weighted_latency_sum += float(avg_lat) * n
            latency_weight += n

    total = sum(counts.values())
    ack_rate = round((counts["ACKED"] / total) * 100.0, 2) if total > 0 else None
    avg_latency = round(weighted_latency_sum / latency_weight, 2) if latency_weight > 0 else None

    return {
        "window_hours": max(1, window_hours),
        "window_start": window_start,
        "window_end": now,
        "total_attempts": total,
        "acked": counts["ACKED"],
        "naked": counts["NAKED"],
        "timed_out": counts["TIMED_OUT"],
        "network_blocked": counts["NETWORK_BLOCKED"],
        "error": counts["ERROR"],
        "ack_rate_pct": ack_rate,
        "avg_latency_ms": avg_latency,
    }


def _evaluate_nas_sync(
    router: Router,
    *,
    nas: RadiusNas | None,
    has_radius_secret: bool,
) -> tuple[bool, str | None]:
    """Authoritative NAS synchronization check using tenant_id, router_id & nas_identifier."""
    if not has_radius_secret:
        return False, "Missing active RADIUS_NAS_SECRET credential."
    if nas is None:
        return False, "No radius.nas entry mapped to this router."
    if nas.tenant_id != router.tenant_id or nas.router_id != router.id:
        return False, "radius.nas tenant/router mapping mismatch."
    expected_ip = str(router.nas_ip_address) if router.nas_ip_address else None
    if expected_ip and nas.nasname != expected_ip and nas.shortname != router.nas_identifier:
        return False, "radius.nas nasname/shortname diverges from router authoritative identifiers."
    return True, None


def _detect_reboot_from_consecutive_successes(
    metrics_desc: list[RouterHealthMetric],
) -> tuple[bool, datetime | None, int | None, int | None]:
    """Detect router reboot ONLY from consecutive successful measurements with uptime_seconds."""
    successful_asc = [
        m
        for m in reversed(metrics_desc)
        if m.status in ("ONLINE", "DEGRADED") and m.uptime_seconds is not None
    ]
    if len(successful_asc) < 2:
        return False, None, None, None

    # Check most recent consecutive pair first (or latest drop in window)
    for idx in range(len(successful_asc) - 1, 0, -1):
        prev_m = successful_asc[idx - 1]
        curr_m = successful_asc[idx]
        assert prev_m.uptime_seconds is not None and curr_m.uptime_seconds is not None
        if curr_m.uptime_seconds < prev_m.uptime_seconds:
            return True, curr_m.checked_at, prev_m.uptime_seconds, curr_m.uptime_seconds
    return False, None, None, None


# ---------------------------------------------------------------------------
# 1. Tenant Fleet & Site Health Summary (Read-Only, Zero N+1)
# ---------------------------------------------------------------------------
def get_tenant_network_summary(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    settings: Settings,
    coa_window_hours: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    eff_now = now or datetime.now(UTC)
    stale_cutoff = eff_now - timedelta(seconds=settings.router_health_stale_seconds)
    session_stale_cutoff = eff_now - timedelta(
        seconds=settings.network_session_interim_stale_seconds
    )
    eff_coa_hours = coa_window_hours or settings.coa_metrics_window_hours

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        routers = list(
            session.scalars(
                select(Router)
                .where(Router.tenant_id == tenant_ctx.tenant_id)
                .order_by(Router.name.asc(), Router.id.asc())
            ).all()
        )
        sites_map: dict[UUID, NetworkSite] = {
            s.id: s
            for s in session.scalars(
                select(NetworkSite).where(NetworkSite.tenant_id == tenant_ctx.tenant_id)
            ).all()
        }

        # Single window-function query for latest health metric per router (zero N+1)
        latest_metrics_map: dict[UUID, RouterHealthMetric] = {}
        if routers:
            ranked = (
                select(
                    RouterHealthMetric.id.label("mid"),
                    func.row_number()
                    .over(
                        partition_by=RouterHealthMetric.router_id,
                        order_by=(
                            RouterHealthMetric.checked_at.desc(),
                            RouterHealthMetric.id.desc(),
                        ),
                    )
                    .label("rn"),
                )
                .where(RouterHealthMetric.tenant_id == tenant_ctx.tenant_id)
                .subquery()
            )
            latest_rows = session.scalars(
                select(RouterHealthMetric)
                .join(ranked, RouterHealthMetric.id == ranked.c.mid)
                .where(ranked.c.rn == 1)
            ).all()
            latest_metrics_map = {m.router_id: m for m in latest_rows}

        # Active & suspected stale sessions (single aggregated query)
        last_activity_expr = func.coalesce(
            NetworkSession.last_interim_at,
            NetworkSession.started_at,
            NetworkSession.created_at,
        )
        sess_row = session.execute(
            select(
                func.count(NetworkSession.id),
                func.coalesce(
                    func.sum(case((last_activity_expr < session_stale_cutoff, 1), else_=0)),
                    0,
                ),
            ).where(
                NetworkSession.tenant_id == tenant_ctx.tenant_id,
                NetworkSession.status == "ACTIVE",
            )
        ).one()
        active_sessions = int(sess_row[0] or 0)
        suspected_stale_sessions = int(sess_row[1] or 0)

        open_anomalies = int(
            session.scalar(
                select(func.count(AccountingAnomaly.id)).where(
                    AccountingAnomaly.tenant_id == tenant_ctx.tenant_id,
                    AccountingAnomaly.resolution_status == "OPEN",
                )
            )
            or 0
        )
        coa_summary = _build_coa_window_summary(
            session,
            tenant_id=tenant_ctx.tenant_id,
            window_hours=eff_coa_hours,
            now=eff_now,
        )

    status_counts = {
        "ONLINE": 0,
        "DEGRADED": 0,
        "OFFLINE": 0,
        "REGISTERED": 0,
        "MAINTENANCE": 0,
    }
    stale_count = 0
    pressure_count = 0
    site_buckets: dict[UUID | None, dict[str, Any]] = {}

    for r in routers:
        status_counts[r.status] = status_counts.get(r.status, 0) + 1
        is_stale = _is_health_check_stale(r, stale_cutoff=stale_cutoff)
        if is_stale:
            stale_count += 1
        cpu_p, mem_p, lat_p = _resource_pressure_flags(
            latest_metrics_map.get(r.id), settings=settings
        )
        if r.status != "MAINTENANCE" and (cpu_p or mem_p or lat_p):
            pressure_count += 1

        bucket = site_buckets.get(r.site_id)
        if bucket is None:
            site_obj = sites_map.get(r.site_id) if r.site_id else None
            bucket = {
                "site_id": r.site_id,
                "site_name": site_obj.name if site_obj else "Unassigned",
                "site_code": site_obj.code if site_obj else None,
                "site_status": site_obj.status if site_obj else None,
                "total_routers": 0,
                "online": 0,
                "degraded": 0,
                "offline": 0,
                "registered": 0,
                "maintenance": 0,
                "stale_health_checks": 0,
            }
            site_buckets[r.site_id] = bucket
        bucket["total_routers"] += 1
        st_key = r.status.lower()
        if st_key in bucket:
            bucket[st_key] += 1
        if is_stale:
            bucket["stale_health_checks"] += 1

    non_maint = len(routers) - status_counts["MAINTENANCE"]
    if non_maint > 0 and status_counts["OFFLINE"] == non_maint:
        overall_status = "UNAVAILABLE"
    elif (
        status_counts["OFFLINE"] > 0
        or status_counts["DEGRADED"] > 0
        or stale_count > 0
        or pressure_count > 0
        or open_anomalies > 0
    ):
        overall_status = "DEGRADED"
    else:
        overall_status = "HEALTHY"

    sites_list = sorted(site_buckets.values(), key=lambda b: str(b["site_name"]))
    return {
        "tenant_id": tenant_ctx.tenant_id,
        "evaluated_at": eff_now,
        "overall_status": overall_status,
        "total_routers": len(routers),
        "online_routers": status_counts["ONLINE"],
        "degraded_routers": status_counts["DEGRADED"],
        "offline_routers": status_counts["OFFLINE"],
        "registered_routers": status_counts["REGISTERED"],
        "maintenance_routers": status_counts["MAINTENANCE"],
        "stale_health_check_routers": stale_count,
        "resource_pressure_routers": pressure_count,
        "active_sessions": active_sessions,
        "suspected_stale_sessions": suspected_stale_sessions,
        "suspected_stale_session_threshold_seconds": settings.network_session_interim_stale_seconds,
        "open_accounting_anomalies": open_anomalies,
        "coa_summary": coa_summary,
        "sites": sites_list,
    }


# ---------------------------------------------------------------------------
# 2. Paginated Monitored Routers List (Read-Only, Batched, Zero N+1)
# ---------------------------------------------------------------------------
def list_tenant_monitored_routers(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    settings: Settings,
    status_filter: str | None = None,
    site_id: UUID | None = None,
    only_unhealthy: bool = False,
    limit: int = 50,
    offset: int = 0,
    now: datetime | None = None,
) -> dict[str, Any]:
    eff_now = now or datetime.now(UTC)
    eff_limit = max(1, min(limit, 200))
    eff_offset = max(0, offset)
    stale_cutoff = eff_now - timedelta(seconds=settings.router_health_stale_seconds)
    session_stale_cutoff = eff_now - timedelta(
        seconds=settings.network_session_interim_stale_seconds
    )
    coa_window_start = eff_now - timedelta(hours=settings.coa_metrics_window_hours)

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        base_stmt = select(Router).where(Router.tenant_id == tenant_ctx.tenant_id)
        if status_filter:
            base_stmt = base_stmt.where(Router.status == status_filter)
        if site_id is not None:
            base_stmt = base_stmt.where(Router.site_id == site_id)

        routers = list(
            session.scalars(base_stmt.order_by(Router.name.asc(), Router.id.asc())).all()
        )
        router_ids = [r.id for r in routers]
        if not router_ids:
            return {
                "tenant_id": tenant_ctx.tenant_id,
                "evaluated_at": eff_now,
                "total": 0,
                "limit": eff_limit,
                "offset": eff_offset,
                "items": [],
            }

        site_ids = list({r.site_id for r in routers if r.site_id is not None})
        sites_map: dict[UUID, NetworkSite] = {}
        if site_ids:
            sites_map = {
                s.id: s
                for s in session.scalars(
                    select(NetworkSite).where(
                        NetworkSite.tenant_id == tenant_ctx.tenant_id,
                        NetworkSite.id.in_(site_ids),
                    )
                ).all()
            }

        # Batched latest health metric per router
        ranked = (
            select(
                RouterHealthMetric.id.label("mid"),
                func.row_number()
                .over(
                    partition_by=RouterHealthMetric.router_id,
                    order_by=(
                        RouterHealthMetric.checked_at.desc(),
                        RouterHealthMetric.id.desc(),
                    ),
                )
                .label("rn"),
            )
            .where(
                RouterHealthMetric.tenant_id == tenant_ctx.tenant_id,
                RouterHealthMetric.router_id.in_(router_ids),
            )
            .subquery()
        )
        latest_metrics_map: dict[UUID, RouterHealthMetric] = {
            m.router_id: m
            for m in session.scalars(
                select(RouterHealthMetric)
                .join(ranked, RouterHealthMetric.id == ranked.c.mid)
                .where(ranked.c.rn == 1)
            ).all()
        }

        # Batched active & suspected stale sessions per router
        last_activity_expr = func.coalesce(
            NetworkSession.last_interim_at,
            NetworkSession.started_at,
            NetworkSession.created_at,
        )
        sessions_by_router: dict[UUID, tuple[int, int]] = {}
        for rid, total_s, stale_s in session.execute(
            select(
                NetworkSession.router_id,
                func.count(NetworkSession.id),
                func.coalesce(
                    func.sum(case((last_activity_expr < session_stale_cutoff, 1), else_=0)),
                    0,
                ),
            )
            .where(
                NetworkSession.tenant_id == tenant_ctx.tenant_id,
                NetworkSession.router_id.in_(router_ids),
                NetworkSession.status == "ACTIVE",
            )
            .group_by(NetworkSession.router_id)
        ).all():
            sessions_by_router[rid] = (int(total_s or 0), int(stale_s or 0))

        # Batched open anomalies per router
        anomalies_by_router: dict[UUID, int] = {
            rid: int(cnt)
            for rid, cnt in session.execute(
                select(AccountingAnomaly.router_id, func.count(AccountingAnomaly.id))
                .where(
                    AccountingAnomaly.tenant_id == tenant_ctx.tenant_id,
                    AccountingAnomaly.router_id.in_(router_ids),
                    AccountingAnomaly.resolution_status == "OPEN",
                )
                .group_by(AccountingAnomaly.router_id)
            ).all()
        }

        # Batched CoA attempts & failures per router within explicit window
        coa_by_router: dict[UUID, tuple[int, int]] = {}
        for rid, total_c, fail_c in session.execute(
            select(
                DisconnectAttempt.router_id,
                func.count(DisconnectAttempt.id),
                func.coalesce(
                    func.sum(case((DisconnectAttempt.outcome != "ACKED", 1), else_=0)),
                    0,
                ),
            )
            .where(
                DisconnectAttempt.tenant_id == tenant_ctx.tenant_id,
                DisconnectAttempt.router_id.in_(router_ids),
                DisconnectAttempt.created_at >= coa_window_start,
            )
            .group_by(DisconnectAttempt.router_id)
        ).all():
            coa_by_router[rid] = (int(total_c or 0), int(fail_c or 0))

    items: list[dict[str, Any]] = []
    for r in routers:
        metric = latest_metrics_map.get(r.id)
        is_stale = _is_health_check_stale(r, stale_cutoff=stale_cutoff)
        cpu_p, mem_p, lat_p = _resource_pressure_flags(metric, settings=settings)
        active_s, stale_s = sessions_by_router.get(r.id, (0, 0))
        open_anom = anomalies_by_router.get(r.id, 0)
        coa_total, coa_fail = coa_by_router.get(r.id, (0, 0))
        is_unhealthy = r.status != "MAINTENANCE" and (
            r.status in ("OFFLINE", "DEGRADED")
            or is_stale
            or cpu_p
            or mem_p
            or lat_p
            or open_anom > 0
        )
        if only_unhealthy and not is_unhealthy:
            continue
        site_obj = sites_map.get(r.site_id) if r.site_id else None
        items.append(
            {
                "router_id": r.id,
                "name": r.name,
                "vendor": r.vendor,
                "site_id": r.site_id,
                "site_name": site_obj.name if site_obj else None,
                "nas_identifier": r.nas_identifier,
                "status": r.status,
                "is_unhealthy": is_unhealthy,
                "health_check_stale": is_stale,
                "last_seen_at": r.last_seen_at,
                "last_health_check_at": r.last_health_check_at,
                "last_health_error": _sanitize_opt_error(r.last_health_error),
                "latest_latency_ms": metric.latency_ms if metric else None,
                "latest_cpu_load_pct": metric.cpu_load_pct if metric else None,
                "latest_memory_used_pct": metric.memory_used_pct if metric else None,
                "latest_uptime_seconds": metric.uptime_seconds if metric else None,
                "cpu_pressure": cpu_p,
                "memory_pressure": mem_p,
                "latency_pressure": lat_p,
                "active_sessions": active_s,
                "suspected_stale_sessions": stale_s,
                "open_accounting_anomalies": open_anom,
                "coa_attempts_in_window": coa_total,
                "coa_failures_in_window": coa_fail,
            }
        )

    total = len(items)
    page = items[eff_offset : eff_offset + eff_limit]
    return {
        "tenant_id": tenant_ctx.tenant_id,
        "evaluated_at": eff_now,
        "total": total,
        "limit": eff_limit,
        "offset": eff_offset,
        "items": page,
    }


# ---------------------------------------------------------------------------
# 3. Detailed Per-Router Operational Diagnostics (Read-Only, Zero Secrets)
# ---------------------------------------------------------------------------
def get_tenant_router_diagnostics(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    settings: Settings,
    router_id: UUID,
    history_limit: int = 20,
    coa_window_hours: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    eff_now = now or datetime.now(UTC)
    eff_limit = max(1, min(history_limit, 100))
    eff_coa_hours = coa_window_hours or settings.coa_metrics_window_hours
    stale_cutoff = eff_now - timedelta(seconds=settings.router_health_stale_seconds)
    session_stale_cutoff = eff_now - timedelta(
        seconds=settings.network_session_interim_stale_seconds
    )
    receipt_window_start = eff_now - timedelta(hours=eff_coa_hours)

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        router = session.scalar(
            select(Router).where(
                Router.tenant_id == tenant_ctx.tenant_id,
                Router.id == router_id,
            )
        )
        if router is None:
            raise AuthError("Router not found.", status_code=404)

        site_obj = (
            session.scalar(
                select(NetworkSite).where(
                    NetworkSite.tenant_id == tenant_ctx.tenant_id,
                    NetworkSite.id == router.site_id,
                )
            )
            if router.site_id
            else None
        )

        metrics_desc = list(
            session.scalars(
                select(RouterHealthMetric)
                .where(
                    RouterHealthMetric.tenant_id == tenant_ctx.tenant_id,
                    RouterHealthMetric.router_id == router.id,
                )
                .order_by(RouterHealthMetric.checked_at.desc(), RouterHealthMetric.id.desc())
                .limit(eff_limit)
            ).all()
        )

        # Active credential metadata ONLY (never read ciphertext or secrets)
        cred_rows = session.execute(
            select(RouterCredential.credential_type, RouterCredential.key_version).where(
                RouterCredential.tenant_id == tenant_ctx.tenant_id,
                RouterCredential.router_id == router.id,
                RouterCredential.is_active.is_(True),
            )
        ).all()
        cred_versions: dict[str, int] = {ctype: int(kv) for ctype, kv in cred_rows}

        nas = session.scalar(
            select(RadiusNas).where(
                RadiusNas.tenant_id == tenant_ctx.tenant_id,
                RadiusNas.router_id == router.id,
            )
        )
        nas_synced, nas_issue = _evaluate_nas_sync(
            router,
            nas=nas,
            has_radius_secret="RADIUS_NAS_SECRET" in cred_versions,
        )

        last_activity_expr = func.coalesce(
            NetworkSession.last_interim_at,
            NetworkSession.started_at,
            NetworkSession.created_at,
        )
        sess_row = session.execute(
            select(
                func.count(NetworkSession.id),
                func.coalesce(
                    func.sum(case((last_activity_expr < session_stale_cutoff, 1), else_=0)),
                    0,
                ),
            ).where(
                NetworkSession.tenant_id == tenant_ctx.tenant_id,
                NetworkSession.router_id == router.id,
                NetworkSession.status == "ACTIVE",
            )
        ).one()
        active_sessions = int(sess_row[0] or 0)
        suspected_stale_sessions = int(sess_row[1] or 0)

        open_anomalies = int(
            session.scalar(
                select(func.count(AccountingAnomaly.id)).where(
                    AccountingAnomaly.tenant_id == tenant_ctx.tenant_id,
                    AccountingAnomaly.router_id == router.id,
                    AccountingAnomaly.resolution_status == "OPEN",
                )
            )
            or 0
        )
        receipts_in_window = int(
            session.scalar(
                select(func.count(AccountingEventReceipt.id)).where(
                    AccountingEventReceipt.tenant_id == tenant_ctx.tenant_id,
                    AccountingEventReceipt.router_id == router.id,
                    AccountingEventReceipt.received_at >= receipt_window_start,
                )
            )
            or 0
        )
        coa_summary = _build_coa_window_summary(
            session,
            tenant_id=tenant_ctx.tenant_id,
            window_hours=eff_coa_hours,
            now=eff_now,
            router_id=router.id,
        )

    latest = metrics_desc[0] if metrics_desc else None
    cpu_p, mem_p, lat_p = _resource_pressure_flags(latest, settings=settings)

    consecutive_failures = 0
    for m in metrics_desc:
        if m.status == "OFFLINE":
            consecutive_failures += 1
        else:
            break

    latencies = [m.latency_ms for m in metrics_desc if m.latency_ms is not None]
    avg_lat = round(sum(latencies) / len(latencies), 2) if latencies else None
    max_lat = max(latencies) if latencies else None

    reboot_detected, reboot_at, prev_up, curr_up = _detect_reboot_from_consecutive_successes(
        metrics_desc
    )

    return {
        "tenant_id": tenant_ctx.tenant_id,
        "evaluated_at": eff_now,
        "router_id": router.id,
        "name": router.name,
        "vendor": router.vendor,
        "model": router.model,
        "routeros_version": router.routeros_version,
        "site_id": router.site_id,
        "site_name": site_obj.name if site_obj else None,
        "nas_identifier": router.nas_identifier,
        "nas_ip_address": str(router.nas_ip_address) if router.nas_ip_address else None,
        "status": router.status,
        "health_check_stale": _is_health_check_stale(router, stale_cutoff=stale_cutoff),
        "last_seen_at": router.last_seen_at,
        "last_health_check_at": router.last_health_check_at,
        "last_health_error": _sanitize_opt_error(router.last_health_error),
        "consecutive_failures": consecutive_failures,
        "cpu_pressure": cpu_p,
        "memory_pressure": mem_p,
        "latency_pressure": lat_p,
        "avg_latency_ms": avg_lat,
        "max_latency_ms": max_lat,
        "reboot_detected": reboot_detected,
        "reboot_detected_at": reboot_at,
        "previous_uptime_seconds": prev_up,
        "current_uptime_seconds": curr_up,
        "active_sessions": active_sessions,
        "suspected_stale_sessions": suspected_stale_sessions,
        "suspected_stale_session_threshold_seconds": settings.network_session_interim_stale_seconds,
        "open_accounting_anomalies": open_anomalies,
        "accounting_receipts_in_window": receipts_in_window,
        "coa_summary": coa_summary,
        "credential_readiness": {
            "has_api_credential": "ROUTER_API" in cred_versions,
            "api_key_version": cred_versions.get("ROUTER_API"),
            "has_radius_nas_secret": "RADIUS_NAS_SECRET" in cred_versions,
            "radius_secret_key_version": cred_versions.get("RADIUS_NAS_SECRET"),
            "has_radius_coa_secret": "RADIUS_COA_SECRET" in cred_versions,
            "coa_secret_key_version": cred_versions.get("RADIUS_COA_SECRET"),
            "nas_synchronized": nas_synced,
            "nas_sync_issue": nas_issue,
        },
        "recent_metrics": [
            {
                "id": m.id,
                "status": m.status,
                "latency_ms": m.latency_ms,
                "cpu_load_pct": m.cpu_load_pct,
                "memory_used_pct": m.memory_used_pct,
                "uptime_seconds": m.uptime_seconds,
                "reported_identity": m.reported_identity,
                "reported_version": m.reported_version,
                "error_message": _sanitize_opt_error(m.error_message),
                "checked_at": m.checked_at,
            }
            for m in metrics_desc
        ],
    }


# ---------------------------------------------------------------------------
# 4. FreeRADIUS, Accounting, NAS Sync & CoA Operational Summary (Read-Only)
# ---------------------------------------------------------------------------
def get_tenant_radius_operational_summary(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    settings: Settings,
    window_hours: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    eff_now = now or datetime.now(UTC)
    eff_hours = max(1, window_hours or settings.coa_metrics_window_hours)
    window_start = eff_now - timedelta(hours=eff_hours)
    session_stale_cutoff = eff_now - timedelta(
        seconds=settings.network_session_interim_stale_seconds
    )

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        routers = list(
            session.scalars(
                select(Router)
                .where(
                    Router.tenant_id == tenant_ctx.tenant_id,
                    Router.status != "MAINTENANCE",
                )
                .order_by(Router.id.asc())
            ).all()
        )
        router_ids = [r.id for r in routers]

        nas_by_router: dict[UUID, RadiusNas] = {}
        secret_router_ids: set[UUID] = set()
        if router_ids:
            nas_by_router = {
                n.router_id: n
                for n in session.scalars(
                    select(RadiusNas).where(
                        RadiusNas.tenant_id == tenant_ctx.tenant_id,
                        RadiusNas.router_id.in_(router_ids),
                    )
                ).all()
            }
            secret_router_ids = set(
                session.scalars(
                    select(RouterCredential.router_id).where(
                        RouterCredential.tenant_id == tenant_ctx.tenant_id,
                        RouterCredential.router_id.in_(router_ids),
                        RouterCredential.credential_type == "RADIUS_NAS_SECRET",
                        RouterCredential.is_active.is_(True),
                    )
                ).all()
            )

        last_activity_expr = func.coalesce(
            NetworkSession.last_interim_at,
            NetworkSession.started_at,
            NetworkSession.created_at,
        )
        sess_row = session.execute(
            select(
                func.count(NetworkSession.id),
                func.coalesce(
                    func.sum(case((last_activity_expr < session_stale_cutoff, 1), else_=0)),
                    0,
                ),
            ).where(
                NetworkSession.tenant_id == tenant_ctx.tenant_id,
                NetworkSession.status == "ACTIVE",
            )
        ).one()
        active_sessions = int(sess_row[0] or 0)
        suspected_stale_sessions = int(sess_row[1] or 0)

        receipts_by_tier: dict[str, int] = {}
        for tier, cnt in session.execute(
            select(AccountingEventReceipt.tier, func.count(AccountingEventReceipt.id))
            .where(
                AccountingEventReceipt.tenant_id == tenant_ctx.tenant_id,
                AccountingEventReceipt.received_at >= window_start,
            )
            .group_by(AccountingEventReceipt.tier)
        ).all():
            receipts_by_tier[str(tier)] = int(cnt)

        last_acct_at = session.scalar(
            select(func.max(AccountingEventReceipt.received_at)).where(
                AccountingEventReceipt.tenant_id == tenant_ctx.tenant_id
            )
        )

        anomalies_by_type: dict[str, int] = {}
        for atype, cnt in session.execute(
            select(AccountingAnomaly.anomaly_type, func.count(AccountingAnomaly.id))
            .where(
                AccountingAnomaly.tenant_id == tenant_ctx.tenant_id,
                AccountingAnomaly.resolution_status == "OPEN",
            )
            .group_by(AccountingAnomaly.anomaly_type)
        ).all():
            anomalies_by_type[str(atype)] = int(cnt)

        coa_summary = _build_coa_window_summary(
            session,
            tenant_id=tenant_ctx.tenant_id,
            window_hours=eff_hours,
            now=eff_now,
        )

    synced_count = 0
    unsynced_ids: list[UUID] = []
    for r in routers:
        ok, _ = _evaluate_nas_sync(
            r,
            nas=nas_by_router.get(r.id),
            has_radius_secret=r.id in secret_router_ids,
        )
        if ok:
            synced_count += 1
        else:
            unsynced_ids.append(r.id)

    return {
        "tenant_id": tenant_ctx.tenant_id,
        "evaluated_at": eff_now,
        "window_hours": eff_hours,
        "total_non_maintenance_routers": len(routers),
        "nas_synchronized_routers": synced_count,
        "nas_unsynchronized_router_ids": unsynced_ids,
        "active_sessions": active_sessions,
        "suspected_stale_sessions": suspected_stale_sessions,
        "suspected_stale_session_threshold_seconds": settings.network_session_interim_stale_seconds,
        "accounting_receipts_in_window": sum(receipts_by_tier.values()),
        "accounting_receipts_by_tier": receipts_by_tier,
        "last_accounting_event_at": last_acct_at,
        "open_accounting_anomalies": sum(anomalies_by_type.values()),
        "open_anomalies_by_type": anomalies_by_type,
        "coa_summary": coa_summary,
    }


# ---------------------------------------------------------------------------
# 5. Bounded Tenant-Scoped Router Health Polling (External I/O Outside DB TX)
# ---------------------------------------------------------------------------
def poll_tenant_routers_health(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    adapter: RouterAdapter,
    tenant_ctx: VerifiedTenantContext,
    batch_size: int = 20,
    max_routers: int = 100,
    max_concurrency: int = 4,
    request_id: str | None = None,
    router_ids: list[UUID] | tuple[UUID, ...] | None = None,
) -> dict[str, Any]:
    """Bounded tenant-scoped router health sweep reusing `run_router_health_check`.

    - Skips MAINTENANCE routers.
    - When `router_ids` is supplied, restricts polling to those target routers while
      preserving 100% of M11.5 lock, lease, epoch-fencing, timeout, and concurrency controls.
    - Fetches router IDs in bounded keyset-paginated transactions (zero network I/O in DB TX).
    - Prevents overlapping checks for the same router via per-router non-blocking lock.
    - Isolates per-router failures with sanitized errors.
    """
    started_at = datetime.now(UTC)
    eff_batch = max(1, min(batch_size, settings.router_poll_max_batch_size))
    eff_max_routers = max(1, min(max_routers, settings.router_poll_max_routers_per_invocation))
    eff_concurrency = max(1, min(max_concurrency, settings.router_poll_max_concurrency))

    eligible: list[tuple[UUID, str]] = []
    truncated = False
    last_id: UUID | None = None
    target_router_ids = list(dict.fromkeys(router_ids)) if router_ids is not None else None

    while len(eligible) < eff_max_routers and (
        target_router_ids is None or len(target_router_ids) > 0
    ):
        remaining = eff_max_routers - len(eligible)
        fetch_limit = min(eff_batch, remaining) + 1
        with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
            stmt = (
                select(Router.id, Router.name)
                .where(
                    Router.tenant_id == tenant_ctx.tenant_id,
                    Router.status != "MAINTENANCE",
                )
                .order_by(Router.id.asc())
                .limit(fetch_limit)
            )
            if target_router_ids is not None:
                stmt = stmt.where(Router.id.in_(target_router_ids))
            if last_id is not None:
                stmt = stmt.where(Router.id > last_id)
            rows = list(session.execute(stmt).all())

        if not rows:
            break
        take = min(len(rows), remaining, eff_batch)
        for rid, rname in rows[:take]:
            eligible.append((rid, str(rname)))
        last_id = rows[take - 1][0]
        if len(rows) > take and len(eligible) >= eff_max_routers:
            truncated = True
            break
        if len(rows) < fetch_limit:
            break

    def _poll_one(item: tuple[UUID, str]) -> dict[str, Any]:
        rid, rname = item
        lock_status, lease = _acquire_router_poll_lock(
            settings,
            tenant_id=tenant_ctx.tenant_id,
            router_id=rid,
        )
        if lock_status == "IN_PROGRESS":
            return {
                "router_id": rid,
                "router_name": rname,
                "outcome": "SKIPPED_IN_PROGRESS",
                "latency_ms": None,
                "error": None,
            }
        if lock_status == "LOCK_UNAVAILABLE" or lease is None:
            return {
                "router_id": rid,
                "router_name": rname,
                "outcome": "SKIPPED_LOCK_UNAVAILABLE",
                "latency_ms": None,
                "error": "Distributed router poll lock unavailable.",
            }
        try:
            _router, metric = run_router_health_check(
                session_factory,
                settings,
                adapter,
                tenant_ctx=tenant_ctx,
                router_id=rid,
                request_id=request_id,
                should_abort=lambda: lease.is_lost,
                verify_lease_before_commit=lease.verify_owned_now,
            )
            return {
                "router_id": rid,
                "router_name": rname,
                "outcome": metric.status,
                "latency_ms": metric.latency_ms,
                "error": _sanitize_opt_error(metric.error_message),
            }
        except RouterPollLeaseLostError:
            return {
                "router_id": rid,
                "router_name": rname,
                "outcome": "SKIPPED_LOCK_UNAVAILABLE",
                "latency_ms": None,
                "error": "Router poll aborted: distributed lock lease lost.",
            }
        except Exception as exc:
            return {
                "router_id": rid,
                "router_name": rname,
                "outcome": "ERROR",
                "latency_ms": None,
                "error": sanitize_infra_error(exc, component="router"),
            }
        finally:
            lease.release()

    results: list[dict[str, Any]] = []
    if eligible:
        with ThreadPoolExecutor(
            max_workers=min(eff_concurrency, len(eligible)),
            thread_name_prefix="wiflow-router-poll",
        ) as pool:
            results = list(pool.map(_poll_one, eligible))

    finished_at = datetime.now(UTC)
    online = sum(1 for r in results if r["outcome"] == "ONLINE")
    degraded = sum(1 for r in results if r["outcome"] == "DEGRADED")
    offline = sum(1 for r in results if r["outcome"] == "OFFLINE")
    skipped = sum(1 for r in results if r["outcome"] == "SKIPPED_IN_PROGRESS")
    skipped_lock_unavailable = sum(
        1 for r in results if r["outcome"] == "SKIPPED_LOCK_UNAVAILABLE"
    )
    errors = sum(1 for r in results if r["outcome"] == "ERROR")

    return {
        "tenant_id": tenant_ctx.tenant_id,
        "started_at": started_at,
        "finished_at": finished_at,
        "batch_size": eff_batch,
        "max_routers": eff_max_routers,
        "max_concurrency": eff_concurrency,
        "total_eligible": len(eligible),
        "polled": online + degraded + offline,
        "online": online,
        "degraded": degraded,
        "offline": offline,
        "skipped_in_progress": skipped,
        "skipped_lock_unavailable": skipped_lock_unavailable,
        "errors": errors,
        "truncated_by_limit": truncated,
        "results": results,
    }
