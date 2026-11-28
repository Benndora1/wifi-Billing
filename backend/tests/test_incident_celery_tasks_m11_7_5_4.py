"""Milestone 11.7.5.4: Celery On-Demand SLA Escalation & Suppression Tasks tests.

Verifies against live PostgreSQL (FORCE RLS, zero BYPASSRLS):
1. Both tenant and platform tasks are registered on `celery_app` and NOT in `beat_schedule`.
2. Trusted tenant context verification: valid ACTIVE tenant executes; unknown or
   non-ACTIVE (SUSPENDED) tenant cleanly returns a structured no-op summary; malformed
   tenant_id or invalid/boolean/non-positive max_items raises ValueError; oversized
   max_items is bounded to 200.
3. Strict tenant/platform RLS isolation: tenant task only affects its own tenant's
   incidents (never other tenants or PLATFORM); platform task uses
   `VerifiedPlatformWorkerContext` and only affects PLATFORM incidents (never TENANT).
4. Retry idempotency: repeated invocation and partial-failure + retry (suppression expiry
   commits, escalation raises, retry succeeds) produce zero duplicate REOPENED or
   ESCALATED events.
5. Safe failure logging: exceptions are logged without exposing secrets or sensitive
   tenant strings from the exception payload.
"""

import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session, sessionmaker

import workers.celery_app as celery_mod
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformWorkerContext,
    VerifiedTenantContext,
    platform_worker_transaction,
    tenant_scoped_transaction,
)
from app.modules.monitoring.incident_service import (
    SignalDraft,
    evaluate_platform_sla_escalations,
    evaluate_tenant_sla_escalations,
    get_tenant_incident,
    list_tenant_incident_events,
    upsert_incident_from_signal_in_tx,
)
from app.modules.monitoring.models import IncidentEvent, OperationalIncident
from app.modules.tenants.models import Tenant


@pytest.fixture()
def m11_7_5_4_session_factory() -> Iterator[sessionmaker[Session]]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url)
    factory = create_session_factory(engine)
    try:
        yield factory
    finally:
        engine.dispose()


def _mk_tenant(
    sf: sessionmaker[Session], slug_prefix: str
) -> tuple[UUID, VerifiedTenantContext]:
    u = uuid4().hex[:8]
    with sf() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        t = Tenant(
            name=f"M11754 {slug_prefix} {u}",
            slug=f"m11754-{slug_prefix}-{u}",
            status="ACTIVE",
        )
        session.add(t)
        session.flush()
        tid = t.id
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))
    return tid, ctx


def _seed_overdue_incident(
    sf: sessionmaker[Session],
    *,
    settings: Settings,
    scope: str,
    tenant_ctx: VerifiedTenantContext | None,
    worker_ctx: VerifiedPlatformWorkerContext | None,
    dedup_key: str,
    suppressed_expired: bool = False,
) -> UUID:
    now = datetime.now(UTC)
    if scope == "TENANT":
        assert tenant_ctx is not None
        with tenant_scoped_transaction(sf, tenant_ctx) as session:
            inc, _ = upsert_incident_from_signal_in_tx(
                session,
                draft=SignalDraft(
                    scope="TENANT",
                    tenant_id=tenant_ctx.tenant_id,
                    dedup_key=dedup_key,
                    source_subsystem="QUEUE",
                    category="outbox_processing_delayed",
                    resource_type="outbox_event",
                    resource_id=dedup_key,
                    severity="LOW",
                    title=f"Tenant incident {dedup_key}",
                    summary="Overdue test incident.",
                    evidence_json={},
                ),
                settings=settings,
            )
            if suppressed_expired:
                inc.status = "SUPPRESSED"
                inc.suppressed_until = now - timedelta(minutes=5)
            else:
                inc.ack_sla_due_at = now - timedelta(minutes=10)
            session.flush()
            return inc.id
    else:
        assert worker_ctx is not None
        with platform_worker_transaction(sf, worker_ctx) as session:
            inc, _ = upsert_incident_from_signal_in_tx(
                session,
                draft=SignalDraft(
                    scope="PLATFORM",
                    tenant_id=None,
                    dedup_key=dedup_key,
                    source_subsystem="WORKER",
                    category="worker_offline",
                    resource_type="worker_heartbeat",
                    resource_id=dedup_key,
                    severity="LOW",
                    title=f"Platform incident {dedup_key}",
                    summary="Overdue platform incident.",
                    evidence_json={},
                ),
                settings=settings,
            )
            if suppressed_expired:
                inc.status = "SUPPRESSED"
                inc.suppressed_until = now - timedelta(minutes=5)
            else:
                inc.ack_sla_due_at = now - timedelta(minutes=10)
            session.flush()
            return inc.id


def test_m11_7_5_4_celery_tasks_registration_context_isolation_and_bounds(
    m11_7_5_4_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(celery_mod, "_worker_session_factory", m11_7_5_4_session_factory)
    monkeypatch.setattr(celery_mod, "_settings", settings)

    # 1. Registered on celery_app, strictly ABSENT from beat_schedule.
    tenant_task_name = "workers.celery_app.evaluate_tenant_incident_sla_and_suppressions_task"
    platform_task_name = "workers.celery_app.evaluate_platform_incident_sla_and_suppressions_task"
    assert tenant_task_name in celery_mod.celery_app.tasks
    assert platform_task_name in celery_mod.celery_app.tasks
    beat_tasks = {
        cfg.get("task") for cfg in (celery_mod.celery_app.conf.beat_schedule or {}).values()
    }
    assert tenant_task_name not in beat_tasks
    assert platform_task_name not in beat_tasks

    # 2. Input validation & bounding of max_items and tenant_id.
    with pytest.raises(ValueError, match="max_items"):
        celery_mod.evaluate_tenant_incident_sla_and_suppressions_task(str(uuid4()), max_items=0)
    with pytest.raises(ValueError, match="max_items"):
        celery_mod.evaluate_tenant_incident_sla_and_suppressions_task(str(uuid4()), max_items=True)
    with pytest.raises(ValueError, match="max_items"):
        celery_mod.evaluate_platform_incident_sla_and_suppressions_task(max_items=-5)
    with pytest.raises(ValueError, match="Invalid tenant_id"):
        celery_mod.evaluate_tenant_incident_sla_and_suppressions_task("not-a-uuid")

    # Unknown tenant -> safe structured no-op summary (tenant_active=False).
    unknown_tid = uuid4()
    unknown_res = celery_mod.evaluate_tenant_incident_sla_and_suppressions_task(
        str(unknown_tid), max_items=999
    )
    assert unknown_res == {
        "scope": "TENANT",
        "tenant_id": str(unknown_tid),
        "tenant_active": False,
        "max_items": 200,
        "suppressions_evaluated": 0,
        "suppressions_expired_reopened": 0,
        "escalations_evaluated": 0,
        "escalated_level_1": 0,
        "escalated_level_2": 0,
    }

    # Seed two tenants + one suspended tenant + platform incidents.
    tid_a, ctx_a = _mk_tenant(m11_7_5_4_session_factory, "ta")
    tid_b, ctx_b = _mk_tenant(m11_7_5_4_session_factory, "tb")
    tid_susp, ctx_susp = _mk_tenant(m11_7_5_4_session_factory, "tsusp")
    wctx = VerifiedPlatformWorkerContext(
        worker_name="test-worker", task_name="test_m11_7_5_4", request_id="seed-req"
    )

    inc_a_esc = _seed_overdue_incident(
        m11_7_5_4_session_factory,
        settings=settings,
        scope="TENANT",
        tenant_ctx=ctx_a,
        worker_ctx=None,
        dedup_key=f"a-esc-{uuid4().hex[:6]}",
    )
    inc_a_exp = _seed_overdue_incident(
        m11_7_5_4_session_factory,
        settings=settings,
        scope="TENANT",
        tenant_ctx=ctx_a,
        worker_ctx=None,
        dedup_key=f"a-exp-{uuid4().hex[:6]}",
        suppressed_expired=True,
    )
    inc_b_esc = _seed_overdue_incident(
        m11_7_5_4_session_factory,
        settings=settings,
        scope="TENANT",
        tenant_ctx=ctx_b,
        worker_ctx=None,
        dedup_key=f"b-esc-{uuid4().hex[:6]}",
    )
    inc_susp = _seed_overdue_incident(
        m11_7_5_4_session_factory,
        settings=settings,
        scope="TENANT",
        tenant_ctx=ctx_susp,
        worker_ctx=None,
        dedup_key=f"s-esc-{uuid4().hex[:6]}",
    )
    inc_plat_esc = _seed_overdue_incident(
        m11_7_5_4_session_factory,
        settings=settings,
        scope="PLATFORM",
        tenant_ctx=None,
        worker_ctx=wctx,
        dedup_key=f"p-esc-{uuid4().hex[:6]}",
    )
    inc_plat_exp = _seed_overdue_incident(
        m11_7_5_4_session_factory,
        settings=settings,
        scope="PLATFORM",
        tenant_ctx=None,
        worker_ctx=wctx,
        dedup_key=f"p-exp-{uuid4().hex[:6]}",
        suppressed_expired=True,
    )

    # Mark tid_susp as SUSPENDED via its own tenant_scoped_transaction.
    with tenant_scoped_transaction(m11_7_5_4_session_factory, ctx_susp) as session:
        session.execute(update(Tenant).where(Tenant.id == tid_susp).values(status="SUSPENDED"))
    susp_res = celery_mod.evaluate_tenant_incident_sla_and_suppressions_task(str(tid_susp))
    assert susp_res["tenant_active"] is False
    assert susp_res["escalated_level_1"] == 0
    assert (
        get_tenant_incident(
            m11_7_5_4_session_factory, tenant_ctx=ctx_susp, incident_id=inc_susp
        ).escalation_level
        == 0
    )

    # 3. Execute tenant task for Tenant A with oversized max_items -> clamped to 200.
    res_a = celery_mod.evaluate_tenant_incident_sla_and_suppressions_task(
        str(tid_a), max_items=500, request_id="req-ta-1"
    )
    assert res_a == {
        "scope": "TENANT",
        "tenant_id": str(tid_a),
        "tenant_active": True,
        "max_items": 200,
        "suppressions_evaluated": 1,
        "suppressions_expired_reopened": 1,
        "escalations_evaluated": 1,
        "escalated_level_1": 1,
        "escalated_level_2": 0,
    }
    assert (
        get_tenant_incident(
            m11_7_5_4_session_factory, tenant_ctx=ctx_a, incident_id=inc_a_esc
        ).escalation_level
        == 1
    )
    assert (
        get_tenant_incident(
            m11_7_5_4_session_factory, tenant_ctx=ctx_a, incident_id=inc_a_exp
        ).status
        == "OPEN"
    )

    # Tenant B and Platform incidents MUST remain untouched!
    assert (
        get_tenant_incident(
            m11_7_5_4_session_factory, tenant_ctx=ctx_b, incident_id=inc_b_esc
        ).escalation_level
        == 0
    )
    with platform_worker_transaction(m11_7_5_4_session_factory, wctx) as session:
        p_esc_row = session.scalar(
            select(OperationalIncident).where(OperationalIncident.id == inc_plat_esc)
        )
        p_exp_row = session.scalar(
            select(OperationalIncident).where(OperationalIncident.id == inc_plat_exp)
        )
        assert p_esc_row is not None and p_esc_row.escalation_level == 0
        assert p_exp_row is not None and p_exp_row.status == "SUPPRESSED"

    # 4. Execute platform task -> affects ONLY platform incidents, leaves Tenant B untouched.
    res_plat = celery_mod.evaluate_platform_incident_sla_and_suppressions_task(
        max_items=350, request_id="req-plat-1"
    )
    assert res_plat["scope"] == "PLATFORM"
    assert res_plat["max_items"] == 200
    assert res_plat["suppressions_expired_reopened"] >= 1
    assert res_plat["escalated_level_1"] >= 1

    assert (
        get_tenant_incident(
            m11_7_5_4_session_factory, tenant_ctx=ctx_b, incident_id=inc_b_esc
        ).escalation_level
        == 0
    )
    with platform_worker_transaction(m11_7_5_4_session_factory, wctx) as session:
        p_esc_row2 = session.scalar(
            select(OperationalIncident).where(OperationalIncident.id == inc_plat_esc)
        )
        p_exp_row2 = session.scalar(
            select(OperationalIncident).where(OperationalIncident.id == inc_plat_exp)
        )
        assert p_esc_row2 is not None and p_esc_row2.escalation_level == 1
        assert p_exp_row2 is not None and p_exp_row2.status == "OPEN"


def test_m11_7_5_4_retry_idempotency_and_safe_failure_logging(
    m11_7_5_4_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(celery_mod, "_worker_session_factory", m11_7_5_4_session_factory)
    monkeypatch.setattr(celery_mod, "_settings", settings)

    tid, ctx = _mk_tenant(m11_7_5_4_session_factory, "retry")
    inc_exp = _seed_overdue_incident(
        m11_7_5_4_session_factory,
        settings=settings,
        scope="TENANT",
        tenant_ctx=ctx,
        worker_ctx=None,
        dedup_key=f"retry-exp-{uuid4().hex[:6]}",
        suppressed_expired=True,
    )
    inc_esc = _seed_overdue_incident(
        m11_7_5_4_session_factory,
        settings=settings,
        scope="TENANT",
        tenant_ctx=ctx,
        worker_ctx=None,
        dedup_key=f"retry-esc-{uuid4().hex[:6]}",
    )

    # 1. Partial failure: suppression expiry commits, escalation raises with a secret-like string.
    secret_sentinel = "SUPER_SECRET_WEBHOOK_KEY_9999"

    def _boom_once(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError(f"db failure leaking {secret_sentinel}")

    monkeypatch.setattr(celery_mod, "evaluate_tenant_sla_escalations", _boom_once)
    with caplog.at_level(logging.ERROR, logger="workers.celery_app"), pytest.raises(RuntimeError):
        celery_mod.evaluate_tenant_incident_sla_and_suppressions_task(
            str(tid), max_items=50, request_id="req-fail-1"
        )

    # Verify log recorded safe metadata and NEVER leaked the secret sentinel.
    assert any(
        "RuntimeError" in rec.getMessage() and "req-fail-1" in rec.getMessage()
        for rec in caplog.records
    )
    assert all(secret_sentinel not in rec.getMessage() for rec in caplog.records)

    # 2. Restore escalation function and retry the task twice -> zero duplicate events!
    monkeypatch.setattr(
        celery_mod, "evaluate_tenant_sla_escalations", evaluate_tenant_sla_escalations
    )
    retry1 = celery_mod.evaluate_tenant_incident_sla_and_suppressions_task(
        str(tid), max_items=50, request_id="req-retry-1"
    )
    assert retry1["suppressions_expired_reopened"] == 0  # already reopened on first attempt
    assert retry1["escalated_level_1"] == 1

    retry2 = celery_mod.evaluate_tenant_incident_sla_and_suppressions_task(
        str(tid), max_items=50, request_id="req-retry-2"
    )
    assert retry2["suppressions_expired_reopened"] == 0
    assert retry2["escalated_level_1"] == 0
    assert retry2["escalated_level_2"] == 0

    exp_events = list_tenant_incident_events(
        m11_7_5_4_session_factory, tenant_ctx=ctx, incident_id=inc_exp
    )
    esc_events = list_tenant_incident_events(
        m11_7_5_4_session_factory, tenant_ctx=ctx, incident_id=inc_esc
    )
    assert sum(1 for e in exp_events if e.event_type == "REOPENED") == 1
    assert sum(1 for e in esc_events if e.event_type == "ESCALATED") == 1

    # 3. Platform task failure logging also never leaks secrets.
    caplog.clear()
    monkeypatch.setattr(celery_mod, "evaluate_platform_sla_escalations", _boom_once)
    with caplog.at_level(logging.ERROR, logger="workers.celery_app"), pytest.raises(RuntimeError):
        celery_mod.evaluate_platform_incident_sla_and_suppressions_task(
            max_items=25, request_id="req-plat-fail"
        )
    monkeypatch.setattr(
        celery_mod, "evaluate_platform_sla_escalations", evaluate_platform_sla_escalations
    )
    assert any(
        "RuntimeError" in rec.getMessage() and "req-plat-fail" in rec.getMessage()
        for rec in caplog.records
    )
    assert all(secret_sentinel not in rec.getMessage() for rec in caplog.records)

    with tenant_scoped_transaction(m11_7_5_4_session_factory, ctx) as session:
        assert (
            session.scalar(
                select(IncidentEvent.id).where(IncidentEvent.incident_id == inc_esc).limit(1)
            )
            is not None
        )
