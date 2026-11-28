"""Milestone 11.7.3 tests: incident detection, concurrency, hysteresis, isolation & lifecycle."""

import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformWorkerContext,
    VerifiedTenantContext,
    platform_worker_transaction,
    tenant_scoped_transaction,
)
from app.modules.customers.models import Customer, NetworkAccount
from app.modules.identity.models import TenantMembership, User
from app.modules.identity.service import AuthError
from app.modules.monitoring.health_service import ComponentHealth
from app.modules.monitoring.incident_service import (
    IncidentTransitionError,
    _is_active_dedup_unique_violation,
    acknowledge_incident,
    add_incident_comment,
    close_incident,
    detect_platform_incidents,
    detect_tenant_incidents,
    get_tenant_incident,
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
    RecoveryEvent,
    RecoveryOperation,
    WorkerHeartbeat,
)
from app.modules.network.models import Router, RouterHealthMetric
from app.modules.packages.models import BandwidthProfile, InternetPackage, PackageSnapshot
from app.modules.payments.models import OutboxEvent
from app.modules.radius.models import RadiusNas
from app.modules.subscriptions.models import ProvisioningJob, Subscription
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def m11_7_3_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=8, max_overflow=8)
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


def _create_user(
    session_factory: sessionmaker[Session],
    prefix: str,
    *,
    member_of_tenant_id: UUID | None = None,
    membership_status: str = "ACTIVE",
) -> UUID:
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
        if member_of_tenant_id is not None:
            session.add(
                TenantMembership(
                    tenant_id=member_of_tenant_id,
                    user_id=u.id,
                    status=membership_status,
                )
            )
            session.flush()
        return u.id


def _seed_subscription(
    session_factory: sessionmaker[Session],
    ctx: VerifiedTenantContext,
) -> UUID:
    suffix = uuid4().hex[:8]
    with tenant_scoped_transaction(session_factory, ctx) as session:
        cust = Customer(tenant_id=ctx.tenant_id, full_name=f"Cust {suffix}", status="ACTIVE")
        session.add(cust)
        session.flush()
        acct = NetworkAccount(
            tenant_id=ctx.tenant_id,
            customer_id=cust.id,
            username=f"u_{suffix}",
            account_type="HOTSPOT",
            status="ACTIVE",
        )
        session.add(acct)
        session.flush()
        bp = BandwidthProfile(
            tenant_id=ctx.tenant_id,
            name=f"BP {suffix}",
            code=f"BP-{suffix}",
            upload_kbps=5000,
            download_kbps=10000,
        )
        session.add(bp)
        session.flush()
        pkg = InternetPackage(
            tenant_id=ctx.tenant_id,
            bandwidth_profile_id=bp.id,
            name=f"Pkg {suffix}",
            code=f"PKG-{suffix}",
            package_type="TIME_BASED",
            price=Decimal("500.00"),
            currency_code="KES",
            validity_minutes=60,
            concurrent_session_limit=1,
        )
        session.add(pkg)
        session.flush()
        snap = PackageSnapshot(
            tenant_id=ctx.tenant_id,
            internet_package_id=pkg.id,
            package_version=1,
            package_name=pkg.name,
            package_code=pkg.code,
            package_type="TIME_BASED",
            price=Decimal("500.00"),
            currency_code="KES",
            validity_minutes=60,
            validity_start_policy="PAYMENT_CONFIRMATION",
            is_unlimited=True,
            concurrent_session_limit=1,
            renewal_policy="MANUAL",
            bandwidth_profile_id=bp.id,
            bandwidth_profile_code=bp.code,
            upload_kbps=5000,
            download_kbps=10000,
        )
        session.add(snap)
        session.flush()
        sub = Subscription(
            tenant_id=ctx.tenant_id,
            customer_id=cust.id,
            network_account_id=acct.id,
            package_snapshot_id=snap.id,
            status="PENDING_ACTIVATION",
            validity_start_policy="PAYMENT_CONFIRMATION",
        )
        session.add(sub)
        session.flush()
        return sub.id


def test_m11_7_3_router_dedup_resource_pressure_nas_drift_and_no_recovery(
    m11_7_3_session_factory: sessionmaker[Session],
) -> None:
    """Verify Family 1a (connectivity), Family 1b (CPU/memory pressure), Family 2 (NAS drift)."""
    settings = _make_settings()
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
        r_drift = Router(
            tenant_id=tid,
            name=f"r-drift-{suffix}",
            vendor="MIKROTIK",
            management_host="10.66.0.3",
            management_port=8728,
            use_tls=False,
            nas_identifier=f"nas-drift-{suffix}",
            nas_ip_address="10.66.0.3",
            coa_port=3799,
            status="ONLINE",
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
        session.add_all([r_deg, r_drift, r_maint])
        session.flush()
        # Sync NAS for r_deg only; r_drift intentionally has no RadiusNas -> Family 2 drift.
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
        # r_deg: 2 DEGRADED metrics + elevated CPU (85%, 86%) -> MEDIUM conn + MEDIUM res
        session.add_all(
            [
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_deg.id,
                    status="DEGRADED",
                    cpu_load_pct=85,
                    memory_used_pct=60,
                    checked_at=now - timedelta(seconds=60),
                ),
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_deg.id,
                    status="DEGRADED",
                    cpu_load_pct=86,
                    memory_used_pct=62,
                    checked_at=now - timedelta(seconds=10),
                ),
            ]
        )
        session.flush()
        r_deg_id = r_deg.id
        r_drift_id = r_drift.id

    rep1 = detect_tenant_incidents(m11_7_3_session_factory, settings=settings, tenant_ctx=ctx)
    assert rep1["created"] == 3
    by_key = {
        i.dedup_key: i for i in list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    }
    assert by_key[f"router:{r_deg_id}:connectivity"].severity == "MEDIUM"
    assert by_key[f"router:{r_deg_id}:resource_pressure"].severity == "MEDIUM"
    assert by_key[f"radius:nas_sync:{r_drift_id}"].severity == "HIGH"
    conn_inc_id = by_key[f"router:{r_deg_id}:connectivity"].id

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
                    cpu_load_pct=95,
                    memory_used_pct=92,
                    checked_at=now + timedelta(seconds=10),
                ),
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_deg_id,
                    status="OFFLINE",
                    cpu_load_pct=96,
                    memory_used_pct=94,
                    checked_at=now + timedelta(seconds=20),
                ),
            ]
        )
        session.flush()

    rep2 = detect_tenant_incidents(m11_7_3_session_factory, settings=settings, tenant_ctx=ctx)
    assert rep2["created"] == 0
    assert rep2["severity_changed"] == 1  # connectivity escalated MEDIUM -> HIGH

    after_by_key = {
        i.dedup_key: i for i in list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    }
    assert after_by_key[f"router:{r_deg_id}:connectivity"].id == conn_inc_id
    assert after_by_key[f"router:{r_deg_id}:connectivity"].severity == "HIGH"
    assert after_by_key[f"router:{r_deg_id}:resource_pressure"].severity == "MEDIUM"
    evts = list_tenant_incident_events(
        m11_7_3_session_factory, tenant_ctx=ctx, incident_id=conn_inc_id
    )
    assert [e.event_type for e in evts] == ["DETECTED", "SEVERITY_CHANGED"]

    # Confirm incident detection NEVER created any M11.6 RecoveryOperation.
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        assert session.scalars(select(RecoveryOperation)).all() == []


def test_m11_7_3_hysteresis_interval_reset_missing_probes_truncation_and_peak_high_guard(
    m11_7_3_session_factory: sessionmaker[Session],
) -> None:
    """Verify H2 (interval, reset, missing probes, truncation), L1 (peak-HIGH guard), & platform."""
    settings = _make_settings(
        outbox_delay_threshold_seconds=60,
        worker_heartbeat_stale_seconds=60,
    )
    tid = _create_tenant(m11_7_3_session_factory, "m1173-hys")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))
    now = datetime.now(UTC)

    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        evt1 = OutboxEvent(
            tenant_id=tid,
            event_type="payment.confirmed",
            aggregate_type="payment",
            aggregate_id="p-hys-1",
            payload_json={},
            status="PENDING",
            created_at=now - timedelta(seconds=180),
        )
        evt2 = OutboxEvent(
            tenant_id=tid,
            event_type="payment.confirmed",
            aggregate_type="payment",
            aggregate_id="p-hys-2",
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
        # Router that starts HIGH (OFFLINE), downgrades to MEDIUM (DEGRADED), then turns ONLINE:
        # L1 guarantees it MUST NOT auto-resolve because it reached HIGH!
        r_peak = Router(
            tenant_id=tid,
            name=f"r-peak-{uuid4().hex[:6]}",
            vendor="MIKROTIK",
            management_host="10.67.0.1",
            management_port=8728,
            use_tls=False,
            nas_identifier=f"nas-peak-{uuid4().hex[:6]}",
            nas_ip_address="10.67.0.1",
            coa_port=3799,
            status="OFFLINE",
        )
        session.add_all([evt1, evt2, recon_finding, r_peak])
        session.flush()
        session.add(
            RadiusNas(
                nasname=f"10.67.{uuid4().int % 200 + 1}.{uuid4().int % 200 + 1}",
                shortname=f"sn-{uuid4().hex[:6]}",
                type="other",
                secret="sec",
                tenant_id=tid,
                router_id=r_peak.id,
            )
        )
        session.add_all(
            [
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_peak.id,
                    status="OFFLINE",
                    checked_at=now - timedelta(seconds=60),
                ),
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_peak.id,
                    status="OFFLINE",
                    checked_at=now - timedelta(seconds=10),
                ),
            ]
        )
        session.flush()
        evt1_id = evt1.id
        r_peak_id = r_peak.id

    # Detection creates 2 MEDIUM queue incidents + 1 HIGH recon + 1 HIGH router connectivity.
    r1 = detect_tenant_incidents(m11_7_3_session_factory, settings=settings, tenant_ctx=ctx)
    assert r1["created"] == 4

    # H2 Truncation test: with max_items=1 while 2 delayed outbox events remain PENDING,
    # QUEUE is truncated -> MUST NOT increment clear_observation_count on the truncated incident!
    detect_tenant_incidents(
        m11_7_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        max_items=1,
        min_clear_interval_seconds=0,
    )
    q_incs = list_tenant_incidents(
        m11_7_3_session_factory, tenant_ctx=ctx, source_subsystem="QUEUE"
    )
    assert all(i.clear_observation_count == 0 and i.status == "OPEN" for i in q_incs)

    # Clear evt1 (published), keep evt2 PENDING.
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        e1 = session.scalar(select(OutboxEvent).where(OutboxEvent.id == evt1_id))
        assert e1 is not None
        e1.status = "PUBLISHED"
        e1.published_at = now
        session.flush()

    # 1st healthy observation for evt1: clear_observation_count == 1.
    detect_tenant_incidents(
        m11_7_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        min_clear_interval_seconds=60,
    )
    evt1_key = f"queue:outbox_event:{evt1_id}:delayed"
    by_key = {
        i.dedup_key: i for i in list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    }
    assert by_key[evt1_key].clear_observation_count == 1
    assert by_key[evt1_key].status == "OPEN"

    # H2 Minimum interval test: immediate back-to-back sweep within 60s MUST NOT increment to 2!
    r_too_soon = detect_tenant_incidents(
        m11_7_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        min_clear_interval_seconds=60,
    )
    assert r_too_soon["auto_resolved"] == 0
    by_key = {
        i.dedup_key: i for i in list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    }
    assert by_key[evt1_key].clear_observation_count == 1
    assert by_key[evt1_key].status == "OPEN"

    # H2 Counter reset test: evt1 recurs (back to PENDING) -> clear_observation_count resets to 0!
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        e1 = session.scalar(select(OutboxEvent).where(OutboxEvent.id == evt1_id))
        assert e1 is not None
        e1.status = "PENDING"
        session.flush()
    detect_tenant_incidents(
        m11_7_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        min_clear_interval_seconds=0,
    )
    by_key = {
        i.dedup_key: i for i in list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    }
    assert by_key[evt1_key].clear_observation_count == 0

    # Clear evt1 again and run 2 distinct observations (interval=0) -> auto-resolves!
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        e1 = session.scalar(select(OutboxEvent).where(OutboxEvent.id == evt1_id))
        assert e1 is not None
        e1.status = "PUBLISHED"
        session.flush()
    detect_tenant_incidents(
        m11_7_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        min_clear_interval_seconds=0,
    )
    r_auto = detect_tenant_incidents(
        m11_7_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        min_clear_interval_seconds=0,
    )
    assert r_auto["auto_resolved"] == 1
    by_key = {
        i.dedup_key: i for i in list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    }
    assert by_key[evt1_key].status == "RESOLVED"
    assert by_key[evt1_key].clear_observation_count == 2

    # L1 Peak-HIGH guard + H2 MAINTENANCE non-healthy test on r_peak:
    # 1) Downgrade r_peak from HIGH (OFFLINE) to MEDIUM (DEGRADED).
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        session.add_all(
            [
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_peak_id,
                    status="DEGRADED",
                    checked_at=now + timedelta(seconds=10),
                ),
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_peak_id,
                    status="DEGRADED",
                    checked_at=now + timedelta(seconds=20),
                ),
            ]
        )
        session.flush()
    detect_tenant_incidents(
        m11_7_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        min_clear_interval_seconds=0,
    )
    # 2) Put r_peak in MAINTENANCE -> MUST NOT count as healthy!
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        rp = session.scalar(select(Router).where(Router.id == r_peak_id))
        assert rp is not None
        rp.status = "MAINTENANCE"
        session.flush()
    detect_tenant_incidents(
        m11_7_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        min_clear_interval_seconds=0,
    )
    peak_key = f"router:{r_peak_id}:connectivity"
    by_key = {
        i.dedup_key: i for i in list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    }
    assert by_key[peak_key].severity == "MEDIUM"
    assert by_key[peak_key].clear_observation_count == 0

    # 3) Return r_peak to ONLINE with positive ONLINE metric and run 2 sweeps ->
    #    clear_observation_count reaches 2, BUT L1 blocks auto-resolution because it reached HIGH!
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        rp = session.scalar(select(Router).where(Router.id == r_peak_id))
        assert rp is not None
        rp.status = "ONLINE"
        session.add(
            RouterHealthMetric(
                tenant_id=tid,
                router_id=r_peak_id,
                status="ONLINE",
                checked_at=now + timedelta(seconds=40),
            )
        )
        session.flush()
    detect_tenant_incidents(
        m11_7_3_session_factory, settings=settings, tenant_ctx=ctx, min_clear_interval_seconds=0
    )
    detect_tenant_incidents(
        m11_7_3_session_factory, settings=settings, tenant_ctx=ctx, min_clear_interval_seconds=0
    )
    by_key = {
        i.dedup_key: i for i in list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    }
    assert by_key[peak_key].clear_observation_count == 2
    assert by_key[peak_key].status == "OPEN"  # Human-only because it peaked at HIGH!

    # Platform worker detection + H2 missing probe (component_health=None) non-healthy test:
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

    # Missing probe (component_health=None) MUST NOT increment clear_observation_count on HEALTH!
    detect_platform_incidents(
        m11_7_3_session_factory,
        settings=settings,
        worker_ctx=wctx,
        component_health=None,
        min_clear_interval_seconds=0,
    )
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
        assert r_inc.clear_observation_count == 0


def test_m11_7_3_concurrent_first_creation_and_resolved_reopen_serialization(
    m11_7_3_session_factory: sessionmaker[Session],
) -> None:
    """Verify H1: real 2-thread barrier concurrency on first-time creation and RESOLVED reopen."""
    settings = _make_settings(outbox_delay_threshold_seconds=60)
    tid = _create_tenant(m11_7_3_session_factory, "m1173-conc")
    uid = _create_user(m11_7_3_session_factory, "m1173-cops", member_of_tenant_id=tid)
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=uid, membership_id=uuid4())
    now = datetime.now(UTC)

    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        evt = OutboxEvent(
            tenant_id=tid,
            event_type="payment.confirmed",
            aggregate_type="payment",
            aggregate_id="p-conc",
            payload_json={},
            status="PENDING",
            created_at=now - timedelta(seconds=180),
        )
        session.add(evt)
        session.flush()

    def _run_two_concurrent_sweeps() -> list[dict[str, Any]]:
        barrier = threading.Barrier(2)
        results: list[dict[str, Any]] = []
        errors: list[BaseException] = []
        lock = threading.Lock()

        def _worker() -> None:
            try:
                barrier.wait(timeout=5)
                res = detect_tenant_incidents(
                    m11_7_3_session_factory,
                    settings=settings,
                    tenant_ctx=ctx,
                    min_clear_interval_seconds=0,
                )
                with lock:
                    results.append(res)
            except BaseException as exc:  # pragma: no cover
                with lock:
                    errors.append(exc)

        t1 = threading.Thread(target=_worker)
        t2 = threading.Thread(target=_worker)
        t1.start()
        t2.start()
        t1.join(timeout=15)
        t2.join(timeout=15)
        assert not errors, f"Concurrent sweep failed with errors: {errors}"
        assert len(results) == 2
        return results

    # 1. Concurrent first-time creation: 1 CREATED + 1 UPDATED, zero IntegrityError!
    res_create = _run_two_concurrent_sweeps()
    assert sum(r["created"] for r in res_create) == 1
    assert sum(r["updated"] for r in res_create) == 1
    incs = list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    assert len(incs) == 1
    assert incs[0].occurrence_count == 2

    # 2. Resolve the incident, then run 2 concurrent sweeps while signal is still active:
    #    1 REOPENED + 1 UPDATED, zero IntegrityError, same incident row!
    resolve_incident(
        m11_7_3_session_factory, tenant_ctx=ctx, incident_id=incs[0].id, reason="Temporary fix"
    )
    res_reopen = _run_two_concurrent_sweeps()
    assert sum(r["reopened"] for r in res_reopen) == 1
    assert sum(r["updated"] for r in res_reopen) == 1
    incs_after = list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    assert len(incs_after) == 1
    assert incs_after[0].id == incs[0].id
    assert incs_after[0].status == "OPEN"
    assert incs_after[0].occurrence_count == 4


def test_m11_7_3_lifecycle_assignment_suppression_expiry_and_cross_scope_isolation(
    m11_7_3_session_factory: sessionmaker[Session],
) -> None:
    """Verify M1 assignment validation, L2 naive dt, L3/L4 suppression events, & RLS isolation."""
    settings = _make_settings(outbox_delay_threshold_seconds=60)
    tid_a = _create_tenant(m11_7_3_session_factory, "m1173-iso-a")
    tid_b = _create_tenant(m11_7_3_session_factory, "m1173-iso-b")
    user_a = _create_user(m11_7_3_session_factory, "ops-a", member_of_tenant_id=tid_a)
    user_b = _create_user(m11_7_3_session_factory, "ops-b", member_of_tenant_id=tid_b)
    ctx_a = VerifiedTenantContext(tenant_id=tid_a, user_id=user_a, membership_id=uuid4())
    ctx_b = VerifiedTenantContext(tenant_id=tid_b, user_id=user_b, membership_id=uuid4())
    now = datetime.now(UTC)

    with tenant_scoped_transaction(m11_7_3_session_factory, ctx_a) as session:
        session.add(
            OutboxEvent(
                tenant_id=tid_a,
                event_type="payment.confirmed",
                aggregate_type="payment",
                aggregate_id="p-life",
                payload_json={},
                status="PENDING",
                created_at=now - timedelta(seconds=180),
            )
        )
        session.flush()

    detect_tenant_incidents(m11_7_3_session_factory, settings=settings, tenant_ctx=ctx_a)
    inc = list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx_a)[0]

    # Cross-tenant isolation: Tenant B cannot read or mutate Tenant A's incident.
    with pytest.raises(AuthError):
        get_tenant_incident(m11_7_3_session_factory, tenant_ctx=ctx_b, incident_id=inc.id)
    with pytest.raises(AuthError):
        acknowledge_incident(m11_7_3_session_factory, tenant_ctx=ctx_b, incident_id=inc.id)

    # Tenant-to-platform isolation: Tenant A cannot read or mutate a PLATFORM incident.
    wctx = VerifiedPlatformWorkerContext(worker_name="iso-worker", task_name="detect")
    comp_name = f"plat-iso-{uuid4().hex[:6]}"
    detect_platform_incidents(
        m11_7_3_session_factory,
        settings=settings,
        worker_ctx=wctx,
        component_health=[
            ComponentHealth(
                name=comp_name,
                status="UNAVAILABLE",
                latency_ms=10.0,
                last_successful_check=None,
                error="down",
            )
        ],
    )
    with platform_worker_transaction(m11_7_3_session_factory, wctx) as session:
        p_inc = session.scalar(
            select(OperationalIncident).where(
                OperationalIncident.dedup_key == f"health:{comp_name}:availability"
            )
        )
        assert p_inc is not None
        p_inc_id = p_inc.id
    with pytest.raises(AuthError):
        get_tenant_incident(m11_7_3_session_factory, tenant_ctx=ctx_a, incident_id=p_inc_id)
    with pytest.raises(AuthError):
        acknowledge_incident(m11_7_3_session_factory, tenant_ctx=ctx_a, incident_id=p_inc_id)

    # M1: Cross-tenant user assignment MUST be rejected; active member of tenant A succeeds.
    ack = acknowledge_incident(
        m11_7_3_session_factory, tenant_ctx=ctx_a, incident_id=inc.id, reason="On it"
    )
    assert ack.status == "ACKNOWLEDGED" and ack.acknowledged_at is not None

    with pytest.raises(IncidentTransitionError):
        start_investigating_incident(
            m11_7_3_session_factory,
            tenant_ctx=ctx_a,
            incident_id=inc.id,
            assigned_to_user_id=user_b,
        )

    inv = start_investigating_incident(
        m11_7_3_session_factory,
        tenant_ctx=ctx_a,
        incident_id=inc.id,
        assigned_to_user_id=user_a,
        reason="Checking worker logs",
    )
    assert inv.status == "INVESTIGATING" and inv.assigned_to_user_id == user_a

    cmt = add_incident_comment(
        m11_7_3_session_factory, tenant_ctx=ctx_a, incident_id=inc.id, comment="Root cause found"
    )
    assert cmt.event_type == "COMMENTED"

    # L2: Naive datetime rejected with IncidentTransitionError (not TypeError).
    with pytest.raises(IncidentTransitionError):
        suppress_incident(
            m11_7_3_session_factory,
            tenant_ctx=ctx_a,
            incident_id=inc.id,
            suppressed_until=datetime(2099, 1, 1, 0, 0, 0),
            reason="Naive datetime must fail",
        )

    sup = suppress_incident(
        m11_7_3_session_factory,
        tenant_ctx=ctx_a,
        incident_id=inc.id,
        suppressed_until=now + timedelta(hours=1),
        reason="Planned maintenance window",
    )
    assert sup.status == "SUPPRESSED"

    # L3: Expire suppression window and re-detect -> single REOPENED (SUPPRESSED -> OPEN),
    #     no redundant REOCCURRED event!
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx_a) as session:
        row = session.scalar(
            select(OperationalIncident).where(OperationalIncident.id == inc.id)
        )
        assert row is not None
        row.suppressed_until = now - timedelta(seconds=5)
        session.flush()
    rep_unsup = detect_tenant_incidents(
        m11_7_3_session_factory, settings=settings, tenant_ctx=ctx_a
    )
    assert rep_unsup["reopened"] == 1
    evts_unsup = list_tenant_incident_events(
        m11_7_3_session_factory, tenant_ctx=ctx_a, incident_id=inc.id
    )
    assert evts_unsup[-1].event_type == "REOPENED"
    assert evts_unsup[-1].status_before == "SUPPRESSED"
    assert evts_unsup[-1].status_after == "OPEN"

    with pytest.raises(IncidentTransitionError):
        resolve_incident(
            m11_7_3_session_factory, tenant_ctx=ctx_a, incident_id=inc.id, reason="   "
        )

    res = resolve_incident(
        m11_7_3_session_factory, tenant_ctx=ctx_a, incident_id=inc.id, reason="Worker resumed"
    )
    assert res.status == "RESOLVED" and res.resolved_at is not None

    reop = reopen_incident(
        m11_7_3_session_factory, tenant_ctx=ctx_a, incident_id=inc.id, reason="Issue reappeared"
    )
    assert reop.status == "OPEN" and reop.resolved_at is None

    resolve_incident(
        m11_7_3_session_factory, tenant_ctx=ctx_a, incident_id=inc.id, reason="Fixed permanently"
    )
    closed = close_incident(
        m11_7_3_session_factory, tenant_ctx=ctx_a, incident_id=inc.id, reason="Postmortem complete"
    )
    assert closed.status == "CLOSED" and closed.closed_at is not None

    # CLOSED is terminal: cannot reopen or comment.
    with pytest.raises(IncidentTransitionError):
        reopen_incident(
            m11_7_3_session_factory, tenant_ctx=ctx_a, incident_id=inc.id, reason="Cannot reopen"
        )
    with pytest.raises(IncidentTransitionError):
        add_incident_comment(
            m11_7_3_session_factory, tenant_ctx=ctx_a, incident_id=inc.id, comment="Cannot comment"
        )

    # Recurrence after CLOSED opens a NEW incident linked via parent_incident_id == closed.id!
    rep_after_close = detect_tenant_incidents(
        m11_7_3_session_factory, settings=settings, tenant_ctx=ctx_a
    )
    assert rep_after_close["created"] == 1
    all_incs = list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx_a)
    assert len(all_incs) == 2
    new_open = [i for i in all_incs if i.status == "OPEN"][0]
    assert new_open.parent_incident_id == closed.id


def test_m11_7_3_remaining_signal_families_stuck_job_recovery_and_burst(
    m11_7_3_session_factory: sessionmaker[Session],
) -> None:
    """Verify Family 3a (stuck RUNNING job), Family 5 (recovery ops + circuit), Family 6 (burst)."""
    settings = _make_settings(
        stuck_job_threshold_seconds=60,
        recovery_circuit_breaker_failure_threshold=2,
        recovery_circuit_breaker_window_seconds=300,
    )
    tid = _create_tenant(m11_7_3_session_factory, "m1173-fam")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))
    sub_id = _seed_subscription(m11_7_3_session_factory, ctx)
    now = datetime.now(UTC)

    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        # Family 3a: stuck RUNNING provisioning job
        stuck_job = ProvisioningJob(
            tenant_id=tid,
            subscription_id=sub_id,
            job_type="ACTIVATE_RADIUS",
            status="RUNNING",
            idempotency_key=f"stuck-{uuid4().hex[:8]}",
            updated_at=now - timedelta(seconds=180),
        )
        # Family 6: 3 recent DEAD_LETTER jobs -> provisioning failure burst
        dl_jobs = [
            ProvisioningJob(
                tenant_id=tid,
                subscription_id=sub_id,
                job_type="ACTIVATE_RADIUS",
                status="DEAD_LETTER",
                idempotency_key=f"dl-{i}-{uuid4().hex[:8]}",
                updated_at=now - timedelta(minutes=2),
            )
            for i in range(3)
        ]
        # Family 5: 2 recent EXHAUSTED AUTO_SWEEP ops -> op incidents + open circuit breaker
        rec_ops = [
            RecoveryOperation(
                tenant_id=tid,
                action_type="RETRY_PROVISIONING_JOB",
                target_resource_type="provisioning_job",
                target_resource_id=uuid4(),
                status="EXHAUSTED",
                trigger_source="AUTO_SWEEP",
                idempotency_key=f"rec-ex-{i}-{uuid4().hex[:8]}",
                reason="Auto retry exhausted",
                last_error="Timed out",
                updated_at=now - timedelta(seconds=30),
            )
            for i in range(2)
        ]
        session.add_all([stuck_job, *dl_jobs, *rec_ops])
        session.flush()
        for op in rec_ops:
            session.add(
                RecoveryEvent(
                    tenant_id=tid,
                    recovery_operation_id=op.id,
                    action_type=op.action_type,
                    target_resource_type=op.target_resource_type,
                    target_resource_id=op.target_resource_id,
                    event_type="EXHAUSTED",
                    actor_type="SYSTEM_WORKER",
                )
            )
        session.flush()
        stuck_job_id = stuck_job.id
        rec_op_ids = [op.id for op in rec_ops]

    rep = detect_tenant_incidents(m11_7_3_session_factory, settings=settings, tenant_ctx=ctx)
    assert rep["created"] == 5  # stuck_job + burst + 2 exhausted ops + circuit_open
    by_key = {
        i.dedup_key: i for i in list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    }
    assert by_key[f"queue:provisioning_job:{stuck_job_id}:stuck_running"].severity == "HIGH"
    assert by_key[f"provisioning:failure_burst:{tid}"].severity == "HIGH"
    assert by_key[f"recovery:op:{rec_op_ids[0]}"].severity == "HIGH"
    assert by_key[f"recovery:op:{rec_op_ids[1]}"].severity == "HIGH"
    assert by_key[f"recovery:circuit_open:{tid}"].severity == "CRITICAL"


def test_m11_7_3_follow_up_freshness_independent_cpu_mem_partial_telemetry_and_integrity_guard(
    m11_7_3_session_factory: sessionmaker[Session],
) -> None:
    """Verify M-NEW-1, M-NEW-2, L-NEW-1, L-NEW-2, and L-NEW-3 edge cases."""
    settings = _make_settings(
        router_health_stale_seconds=300,
        router_cpu_warning_pct=85,
        router_memory_warning_pct=85,
    )
    tid = _create_tenant(m11_7_3_session_factory, "m1173-fup")
    user_active = _create_user(
        m11_7_3_session_factory, "fup-act", member_of_tenant_id=tid, membership_status="ACTIVE"
    )
    user_suspended = _create_user(
        m11_7_3_session_factory,
        "fup-susp",
        member_of_tenant_id=tid,
        membership_status="SUSPENDED",
    )
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=user_active, membership_id=uuid4())
    now = datetime.now(UTC)
    suffix = uuid4().hex[:8]

    # 1. L-NEW-2: _is_active_dedup_unique_violation strictly requires 23505 + constraint name.
    class _FakePgError(Exception):
        def __init__(self, sqlstate: str, constraint_name: str) -> None:
            super().__init__(constraint_name)
            self.sqlstate = sqlstate
            self.diag = SimpleNamespace(constraint_name=constraint_name)

    good_exc = IntegrityError(
        "INSERT", {}, _FakePgError("23505", "uq_incidents_active_dedup")
    )
    wrong_constraint = IntegrityError(
        "INSERT", {}, _FakePgError("23505", "other_unique_constraint")
    )
    fk_exc = IntegrityError(
        "INSERT", {}, _FakePgError("23503", "fk_operational_incidents_tenant_id_tenants")
    )
    assert _is_active_dedup_unique_violation(good_exc) is True
    assert _is_active_dedup_unique_violation(wrong_constraint) is False
    assert _is_active_dedup_unique_violation(fk_exc) is False

    # 2. M-NEW-1: Alternating CPU and memory spikes MUST NOT trigger resource_pressure;
    #    82% (below accepted 85% setting) MUST NOT trigger; 2 consecutive >=85% memory DOES.
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        r_alt = Router(
            tenant_id=tid,
            name=f"r-alt-{suffix}",
            vendor="MIKROTIK",
            management_host="10.71.0.1",
            management_port=8728,
            use_tls=False,
            nas_identifier=f"nas-alt-{suffix}",
            nas_ip_address="10.71.0.1",
            coa_port=3799,
            status="ONLINE",
        )
        r_mem = Router(
            tenant_id=tid,
            name=f"r-mem-{suffix}",
            vendor="MIKROTIK",
            management_host="10.71.0.2",
            management_port=8728,
            use_tls=False,
            nas_identifier=f"nas-mem-{suffix}",
            nas_ip_address="10.71.0.2",
            coa_port=3799,
            status="DEGRADED",
        )
        session.add_all([r_alt, r_mem])
        session.flush()
        for idx, r in enumerate([r_alt, r_mem], start=1):
            session.add(
                RadiusNas(
                    nasname=f"10.71.{uuid4().int % 200 + 1}.{idx}",
                    shortname=f"sn-{idx}-{suffix}",
                    type="other",
                    secret="sec",
                    tenant_id=tid,
                    router_id=r.id,
                )
            )
        # r_alt: alternating CPU=92/mem=40 then CPU=40/mem=92 -> neither >= 85% twice in a row!
        session.add_all(
            [
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_alt.id,
                    status="ONLINE",
                    cpu_load_pct=92,
                    memory_used_pct=40,
                    checked_at=now - timedelta(seconds=60),
                ),
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_alt.id,
                    status="ONLINE",
                    cpu_load_pct=40,
                    memory_used_pct=92,
                    checked_at=now - timedelta(seconds=10),
                ),
                # r_mem: 2 consecutive DEGRADED + memory >= 85% (CPU low) -> connectivity + resource
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_mem.id,
                    status="DEGRADED",
                    cpu_load_pct=30,
                    memory_used_pct=86,
                    checked_at=now - timedelta(seconds=60),
                ),
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_mem.id,
                    status="DEGRADED",
                    cpu_load_pct=32,
                    memory_used_pct=88,
                    checked_at=now - timedelta(seconds=10),
                ),
            ]
        )
        session.flush()
        r_alt_id = r_alt.id
        r_mem_id = r_mem.id

    detect_tenant_incidents(m11_7_3_session_factory, settings=settings, tenant_ctx=ctx)
    by_key = {
        i.dedup_key: i for i in list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    }
    assert f"router:{r_alt_id}:resource_pressure" not in by_key
    conn_inc = by_key[f"router:{r_mem_id}:connectivity"]
    res_inc = by_key[f"router:{r_mem_id}:resource_pressure"]
    assert res_inc.severity == "MEDIUM"

    # 3. Inactive (SUSPENDED) same-tenant membership rejected on assignment.
    with pytest.raises(IncidentTransitionError):
        start_investigating_incident(
            m11_7_3_session_factory,
            tenant_ctx=ctx,
            incident_id=res_inc.id,
            assigned_to_user_id=user_suspended,
        )

    # 4. L-NEW-1: Partial telemetry (cpu=20, memory=None) MUST NOT increment clear counter!
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        session.add(
            RouterHealthMetric(
                tenant_id=tid,
                router_id=r_mem_id,
                status="ONLINE",
                cpu_load_pct=20,
                memory_used_pct=None,
                checked_at=now + timedelta(seconds=5),
            )
        )
        session.flush()
    detect_tenant_incidents(
        m11_7_3_session_factory, settings=settings, tenant_ctx=ctx, min_clear_interval_seconds=0
    )
    by_key = {
        i.dedup_key: i for i in list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    }
    assert by_key[f"router:{r_mem_id}:resource_pressure"].clear_observation_count == 0
    assert by_key[f"router:{r_mem_id}:connectivity"].clear_observation_count == 1

    # 5. M-NEW-2: Stale ONLINE/low-utilization metrics (checked_at older than 300s) MUST NOT
    #    increment clear_observation_count for connectivity or resource_pressure!
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        for m_row in session.scalars(
            select(RouterHealthMetric).where(RouterHealthMetric.router_id == r_mem_id)
        ).all():
            m_row.checked_at = now - timedelta(seconds=600)
            m_row.status = "ONLINE"
            m_row.cpu_load_pct = 10
            m_row.memory_used_pct = 10
        session.flush()
    detect_tenant_incidents(
        m11_7_3_session_factory, settings=settings, tenant_ctx=ctx, min_clear_interval_seconds=0
    )
    by_key = {
        i.dedup_key: i for i in list_tenant_incidents(m11_7_3_session_factory, tenant_ctx=ctx)
    }
    assert by_key[f"router:{r_mem_id}:resource_pressure"].clear_observation_count == 0
    assert by_key[f"router:{r_mem_id}:connectivity"].clear_observation_count == 1

    # 6. Suppression expiry combined with simultaneous severity change + concurrent escalation:
    #    Suppress conn_inc (MEDIUM), expire suppression, push 2 fresh OFFLINE metrics, and run
    #    2 concurrent barrier-synchronized sweeps -> REOPENED (SUPPRESSED->OPEN) then
    #    SEVERITY_CHANGED (OPEN->OPEN, MEDIUM->HIGH), zero errors!
    suppress_incident(
        m11_7_3_session_factory,
        tenant_ctx=ctx,
        incident_id=conn_inc.id,
        suppressed_until=now + timedelta(hours=1),
        reason="Brief suppression",
    )
    with tenant_scoped_transaction(m11_7_3_session_factory, ctx) as session:
        c_row = session.scalar(
            select(OperationalIncident).where(OperationalIncident.id == conn_inc.id)
        )
        assert c_row is not None
        c_row.suppressed_until = now - timedelta(seconds=10)
        session.add_all(
            [
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_mem_id,
                    status="OFFLINE",
                    cpu_load_pct=20,
                    memory_used_pct=20,
                    checked_at=now + timedelta(seconds=15),
                ),
                RouterHealthMetric(
                    tenant_id=tid,
                    router_id=r_mem_id,
                    status="OFFLINE",
                    cpu_load_pct=20,
                    memory_used_pct=20,
                    checked_at=now + timedelta(seconds=20),
                ),
            ]
        )
        session.flush()

    barrier = threading.Barrier(2)
    errors: list[BaseException] = []
    results: list[dict[str, Any]] = []
    lock = threading.Lock()

    def _escalate_worker() -> None:
        try:
            barrier.wait(timeout=5)
            r = detect_tenant_incidents(
                m11_7_3_session_factory,
                settings=settings,
                tenant_ctx=ctx,
                min_clear_interval_seconds=0,
            )
            with lock:
                results.append(r)
        except BaseException as exc:  # pragma: no cover
            with lock:
                errors.append(exc)

    t1 = threading.Thread(target=_escalate_worker)
    t2 = threading.Thread(target=_escalate_worker)
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)
    assert not errors, f"Concurrent escalation failed: {errors}"
    assert sum(r["severity_changed"] for r in results) == 1

    evts = list_tenant_incident_events(
        m11_7_3_session_factory, tenant_ctx=ctx, incident_id=conn_inc.id
    )
    etypes = [e.event_type for e in evts]
    assert "REOPENED" in etypes and "SEVERITY_CHANGED" in etypes
    reop_idx = etypes.index("REOPENED")
    sev_idx = etypes.index("SEVERITY_CHANGED")
    assert reop_idx < sev_idx
    assert evts[reop_idx].status_before == "SUPPRESSED"
    assert evts[reop_idx].status_after == "OPEN"
    assert evts[sev_idx].status_before == "OPEN"
    assert evts[sev_idx].status_after == "OPEN"
