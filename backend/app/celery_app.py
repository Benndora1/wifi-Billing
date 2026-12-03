"""Milestone 12.10.2: Celery application entrypoint, opt-in Beat schedule, and worker lifecycle.

Thin task wrappers that delegate strictly to existing tenant-scoped / platform-worker services
(zero duplicated business logic, zero BYPASSRLS).

Reliability & prefork safety (M12.10.2-R2):
- Bounded execution via `task_soft_time_limit`, `task_time_limit`, and `task_reject_on_worker_lost`.
- Per-tenant sweep tasks isolate individual tenant errors while raising `TenantSweepFailureError`
  if 100% of discovered tenants fail (never falsely reporting SUCCESS on total failure).
- No SQLAlchemy engine or session factory is constructed at module import time; prefork child
  processes dispose any inherited engine on `worker_process_init`, and worker lifecycle hooks are
  attached lazily on `worker_ready`.
"""

import atexit
import logging
import os
import threading
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import redis
from celery import Celery, signals  # type: ignore[import-untyped]
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.db.session import get_engine, get_session_factory
from app.db.tenant_context import (
    VerifiedPlatformWorkerContext,
    VerifiedTenantContext,
    tenant_scoped_transaction,
)
from app.integrations.payments.pesapal.adapter import PesapalAdapter
from app.integrations.radius.coa import RadclientCoaAdapter
from app.integrations.routers.mikrotik.adapter import MikroTikRouterAdapter
from app.modules.monitoring.alerting_service import (
    deliver_platform_notifications,
    deliver_tenant_notifications,
)
from app.modules.monitoring.incident_service import (
    evaluate_platform_sla_escalations,
    evaluate_tenant_sla_escalations,
    expire_platform_suppressed_incidents,
    expire_tenant_suppressed_incidents,
)
from app.modules.monitoring.network_monitoring_service import poll_tenant_routers_health
from app.modules.monitoring.reconciliation_service import run_tenant_reconciliation
from app.modules.monitoring.recovery_service import run_tenant_recovery_sweep
from app.modules.monitoring.worker_lifecycle import attach_celery_lifecycle_hooks
from app.modules.payments.pesapal_service import process_due_pesapal_verification_jobs
from app.modules.radius.service import sync_radacct_to_network_sessions
from app.modules.subscriptions.service import (
    discover_tenants_with_due_subscriptions,
    discover_tenants_with_pending_outbox,
    process_tenant_outbox_events,
    sweep_due_subscriptions_for_tenant,
)
from app.modules.tenants.models import Tenant

logger = logging.getLogger(__name__)

DEFAULT_TASK_SOFT_TIME_LIMIT_SECONDS = 120
DEFAULT_TASK_TIME_LIMIT_SECONDS = 180
MAX_INCIDENT_SWEEP_ITEMS = 200
BEAT_SINGLETON_LOCK_KEY = "wiflow:celery:beat:singleton"
BEAT_SINGLETON_LOCK_TTL_SECONDS = 60

_BEAT_LOCK_RELEASE_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""

_BEAT_LOCK_RENEW_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('expire', KEYS[1], ARGV[2])
end
return 0
"""


class TenantSweepFailureError(RuntimeError):
    """Raised when every discovered tenant fails during a multi-tenant sweep task."""


class DuplicateBeatSchedulerError(RuntimeError):
    """Raised when a second Celery Beat instance attempts to start concurrently."""


class BeatSingletonLock:
    """Redis-backed fail-closed singleton lock preventing duplicate Celery Beat schedulers."""

    def __init__(
        self,
        *,
        redis_url: str,
        lock_key: str = BEAT_SINGLETON_LOCK_KEY,
        ttl_seconds: int = BEAT_SINGLETON_LOCK_TTL_SECONDS,
        instance_token: str | None = None,
    ) -> None:
        self._redis_url = redis_url
        self._lock_key = lock_key
        self._ttl_seconds = max(15, int(ttl_seconds))
        self.instance_token = instance_token or f"beat-{os.getpid()}-{uuid4().hex[:12]}"
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._acquired = False
        self.lock_lost = False

    def acquire(self) -> None:
        client = redis.Redis.from_url(
            self._redis_url, socket_connect_timeout=3, socket_timeout=3
        )
        try:
            acquired = bool(
                client.set(self._lock_key, self.instance_token, nx=True, ex=self._ttl_seconds)
            )
        finally:
            client.close()  # type: ignore[no-untyped-call]

        if not acquired:
            raise DuplicateBeatSchedulerError(
                f"Another Celery Beat scheduler already holds {self._lock_key!r}; "
                "refusing duplicate scheduler startup."
            )
        self._acquired = True
        self.lock_lost = False
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._renew_loop,
            name="celery-beat-singleton-lock",
            daemon=True,
        )
        self._thread.start()

    def _renew_loop(self) -> None:
        interval = max(5.0, self._ttl_seconds / 3.0)
        while not self._stop_event.wait(timeout=interval):
            try:
                client = redis.Redis.from_url(
                    self._redis_url, socket_connect_timeout=3, socket_timeout=3
                )
                try:
                    renewed = int(
                        client.eval(  # type: ignore[arg-type]
                            _BEAT_LOCK_RENEW_LUA,
                            1,
                            self._lock_key,
                            self.instance_token,
                            str(self._ttl_seconds),
                        )
                    )
                    if renewed == 0:
                        self.lock_lost = True
                        self._acquired = False
                        self._stop_event.set()
                        logger.error("Celery Beat singleton lock lost for key=%s", self._lock_key)
                finally:
                    client.close()  # type: ignore[no-untyped-call]
            except Exception:
                logger.warning("Failed to renew Celery Beat singleton lock key=%s", self._lock_key)

    def release(self) -> bool:
        self._stop_event.set()
        if not self._acquired:
            return False
        self._acquired = False
        try:
            client = redis.Redis.from_url(
                self._redis_url, socket_connect_timeout=3, socket_timeout=3
            )
            try:
                deleted = int(
                    client.eval(  # type: ignore[arg-type]
                        _BEAT_LOCK_RELEASE_LUA,
                        1,
                        self._lock_key,
                        self.instance_token,
                    )
                )
                return deleted == 1
            finally:
                client.close()  # type: ignore[no-untyped-call]
        except Exception:
            logger.warning("Failed to release Celery Beat singleton lock key=%s", self._lock_key)
            return False


_ACTIVE_BEAT_LOCK: BeatSingletonLock | None = None


def _on_beat_init(**_kwargs: Any) -> None:
    """Enforce single active Celery Beat scheduler via Redis NX lock on Beat boot.

    Celery's `signal.send()` catches `Exception` subclasses and continues booting Beat;
    raising `SystemExit(1)` (a `BaseException`) guarantees fail-closed termination of any
    duplicate scheduler instance.
    """
    global _ACTIVE_BEAT_LOCK
    target_redis_url = os.environ.get("REDIS_URL") or get_settings().redis_url
    lock = BeatSingletonLock(redis_url=target_redis_url)
    try:
        lock.acquire()
    except DuplicateBeatSchedulerError as exc:
        logger.critical("%s", exc)
        raise SystemExit(1) from exc
    _ACTIVE_BEAT_LOCK = lock
    atexit.register(lock.release)


def is_celery_beat_cmdline(raw_cmdline: bytes) -> bool:
    """Return True iff raw NUL-delimited /proc/1/cmdline belongs to our Celery Beat process."""
    args = [arg for arg in raw_cmdline.decode("utf-8", errors="ignore").split("\x00") if arg]
    if len(args) < 3 or "-c" in args:
        return False
    has_celery_bin = any(Path(token).name == "celery" for token in args[:2])
    return has_celery_bin and "beat" in args and "app.celery_app" in args


def verify_celery_beat_health(
    *,
    cmdline_path: Path = Path("/proc/1/cmdline"),
    redis_url: str | None = None,
) -> None:
    """Fail-closed Celery Beat container health check (PID 1 identity + Redis broker ping)."""
    try:
        raw_cmdline = cmdline_path.read_bytes()
    except OSError as exc:
        raise RuntimeError(f"Unable to read Beat PID 1 cmdline at {cmdline_path}.") from exc

    if not is_celery_beat_cmdline(raw_cmdline):
        raise RuntimeError("Container PID 1 is not the expected Celery Beat process.")

    target_redis_url = redis_url or os.environ.get("REDIS_URL") or get_settings().redis_url
    client = redis.Redis.from_url(target_redis_url, socket_connect_timeout=3)
    try:
        if not client.ping():
            raise RuntimeError("Redis broker ping returned falsy for Celery Beat health check.")
    finally:
        client.close()  # type: ignore[no-untyped-call]


def create_celery_app(settings: Settings | None = None) -> Celery:
    app_settings = settings or get_settings()
    app = Celery(
        "wiflow",
        broker=app_settings.redis_url,
        backend=app_settings.redis_url,
    )

    # Beat schedule is strictly empty by default (M12.10.2-R1).
    # Only approved M10 outbox/subscription schedules may be opted in via explicit configuration.
    # M11.7.5 notification/SLA/suppression tasks and M11.6 recovery remain strictly on-demand.
    beat_schedule: dict[str, dict[str, Any]] = {}
    if app_settings.celery_beat_enabled:
        if app_settings.celery_schedule_m10_outbox_enabled:
            beat_schedule["sweep-payment-outbox-every-5s"] = {
                "task": "wiflow.sweep_payment_outbox",
                "schedule": 5.0,
            }
        if app_settings.celery_schedule_m10_subscriptions_enabled:
            beat_schedule["sweep-due-subscriptions-every-60s"] = {
                "task": "wiflow.sweep_due_subscriptions",
                "schedule": 60.0,
            }
        if app_settings.celery_schedule_m13_pesapal_verification_enabled:
            interval = max(
                5.0,
                float(app_settings.celery_schedule_m13_pesapal_verification_interval_seconds),
            )
            beat_schedule["sweep-pesapal-verification-jobs"] = {
                "task": "wiflow.sweep_pesapal_verification_jobs",
                "schedule": interval,
            }
        if app_settings.celery_schedule_m19_radacct_bridge_enabled:
            bridge_interval = max(
                5.0,
                float(app_settings.celery_schedule_m19_radacct_bridge_interval_seconds),
            )
            beat_schedule["sync-radacct-sessions"] = {
                "task": "wiflow.sync_radacct_sessions",
                "schedule": bridge_interval,
            }

    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="UTC",
        enable_utc=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_soft_time_limit=DEFAULT_TASK_SOFT_TIME_LIMIT_SECONDS,
        task_time_limit=DEFAULT_TASK_TIME_LIMIT_SECONDS,
        beat_schedule=beat_schedule,
    )
    return app


def _on_worker_process_init(**_kwargs: Any) -> None:
    """Dispose any inherited SQLAlchemy engine after prefork child initialization (M3)."""
    if get_engine.cache_info().currsize > 0:
        get_engine().dispose()
        get_engine.cache_clear()


def _on_worker_ready(**_kwargs: Any) -> None:
    """Lazily initialize session factory and start worker heartbeat lifecycle on boot (M3)."""
    manager = attach_celery_lifecycle_hooks(
        get_session_factory(),
        worker_name="wiflow-celery-worker",
        worker_type="GENERAL",
        dispatch_uid="wiflow.celery_app.worker_lifecycle",
    )
    manager.start()


def register_celery_worker_signals() -> None:
    """Connect prefork engine disposal and lazy lifecycle startup signals idempotently."""
    signals.worker_process_init.connect(
        _on_worker_process_init,
        dispatch_uid="wiflow.celery_app.worker_process_init",
        weak=False,
    )
    signals.worker_ready.connect(
        _on_worker_ready,
        dispatch_uid="wiflow.celery_app.worker_ready",
        weak=False,
    )
    signals.beat_init.connect(
        _on_beat_init,
        dispatch_uid="wiflow.celery_app.beat_init",
        weak=False,
    )


celery_app = create_celery_app()
register_celery_worker_signals()


@celery_app.task(name="wiflow.sweep_payment_outbox")  # type: ignore[misc]
def sweep_payment_outbox_task(limit: int = 100, max_events_per_tenant: int = 50) -> dict[str, Any]:
    """Discover tenants with pending payment outbox events and provision under tenant RLS."""
    settings = get_settings()
    session_factory = get_session_factory()
    coa_adapter = RadclientCoaAdapter()

    tenant_ids = discover_tenants_with_pending_outbox(session_factory, limit=limit)
    tenants_processed = 0
    total_events = 0
    errors = 0

    for tenant_id in tenant_ids:
        try:
            result = process_tenant_outbox_events(
                session_factory,
                settings=settings,
                coa_adapter=coa_adapter,
                tenant_id=tenant_id,
                max_events=max_events_per_tenant,
            )
            tenants_processed += 1
            total_events += int(result.get("processed", 0))
        except Exception:
            errors += 1
            logger.exception("Outbox processing failed for tenant_id=%s", tenant_id)

    if tenant_ids and errors == len(tenant_ids):
        raise TenantSweepFailureError(
            f"All {errors} discovered tenant(s) failed during payment outbox sweep."
        )

    return {
        "tenants_discovered": len(tenant_ids),
        "tenants_processed": tenants_processed,
        "events_processed": total_events,
        "errors": errors,
        "partial_failure": errors > 0,
    }


@celery_app.task(name="wiflow.sweep_due_subscriptions")  # type: ignore[misc]
def sweep_due_subscriptions_task(limit: int = 100) -> dict[str, Any]:
    """Discover tenants with due/expiring subscriptions and sweep each under tenant RLS."""
    settings = get_settings()
    session_factory = get_session_factory()
    coa_adapter = RadclientCoaAdapter()

    tenant_ids = discover_tenants_with_due_subscriptions(session_factory, limit=limit)
    tenants_processed = 0
    activated = 0
    expired = 0
    errors = 0

    for tenant_id in tenant_ids:
        try:
            result = sweep_due_subscriptions_for_tenant(
                session_factory,
                settings=settings,
                coa_adapter=coa_adapter,
                tenant_id=tenant_id,
            )
            tenants_processed += 1
            activated += int(result.get("activated", 0))
            expired += int(result.get("expired", 0))
        except Exception:
            errors += 1
            logger.exception("Due subscription sweep failed for tenant_id=%s", tenant_id)

    if tenant_ids and errors == len(tenant_ids):
        raise TenantSweepFailureError(
            f"All {errors} discovered tenant(s) failed during due subscription sweep."
        )

    return {
        "tenants_discovered": len(tenant_ids),
        "tenants_processed": tenants_processed,
        "activated": activated,
        "expired": expired,
        "errors": errors,
        "partial_failure": errors > 0,
    }


@celery_app.task(name="wiflow.deliver_platform_notifications")  # type: ignore[misc]
def deliver_platform_notifications_task(batch_size: int = 20) -> dict[str, Any]:
    """Deliver due PLATFORM alert notifications strictly under platform_worker_transaction."""
    settings = get_settings()
    session_factory = get_session_factory()
    worker_ctx = VerifiedPlatformWorkerContext(
        worker_name="wiflow-celery-worker",
        task_name="wiflow.deliver_platform_notifications",
        request_id=f"celery-notif-{uuid4().hex[:12]}",
    )
    return deliver_platform_notifications(
        session_factory,
        settings=settings,
        worker_ctx=worker_ctx,
        batch_size=batch_size,
    )


@celery_app.task(name="wiflow.sweep_platform_sla_and_suppressions")  # type: ignore[misc]
def sweep_platform_sla_and_suppressions_task(max_items: int = 100) -> dict[str, Any]:
    """Expire overdue PLATFORM suppressions and evaluate PLATFORM SLA escalations."""
    settings = get_settings()
    session_factory = get_session_factory()
    worker_ctx = VerifiedPlatformWorkerContext(
        worker_name="wiflow-celery-worker",
        task_name="wiflow.sweep_platform_sla_and_suppressions",
        request_id=f"celery-sla-{uuid4().hex[:12]}",
    )
    suppression_result = expire_platform_suppressed_incidents(
        session_factory,
        settings=settings,
        worker_ctx=worker_ctx,
        max_items=max_items,
    )
    sla_result = evaluate_platform_sla_escalations(
        session_factory,
        settings=settings,
        worker_ctx=worker_ctx,
        max_items=max_items,
    )
    return {
        "suppressions": suppression_result,
        "sla_escalations": sla_result,
    }


@celery_app.task(name="wiflow.sweep_pesapal_verification_jobs")  # type: ignore[misc]
def sweep_pesapal_verification_jobs_task(limit: int = 50) -> dict[str, int]:
    """Process due Pesapal verification jobs under strict per-tenant RLS (M13.2)."""
    settings = get_settings()
    session_factory = get_session_factory()
    return process_due_pesapal_verification_jobs(
        session_factory,
        settings=settings,
        adapter=PesapalAdapter(),
        limit=limit,
    )


@celery_app.task(name="wiflow.sync_radacct_sessions")  # type: ignore[misc]
def sync_radacct_sessions_task(batch_size: int = 200) -> dict[str, int]:
    """Idempotently bridge `radius.radacct` into `network.network_sessions` (M19.2-B4)."""
    session_factory = get_session_factory()
    return sync_radacct_to_network_sessions(session_factory, batch_size=batch_size)


def _validate_and_bound_max_items(max_items: int) -> int:
    """Validate max_items is a positive integer (rejecting booleans) and clamp to [1, 200]."""
    if isinstance(max_items, bool) or not isinstance(max_items, int) or max_items < 1:
        raise ValueError("max_items must be a positive integer.")
    return min(max_items, MAX_INCIDENT_SWEEP_ITEMS)


def _resolve_verified_tenant_worker_context(tenant_id: str) -> VerifiedTenantContext | None:
    """Parse tenant_id and verify ACTIVE tenant existence under tenant-scoped FORCE RLS."""
    try:
        parsed_tid = UUID(str(tenant_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid tenant_id format.") from exc

    candidate_ctx = VerifiedTenantContext(
        tenant_id=parsed_tid,
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    session_factory = get_session_factory()
    with tenant_scoped_transaction(session_factory, candidate_ctx) as session:
        status = session.scalar(select(Tenant.status).where(Tenant.id == parsed_tid))
        if status != "ACTIVE":
            return None
    return candidate_ctx


@celery_app.task(name="wiflow.reconcile_tenant")  # type: ignore[misc]
def reconcile_tenant_task(
    tenant_id: str,
    batch_size: int = 200,
    stale_run_timeout_seconds: int = 1800,
) -> dict[str, Any]:
    """Run on-demand tenant-scoped read-only reconciliation (no Beat schedule)."""
    settings = get_settings()
    session_factory = get_session_factory()
    ctx = VerifiedTenantContext(
        tenant_id=UUID(str(tenant_id)),
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    run = run_tenant_reconciliation(
        session_factory,
        tenant_ctx=ctx,
        settings=settings,
        batch_size=batch_size,
        trigger_source="CELERY_SCHEDULED",
        stale_run_timeout_seconds=stale_run_timeout_seconds,
    )
    return {
        "run_id": str(run.id),
        "tenant_id": str(run.tenant_id),
        "status": run.status,
        "records_inspected": run.records_inspected,
        "findings_created": run.findings_created,
        "findings_updated": run.findings_updated,
        "findings_reopened": run.findings_reopened,
    }


@celery_app.task(name="wiflow.poll_tenant_routers_health")  # type: ignore[misc]
def poll_tenant_routers_health_task(
    tenant_id: str,
    batch_size: int = 20,
    max_routers: int = 100,
    max_concurrency: int = 4,
) -> dict[str, Any]:
    """Run bounded on-demand tenant-scoped router health polling (no Beat schedule)."""
    settings = get_settings()
    session_factory = get_session_factory()
    ctx = VerifiedTenantContext(
        tenant_id=UUID(str(tenant_id)),
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    sweep = poll_tenant_routers_health(
        session_factory,
        settings=settings,
        adapter=MikroTikRouterAdapter(),
        tenant_ctx=ctx,
        batch_size=batch_size,
        max_routers=max_routers,
        max_concurrency=max_concurrency,
    )
    return {
        "tenant_id": str(sweep["tenant_id"]),
        "total_eligible": sweep["total_eligible"],
        "polled": sweep["polled"],
        "online": sweep["online"],
        "degraded": sweep["degraded"],
        "offline": sweep["offline"],
        "skipped_in_progress": sweep["skipped_in_progress"],
        "skipped_lock_unavailable": sweep["skipped_lock_unavailable"],
        "errors": sweep["errors"],
        "truncated_by_limit": sweep["truncated_by_limit"],
    }


@celery_app.task(name="wiflow.recover_tenant")  # type: ignore[misc]
def recover_tenant_task(
    tenant_id: str,
    max_operations: int = 25,
) -> dict[str, Any]:
    """Run bounded on-demand tenant-scoped recovery sweep (strictly no Beat schedule)."""
    settings = get_settings()
    session_factory = get_session_factory()
    ctx = VerifiedTenantContext(
        tenant_id=UUID(str(tenant_id)),
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    report = run_tenant_recovery_sweep(
        session_factory,
        settings=settings,
        coa_adapter=RadclientCoaAdapter(),
        router_adapter=MikroTikRouterAdapter(),
        tenant_ctx=ctx,
        trigger_source="AUTO_SWEEP",
        max_operations=max_operations,
    )
    return {
        "tenant_id": str(report["tenant_id"]),
        "supersession": report["supersession"],
        "detection": report["detection"],
        "execution": report["execution"],
    }


@celery_app.task(name="wiflow.deliver_tenant_notifications")  # type: ignore[misc]
def deliver_tenant_notifications_task(
    tenant_id: str,
    batch_size: int = 20,
) -> dict[str, Any]:
    """Run bounded on-demand tenant-scoped notification delivery (strictly no Beat schedule)."""
    settings = get_settings()
    session_factory = get_session_factory()
    ctx = VerifiedTenantContext(
        tenant_id=UUID(str(tenant_id)),
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    report = deliver_tenant_notifications(
        session_factory,
        settings=settings,
        tenant_ctx=ctx,
        batch_size=max(1, min(batch_size, 100)),
    )
    return {
        "tenant_id": str(report["tenant_id"]),
        "claimed": report["claimed"],
        "sent": report["sent"],
        "retry_scheduled": report["retry_scheduled"],
        "dead_lettered": report["dead_lettered"],
        "suppressed_disabled": report["suppressed_disabled"],
        "deferred_quiet_hours": report["deferred_quiet_hours"],
        "lease_lost": report["lease_lost"],
    }


@celery_app.task(name="wiflow.evaluate_tenant_incident_sla_and_suppressions")  # type: ignore[misc]
def evaluate_tenant_incident_sla_and_suppressions_task(
    tenant_id: str,
    max_items: int = 100,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Bounded on-demand tenant SLA escalation & suppression-expiry task (no Beat schedule)."""
    safe_tid = "invalid"
    try:
        bounded_max = _validate_and_bound_max_items(max_items)
        ctx = _resolve_verified_tenant_worker_context(tenant_id)
        if ctx is None:
            parsed_tid = UUID(str(tenant_id))
            safe_tid = str(parsed_tid)
            return {
                "scope": "TENANT",
                "tenant_id": safe_tid,
                "tenant_active": False,
                "max_items": bounded_max,
                "suppressions_evaluated": 0,
                "suppressions_expired_reopened": 0,
                "escalations_evaluated": 0,
                "escalated_level_1": 0,
                "escalated_level_2": 0,
            }

        safe_tid = str(ctx.tenant_id)
        settings = get_settings()
        session_factory = get_session_factory()
        exp_report = expire_tenant_suppressed_incidents(
            session_factory,
            settings=settings,
            tenant_ctx=ctx,
            max_items=bounded_max,
            request_id=request_id,
        )
        esc_report = evaluate_tenant_sla_escalations(
            session_factory,
            settings=settings,
            tenant_ctx=ctx,
            max_items=bounded_max,
            request_id=request_id,
        )
        return {
            "scope": "TENANT",
            "tenant_id": safe_tid,
            "tenant_active": True,
            "max_items": bounded_max,
            "suppressions_evaluated": exp_report["evaluated"],
            "suppressions_expired_reopened": exp_report["expired_reopened"],
            "escalations_evaluated": esc_report["evaluated"],
            "escalated_level_1": esc_report["escalated_level_1"],
            "escalated_level_2": esc_report["escalated_level_2"],
        }
    except Exception as exc:
        logger.error(
            "Tenant incident SLA/suppression task failed: tenant_id=%s request_id=%s error_type=%s",
            safe_tid,
            request_id,
            type(exc).__name__,
        )
        raise
