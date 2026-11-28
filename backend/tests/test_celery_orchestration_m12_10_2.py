"""Milestone 12.10.2 / R1: Non-mutating unit tests for Celery scheduler governance & Compose."""

from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

from app.celery_app import (
    celery_app,
    create_celery_app,
    sweep_due_subscriptions_task,
    sweep_payment_outbox_task,
)
from app.core.config import Settings


def test_celery_app_beat_schedule_is_empty_by_default() -> None:
    default_settings = Settings(_env_file=None)  # type: ignore[call-arg]
    app = create_celery_app(default_settings)

    assert app.conf.task_serializer == "json"
    assert app.conf.result_serializer == "json"
    assert app.conf.timezone == "UTC"
    assert app.conf.enable_utc is True
    assert app.conf.task_acks_late is True
    assert app.conf.worker_prefetch_multiplier == 1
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


def test_sweep_payment_outbox_task_delegates_to_tenant_service() -> None:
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
    }
    mock_discover.assert_called_once_with(fake_sf, limit=50)
    assert mock_process.call_count == 2


def test_sweep_due_subscriptions_task_isolates_per_tenant_errors() -> None:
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
    }


def test_docker_compose_excludes_celery_beat_from_default_up() -> None:
    compose_path = Path(__file__).resolve().parents[2] / "docker-compose.yml"
    content = compose_path.read_text(encoding="utf-8")

    for required_service in (
        "postgres:",
        "redis:",
        "backend:",
        "celery-worker:",
        "celery-beat:",
        "frontend:",
        "captive-portal:",
        "freeradius:",
    ):
        assert required_service in content, f"Missing service {required_service} in docker-compose"

    beat_block = content.split("celery-beat:", 1)[1].split("frontend:", 1)[0]
    assert "profiles:" in beat_block
    assert "- scheduler" in beat_block
    assert "CELERY_BEAT_ENABLED: ${CELERY_BEAT_ENABLED:-false}" in beat_block
