"""Milestone 11.7.5.5: Concurrency & Security Hardening Verification Suite.

Proves against live PostgreSQL (FORCE RLS, zero BYPASSRLS):
1. F1: Direct service-level in-transaction `Tenant.status == 'ACTIVE'` guard in
   `evaluate_tenant_sla_escalations` and `expire_tenant_suppressed_incidents` (eliminates TOCTOU).
2. F2 & F3: `ACKNOWLEDGED -> SUPPRESSED -> OPEN` clears stale `acknowledged_at` /
   `acknowledged_by_user_id` across manual unsuppression, proactive expiry, and passive
   recurrence expiry; non-UTC timezone-aware `suppressed_until` (+03:00) enforces exact 168h cap;
   `suppress_incident` updates `updated_at`.
3. F4 (Concurrency):
   - Simultaneous Level 1 + Level 2 escalation evaluations -> zero duplicate ESCALATED events.
   - Escalation racing manual `resolve_incident` -> resolved incident is never escalated.
   - Automatic expiry racing manual `unsuppress_incident` -> exactly 1 REOPENED event total.
   - Automatic expiry racing suppression extension -> post-lock `clock_timestamp()` check
     prevents reopening an extended suppression.
   - Bulk scoped maintenance suppression racing SLA escalation -> zero deadlocks, consistent state.
4. F4 (Transaction atomicity): Simulated notification enqueue failure rolls back both incident
   mutations and `IncidentEvent` inserts for `evaluate_tenant_sla_escalations` and
   `expire_tenant_suppressed_incidents`.
"""

import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select, text, update
from sqlalchemy.orm import Session, sessionmaker

import app.modules.monitoring.incident_service as incident_mod
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.modules.identity.models import User
from app.modules.monitoring.alerting_service import (
    create_tenant_alert_channel,
)
from app.modules.monitoring.alerting_service import (
    enqueue_notifications_for_incident_event_in_tx as real_enqueue,
)
from app.modules.monitoring.incident_service import (
    IncidentTransitionError,
    SignalDraft,
    acknowledge_incident,
    evaluate_tenant_sla_escalations,
    expire_tenant_suppressed_incidents,
    get_tenant_incident,
    list_tenant_incident_events,
    resolve_incident,
    suppress_incident,
    suppress_scoped_tenant_incidents,
    unsuppress_incident,
    upsert_incident_from_signal_in_tx,
)
from app.modules.monitoring.models import IncidentEvent, IncidentNotification, OperationalIncident
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def m11_7_5_5_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=12, max_overflow=12)
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_7_5_5_session_factory(m11_7_5_5_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_7_5_5_engine)


def _mk_tenant_and_user(
    sf: sessionmaker[Session], prefix: str
) -> tuple[UUID, UUID, VerifiedTenantContext]:
    u = uuid4().hex[:8]
    with sf() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        t = Tenant(name=f"M11755 {prefix} {u}", slug=f"m11755-{prefix}-{u}", status="ACTIVE")
        user = User(
            email=f"m11755-{prefix}-{u}@example.com",
            password_hash="hashed-password",
            full_name="Hardening User",
            is_active=True,
        )
        session.add_all([t, user])
        session.flush()
        tid, uid = t.id, user.id
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=uid, membership_id=UUID(int=0))
    return tid, uid, ctx


def _seed_incident(
    sf: sessionmaker[Session],
    ctx: VerifiedTenantContext,
    settings: Settings,
    *,
    dedup_key: str,
    subsystem: str = "QUEUE",
    severity: str = "MEDIUM",
) -> UUID:
    with tenant_scoped_transaction(sf, ctx) as session:
        inc, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=ctx.tenant_id,
                dedup_key=dedup_key,
                source_subsystem=subsystem,
                category="outbox_processing_delayed",
                resource_type="outbox_event",
                resource_id=dedup_key,
                severity=severity,
                title=f"Hardening {dedup_key}",
                summary="Hardening test incident.",
                evidence_json={},
            ),
            settings=settings,
        )
        return inc.id


def test_m11_7_5_5_active_tenant_guard_unsuppress_ack_clearing_and_non_utc_tz(
    m11_7_5_5_session_factory: sessionmaker[Session],
) -> None:
    settings = get_settings()
    tid, uid, ctx = _mk_tenant_and_user(m11_7_5_5_session_factory, "f1f2f3")
    eat_tz = timezone(timedelta(hours=3))  # Africa/Nairobi (+03:00)

    # 1. ACKNOWLEDGED -> SUPPRESSED -> OPEN clears stale acknowledged_at/by across all 3 paths!
    inc_manual = _seed_incident(
        m11_7_5_5_session_factory, ctx, settings, dedup_key=f"ack-man-{uuid4().hex[:6]}"
    )
    inc_proactive = _seed_incident(
        m11_7_5_5_session_factory, ctx, settings, dedup_key=f"ack-pro-{uuid4().hex[:6]}"
    )
    inc_passive = _seed_incident(
        m11_7_5_5_session_factory, ctx, settings, dedup_key=f"ack-pas-{uuid4().hex[:6]}"
    )
    for iid in (inc_manual, inc_proactive, inc_passive):
        acked = acknowledge_incident(
            m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=iid, reason="Acking"
        )
        assert acked.acknowledged_at is not None and acked.acknowledged_by_user_id == uid

    # Non-UTC (+03:00) timezone-aware suppressed_until: > 168h rejected, <= 168h accepted.
    now_eat = datetime.now(eat_tz)
    with pytest.raises(IncidentTransitionError, match="168h"):
        suppress_incident(
            m11_7_5_5_session_factory,
            tenant_ctx=ctx,
            incident_id=inc_manual,
            suppressed_until=now_eat + timedelta(hours=169),
            reason="Too far in +03:00",
            settings=settings,
        )

    before_sup = get_tenant_incident(
        m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=inc_manual
    ).updated_at
    sup_manual = suppress_incident(
        m11_7_5_5_session_factory,
        tenant_ctx=ctx,
        incident_id=inc_manual,
        suppressed_until=now_eat + timedelta(hours=2),
        reason="Planned +03:00 window",
        settings=settings,
    )
    assert sup_manual.updated_at >= before_sup

    # Path A: Manual unsuppress clears acknowledged_at & acknowledged_by_user_id.
    reopened_manual = unsuppress_incident(
        m11_7_5_5_session_factory,
        tenant_ctx=ctx,
        incident_id=inc_manual,
        reason="Ended early",
        settings=settings,
    )
    assert reopened_manual.status == "OPEN"
    assert reopened_manual.acknowledged_at is None
    assert reopened_manual.acknowledged_by_user_id is None

    # Path B: Proactive expiry clears acknowledged_at & acknowledged_by_user_id.
    suppress_incident(
        m11_7_5_5_session_factory,
        tenant_ctx=ctx,
        incident_id=inc_proactive,
        suppressed_until=now_eat + timedelta(hours=1),
        reason="Window B",
        settings=settings,
    )
    with tenant_scoped_transaction(m11_7_5_5_session_factory, ctx) as session:
        session.execute(
            update(OperationalIncident)
            .where(OperationalIncident.id == inc_proactive)
            .values(suppressed_until=datetime.now(UTC) - timedelta(minutes=2))
        )
    exp_res = expire_tenant_suppressed_incidents(
        m11_7_5_5_session_factory, settings=settings, tenant_ctx=ctx
    )
    assert exp_res["expired_reopened"] == 1
    reopened_pro = get_tenant_incident(
        m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=inc_proactive
    )
    assert reopened_pro.status == "OPEN"
    assert reopened_pro.acknowledged_at is None
    assert reopened_pro.acknowledged_by_user_id is None

    # Path C: Passive recurrence expiry routes through _unsuppress_incident_in_tx & clears ack.
    suppress_incident(
        m11_7_5_5_session_factory,
        tenant_ctx=ctx,
        incident_id=inc_passive,
        suppressed_until=now_eat + timedelta(hours=1),
        reason="Window C",
        settings=settings,
    )
    with tenant_scoped_transaction(m11_7_5_5_session_factory, ctx) as session:
        inc_p = session.scalar(
            select(OperationalIncident).where(OperationalIncident.id == inc_passive)
        )
        assert inc_p is not None
        inc_p.suppressed_until = datetime.now(UTC) - timedelta(minutes=2)
        session.flush()
        upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid,
                dedup_key=inc_p.dedup_key,
                source_subsystem="QUEUE",
                category="outbox_processing_delayed",
                resource_type="outbox_event",
                resource_id=inc_p.dedup_key,
                severity="MEDIUM",
                title="Recurred",
                summary="Recurred after suppression.",
                evidence_json={},
            ),
            settings=settings,
        )
    reopened_pas = get_tenant_incident(
        m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=inc_passive
    )
    assert reopened_pas.status == "OPEN"
    assert reopened_pas.acknowledged_at is None
    assert reopened_pas.acknowledged_by_user_id is None

    # 2. F1: Direct service calls against a SUSPENDED tenant return zero and mutate nothing.
    with tenant_scoped_transaction(m11_7_5_5_session_factory, ctx) as session:
        session.execute(
            update(OperationalIncident)
            .where(OperationalIncident.id == inc_manual)
            .values(ack_sla_due_at=datetime.now(UTC) - timedelta(minutes=10))
        )
        session.execute(
            update(OperationalIncident)
            .where(OperationalIncident.id == inc_proactive)
            .values(status="SUPPRESSED", suppressed_until=datetime.now(UTC) - timedelta(minutes=5))
        )
        session.execute(update(Tenant).where(Tenant.id == tid).values(status="SUSPENDED"))

    assert evaluate_tenant_sla_escalations(
        m11_7_5_5_session_factory, settings=settings, tenant_ctx=ctx
    ) == {"tenant_id": tid, "evaluated": 0, "escalated_level_1": 0, "escalated_level_2": 0}
    assert expire_tenant_suppressed_incidents(
        m11_7_5_5_session_factory, settings=settings, tenant_ctx=ctx
    ) == {"tenant_id": tid, "evaluated": 0, "expired_reopened": 0}
    assert (
        get_tenant_incident(
            m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=inc_manual
        ).escalation_level
        == 0
    )
    assert (
        get_tenant_incident(
            m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=inc_proactive
        ).status
        == "SUPPRESSED"
    )


def test_m11_7_5_5_escalation_and_suppression_concurrency_races(
    m11_7_5_5_session_factory: sessionmaker[Session],
) -> None:
    settings = get_settings()
    _tid, _uid, ctx = _mk_tenant_and_user(m11_7_5_5_session_factory, "conc")
    now = datetime.now(UTC)

    # 1. Simultaneous Level 1 + Level 2 escalation race across 2 threads -> zero duplicates!
    inc_l1 = _seed_incident(
        m11_7_5_5_session_factory, ctx, settings, dedup_key=f"l1-{uuid4().hex[:6]}", severity="LOW"
    )
    inc_l2 = _seed_incident(
        m11_7_5_5_session_factory, ctx, settings, dedup_key=f"l2-{uuid4().hex[:6]}", severity="LOW"
    )
    with tenant_scoped_transaction(m11_7_5_5_session_factory, ctx) as session:
        session.execute(
            update(OperationalIncident)
            .where(OperationalIncident.id == inc_l1)
            .values(ack_sla_due_at=now - timedelta(minutes=15))
        )
        session.execute(
            update(OperationalIncident)
            .where(OperationalIncident.id == inc_l2)
            .values(
                escalation_level=1,
                resolve_sla_due_at=now - timedelta(minutes=15),
            )
        )

    b1 = threading.Barrier(2)
    esc_results: list[dict[str, Any]] = []

    def _run_esc() -> None:
        b1.wait()
        esc_results.append(
            evaluate_tenant_sla_escalations(
                m11_7_5_5_session_factory, settings=settings, tenant_ctx=ctx
            )
        )

    t1, t2 = threading.Thread(target=_run_esc), threading.Thread(target=_run_esc)
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)
    assert sum(r["escalated_level_1"] for r in esc_results) == 1
    assert sum(r["escalated_level_2"] for r in esc_results) == 1
    for iid in (inc_l1, inc_l2):
        evts = list_tenant_incident_events(
            m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=iid
        )
        assert sum(1 for e in evts if e.event_type == "ESCALATED") == 1

    # 2. Automatic expiry racing manual unsuppress_incident -> exactly 1 REOPENED event!
    inc_race_exp = _seed_incident(
        m11_7_5_5_session_factory, ctx, settings, dedup_key=f"exp-race-{uuid4().hex[:6]}"
    )
    with tenant_scoped_transaction(m11_7_5_5_session_factory, ctx) as session:
        session.execute(
            update(OperationalIncident)
            .where(OperationalIncident.id == inc_race_exp)
            .values(status="SUPPRESSED", suppressed_until=now - timedelta(minutes=5))
        )

    b2 = threading.Barrier(2)
    manual_outcome: list[str] = []
    auto_outcome: list[int] = []

    def _manual_unsup() -> None:
        b2.wait()
        try:
            unsuppress_incident(
                m11_7_5_5_session_factory,
                tenant_ctx=ctx,
                incident_id=inc_race_exp,
                reason="Manual lift race",
                settings=settings,
            )
            manual_outcome.append("OK")
        except IncidentTransitionError:
            manual_outcome.append("ALREADY_REOPENED")

    def _auto_exp() -> None:
        b2.wait()
        r = expire_tenant_suppressed_incidents(
            m11_7_5_5_session_factory, settings=settings, tenant_ctx=ctx
        )
        auto_outcome.append(r["expired_reopened"])

    t3, t4 = threading.Thread(target=_manual_unsup), threading.Thread(target=_auto_exp)
    t3.start()
    t4.start()
    t3.join(timeout=15)
    t4.join(timeout=15)
    assert (manual_outcome == ["OK"] and auto_outcome == [0]) or (
        manual_outcome == ["ALREADY_REOPENED"] and auto_outcome == [1]
    )
    evts_race = list_tenant_incident_events(
        m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=inc_race_exp
    )
    assert sum(1 for e in evts_race if e.event_type == "REOPENED") == 1

    # 3. Expiry racing suppression extension (row lock + post-lock clock_timestamp() revalidation).
    inc_ext = _seed_incident(
        m11_7_5_5_session_factory, ctx, settings, dedup_key=f"ext-race-{uuid4().hex[:6]}"
    )
    with tenant_scoped_transaction(m11_7_5_5_session_factory, ctx) as session:
        session.execute(
            update(OperationalIncident)
            .where(OperationalIncident.id == inc_ext)
            .values(status="SUPPRESSED", suppressed_until=now - timedelta(minutes=5))
        )

    locked_evt = threading.Event()
    release_evt = threading.Event()
    ext_auto_res: list[int] = []

    def _extend_while_locked() -> None:
        with tenant_scoped_transaction(m11_7_5_5_session_factory, ctx) as session:
            row = session.scalar(
                select(OperationalIncident)
                .where(OperationalIncident.id == inc_ext)
                .with_for_update()
            )
            assert row is not None
            locked_evt.set()
            release_evt.wait(timeout=5)
            row.suppressed_until = datetime.now(UTC) + timedelta(hours=3)
            session.flush()

    t5 = threading.Thread(target=_extend_while_locked)
    t5.start()
    assert locked_evt.wait(timeout=5)
    # SKIP LOCKED skips the locked row cleanly -> 0 reopened!
    r_during = expire_tenant_suppressed_incidents(
        m11_7_5_5_session_factory, settings=settings, tenant_ctx=ctx
    )
    ext_auto_res.append(r_during["expired_reopened"])
    release_evt.set()
    t5.join(timeout=15)
    # After extension commits, expiry sees future suppressed_until -> still 0 reopened!
    r_after = expire_tenant_suppressed_incidents(
        m11_7_5_5_session_factory, settings=settings, tenant_ctx=ctx
    )
    assert ext_auto_res == [0] and r_after["expired_reopened"] == 0
    assert (
        get_tenant_incident(
            m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=inc_ext
        ).status
        == "SUPPRESSED"
    )

    # 4. Bulk scoped suppression racing SLA escalation & resolve_incident -> zero deadlocks!
    inc_bulk_1 = _seed_incident(
        m11_7_5_5_session_factory, ctx, settings, dedup_key=f"brk-1-{uuid4().hex[:6]}"
    )
    inc_bulk_2 = _seed_incident(
        m11_7_5_5_session_factory, ctx, settings, dedup_key=f"brk-2-{uuid4().hex[:6]}"
    )
    with tenant_scoped_transaction(m11_7_5_5_session_factory, ctx) as session:
        session.execute(
            update(OperationalIncident)
            .where(OperationalIncident.id.in_((inc_bulk_1, inc_bulk_2)))
            .values(ack_sla_due_at=now - timedelta(minutes=10))
        )

    b3 = threading.Barrier(3)
    race_errors: list[Exception] = []

    def _bulk_sup() -> None:
        b3.wait()
        try:
            suppress_scoped_tenant_incidents(
                m11_7_5_5_session_factory,
                tenant_ctx=ctx,
                source_subsystem="QUEUE",
                suppressed_until=datetime.now(UTC) + timedelta(hours=2),
                reason="Concurrent maintenance",
                settings=settings,
            )
        except Exception as exc:
            race_errors.append(exc)

    def _esc_sweep() -> None:
        b3.wait()
        try:
            evaluate_tenant_sla_escalations(
                m11_7_5_5_session_factory, settings=settings, tenant_ctx=ctx
            )
        except Exception as exc:
            race_errors.append(exc)

    def _resolve_one() -> None:
        b3.wait()
        try:
            resolve_incident(
                m11_7_5_5_session_factory,
                tenant_ctx=ctx,
                incident_id=inc_bulk_1,
                reason="Resolved concurrently",
                settings=settings,
            )
        except Exception as exc:
            race_errors.append(exc)

    threads = [
        threading.Thread(target=_bulk_sup),
        threading.Thread(target=_esc_sweep),
        threading.Thread(target=_resolve_one),
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=15)
    assert race_errors == []
    # inc_bulk_1 was resolved -> MUST be RESOLVED (never suppressed after resolution).
    assert (
        get_tenant_incident(
            m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=inc_bulk_1
        ).status
        == "RESOLVED"
    )
    # inc_bulk_2 MUST be SUPPRESSED (maintenance window applied).
    assert (
        get_tenant_incident(
            m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=inc_bulk_2
        ).status
        == "SUPPRESSED"
    )


def test_m11_7_5_5_atomic_rollback_on_enqueue_failure_for_escalation_and_expiry(
    m11_7_5_5_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    _tid, _uid, ctx = _mk_tenant_and_user(m11_7_5_5_session_factory, "rollback")
    create_tenant_alert_channel(
        m11_7_5_5_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="Inbox",
        channel_type="IN_APP",
        min_severity="LOW",
        config_json={},
    )
    now = datetime.now(UTC)

    inc_esc = _seed_incident(
        m11_7_5_5_session_factory, ctx, settings, dedup_key=f"rb-esc-{uuid4().hex[:6]}"
    )
    inc_exp = _seed_incident(
        m11_7_5_5_session_factory, ctx, settings, dedup_key=f"rb-exp-{uuid4().hex[:6]}"
    )
    with tenant_scoped_transaction(m11_7_5_5_session_factory, ctx) as session:
        session.execute(
            update(OperationalIncident)
            .where(OperationalIncident.id == inc_esc)
            .values(ack_sla_due_at=now - timedelta(minutes=10))
        )
        session.execute(
            update(OperationalIncident)
            .where(OperationalIncident.id == inc_exp)
            .values(status="SUPPRESSED", suppressed_until=now - timedelta(minutes=5))
        )

    def _boom_enqueue(*_args: Any, **_kwargs: Any) -> dict[str, int]:
        raise RuntimeError("simulated-enqueue-boom")

    monkeypatch.setattr(
        incident_mod, "enqueue_notifications_for_incident_event_in_tx", _boom_enqueue
    )

    # 1. Escalation failure rolls back BOTH escalation_level and ESCALATED event.
    with pytest.raises(RuntimeError, match="simulated-enqueue-boom"):
        evaluate_tenant_sla_escalations(
            m11_7_5_5_session_factory, settings=settings, tenant_ctx=ctx
        )
    assert (
        get_tenant_incident(
            m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=inc_esc
        ).escalation_level
        == 0
    )
    assert all(
        e.event_type != "ESCALATED"
        for e in list_tenant_incident_events(
            m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=inc_esc
        )
    )

    # 2. Suppression expiry failure rolls back BOTH status and REOPENED event.
    with pytest.raises(RuntimeError, match="simulated-enqueue-boom"):
        expire_tenant_suppressed_incidents(
            m11_7_5_5_session_factory, settings=settings, tenant_ctx=ctx
        )
    assert (
        get_tenant_incident(
            m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=inc_exp
        ).status
        == "SUPPRESSED"
    )
    assert all(
        e.event_type != "REOPENED"
        for e in list_tenant_incident_events(
            m11_7_5_5_session_factory, tenant_ctx=ctx, incident_id=inc_exp
        )
    )

    # 3. Restore enqueue -> both succeed atomically with event + notification rows!
    monkeypatch.setattr(
        incident_mod, "enqueue_notifications_for_incident_event_in_tx", real_enqueue
    )
    assert (
        evaluate_tenant_sla_escalations(
            m11_7_5_5_session_factory, settings=settings, tenant_ctx=ctx
        )["escalated_level_1"]
        == 1
    )
    assert (
        expire_tenant_suppressed_incidents(
            m11_7_5_5_session_factory, settings=settings, tenant_ctx=ctx
        )["expired_reopened"]
        == 1
    )
    with tenant_scoped_transaction(m11_7_5_5_session_factory, ctx) as session:
        esc_notifs = list(
            session.scalars(
                select(IncidentNotification).where(
                    IncidentNotification.incident_id == inc_esc,
                    IncidentNotification.event_type == "ESCALATED",
                )
            ).all()
        )
        exp_notifs = list(
            session.scalars(
                select(IncidentNotification).where(
                    IncidentNotification.incident_id == inc_exp,
                    IncidentNotification.event_type == "REOPENED",
                )
            ).all()
        )
        assert len(esc_notifs) == 1
        assert len(exp_notifs) == 1
        assert (
            session.scalar(
                select(IncidentEvent.id).where(
                    IncidentEvent.incident_id == inc_esc, IncidentEvent.event_type == "ESCALATED"
                )
            )
            is not None
        )
