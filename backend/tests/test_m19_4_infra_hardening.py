"""M19.4 tests: Container hardening, non-root runtime, FreeRADIUS healthcheck,
Celery Beat singleton lock (anti-duplicate scheduler), and financial-safety boundaries.
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
import redis

from app.celery_app import (
    BEAT_SINGLETON_LOCK_KEY,
    BeatSingletonLock,
    DuplicateBeatSchedulerError,
    _on_beat_init,
    create_celery_app,
    is_celery_beat_cmdline,
)
from app.core.config import Settings, get_settings

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_m19_4_backend_dockerfile_runs_as_non_root_user() -> None:
    dockerfile = (REPO_ROOT / "infrastructure" / "docker" / "backend.Dockerfile").read_text(
        encoding="utf-8"
    )
    assert "adduser" in dockerfile
    assert "USER wiflow" in dockerfile


def test_m19_4_docker_compose_hardening_healthchecks_and_graceful_shutdown() -> None:
    compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert compose.count("stop_grace_period: 30s") >= 4
    assert "--pidfile=/tmp/celerybeat.pid" in compose
    assert "--schedule=/tmp/celerybeat-schedule" in compose
    # FreeRADIUS healthcheck verifies radiusd + UDP 1812 (0x0714) and UDP 1813 (0x0715)
    assert "pidof radiusd" in compose
    assert ":0714 " in compose
    assert ":0715 " in compose


def test_m19_4_beat_cmdline_check_supports_tmp_pid_and_schedule_flags() -> None:
    cmdline = (
        b"/usr/local/bin/python\x00/usr/local/bin/celery\x00-A\x00app.celery_app\x00"
        b"beat\x00--loglevel=info\x00--pidfile=/tmp/celerybeat.pid\x00"
        b"--schedule=/tmp/celerybeat-schedule\x00"
    )
    assert is_celery_beat_cmdline(cmdline) is True


def test_m19_4_beat_singleton_lock_prevents_duplicate_schedulers() -> None:
    redis_url = get_settings().redis_url
    client = redis.Redis.from_url(redis_url, socket_connect_timeout=2)
    try:
        client.ping()
    except Exception as exc:  # pragma: no cover - environment guard
        pytest.skip(f"Redis unavailable for M19.4 Beat singleton lock test: {exc}")
    finally:
        client.close()  # type: ignore[no-untyped-call]

    test_key = f"wiflow:test:beat:singleton:{uuid4().hex}"
    lock_a = BeatSingletonLock(redis_url=redis_url, lock_key=test_key, ttl_seconds=20)
    lock_b = BeatSingletonLock(redis_url=redis_url, lock_key=test_key, ttl_seconds=20)

    lock_a.acquire()
    try:
        # Second concurrent Beat instance MUST fail closed
        with pytest.raises(DuplicateBeatSchedulerError):
            lock_b.acquire()

        # Non-owner Lua compare-and-delete MUST NOT delete lock_a's Redis key
        lock_b._acquired = True
        assert lock_b.release() is False
        with pytest.raises(DuplicateBeatSchedulerError):
            lock_b.acquire()
    finally:
        assert lock_a.release() is True

    # After clean release by owner, a new Beat instance can acquire cleanly
    lock_c = BeatSingletonLock(redis_url=redis_url, lock_key=test_key, ttl_seconds=20)
    lock_c.acquire()
    assert lock_c.release() is True

    # Verify _on_beat_init raises SystemExit(1) (BaseException, unswallowable by Celery) on conflict
    holder = BeatSingletonLock(
        redis_url=redis_url, lock_key=BEAT_SINGLETON_LOCK_KEY, ttl_seconds=20
    )
    holder.acquire()
    try:
        with pytest.raises(SystemExit) as exc_info:
            _on_beat_init()
        assert exc_info.value.code == 1
    finally:
        assert holder.release() is True


def test_m19_4_recovery_and_alert_tasks_never_auto_scheduled_in_beat() -> None:
    all_opt_in = Settings(
        _env_file=None,
        celery_beat_enabled=True,
        celery_schedule_m10_outbox_enabled=True,
        celery_schedule_m10_subscriptions_enabled=True,
        celery_schedule_m13_pesapal_verification_enabled=True,
        celery_schedule_m19_radacct_bridge_enabled=True,
    )
    app = create_celery_app(all_opt_in)
    scheduled = {entry["task"] for entry in app.conf.beat_schedule.values()}
    assert scheduled == {
        "wiflow.sweep_payment_outbox",
        "wiflow.sweep_due_subscriptions",
        "wiflow.sweep_pesapal_verification_jobs",
        "wiflow.sync_radacct_sessions",
    }
    for forbidden_auto_task in (
        "wiflow.recover_tenant",
        "wiflow.reconcile_tenant",
        "wiflow.poll_tenant_routers_health",
        "wiflow.deliver_tenant_notifications",
        "wiflow.deliver_platform_notifications",
        "wiflow.evaluate_tenant_incident_sla_and_suppressions",
        "wiflow.sweep_platform_sla_and_suppressions",
    ):
        assert forbidden_auto_task not in scheduled
