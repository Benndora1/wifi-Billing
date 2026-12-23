"""Process-level worker liveness manager and Celery lifecycle hook integration.

Decouples process liveness (periodic heartbeat thread while IDLE or BUSY on a
long-running task) from individual task execution outcomes (success/failure).
"""

import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.modules.monitoring.worker_service import (
    mark_worker_stopped,
    refresh_worker_heartbeat_tick,
    register_worker_heartbeat,
    update_worker_heartbeat,
)

logger = logging.getLogger(__name__)
T = TypeVar("T")

_REGISTRY_LOCK = threading.Lock()
_ATTACHED_MANAGERS: dict[tuple[int, str], "WorkerLifecycleManager"] = {}


class WorkerLifecycleManager:
    """Manages independent process-level heartbeats for a single worker instance.

    - `start()` registers a unique instance UUID and starts a daemon thread that
      periodically refreshes `last_heartbeat_at` while IDLE or BUSY.
    - `run_task()` transitions status to BUSY, executes the task while heartbeats
      continue independently, and records completion or failure without marking
      the worker process STOPPED on task failure.
    - `stop()` terminates the heartbeat thread cleanly and marks status STOPPED.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        worker_name: str,
        worker_type: str,
        heartbeat_interval_seconds: float = 15.0,
        hostname: str | None = None,
        pid: int | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._worker_name = worker_name
        self._worker_type = worker_type
        self._interval = max(0.05, heartbeat_interval_seconds)
        self._hostname = hostname
        self._pid = pid
        self._lifecycle_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._worker_id: UUID | None = None
        self._started_pid: int | None = None

    @property
    def worker_id(self) -> UUID:
        if self._worker_id is None:
            raise RuntimeError("WorkerLifecycleManager has not been started.")
        return self._worker_id

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> UUID:
        """Start the heartbeat manager idempotently per OS process."""
        current_pid = os.getpid()
        with self._lifecycle_lock:
            if (
                self._worker_id is not None
                and self._started_pid == current_pid
                and self._thread is not None
                and self._thread.is_alive()
            ):
                return self._worker_id

            # If forked into a new OS process, discard inherited parent state.
            if self._started_pid is not None and self._started_pid != current_pid:
                self._worker_id = None
                self._thread = None

            hb = register_worker_heartbeat(
                self._session_factory,
                worker_name=self._worker_name,
                worker_type=self._worker_type,
                hostname=self._hostname,
                pid=self._pid if self._pid is not None else current_pid,
            )
            self._worker_id = hb.id
            self._started_pid = current_pid
            update_worker_heartbeat(
                self._session_factory,
                worker_id=hb.id,
                status="IDLE",
            )
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._heartbeat_loop,
                name=f"worker-hb-{self._worker_name}-{str(hb.id)[:8]}",
                daemon=True,
            )
            self._thread.start()
            return hb.id

    def _heartbeat_loop(self) -> None:
        while not self._stop_event.wait(timeout=self._interval):
            wid = self._worker_id
            if wid is None:
                break
            try:
                refresh_worker_heartbeat_tick(
                    self._session_factory,
                    worker_id=wid,
                )
            except Exception:
                # Transient DB failures must NEVER kill the heartbeat thread.
                logger.warning(
                    "Periodic worker heartbeat tick failed for worker_id=%s",
                    wid,
                )

    def run_task(
        self,
        task_name: str,
        fn: Callable[[], T],
        *,
        processed_count_extractor: Callable[[T], int] | None = None,
    ) -> T:
        wid = self.worker_id
        started_at = datetime.now(UTC)
        started_mono = time.monotonic()
        update_worker_heartbeat(
            self._session_factory,
            worker_id=wid,
            status="BUSY",
            current_task=task_name,
            current_task_started_at=started_at,
        )
        try:
            result = fn()
            elapsed_ms = int((time.monotonic() - started_mono) * 1000)
            processed = processed_count_extractor(result) if processed_count_extractor else 1
            update_worker_heartbeat(
                self._session_factory,
                worker_id=wid,
                status="IDLE",
                current_task=None,
                current_task_started_at=None,
                last_successful_cycle_at=datetime.now(UTC),
                last_cycle_duration_ms=elapsed_ms,
                last_processed_count=processed,
                reset_failures=True,
            )
            return result
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - started_mono) * 1000)
            # Task failure degrades execution health, NEVER marks worker process STOPPED!
            update_worker_heartbeat(
                self._session_factory,
                worker_id=wid,
                status="DEGRADED",
                current_task=None,
                current_task_started_at=None,
                last_cycle_duration_ms=elapsed_ms,
                error=exc,
            )
            raise

    def stop(self) -> None:
        """Graceful worker shutdown: stop heartbeat thread and record STOPPED state."""
        with self._lifecycle_lock:
            self._stop_event.set()
            thread = self._thread
            self._thread = None
            wid = self._worker_id
            self._started_pid = None

        if thread is not None:
            thread.join(timeout=5.0)
        if wid is not None:
            try:
                mark_worker_stopped(self._session_factory, worker_id=wid)
            except Exception:
                logger.warning(
                    "Failed to record STOPPED state during shutdown for worker_id=%s",
                    wid,
                )

    def simulate_crash(self) -> None:
        """Test helper: halt heartbeat thread without recording STOPPED (mimics SIGKILL)."""
        with self._lifecycle_lock:
            self._stop_event.set()
            thread = self._thread
            self._thread = None
            self._started_pid = None
        if thread is not None:
            thread.join(timeout=5.0)


def attach_celery_lifecycle_hooks(
    session_factory: sessionmaker[Session],
    *,
    worker_name: str,
    worker_type: str = "GENERAL",
    heartbeat_interval_seconds: float = 15.0,
    dispatch_uid: str | None = None,
) -> WorkerLifecycleManager:
    """Wire Celery worker_ready/worker_shutdown signals once per worker process.

    Uses a per-PID registry and Celery `dispatch_uid` with `weak=False` so:
    - Repeated calls in the same process are idempotent (never register duplicate hooks).
    - Signal receivers are not garbage-collected when this function returns.
    - Separate OS worker processes get independent managers and unique worker UUIDs.
    """
    uid = dispatch_uid or f"wiflow.worker_lifecycle.{worker_name}"
    key = (os.getpid(), uid)

    with _REGISTRY_LOCK:
        existing = _ATTACHED_MANAGERS.get(key)
        if existing is not None:
            return existing

        manager = WorkerLifecycleManager(
            session_factory,
            worker_name=worker_name,
            worker_type=worker_type,
            heartbeat_interval_seconds=heartbeat_interval_seconds,
        )
        _ATTACHED_MANAGERS[key] = manager

        try:
            from celery import signals  # type: ignore[import-untyped]
        except ImportError:
            return manager

        def _on_ready(**_kwargs: Any) -> None:
            manager.start()

        def _on_shutdown(**_kwargs: Any) -> None:
            manager.stop()

        signals.worker_ready.connect(_on_ready, dispatch_uid=f"{uid}.ready", weak=False)
        signals.worker_shutdown.connect(_on_shutdown, dispatch_uid=f"{uid}.shutdown", weak=False)

        return manager


def detach_celery_lifecycle_hooks(dispatch_uid: str) -> None:
    """Disconnect lifecycle hooks for the current process (primarily for test cleanup)."""
    key = (os.getpid(), dispatch_uid)
    with _REGISTRY_LOCK:
        manager = _ATTACHED_MANAGERS.pop(key, None)
    if manager is not None:
        manager.simulate_crash()
    try:
        from celery import signals
    except ImportError:
        return
    signals.worker_ready.disconnect(dispatch_uid=f"{dispatch_uid}.ready")
    signals.worker_shutdown.disconnect(dispatch_uid=f"{dispatch_uid}.shutdown")
