"""Milestone 12.10.2: Non-mutating unit tests for Celery app wiring & Docker Compose services."""

from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

from app.celery_app import (
    celery_app,
    sweep_due_subscriptions_task,
    sweep_payment_outbox_task,
)


def test_celery_app_configuration_and_beat_schedule() -> None:
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.result_serializer == "json"
    assert celery_app.conf.timezone == "UTC"
    assert celery_app.conf.enable_utc is True
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.worker_prefetch_multiplier == 1

    schedule = celery_app.conf.beat_schedule
    scheduled_tasks = {entry["task"] for entry in schedule.values()}
    assert {
        "wiflow.sweep_payment_outbox",
        "wiflow.sweep_due_subscriptions",
        "wiflow.deliver_platform_notifications",
        "wiflow.sweep_platform_sla_and_suppressions",
    }.issubset(scheduled_tasks)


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


def test_docker_compose_defines_full_demo_stack() -> None:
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

    assert "app.celery_app" in content
    assert "3001:3001" in content
    assert "http://localhost:3001" in content
