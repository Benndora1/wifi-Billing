"""Milestone 11.7.5.1 tests: durable SLA escalation engine, routing, concurrency & RLS."""

import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformWorkerContext,
    VerifiedTenantContext,
    platform_worker_transaction,
    tenant_scoped_transaction,
)
from app.modules.identity.models import User
from app.modules.monitoring.alerting_service import (
    AlertConfigurationError,
    create_platform_alert_channel,
    create_tenant_alert_channel,
    list_platform_incident_notifications,
    list_tenant_incident_notifications,
)
from app.modules.monitoring.health_service import ComponentHealth
from app.modules.monitoring.incident_service import (
    SignalDraft,
    acknowledge_incident,
    detect_platform_incidents,
    evaluate_platform_sla_escalations,
    evaluate_tenant_sla_escalations,
    get_tenant_incident,
    list_tenant_incident_events,
    reopen_incident,
    resolve_incident,
    suppress_incident,
    upsert_incident_from_signal_in_tx,
)
from app.modules.monitoring.models import OperationalIncident
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def m11_7_5_1_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=8, max_overflow=8)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.7.5.1 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_7_5_1_session_factory(m11_7_5_1_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_7_5_1_engine)


def _make_settings(**overrides: Any) -> Settings:
    base = get_settings()
    kwargs: dict[str, Any] = {
        "database_url": base.database_url,
        "redis_url": base.redis_url,
        "app_secret_key": "test-secret-key-at-least-32-bytes-long-012345",
    }
    kwargs.update(overrides)
    return Settings(**kwargs)


def _create_tenant(session_factory: sessionmaker[Session], prefix: str) -> UUID:
    suffix = uuid4().hex[:8]
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        t = Tenant(name=f"{prefix}-{suffix}", slug=f"{prefix}-{suffix}", status="ACTIVE")
        session.add(t)
        session.flush()
        return t.id


def _create_user(session_factory: sessionmaker[Session], prefix: str) -> UUID:
    suffix = uuid4().hex[:8]
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        u = User(
            email=f"{prefix}-{suffix}@wiflow.test",
            full_name=f"Ops {suffix}",
            password_hash="not-used",
            is_active=True,
            email_verified_at=datetime.now(UTC),
        )
        session.add(u)
        session.flush()
        return u.id


def test_m11_7_5_1_sla_escalation_levels_routing_severity_bump_and_non_escalation_guards(
    m11_7_5_1_session_factory: sessionmaker[Session],
) -> None:
    """Verify Level 0->1 (ACK SLA), Level 1->2 (Resolve SLA + sev bump), routing, & guards."""
    settings = _make_settings()
    tid = _create_tenant(m11_7_5_1_session_factory, "m11751-esc")
    uid = _create_user(m11_7_5_1_session_factory, "esc-ops")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=uid, membership_id=uuid4())
    now = datetime.now(UTC)

    # Invalid min_escalation_level rejected at channel config validation.
    with pytest.raises(AlertConfigurationError):
        create_tenant_alert_channel(
            m11_7_5_1_session_factory,
            settings=settings,
            tenant_ctx=ctx,
            name="Bad Esc Level",
            channel_type="IN_APP",
            config_json={"min_escalation_level": 3},
        )

    # Create 3 tiered channels: primary (level 0), L1 pager (level 1), L2 exec (level 2).
    ch_l0 = create_tenant_alert_channel(
        m11_7_5_1_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="Primary Inbox",
        channel_type="IN_APP",
        min_severity="LOW",
        config_json={"min_escalation_level": 0},
    )
    ch_l1 = create_tenant_alert_channel(
        m11_7_5_1_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="L1 Escalation Inbox",
        channel_type="IN_APP",
        min_severity="LOW",
        config_json={"min_escalation_level": 1},
    )
    ch_l2 = create_tenant_alert_channel(
        m11_7_5_1_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="L2 Management Inbox",
        channel_type="IN_APP",
        min_severity="LOW",
        config_json={"min_escalation_level": 2},
    )

    with tenant_scoped_transaction(m11_7_5_1_session_factory, ctx) as session:
        inc_main, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid,
                dedup_key=f"esc-main-{uuid4().hex[:8]}",
                source_subsystem="QUEUE",
                category="outbox_processing_delayed",
                resource_type="outbox_event",
                resource_id="ev-main",
                severity="MEDIUM",
                title="Delayed outbox",
                summary="Outbox event delayed.",
                evidence_json={},
            ),
            settings=settings,
        )
        inc_sup, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid,
                dedup_key=f"esc-sup-{uuid4().hex[:8]}",
                source_subsystem="QUEUE",
                category="outbox_processing_delayed",
                resource_type="outbox_event",
                resource_id="ev-sup",
                severity="MEDIUM",
                title="Suppressed incident",
                summary="Must not escalate while suppressed.",
                evidence_json={},
            ),
            settings=settings,
        )
        inc_ack, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid,
                dedup_key=f"esc-ack-{uuid4().hex[:8]}",
                source_subsystem="QUEUE",
                category="outbox_processing_delayed",
                resource_type="outbox_event",
                resource_id="ev-ack",
                severity="MEDIUM",
                title="Acknowledged incident",
                summary="Must not trigger ACK SLA breach.",
                evidence_json={},
            ),
            settings=settings,
        )
        inc_main_id, inc_sup_id, inc_ack_id = inc_main.id, inc_sup.id, inc_ack.id

    # On initial DETECTED (escalation_level == 0): ONLY ch_l0 receives notification!
    init_notifs = list_tenant_incident_notifications(
        m11_7_5_1_session_factory, tenant_ctx=ctx, incident_id=inc_main_id
    )
    assert [n.channel_id for n in init_notifs] == [ch_l0.id]

    suppress_incident(
        m11_7_5_1_session_factory,
        tenant_ctx=ctx,
        incident_id=inc_sup_id,
        suppressed_until=now + timedelta(hours=2),
        reason="Planned maintenance",
    )
    acknowledge_incident(
        m11_7_5_1_session_factory, tenant_ctx=ctx, incident_id=inc_ack_id, reason="Acked"
    )

    # Make ack_sla_due_at overdue for all 3 incidents (resolve_sla_due_at still in future).
    with tenant_scoped_transaction(m11_7_5_1_session_factory, ctx) as session:
        for row in session.scalars(select(OperationalIncident)).all():
            row.ack_sla_due_at = now - timedelta(minutes=5)
            row.resolve_sla_due_at = now + timedelta(hours=4)
        session.flush()

    # Sweep 1: ONLY inc_main (OPEN) escalates to Level 1; inc_sup and inc_ack do NOT!
    r1 = evaluate_tenant_sla_escalations(
        m11_7_5_1_session_factory, settings=settings, tenant_ctx=ctx
    )
    assert r1["escalated_level_1"] == 1
    assert r1["escalated_level_2"] == 0

    main_after_l1 = get_tenant_incident(
        m11_7_5_1_session_factory, tenant_ctx=ctx, incident_id=inc_main_id
    )
    assert main_after_l1.escalation_level == 1 and main_after_l1.severity == "MEDIUM"
    assert (
        get_tenant_incident(
            m11_7_5_1_session_factory, tenant_ctx=ctx, incident_id=inc_sup_id
        ).escalation_level
        == 0
    )
    assert (
        get_tenant_incident(
            m11_7_5_1_session_factory, tenant_ctx=ctx, incident_id=inc_ack_id
        ).escalation_level
        == 0
    )

    # L1 ESCALATED notifies ch_l0 + ch_l1, NOT ch_l2!
    l1_notifs = [
        n
        for n in list_tenant_incident_notifications(
            m11_7_5_1_session_factory, tenant_ctx=ctx, incident_id=inc_main_id
        )
        if n.event_type == "ESCALATED"
    ]
    assert {n.channel_id for n in l1_notifs} == {ch_l0.id, ch_l1.id}

    # Idempotent repeat sweep while resolve_sla_due_at is still future -> 0 escalations.
    r1_dup = evaluate_tenant_sla_escalations(
        m11_7_5_1_session_factory, settings=settings, tenant_ctx=ctx
    )
    assert r1_dup["escalated_level_1"] == 0 and r1_dup["escalated_level_2"] == 0

    # Now make resolve_sla_due_at overdue -> inc_main (L1->L2) AND inc_ack (L0->L2) escalate!
    with tenant_scoped_transaction(m11_7_5_1_session_factory, ctx) as session:
        for row in session.scalars(select(OperationalIncident)).all():
            row.resolve_sla_due_at = now - timedelta(minutes=1)
        session.flush()

    r2 = evaluate_tenant_sla_escalations(
        m11_7_5_1_session_factory, settings=settings, tenant_ctx=ctx
    )
    assert r2["escalated_level_2"] == 2  # inc_main + inc_ack; inc_sup still skipped!

    main_after_l2 = get_tenant_incident(
        m11_7_5_1_session_factory, tenant_ctx=ctx, incident_id=inc_main_id
    )
    assert main_after_l2.escalation_level == 2
    assert main_after_l2.severity == "HIGH"  # Bumped MEDIUM -> HIGH!

    evts = list_tenant_incident_events(
        m11_7_5_1_session_factory, tenant_ctx=ctx, incident_id=inc_main_id
    )
    esc_evts = [e for e in evts if e.event_type == "ESCALATED"]
    assert len(esc_evts) == 2
    assert esc_evts[0].details_json["reason_code"] == "ACK_SLA_BREACHED"
    assert esc_evts[1].details_json["reason_code"] == "RESOLVE_SLA_BREACHED"
    assert esc_evts[1].details_json["severity_before"] == "MEDIUM"
    assert esc_evts[1].details_json["severity_after"] == "HIGH"

    # L2 channel now received its escalation notification!
    all_main_notifs = list_tenant_incident_notifications(
        m11_7_5_1_session_factory, tenant_ctx=ctx, incident_id=inc_main_id
    )
    assert any(n.channel_id == ch_l2.id and n.event_type == "ESCALATED" for n in all_main_notifs)

    # Resolve & reopen resets escalation_level to 0 (with fresh future SLA deadlines).
    resolve_incident(
        m11_7_5_1_session_factory, tenant_ctx=ctx, incident_id=inc_main_id, reason="Fixed"
    )
    reopened = reopen_incident(
        m11_7_5_1_session_factory, tenant_ctx=ctx, incident_id=inc_main_id, reason="Recurred"
    )
    assert reopened.escalation_level == 0


def test_m11_7_5_1_concurrent_escalation_dedup_and_platform_worker_isolation(
    m11_7_5_1_session_factory: sessionmaker[Session],
) -> None:
    """Verify 2-thread barrier concurrency emits 1 ESCALATED event & platform isolation holds."""
    settings = _make_settings()
    tid = _create_tenant(m11_7_5_1_session_factory, "m11751-conc")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))
    now = datetime.now(UTC)

    create_tenant_alert_channel(
        m11_7_5_1_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="Conc L1",
        channel_type="IN_APP",
        min_severity="LOW",
        config_json={"min_escalation_level": 1},
    )
    with tenant_scoped_transaction(m11_7_5_1_session_factory, ctx) as session:
        inc, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid,
                dedup_key=f"conc-esc-{uuid4().hex[:8]}",
                source_subsystem="QUEUE",
                category="outbox_processing_delayed",
                resource_type="outbox_event",
                resource_id="c-1",
                severity="MEDIUM",
                title="Concurrent SLA breach",
                summary="Test concurrent escalation.",
                evidence_json={},
            ),
            settings=settings,
        )
        inc.ack_sla_due_at = now - timedelta(minutes=10)
        inc.resolve_sla_due_at = now + timedelta(hours=5)
        session.flush()
        inc_id = inc.id

    barrier = threading.Barrier(2)
    results: list[dict[str, Any]] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def _worker() -> None:
        try:
            barrier.wait(timeout=5)
            r = evaluate_tenant_sla_escalations(
                m11_7_5_1_session_factory, settings=settings, tenant_ctx=ctx
            )
            with lock:
                results.append(r)
        except BaseException as exc:  # pragma: no cover
            with lock:
                errors.append(exc)

    t1 = threading.Thread(target=_worker)
    t2 = threading.Thread(target=_worker)
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)
    assert not errors, f"Concurrent escalation failed: {errors}"
    assert sum(r["escalated_level_1"] for r in results) == 1

    evts = list_tenant_incident_events(
        m11_7_5_1_session_factory, tenant_ctx=ctx, incident_id=inc_id
    )
    assert len([e for e in evts if e.event_type == "ESCALATED"]) == 1
    notifs = list_tenant_incident_notifications(
        m11_7_5_1_session_factory, tenant_ctx=ctx, incident_id=inc_id
    )
    assert len(notifs) == 1 and notifs[0].event_type == "ESCALATED"

    # Platform SLA escalation runs strictly under platform_worker_transaction (zero tenant access).
    p_ch = create_platform_alert_channel(
        m11_7_5_1_session_factory,
        settings=settings,
        name=f"Platform L1 {uuid4().hex[:6]}",
        channel_type="IN_APP",
        min_severity="HIGH",
        config_json={"min_escalation_level": 1},
    )
    wctx = VerifiedPlatformWorkerContext(
        worker_name="m11751-plat-worker", task_name="evaluate_platform_sla_escalations"
    )
    comp = f"redis-m11751-{uuid4().hex[:6]}"
    detect_platform_incidents(
        m11_7_5_1_session_factory,
        settings=settings,
        worker_ctx=wctx,
        component_health=[
            ComponentHealth(
                name=comp,
                status="UNAVAILABLE",
                latency_ms=10.0,
                last_successful_check=None,
                error="down",
            )
        ],
    )
    with platform_worker_transaction(m11_7_5_1_session_factory, wctx) as session:
        p_inc = session.scalar(
            select(OperationalIncident).where(
                OperationalIncident.dedup_key == f"health:{comp}:availability"
            )
        )
        assert p_inc is not None
        p_inc.ack_sla_due_at = now - timedelta(minutes=5)
        p_inc.resolve_sla_due_at = now + timedelta(hours=2)
        p_inc_id = p_inc.id
        session.flush()

    p_res = evaluate_platform_sla_escalations(
        m11_7_5_1_session_factory, settings=settings, worker_ctx=wctx
    )
    assert p_res["escalated_level_1"] >= 1
    p_notifs = list_platform_incident_notifications(
        m11_7_5_1_session_factory, incident_id=p_inc_id
    )
    assert any(n.channel_id == p_ch.id and n.event_type == "ESCALATED" for n in p_notifs)
