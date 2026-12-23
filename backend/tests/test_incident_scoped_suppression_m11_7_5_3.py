"""Milestone 11.7.5.3 tests: atomic scoped tenant maintenance suppression, concurrency & RLS."""

import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

import app.modules.monitoring.incident_service as incident_mod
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
    create_tenant_alert_channel,
    list_tenant_incident_notifications,
)
from app.modules.monitoring.health_service import ComponentHealth
from app.modules.monitoring.incident_service import (
    IncidentTransitionError,
    SignalDraft,
    acknowledge_incident,
    detect_platform_incidents,
    get_tenant_incident,
    list_tenant_incident_events,
    resolve_incident,
    suppress_scoped_tenant_incidents,
    upsert_incident_from_signal_in_tx,
)
from app.modules.monitoring.models import OperationalIncident
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def m11_7_5_3_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=8, max_overflow=8)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.7.5.3 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_7_5_3_session_factory(m11_7_5_3_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_7_5_3_engine)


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


def test_m11_7_5_3_scoped_maintenance_suppression_filters_events_notifications_and_isolation(
    m11_7_5_3_session_factory: sessionmaker[Session],
) -> None:
    """Verify subsystem/resource filtering, active-only guard, events/notifs, & RLS isolation."""
    settings = _make_settings()
    tid_a = _create_tenant(m11_7_5_3_session_factory, "m11753-a")
    tid_b = _create_tenant(m11_7_5_3_session_factory, "m11753-b")
    uid_a = _create_user(m11_7_5_3_session_factory, "m11753-ops-a")
    uid_b = _create_user(m11_7_5_3_session_factory, "m11753-ops-b")
    ctx_a = VerifiedTenantContext(tenant_id=tid_a, user_id=uid_a, membership_id=uuid4())
    ctx_b = VerifiedTenantContext(tenant_id=tid_b, user_id=uid_b, membership_id=uuid4())
    now = datetime.now(UTC)

    create_tenant_alert_channel(
        m11_7_5_3_session_factory,
        settings=settings,
        tenant_ctx=ctx_a,
        name="Maint Inbox",
        channel_type="IN_APP",
        min_severity="LOW",
    )

    router_target = str(uuid4())
    router_other = str(uuid4())

    with tenant_scoped_transaction(m11_7_5_3_session_factory, ctx_a) as session:
        i_open, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid_a,
                dedup_key=f"router:{router_target}:connectivity",
                source_subsystem="NETWORK",
                category="router_connectivity",
                resource_type="router",
                resource_id=router_target,
                severity="HIGH",
                title="Target router offline",
                summary="Offline.",
                evidence_json={},
            ),
            settings=settings,
        )
        i_ack, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid_a,
                dedup_key=f"router:{router_target}:resource_pressure",
                source_subsystem="NETWORK",
                category="router_resource_pressure",
                resource_type="router",
                resource_id=router_target,
                severity="MEDIUM",
                title="Target router CPU high",
                summary="CPU high.",
                evidence_json={},
            ),
            settings=settings,
        )
        i_resolved, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid_a,
                dedup_key=f"router:{router_target}:old",
                source_subsystem="NETWORK",
                category="router_connectivity",
                resource_type="router",
                resource_id=router_target,
                severity="MEDIUM",
                title="Already resolved",
                summary="Resolved.",
                evidence_json={},
            ),
            settings=settings,
        )
        i_other_router, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid_a,
                dedup_key=f"router:{router_other}:connectivity",
                source_subsystem="NETWORK",
                category="router_connectivity",
                resource_type="router",
                resource_id=router_other,
                severity="HIGH",
                title="Other router offline",
                summary="Must stay OPEN.",
                evidence_json={},
            ),
            settings=settings,
        )
        i_open_id, i_ack_id = i_open.id, i_ack.id
        i_res_id, i_other_id = i_resolved.id, i_other_router.id

    acknowledge_incident(
        m11_7_5_3_session_factory, tenant_ctx=ctx_a, incident_id=i_ack_id, reason="Acked"
    )
    resolve_incident(
        m11_7_5_3_session_factory, tenant_ctx=ctx_a, incident_id=i_res_id, reason="Fixed"
    )

    # Validation checks: bad subsystem, > 168h, missing reason, resource_id without resource_type.
    with pytest.raises(IncidentTransitionError):
        suppress_scoped_tenant_incidents(
            m11_7_5_3_session_factory,
            tenant_ctx=ctx_a,
            source_subsystem="INVALID",
            suppressed_until=now + timedelta(hours=2),
            reason="Maint",
            settings=settings,
        )
    with pytest.raises(IncidentTransitionError):
        suppress_scoped_tenant_incidents(
            m11_7_5_3_session_factory,
            tenant_ctx=ctx_a,
            source_subsystem="NETWORK",
            suppressed_until=now + timedelta(hours=169),
            reason="Too long",
            settings=settings,
        )
    with pytest.raises(IncidentTransitionError):
        suppress_scoped_tenant_incidents(
            m11_7_5_3_session_factory,
            tenant_ctx=ctx_a,
            source_subsystem="NETWORK",
            resource_id=router_target,
            suppressed_until=now + timedelta(hours=2),
            reason="Missing resource_type",
            settings=settings,
        )

    # Tenant B attempting to suppress Tenant A's router affects 0 rows!
    b_res = suppress_scoped_tenant_incidents(
        m11_7_5_3_session_factory,
        tenant_ctx=ctx_b,
        source_subsystem="NETWORK",
        resource_type="router",
        resource_id=router_target,
        suppressed_until=now + timedelta(hours=2),
        reason="Cross-tenant attempt",
        settings=settings,
    )
    assert b_res["suppressed_count"] == 0

    # Platform incident MUST NOT be affected by tenant scoped suppression.
    wctx = VerifiedPlatformWorkerContext(
        worker_name="m11753-worker", task_name="detect_platform_incidents"
    )
    comp = f"redis-m11753-{uuid4().hex[:6]}"
    detect_platform_incidents(
        m11_7_5_3_session_factory,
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
    suppress_scoped_tenant_incidents(
        m11_7_5_3_session_factory,
        tenant_ctx=ctx_a,
        source_subsystem="HEALTH",
        suppressed_until=now + timedelta(hours=2),
        reason="Tenant cannot suppress platform health",
        settings=settings,
    )
    with platform_worker_transaction(m11_7_5_3_session_factory, wctx) as session:
        p_inc = session.scalar(
            select(OperationalIncident).where(
                OperationalIncident.dedup_key == f"health:{comp}:availability"
            )
        )
        assert p_inc is not None and p_inc.status == "OPEN"

    # Tenant A suppresses NETWORK incidents for router_target -> ONLY i_open & i_ack suppressed!
    res = suppress_scoped_tenant_incidents(
        m11_7_5_3_session_factory,
        tenant_ctx=ctx_a,
        source_subsystem="NETWORK",
        resource_type="router",
        resource_id=router_target,
        suppressed_until=now + timedelta(hours=2),
        reason="Scheduled router firmware upgrade",
        settings=settings,
    )
    assert res["suppressed_count"] == 2
    assert res["incident_ids"] == sorted([i_open_id, i_ack_id])

    assert (
        get_tenant_incident(m11_7_5_3_session_factory, tenant_ctx=ctx_a, incident_id=i_open_id)
        .status
        == "SUPPRESSED"
    )
    assert (
        get_tenant_incident(m11_7_5_3_session_factory, tenant_ctx=ctx_a, incident_id=i_ack_id)
        .status
        == "SUPPRESSED"
    )
    assert (
        get_tenant_incident(m11_7_5_3_session_factory, tenant_ctx=ctx_a, incident_id=i_res_id)
        .status
        == "RESOLVED"
    )
    assert (
        get_tenant_incident(m11_7_5_3_session_factory, tenant_ctx=ctx_a, incident_id=i_other_id)
        .status
        == "OPEN"
    )

    for iid in (i_open_id, i_ack_id):
        evts = list_tenant_incident_events(
            m11_7_5_3_session_factory, tenant_ctx=ctx_a, incident_id=iid
        )
        assert evts[-1].event_type == "SUPPRESSED"
        assert evts[-1].details_json["scoped_maintenance"] is True
        notifs = list_tenant_incident_notifications(
            m11_7_5_3_session_factory, tenant_ctx=ctx_a, incident_id=iid
        )
        assert any(n.event_type == "SUPPRESSED" for n in notifs)


def test_m11_7_5_3_atomic_rollback_and_concurrent_scoped_suppression(
    m11_7_5_3_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify full transaction rollback on enqueue error & barrier-synchronized concurrency."""
    settings = _make_settings()
    tid = _create_tenant(m11_7_5_3_session_factory, "m11753-rb")
    uid = _create_user(m11_7_5_3_session_factory, "m11753-rb-ops")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=uid, membership_id=uuid4())
    now = datetime.now(UTC)

    create_tenant_alert_channel(
        m11_7_5_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="RB Inbox",
        channel_type="IN_APP",
        min_severity="LOW",
    )

    ids: list[UUID] = []
    with tenant_scoped_transaction(m11_7_5_3_session_factory, ctx) as session:
        for idx in range(2):
            inc, _ = upsert_incident_from_signal_in_tx(
                session,
                draft=SignalDraft(
                    scope="TENANT",
                    tenant_id=tid,
                    dedup_key=f"rb-q-{idx}-{uuid4().hex[:6]}",
                    source_subsystem="QUEUE",
                    category="outbox_processing_delayed",
                    resource_type="outbox_event",
                    resource_id=f"rb-{idx}",
                    severity="MEDIUM",
                    title=f"Delayed {idx}",
                    summary="Delayed.",
                    evidence_json={},
                ),
                settings=settings,
            )
            ids.append(inc.id)

    # 1. Simulate failure on 2nd incident's notification enqueue -> ENTIRE bulk TX rolls back!
    from app.modules.monitoring.alerting_service import (
        enqueue_notifications_for_incident_event_in_tx as real_enqueue,
    )

    call_count = {"n": 0}

    def _failing_enqueue(*args: Any, **kwargs: Any) -> dict[str, int]:
        call_count["n"] += 1
        if call_count["n"] == 2:
            raise RuntimeError("simulated-enqueue-failure")
        return real_enqueue(*args, **kwargs)

    monkeypatch.setattr(
        incident_mod, "enqueue_notifications_for_incident_event_in_tx", _failing_enqueue
    )
    with pytest.raises(RuntimeError, match="simulated-enqueue-failure"):
        suppress_scoped_tenant_incidents(
            m11_7_5_3_session_factory,
            tenant_ctx=ctx,
            source_subsystem="QUEUE",
            suppressed_until=now + timedelta(hours=1),
            reason="Must roll back completely",
            settings=settings,
        )
    monkeypatch.setattr(
        incident_mod, "enqueue_notifications_for_incident_event_in_tx", real_enqueue
    )

    # Both incidents MUST still be OPEN with zero SUPPRESSED events or notifications!
    for iid in ids:
        assert (
            get_tenant_incident(m11_7_5_3_session_factory, tenant_ctx=ctx, incident_id=iid).status
            == "OPEN"
        )
        evts = list_tenant_incident_events(
            m11_7_5_3_session_factory, tenant_ctx=ctx, incident_id=iid
        )
        assert all(e.event_type != "SUPPRESSED" for e in evts)

    # 2. Two concurrent barrier-synchronized scoped suppressions -> exactly 2 suppressed total,
    #    zero deadlocks, and exactly 1 SUPPRESSED event per incident!
    barrier = threading.Barrier(2)
    results: list[dict[str, Any]] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def _worker() -> None:
        try:
            barrier.wait(timeout=5)
            r = suppress_scoped_tenant_incidents(
                m11_7_5_3_session_factory,
                tenant_ctx=ctx,
                source_subsystem="QUEUE",
                suppressed_until=now + timedelta(hours=1),
                reason="Concurrent maint window",
                settings=settings,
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
    assert not errors, f"Concurrent scoped suppression failed: {errors}"
    assert sum(r["suppressed_count"] for r in results) == 2

    for iid in ids:
        evts = list_tenant_incident_events(
            m11_7_5_3_session_factory, tenant_ctx=ctx, incident_id=iid
        )
        assert len([e for e in evts if e.event_type == "SUPPRESSED"]) == 1
        notifs = list_tenant_incident_notifications(
            m11_7_5_3_session_factory, tenant_ctx=ctx, incident_id=iid
        )
        assert len([n for n in notifs if n.event_type == "SUPPRESSED"]) == 1
