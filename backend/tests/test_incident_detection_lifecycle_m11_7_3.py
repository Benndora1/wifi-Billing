"""Milestone 11.7.3 tests: incident detection, stable dedup, hysteresis & lifecycle."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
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
from app.modules.monitoring.health_service import ComponentHealth
from app.modules.monitoring.incident_service import (
    IncidentTransitionError,
    acknowledge_incident,
    add_incident_comment,
    close_incident,
    detect_platform_incidents,
    detect_tenant_incidents,
    list_tenant_incident_events,
    list_tenant_incidents,
    reopen_incident,
    resolve_incident,
    start_investigating_incident,
    suppress_incident,
)
from app.modules.monitoring.models import (
    OperationalIncident,
    ReconciliationFinding,
    RecoveryOperation,
    WorkerHeartbeat,
)
from app.modules.network.models import Router, RouterHealthMetric
from app.modules.payments.models import OutboxEvent
from app.modules.radius.models import RadiusNas
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def m11_7_3_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=6, max_overflow=6)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.7.3 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_7_3_session_factory(m11_7_3_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_7_3_engine)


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
            full_name=f"Ops Tester {suffix}",
            password_hash="not-a-login-test-hash",
            is_active=True,
            email_verified_at=datetime.now(UTC),
        )
        session.add(u)
        session.flush()
        return u.id


def test_m11_7_3_router_dedup_severity_escalation_and_no_recovery_triggered(
    m11_7_3_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
    )
    tid = _create_tenant(m11_7_3_session_factory, "m1173-net")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))
    now = datetime.now(UTC)
    suffix = uuid4().hex[:8]

    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        r_deg = Router(
            tenant_id=tid,
            name=f"r-deg-{suffix}",
            vendor="MIKROTIK",
            management_host="10.66.0.1",
            management_port=8728,
            use_tls=False,
            nas_identifier=f"nas-deg-{suffix}",
            nas_ip_address="10.66.0.1",
            coa_port=3799,
            status="DEGRADED",
        )
        r_maint = Router(
            tenant_id=tid,
            name=f"r-maint-{suffix}",
            vendor="MIKROTIK",
            management_host="10.66.0.2",
            management_port=8728,
            use_tls=False,
            nas_identifier=f"nas-maint-{suffix}",
            nas_ip_address="10.66.0.2",
            coa_port=3799,
            status="MAINTENANCE",
        )
        session.add_all([r_deg, r_maint])
        session.flush()
        # Sync NAS so only connectivity signal fires
        session.add(
            RadiusNas(
                nasname=f"10.66.{uuid4().int % 200 + 1}.{uuid4().int % 200 + 1}",
                shortname=f"sn-{suffix}",
                type="other",
                secret="sec",
                tenant_id=tid,
                router_id=r_deg.id,
            )
        )
        # 2 consecutive DEGRADED metrics -> MEDIUM connectivity incident
        session.add_all(
            [
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_deg.id,
                    status="DEGRADED",
                    checked_at=now - timedelta(seconds=60),
                ),
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_deg.id,
                    status="DEGRADED",
                    checked_at=now - timedelta(seconds=10),
                ),
            ]
        )
        session.flush()
        r_deg_id = r_deg.id

    rep1 = detect_tenant_incidents(m11_7_3_session_factory, settings=settings, tenant_ctx=ctx)
    assert rep1["created"] == 1
    incidents = list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    assert len(incidents) == 1
    inc = incidents[0]
    assert inc.dedup_key == f"router:{r_deg_id}:connectivity"
    assert inc.severity == "MEDIUM"
    assert inc.status == "OPEN"

    # Router worsens to 2 consecutive OFFLINE checks -> SAME incident escalates to HIGH!
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        r_row = session.scalar(select(Router).where(Router.id == r_deg_id))
        assert r_row is not None
        r_row.status = "OFFLINE"
        session.add_all(
            [
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_deg_id,
                    status="OFFLINE",
                    checked_at=now + timedelta(seconds=10),
                ),
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_deg_id,
                    status="OFFLINE",
                    checked_at=now + timedelta(seconds=20),
                ),
            ]
        )
        session.flush()

    rep2 = detect_tenant_incidents(m11_7_3_session_factory, settings=settings, tenant_ctx=ctx)
    assert rep2["created"] == 0
    assert rep2["severity_changed"] == 1

    incidents_after = list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    assert len(incidents_after) == 1
    assert incidents_after[0].id == inc.id
    assert incidents_after[0].severity == "HIGH"
    assert incidents_after[0].occurrence_count == 2
    evts = list_tenant_incident_events(
        m11_7_3_session_factory, tenant_ctx=ctx, incident_id=inc.id
    )
    assert [e.event_type for e in evts] == ["DETECTED", "SEVERITY_CHANGED"]

    # Confirm incident detection NEVER created any M11.6 RecoveryOperation.
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        assert session.scalars(select(RecoveryOperation)).all() == []


def test_m11_7_3_durable_hysteresis_auto_resolve_vs_human_only_and_platform_detection(
    m11_7_3_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        outbox_delay_threshold_seconds=60,
        worker_heartbeat_stale_seconds=60,
    )
    tid = _create_tenant(m11_7_3_session_factory, "m1173-hys")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))
    now = datetime.now(UTC)

    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        delayed_evt = OutboxEvent(
            tenant_id=tid,
            event_type="payment.confirmed",
            aggregate_type="payment",
            aggregate_id="p-hys",
            payload_json={},
            status="PENDING",
            created_at=now - timedelta(seconds=180),
        )
        recon_finding = ReconciliationFinding(
            tenant_id=tid,
            dedup_key=f"pay-mismatch-{uuid4().hex[:8]}",
            rule_code="PAYMENT_AMOUNT_MISMATCH",
            classification="DETERMINISTIC",
            severity="HIGH",
            resource_type="payment",
            resource_id=str(uuid4()),
            summary="Deterministic payment mismatch.",
            resolution_status="OPEN",
        )
        session.add_all([delayed_evt, recon_finding])
        session.flush()
        delayed_evt_id = delayed_evt.id

    # Detection creates MEDIUM queue incident + HIGH reconciliation incident.
    r1 = detect_tenant_incidents(m11_7_3_session_factory, settings=settings, tenant_ctx=ctx)
    assert r1["created"] == 2

    # Clear the outbox condition (event published); keep reconciliation finding open.
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        e = session.scalar(select(OutboxEvent).where(OutboxEvent.id == delayed_evt_id))
        assert e is not None
        e.status = "PUBLISHED"
        e.published_at = now
        session.flush()

    # 1st healthy observation: clear_observation_count == 1, NOT auto-resolved yet!
    r2 = detect_tenant_incidents(m11_7_3_session_factory, settings=settings, tenant_ctx=ctx)
    assert r2["auto_resolved"] == 0
    incs_1 = {
        i.source_subsystem: i
        for i in list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    }
    assert incs_1["QUEUE"].status == "OPEN"
    assert incs_1["QUEUE"].clear_observation_count == 1

    # 2nd healthy observation: MEDIUM QUEUE auto-resolves; HIGH RECON stays OPEN!
    r3 = detect_tenant_incidents(m11_7_3_session_factory, settings=settings, tenant_ctx=ctx)
    assert r3["auto_resolved"] == 1
    incs_2 = {
        i.source_subsystem: i
        for i in list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    }
    assert incs_2["QUEUE"].status == "RESOLVED"
    assert incs_2["QUEUE"].clear_observation_count == 2
    assert incs_2["RECONCILIATION"].status == "OPEN"

    # Platform worker detection: stale WorkerHeartbeat + UNAVAILABLE Redis under platform_worker_tx.
    hb_id = uuid4()
    with m11_7_3_session_factory() as session, session.begin():
        session.add(
            WorkerHeartbeat(
                id=hb_id,
                worker_name=f"w-stale-{uuid4().hex[:6]}",
                worker_type="GENERAL",
                hostname="node-1",
                pid=12345,
                status="IDLE",
                last_heartbeat_at=now - timedelta(seconds=300),
            )
        )
        session.flush()

    wctx = VerifiedPlatformWorkerContext(
        worker_name="wiflow-platform-worker", task_name="detect_platform_incidents"
    )
    comp_name = f"redis-{uuid4().hex[:6]}"
    plat_res = detect_platform_incidents(
        m11_7_3_session_factory,
        settings=settings,
        worker_ctx=wctx,
        component_health=[
            ComponentHealth(
                name=comp_name,
                status="UNAVAILABLE",
                latency_ms=50.0,
                last_successful_check=None,
                error="redis check timed out.",
            )
        ],
    )
    assert plat_res["created"] >= 2
    with platform_worker_transaction(m11_7_3_session_factory, wctx) as session:
        w_inc = session.scalar(
            select(OperationalIncident).where(
                OperationalIncident.dedup_key == f"worker:{hb_id}:liveness"
            )
        )
        r_inc = session.scalar(
            select(OperationalIncident).where(
                OperationalIncident.dedup_key == f"health:{comp_name}:availability"
            )
        )
        assert w_inc is not None and w_inc.scope == "PLATFORM" and w_inc.tenant_id is None
        assert r_inc is not None and r_inc.severity == "CRITICAL"


def test_m11_7_3_full_incident_lifecycle_and_terminal_closed_parent_link(
    m11_7_3_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        outbox_delay_threshold_seconds=60,
    )
    tid = _create_tenant(m11_7_3_session_factory, "m1173-life")
    user_id = _create_user(m11_7_3_session_factory, "m1173-ops")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=user_id, membership_id=uuid4())
    now = datetime.now(UTC)

    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        evt = OutboxEvent(
            tenant_id=tid,
            event_type="payment.confirmed",
            aggregate_type="payment",
            aggregate_id="p-life",
            payload_json={},
            status="PENDING",
            created_at=now - timedelta(seconds=180),
        )
        session.add(evt)
        session.flush()

    detect_tenant_incidents(m11_7_3_session_factory, settings=settings, tenant_ctx=ctx)
    inc = list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)[0]

    # Full lifecycle: OPEN -> ACK -> INV -> SUPPRESSED -> RESOLVED -> REOPENED -> RESOLVED -> CLOSED
    ack = acknowledge_incident(
        m11_7_3_session_factory, tenant_ctx=ctx, incident_id=inc.id, reason="On it"
    )
    assert ack.status == "ACKNOWLEDGED" and ack.acknowledged_at is not None

    inv = start_investigating_incident(
        m11_7_3_session_factory, tenant_ctx=ctx, incident_id=inc.id, reason="Checking worker logs"
    )
    assert inv.status == "INVESTIGATING"

    cmt = add_incident_comment(
        m11_7_3_session_factory, tenant_ctx=ctx, incident_id=inc.id, comment="Root cause identified"
    )
    assert cmt.event_type == "COMMENTED"

    sup = suppress_incident(
        m11_7_3_session_factory,
        tenant_ctx=ctx,
        incident_id=inc.id,
        suppressed_until=now + timedelta(hours=1),
        reason="Planned maintenance window",
    )
    assert sup.status == "SUPPRESSED"

    with pytest.raises(IncidentTransitionError):
        resolve_incident(
            m11_7_3_session_factory, tenant_ctx=ctx, incident_id=inc.id, reason="   "
        )

    res = resolve_incident(
        m11_7_3_session_factory, tenant_ctx=ctx, incident_id=inc.id, reason="Worker resumed"
    )
    assert res.status == "RESOLVED" and res.resolved_at is not None

    reop = reopen_incident(
        m11_7_3_session_factory, tenant_ctx=ctx, incident_id=inc.id, reason="Issue reappeared"
    )
    assert reop.status == "OPEN" and reop.resolved_at is None

    resolve_incident(
        m11_7_3_session_factory, tenant_ctx=ctx, incident_id=inc.id, reason="Fixed permanently"
    )
    closed = close_incident(
        m11_7_3_session_factory, tenant_ctx=ctx, incident_id=inc.id, reason="Postmortem complete"
    )
    assert closed.status == "CLOSED" and closed.closed_at is not None

    # CLOSED is terminal: cannot reopen or comment.
    with pytest.raises(IncidentTransitionError):
        reopen_incident(
            m11_7_3_session_factory, tenant_ctx=ctx, incident_id=inc.id, reason="Cannot reopen"
        )
    with pytest.raises(IncidentTransitionError):
        add_incident_comment(
            m11_7_3_session_factory, tenant_ctx=ctx, incident_id=inc.id, comment="Cannot comment"
        )

    # Recurrence after CLOSED opens a NEW incident linked via parent_incident_id == closed.id!
    rep_after_close = detect_tenant_incidents(
        m11_7_3_session_factory, settings=settings, tenant_ctx=ctx
    )
    assert rep_after_close["created"] == 1
    all_incs = list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    assert len(all_incs) == 2
    new_open = [i for i in all_incs if i.status == "OPEN"][0]
    assert new_open.parent_incident_id == closed.id
