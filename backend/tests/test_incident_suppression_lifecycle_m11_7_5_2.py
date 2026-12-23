"""Milestone 11.7.5.2 tests: suppression duration, manual unsuppress, expiry & concurrency."""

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
    create_platform_alert_channel,
    create_tenant_alert_channel,
    list_platform_incident_notifications,
    list_tenant_incident_notifications,
)
from app.modules.monitoring.health_service import ComponentHealth
from app.modules.monitoring.incident_service import (
    ALLOWED_LIFECYCLE_TRANSITIONS,
    IncidentTransitionError,
    SignalDraft,
    detect_platform_incidents,
    evaluate_tenant_sla_escalations,
    expire_platform_suppressed_incidents,
    expire_tenant_suppressed_incidents,
    get_tenant_incident,
    list_tenant_incident_events,
    suppress_incident,
    unsuppress_incident,
    upsert_incident_from_signal_in_tx,
)
from app.modules.monitoring.models import OperationalIncident
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def m11_7_5_2_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=8, max_overflow=8)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.7.5.2 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_7_5_2_session_factory(m11_7_5_2_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_7_5_2_engine)


def _make_settings(**overrides: Any) -> Settings:
    base = get_settings()
    kwargs: dict[str, Any] = {
        "database_url": base.database_url,
        "redis_url": base.redis_url,
        "app_secret_key": "test-secret-key-at-least-32-bytes-long-012345",
        "incident_max_suppression_hours": 168,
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


def test_m11_7_5_2_max_duration_manual_unsuppress_and_both_slas_overdue_edge_case(
    m11_7_5_2_session_factory: sessionmaker[Session],
) -> None:
    """Verify 168h max suppression, manual unsuppress + SLA refresh, and dual-SLA overdue."""
    assert "OPEN" in ALLOWED_LIFECYCLE_TRANSITIONS["SUPPRESSED"]
    settings = _make_settings(incident_max_suppression_hours=168)
    tid = _create_tenant(m11_7_5_2_session_factory, "m11752-man")
    uid = _create_user(m11_7_5_2_session_factory, "m11752-ops")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=uid, membership_id=uuid4())
    now = datetime.now(UTC)

    create_tenant_alert_channel(
        m11_7_5_2_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="Ops Inbox",
        channel_type="IN_APP",
        min_severity="LOW",
    )

    with tenant_scoped_transaction(m11_7_5_2_session_factory, ctx) as session:
        inc, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid,
                dedup_key=f"sup-man-{uuid4().hex[:8]}",
                source_subsystem="QUEUE",
                category="outbox_processing_delayed",
                resource_type="outbox_event",
                resource_id="s-1",
                severity="MEDIUM",
                title="Delayed outbox",
                summary="Outbox delayed.",
                evidence_json={},
            ),
            settings=settings,
        )
        inc.escalation_level = 1
        inc.ack_sla_due_at = now - timedelta(hours=1)
        inc.resolve_sla_due_at = now - timedelta(minutes=10)
        session.flush()
        inc_id = inc.id

    # Exceeding 168h max suppression duration MUST be rejected.
    with pytest.raises(IncidentTransitionError):
        suppress_incident(
            m11_7_5_2_session_factory,
            tenant_ctx=ctx,
            incident_id=inc_id,
            suppressed_until=now + timedelta(hours=169),
            reason="Too long",
            settings=settings,
        )

    # Valid suppression within 168h succeeds.
    sup = suppress_incident(
        m11_7_5_2_session_factory,
        tenant_ctx=ctx,
        incident_id=inc_id,
        suppressed_until=now + timedelta(hours=2),
        reason="Planned work",
        settings=settings,
    )
    assert sup.status == "SUPPRESSED"

    # Manual unsuppress requires non-empty reason.
    with pytest.raises(IncidentTransitionError):
        unsuppress_incident(
            m11_7_5_2_session_factory,
            tenant_ctx=ctx,
            incident_id=inc_id,
            reason="   ",
            settings=settings,
        )

    # Valid manual unsuppress -> OPEN, clears suppressed_until, resets escalation_level=0,
    # computes fresh future SLAs, appends REOPENED, and atomically enqueues notification!
    reopened = unsuppress_incident(
        m11_7_5_2_session_factory,
        tenant_ctx=ctx,
        incident_id=inc_id,
        reason="Maintenance finished early",
        settings=settings,
    )
    assert reopened.status == "OPEN"
    assert reopened.suppressed_until is None
    assert reopened.escalation_level == 0
    assert reopened.ack_sla_due_at is not None and reopened.ack_sla_due_at > now
    assert reopened.resolve_sla_due_at is not None and reopened.resolve_sla_due_at > now

    # Cannot unsuppress an already OPEN incident.
    with pytest.raises(IncidentTransitionError):
        unsuppress_incident(
            m11_7_5_2_session_factory,
            tenant_ctx=ctx,
            incident_id=inc_id,
            reason="Already open",
            settings=settings,
        )

    evts = list_tenant_incident_events(
        m11_7_5_2_session_factory, tenant_ctx=ctx, incident_id=inc_id
    )
    assert evts[-1].event_type == "REOPENED"
    assert evts[-1].status_before == "SUPPRESSED" and evts[-1].status_after == "OPEN"
    notifs = list_tenant_incident_notifications(
        m11_7_5_2_session_factory, tenant_ctx=ctx, incident_id=inc_id
    )
    assert any(n.event_type == "REOPENED" for n in notifs)

    # M11.7.5.1 reviewer edge case: BOTH ack_sla_due_at and resolve_sla_due_at overdue at once ->
    # deterministic direct Level 2 escalation with 1 ESCALATED event and 1 severity bump!
    with tenant_scoped_transaction(m11_7_5_2_session_factory, ctx) as session:
        row = session.scalar(select(OperationalIncident).where(OperationalIncident.id == inc_id))
        assert row is not None
        row.ack_sla_due_at = now - timedelta(hours=30)
        row.resolve_sla_due_at = now - timedelta(hours=2)
        session.flush()
    esc_res = evaluate_tenant_sla_escalations(
        m11_7_5_2_session_factory, settings=settings, tenant_ctx=ctx
    )
    assert esc_res["escalated_level_1"] == 0 and esc_res["escalated_level_2"] == 1
    after_esc = get_tenant_incident(m11_7_5_2_session_factory, tenant_ctx=ctx, incident_id=inc_id)
    assert after_esc.escalation_level == 2 and after_esc.severity == "HIGH"
    esc_evts = [
        e
        for e in list_tenant_incident_events(
            m11_7_5_2_session_factory, tenant_ctx=ctx, incident_id=inc_id
        )
        if e.event_type == "ESCALATED"
    ]
    assert len(esc_evts) == 1
    assert esc_evts[0].details_json["escalation_level"] == 2
    assert esc_evts[0].details_json["severity_before"] == "MEDIUM"
    assert esc_evts[0].details_json["severity_after"] == "HIGH"


def test_m11_7_5_2_proactive_concurrent_expiry_and_platform_worker_isolation(
    m11_7_5_2_session_factory: sessionmaker[Session],
) -> None:
    """Verify barrier-synchronized concurrent expiry emits 1 REOPENED & platform isolation holds."""
    settings = _make_settings()
    tid = _create_tenant(m11_7_5_2_session_factory, "m11752-exp")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))
    now = datetime.now(UTC)

    create_tenant_alert_channel(
        m11_7_5_2_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="Expiry Inbox",
        channel_type="IN_APP",
        min_severity="LOW",
    )

    with tenant_scoped_transaction(m11_7_5_2_session_factory, ctx) as session:
        inc_exp, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid,
                dedup_key=f"exp-due-{uuid4().hex[:8]}",
                source_subsystem="QUEUE",
                category="outbox_processing_delayed",
                resource_type="outbox_event",
                resource_id="exp-1",
                severity="MEDIUM",
                title="Expiring suppression",
                summary="Will expire.",
                evidence_json={},
            ),
            settings=settings,
        )
        inc_future, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid,
                dedup_key=f"exp-fut-{uuid4().hex[:8]}",
                source_subsystem="QUEUE",
                category="outbox_processing_delayed",
                resource_type="outbox_event",
                resource_id="exp-2",
                severity="MEDIUM",
                title="Active suppression",
                summary="Must remain suppressed.",
                evidence_json={},
            ),
            settings=settings,
        )
        inc_exp.status = "SUPPRESSED"
        inc_exp.suppressed_until = now - timedelta(seconds=10)
        inc_exp.escalation_level = 1
        inc_future.status = "SUPPRESSED"
        inc_future.suppressed_until = now + timedelta(hours=3)
        session.flush()
        inc_exp_id, inc_future_id = inc_exp.id, inc_future.id

    barrier = threading.Barrier(2)
    results: list[dict[str, Any]] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def _worker() -> None:
        try:
            barrier.wait(timeout=5)
            r = expire_tenant_suppressed_incidents(
                m11_7_5_2_session_factory, settings=settings, tenant_ctx=ctx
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
    assert not errors, f"Concurrent expiry failed: {errors}"
    assert sum(r["expired_reopened"] for r in results) == 1

    exp_after = get_tenant_incident(
        m11_7_5_2_session_factory, tenant_ctx=ctx, incident_id=inc_exp_id
    )
    fut_after = get_tenant_incident(
        m11_7_5_2_session_factory, tenant_ctx=ctx, incident_id=inc_future_id
    )
    assert exp_after.status == "OPEN" and exp_after.suppressed_until is None
    assert exp_after.escalation_level == 0
    assert exp_after.ack_sla_due_at is not None and exp_after.ack_sla_due_at > now
    assert fut_after.status == "SUPPRESSED"

    evts = list_tenant_incident_events(
        m11_7_5_2_session_factory, tenant_ctx=ctx, incident_id=inc_exp_id
    )
    reop_evts = [e for e in evts if e.event_type == "REOPENED"]
    assert len(reop_evts) == 1 and reop_evts[0].actor_type == "SYSTEM_WORKER"
    reop_notifs = [
        n
        for n in list_tenant_incident_notifications(
            m11_7_5_2_session_factory, tenant_ctx=ctx, incident_id=inc_exp_id
        )
        if n.event_type == "REOPENED"
    ]
    assert len(reop_notifs) == 1

    # Platform suppression expiry under platform_worker_transaction (zero tenant visibility).
    create_platform_alert_channel(
        m11_7_5_2_session_factory,
        settings=settings,
        name=f"Platform Exp Inbox {uuid4().hex[:6]}",
        channel_type="IN_APP",
        min_severity="HIGH",
    )
    wctx = VerifiedPlatformWorkerContext(
        worker_name="m11752-plat-worker", task_name="expire_platform_suppressed_incidents"
    )
    comp = f"redis-m11752-{uuid4().hex[:6]}"
    detect_platform_incidents(
        m11_7_5_2_session_factory,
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
    with platform_worker_transaction(m11_7_5_2_session_factory, wctx) as session:
        p_inc = session.scalar(
            select(OperationalIncident).where(
                OperationalIncident.dedup_key == f"health:{comp}:availability"
            )
        )
        assert p_inc is not None
        p_inc.status = "SUPPRESSED"
        p_inc.suppressed_until = now - timedelta(seconds=5)
        p_inc_id = p_inc.id
        session.flush()

    p_res = expire_platform_suppressed_incidents(
        m11_7_5_2_session_factory, settings=settings, worker_ctx=wctx
    )
    assert p_res["expired_reopened"] >= 1
    p_notifs = list_platform_incident_notifications(
        m11_7_5_2_session_factory, incident_id=p_inc_id
    )
    assert any(n.event_type == "REOPENED" for n in p_notifs)
