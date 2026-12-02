"""Milestone 12.10.2 / R1 & R2: Non-mutating tests for scheduler governance & worker reliability."""

from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from app.celery_app import (
    DEFAULT_TASK_SOFT_TIME_LIMIT_SECONDS,
    DEFAULT_TASK_TIME_LIMIT_SECONDS,
    TenantSweepFailureError,
    _on_worker_process_init,
    _on_worker_ready,
    celery_app,
    create_celery_app,
    is_celery_beat_cmdline,
    sweep_due_subscriptions_task,
    sweep_payment_outbox_task,
    verify_celery_beat_health,
)
from app.core.config import Settings
from app.db.session import get_engine


def test_celery_app_beat_schedule_is_empty_and_time_limits_are_bounded() -> None:
    default_settings = Settings(_env_file=None)  # type: ignore[call-arg]
    app = create_celery_app(default_settings)

    assert app.conf.task_serializer == "json"
    assert app.conf.result_serializer == "json"
    assert app.conf.timezone == "UTC"
    assert app.conf.enable_utc is True
    assert app.conf.task_acks_late is True
    assert app.conf.task_reject_on_worker_lost is True
    assert app.conf.worker_prefetch_multiplier == 1
    assert app.conf.task_soft_time_limit == DEFAULT_TASK_SOFT_TIME_LIMIT_SECONDS
    assert app.conf.task_time_limit == DEFAULT_TASK_TIME_LIMIT_SECONDS
    assert app.conf.beat_schedule == {}
    assert celery_app.conf.beat_schedule == {}


def test_celery_beat_only_enables_explicitly_opted_in_m10_tasks() -> None:
    # Master flag alone enables nothing without explicit per-task opt-in.
    beat_only = create_celery_app(
        Settings(_env_file=None, celery_beat_enabled=True)  # type: ignore[call-arg]
    )
    assert beat_only.conf.beat_schedule == {}

    # Enabling both M10 flags schedules ONLY M10 outbox + subscription tasks — NEVER M11.7.5/M11.6.
    m10_enabled = create_celery_app(
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            celery_beat_enabled=True,
            celery_schedule_m10_outbox_enabled=True,
            celery_schedule_m10_subscriptions_enabled=True,
        )
    )
    scheduled_tasks = {entry["task"] for entry in m10_enabled.conf.beat_schedule.values()}
    assert scheduled_tasks == {
        "wiflow.sweep_payment_outbox",
        "wiflow.sweep_due_subscriptions",
    }
    assert "wiflow.deliver_platform_notifications" not in scheduled_tasks
    assert "wiflow.sweep_platform_sla_and_suppressions" not in scheduled_tasks


def test_import_and_create_celery_app_do_not_initialize_db_engine_pre_fork() -> None:
    # M3: Importing celery_app and constructing the Celery instance must not touch DB engine cache.
    get_engine.cache_clear()
    _ = create_celery_app(Settings(_env_file=None))  # type: ignore[call-arg]
    assert get_engine.cache_info().currsize == 0

    # Calling _on_worker_process_init with no cached engine is a safe no-op.
    _on_worker_process_init()
    assert get_engine.cache_info().currsize == 0

    # When an engine WAS cached pre-fork, _on_worker_process_init disposes and clears it.
    fake_engine = MagicMock()
    with patch("app.celery_app.get_engine") as mock_get_engine:
        mock_get_engine.cache_info.return_value = MagicMock(currsize=1)
        mock_get_engine.return_value = fake_engine
        _on_worker_process_init()
        fake_engine.dispose.assert_called_once()
        mock_get_engine.cache_clear.assert_called_once()


def test_worker_ready_lazily_attaches_and_starts_lifecycle_manager() -> None:
    fake_sf = MagicMock()
    fake_manager = MagicMock()
    with (
        patch("app.celery_app.get_session_factory", return_value=fake_sf),
        patch(
            "app.celery_app.attach_celery_lifecycle_hooks", return_value=fake_manager
        ) as mock_attach,
    ):
        _on_worker_ready()

    mock_attach.assert_called_once_with(
        fake_sf,
        worker_name="wiflow-celery-worker",
        worker_type="GENERAL",
        dispatch_uid="wiflow.celery_app.worker_lifecycle",
    )
    fake_manager.start.assert_called_once()


def test_sweep_payment_outbox_task_delegates_and_raises_on_total_failure() -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    fake_sf = MagicMock()

    with (
        patch("app.celery_app.get_session_factory", return_value=fake_sf),
        patch(
            "app.celery_app.discover_tenants_with_pending_outbox",
            return_value=[tenant_a, tenant_b],
        ) as mock_discover,
        patch(
            "app.celery_app.process_tenant_outbox_events",
            side_effect=[{"processed": 2}, {"processed": 1}],
        ) as mock_process,
    ):
        result = sweep_payment_outbox_task(limit=50, max_events_per_tenant=25)

    assert result == {
        "tenants_discovered": 2,
        "tenants_processed": 2,
        "events_processed": 3,
        "errors": 0,
        "partial_failure": False,
    }
    mock_discover.assert_called_once_with(fake_sf, limit=50)
    assert mock_process.call_count == 2

    # M1: Total failure across all discovered tenants must raise TenantSweepFailureError.
    with (
        patch("app.celery_app.get_session_factory", return_value=fake_sf),
        patch(
            "app.celery_app.discover_tenants_with_pending_outbox",
            return_value=[tenant_a, tenant_b],
        ),
        patch(
            "app.celery_app.process_tenant_outbox_events",
            side_effect=RuntimeError("db error"),
        ),
        pytest.raises(TenantSweepFailureError, match="All 2 discovered tenant"),
    ):
        sweep_payment_outbox_task(limit=50, max_events_per_tenant=25)


def test_sweep_due_subscriptions_task_isolates_partial_errors_and_raises_on_total_failure() -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    fake_sf = MagicMock()

    with (
        patch("app.celery_app.get_session_factory", return_value=fake_sf),
        patch(
            "app.celery_app.discover_tenants_with_due_subscriptions",
            return_value=[tenant_a, tenant_b],
        ),
        patch(
            "app.celery_app.sweep_due_subscriptions_for_tenant",
            side_effect=[RuntimeError("simulated failure"), {"activated": 1, "expired": 2}],
        ),
    ):
        result = sweep_due_subscriptions_task(limit=10)

    assert result == {
        "tenants_discovered": 2,
        "tenants_processed": 1,
        "activated": 1,
        "expired": 2,
        "errors": 1,
        "partial_failure": True,
    }

    with (
        patch("app.celery_app.get_session_factory", return_value=fake_sf),
        patch(
            "app.celery_app.discover_tenants_with_due_subscriptions",
            return_value=[tenant_a],
        ),
        patch(
            "app.celery_app.sweep_due_subscriptions_for_tenant",
            side_effect=RuntimeError("total failure"),
        ),
        pytest.raises(TenantSweepFailureError, match="All 1 discovered tenant"),
    ):
        sweep_due_subscriptions_task(limit=10)


def test_docker_compose_enforces_migration_ordering_healthchecks_and_beat_profile() -> None:
    compose_path = Path(__file__).resolve().parents[2] / "docker-compose.yml"
    content = compose_path.read_text(encoding="utf-8")

    for required_service in (
        "postgres:",
        "redis:",
        "migrate:",
        "backend:",
        "celery-worker:",
        "celery-beat:",
        "frontend:",
        "captive-portal:",
        "freeradius:",
    ):
        assert required_service in content, f"Missing service {required_service} in docker-compose"

    migrate_block = content.split("migrate:", 1)[1].split("backend:", 1)[0]
    assert 'restart: "no"' in migrate_block
    assert "alembic upgrade head" in migrate_block
    assert "app.db.bootstrap_roles" in migrate_block
    assert "condition: service_healthy" in migrate_block

    backend_block = content.split("backend:", 1)[1].split("celery-worker:", 1)[0]
    assert "migrate:" in backend_block
    assert "condition: service_completed_successfully" in backend_block
    assert "/api/v1/health/ready" in backend_block

    worker_block = content.split("celery-worker:", 1)[1].split("celery-beat:", 1)[0]
    assert "migrate:" in worker_block
    assert "condition: service_completed_successfully" in worker_block
    assert "inspect ping" in worker_block

    beat_block = content.split("celery-beat:", 1)[1].split("frontend:", 1)[0]
    assert "profiles:" in beat_block
    assert "- scheduler" in beat_block
    assert "migrate:" in beat_block
    assert "condition: service_completed_successfully" in beat_block
    assert "celery-worker:" in beat_block
    assert "healthcheck:" in beat_block
    assert "verify_celery_beat_health()" in beat_block
    assert "CELERY_BEAT_ENABLED: ${CELERY_BEAT_ENABLED:-false}" in beat_block


def test_celery_beat_health_check_validates_pid1_and_fails_closed(tmp_path: Path) -> None:
    # Valid PID 1 Celery Beat command lines
    valid_python_wrapped = (
        b"/usr/local/bin/python3.12\x00/usr/local/bin/celery\x00-A\x00"
        b"app.celery_app\x00beat\x00--loglevel=info\x00"
    )
    valid_direct = b"celery\x00-A\x00app.celery_app\x00beat\x00--loglevel=info\x00"
    assert is_celery_beat_cmdline(valid_python_wrapped) is True
    assert is_celery_beat_cmdline(valid_direct) is True

    # Invalid / non-Beat / self-match command lines MUST fail closed
    self_match = b"python\x00-c\x00celery beat app.celery_app\x00"
    worker_cmdline = (
        b"/usr/local/bin/python3.12\x00/usr/local/bin/celery\x00-A\x00app.celery_app\x00worker\x00"
    )
    assert is_celery_beat_cmdline(self_match) is False
    assert is_celery_beat_cmdline(worker_cmdline) is False
    assert is_celery_beat_cmdline(b"") is False

    # Missing /proc/1/cmdline fails closed
    with pytest.raises(RuntimeError, match="Unable to read Beat PID 1 cmdline"):
        verify_celery_beat_health(cmdline_path=tmp_path / "missing_cmdline")

    # Wrong process in PID 1 fails closed without even needing Redis
    wrong_proc = tmp_path / "cmdline_wrong"
    wrong_proc.write_bytes(self_match)
    with pytest.raises(RuntimeError, match="not the expected Celery Beat process"):
        verify_celery_beat_health(cmdline_path=wrong_proc)

    # Valid PID 1 + healthy Redis ping passes
    good_proc = tmp_path / "cmdline_good"
    good_proc.write_bytes(valid_python_wrapped)
    fake_redis = MagicMock()
    fake_redis.ping.return_value = True
    with patch("app.celery_app.redis.Redis.from_url", return_value=fake_redis):
        verify_celery_beat_health(cmdline_path=good_proc, redis_url="redis://localhost:6379/0")
    fake_redis.ping.assert_called_once()
    fake_redis.close.assert_called_once()

    # Valid PID 1 + failed Redis ping fails closed
    fake_redis.ping.return_value = False
    with (
        patch("app.celery_app.redis.Redis.from_url", return_value=fake_redis),
        pytest.raises(RuntimeError, match="Redis broker ping"),
    ):
        verify_celery_beat_health(cmdline_path=good_proc, redis_url="redis://localhost:6379/0")
