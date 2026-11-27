import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.auth import get_login_throttler
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.main import create_app
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.monitoring.worker_service import (
    evaluate_worker_health,
    mark_worker_stopped,
    register_worker_heartbeat,
    update_worker_heartbeat,
)
from app.modules.payments.models import OutboxEvent
from app.modules.subscriptions.models import ProvisioningJob, Subscription


@pytest.fixture(scope="module")
def m11_3_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=4, max_overflow=4)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.3 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_3_session_factory(m11_3_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_3_engine)


@pytest.fixture()
def m11_3_env(
    m11_3_session_factory: sessionmaker[Session],
) -> Iterator[dict[str, object]]:
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M11.3 Ops API",
        app_env="test",
        database_url=base.database_url,
        redis_url="redis://127.0.0.1:1/0",
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        login_max_attempts_per_window=100,
        worker_heartbeat_stale_seconds=60,
        worker_long_running_grace_seconds=300,
        worker_max_consecutive_failures=3,
        stuck_job_threshold_seconds=300,
        outbox_delay_threshold_seconds=120,
        cookie_secure=False,
        auth_expose_dev_tokens=True,
    )
    app = create_app(settings)
    throttler = LoginThrottler(settings)
    app.dependency_overrides[get_db_session_factory] = lambda: m11_3_session_factory
    app.dependency_overrides[get_login_throttler] = lambda: throttler
    client = TestClient(app)

    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m113-admin-{suffix}@example.com"
    owner_a_email = f"m113-owner-a-{suffix}@example.com"
    owner_b_email = f"m113-owner-b-{suffix}@example.com"
    plan_code = f"m113-plan-{suffix}"

    with m11_3_session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M11.3 Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        session.add(admin)
        session.flush()
        admin_id = admin.id

    admin_tok = client.post(
        "/api/v1/auth/token", json={"email": admin_email, "password": password}
    ).json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    plan_id = client.post(
        "/api/v1/platform/saas-plans",
        headers=admin_hdr,
        json={
            "code": plan_code,
            "name": "M11.3 Plan",
            "monthly_price": "5000.00",
            "currency_code": "KES",
        },
    ).json()["id"]

    t_a = client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": "M11.3 ISP A",
            "slug": f"m113-a-{suffix}",
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_a_email,
            "owner_full_name": "Owner A",
            "owner_password": password,
        },
    ).json()
    t_b = client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": "M11.3 ISP B",
            "slug": f"m113-b-{suffix}",
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_b_email,
            "owner_full_name": "Owner B",
            "owner_password": password,
        },
    ).json()
    tenant_a_id = UUID(t_a["tenant"]["id"])
    tenant_b_id = UUID(t_b["tenant"]["id"])

    tok_a = client.post(
        "/api/v1/auth/token", json={"email": owner_a_email, "password": password}
    ).json()["access_token"]
    tok_b = client.post(
        "/api/v1/auth/token", json={"email": owner_b_email, "password": password}
    ).json()["access_token"]
    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    hdr_b = {"Authorization": f"Bearer {tok_b}"}

    created_worker_ids: list[UUID] = []
    yield {
        "client": client,
        "settings": settings,
        "admin_hdr": admin_hdr,
        "hdr_a": hdr_a,
        "hdr_b": hdr_b,
        "tenant_a_id": tenant_a_id,
        "tenant_b_id": tenant_b_id,
        "suffix": suffix,
        "created_worker_ids": created_worker_ids,
    }

    admin_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M11.3 test cleanup")
    with platform_admin_transaction(
        m11_3_session_factory, admin_ctx, record_audit=False
    ) as session:
        if created_worker_ids:
            session.execute(
                text("DELETE FROM public.worker_heartbeats WHERE id = ANY(:wids)"),
                {"wids": created_worker_ids},
            )
        tids = [tenant_a_id, tenant_b_id]
        for stmt in [
            "DELETE FROM public.provisioning_jobs WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.subscriptions WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.outbox_events WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.package_snapshots WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.internet_packages WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.bandwidth_profiles WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.network_accounts WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.customers WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_subscriptions WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_settings WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_domains WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.user_roles WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_memberships WHERE tenant_id = ANY(:tids)",
            "DELETE FROM audit.audit_logs WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenants WHERE id = ANY(:tids)",
        ]:
            session.execute(text(stmt), {"tids": tids})
        session.execute(
            text("DELETE FROM public.saas_plans WHERE id = :pid"), {"pid": UUID(plan_id)}
        )


def test_m11_3_worker_heartbeats_multi_instance_staleness_long_running_and_concurrency(
    m11_3_session_factory: sessionmaker[Session],
    m11_3_env: dict[str, object],
) -> None:
    client = m11_3_env["client"]
    settings = m11_3_env["settings"]
    admin_hdr = m11_3_env["admin_hdr"]
    hdr_a = m11_3_env["hdr_a"]
    wids = m11_3_env["created_worker_ids"]
    assert isinstance(client, TestClient) and isinstance(settings, Settings)
    assert isinstance(admin_hdr, dict) and isinstance(hdr_a, dict) and isinstance(wids, list)

    now = datetime.now(UTC)

    # 1. Multiple instances of the same worker_name coexist cleanly
    w1 = register_worker_heartbeat(
        m11_3_session_factory,
        worker_name="outbox-dispatcher",
        worker_type="OUTBOX",
        hostname="worker-node-1",
        pid=1001,
        now=now,
    )
    w2 = register_worker_heartbeat(
        m11_3_session_factory,
        worker_name="outbox-dispatcher",
        worker_type="OUTBOX",
        hostname="worker-node-2",
        pid=2002,
        now=now,
    )
    wids.extend([w1.id, w2.id])
    assert w1.id != w2.id

    # 2. Update w1 with successful cycle, and test long-running task on w2 (NOT dead!)
    update_worker_heartbeat(
        m11_3_session_factory,
        worker_id=w1.id,
        status="IDLE",
        last_successful_cycle_at=now,
        last_cycle_duration_ms=42,
        last_processed_count=7,
        reset_failures=True,
        now=now,
    )
    hb_long = update_worker_heartbeat(
        m11_3_session_factory,
        worker_id=w2.id,
        status="BUSY",
        current_task="large_tenant_reconciliation",
        current_task_started_at=now - timedelta(seconds=180),  # 3 min task, fresh heartbeat!
        now=now,
    )
    ev_long = evaluate_worker_health(hb_long, settings=settings, now=now)
    assert ev_long.liveness_status == "LONG_RUNNING"
    assert ev_long.execution_health == "HEALTHY"

    # 3. Stale worker detection (missing heartbeat > 60s)
    w_stale = register_worker_heartbeat(
        m11_3_session_factory,
        worker_name="subscription-sweeper",
        worker_type="SUBSCRIPTION_SWEEP",
        hostname="worker-node-3",
        pid=3003,
        now=now - timedelta(seconds=180),
    )
    wids.append(w_stale.id)
    ev_stale = evaluate_worker_health(w_stale, settings=settings, now=now)
    assert ev_stale.liveness_status == "STALE"
    assert ev_stale.execution_health == "UNHEALTHY"

    # 4. Worker restart (stop old instance, register new instance) & repeated failures -> DEGRADED
    stopped = mark_worker_stopped(m11_3_session_factory, worker_id=w_stale.id, now=now)
    assert evaluate_worker_health(stopped, settings=settings, now=now).liveness_status == "STOPPED"

    w_fail = register_worker_heartbeat(
        m11_3_session_factory,
        worker_name="coa-worker",
        worker_type="COA",
        hostname="worker-node-4",
        pid=4004,
        now=now,
    )
    wids.append(w_fail.id)
    for _ in range(3):
        hb_fail = update_worker_heartbeat(
            m11_3_session_factory,
            worker_id=w_fail.id,
            status="IDLE",
            error="Failed connecting to redis://:SECRET_PW@10.0.0.1:6379/0",
            now=now,
        )
    ev_fail = evaluate_worker_health(hb_fail, settings=settings, now=now)
    assert ev_fail.liveness_status == "ALIVE"
    assert ev_fail.execution_health == "DEGRADED"
    assert hb_fail.last_error is not None and "SECRET_PW" not in hb_fail.last_error

    # 5. Concurrent heartbeat updates on w1 (4 threads, zero deadlocks)
    barrier = threading.Barrier(4)

    def _concurrent_hb(idx: int) -> None:
        barrier.wait(timeout=10)
        update_worker_heartbeat(
            m11_3_session_factory,
            worker_id=w1.id,
            status="IDLE",
            last_processed_count=idx + 1,
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_concurrent_hb, range(4)))

    # 6. Platform-admin-only API enforcement for /ops/workers
    assert client.get("/api/v1/ops/workers").status_code == 401
    assert client.get("/api/v1/ops/workers", headers=hdr_a).status_code == 403
    assert client.get(f"/api/v1/ops/workers/{w1.id}", headers=hdr_a).status_code == 403

    w_list = client.get("/api/v1/ops/workers", headers=admin_hdr)
    assert w_list.status_code == 200
    found_ids = {row["id"] for row in w_list.json()}
    assert {str(w1.id), str(w2.id), str(w_stale.id), str(w_fail.id)}.issubset(found_ids)

    w_detail = client.get(f"/api/v1/ops/workers/{w2.id}", headers=admin_hdr)
    assert w_detail.status_code == 200
    assert w_detail.json()["liveness_status"] == "LONG_RUNNING"


def test_m11_3_tenant_queues_stuck_jobs_dead_letter_and_isolation(
    m11_3_session_factory: sessionmaker[Session],
    m11_3_env: dict[str, object],
) -> None:
    client = m11_3_env["client"]
    hdr_a = m11_3_env["hdr_a"]
    hdr_b = m11_3_env["hdr_b"]
    tenant_a_id = m11_3_env["tenant_a_id"]
    suffix = str(m11_3_env["suffix"])
    assert isinstance(client, TestClient) and isinstance(tenant_a_id, UUID)
    assert isinstance(hdr_a, dict) and isinstance(hdr_b, dict)

    # Create minimal customer, account, bandwidth profile, package & snapshot in Tenant A
    cust_id = client.post(
        "/api/v1/customers",
        headers=hdr_a,
        json={
            "customer_code": f"M113-{suffix}",
            "customer_type": "REGISTERED",
            "full_name": "Ops User",
        },
    ).json()["id"]
    acct_id = client.post(
        f"/api/v1/customers/{cust_id}/network-accounts",
        headers=hdr_a,
        json={"account_type": "HOTSPOT", "username": f"m113u_{suffix}"},
    ).json()["id"]
    bw_id = client.post(
        "/api/v1/bandwidth-profiles",
        headers=hdr_a,
        json={
            "name": "M11.3 5M",
            "code": f"m113-5m-{suffix}",
            "download_kbps": 5120,
            "upload_kbps": 2048,
        },
    ).json()["id"]
    pkg_id = client.post(
        "/api/v1/internet-packages",
        headers=hdr_a,
        json={
            "bandwidth_profile_id": bw_id,
            "name": "M11.3 Daily",
            "code": f"m113-day-{suffix}",
            "package_type": "TIME_BASED",
            "price": "100.00",
            "currency_code": "KES",
            "validity_minutes": 1440,
            "validity_start_policy": "PAYMENT_CONFIRMATION",
            "is_unlimited": False,
        },
    ).json()["id"]
    snap_id = client.post(f"/api/v1/internet-packages/{pkg_id}/snapshots", headers=hdr_a).json()[
        "id"
    ]

    old_time = datetime.now(UTC) - timedelta(minutes=15)
    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    with tenant_scoped_transaction(m11_3_session_factory, ctx_a) as session:
        sub = Subscription(
            tenant_id=tenant_a_id,
            customer_id=UUID(cust_id),
            network_account_id=UUID(acct_id),
            package_snapshot_id=UUID(snap_id),
            status="PENDING_ACTIVATION",
            validity_start_policy="PAYMENT_CONFIRMATION",
        )
        session.add(sub)
        session.flush()

        stuck_job = ProvisioningJob(
            tenant_id=tenant_a_id,
            subscription_id=sub.id,
            job_type="ACTIVATE_RADIUS",
            status="RUNNING",
            idempotency_key=f"stuck-{suffix}",
            attempts=1,
            max_attempts=5,
        )
        dl_job = ProvisioningJob(
            tenant_id=tenant_a_id,
            subscription_id=sub.id,
            job_type="DISCONNECT_SESSION",
            status="DEAD_LETTER",
            idempotency_key=f"dl-{suffix}",
            attempts=5,
            max_attempts=5,
            last_error="CoA timeout",
        )
        delayed_evt = OutboxEvent(
            tenant_id=tenant_a_id,
            event_type="payment.confirmed",
            aggregate_type="payment",
            aggregate_id=str(uuid4()),
            payload_json={},
            status="PENDING",
            attempts=2,
        )
        session.add_all([stuck_job, dl_job, delayed_evt])
        session.flush()
        stuck_job_id = stuck_job.id
        # Backdate stuck_job.updated_at and delayed_evt.created_at past thresholds
        session.execute(
            text("UPDATE public.provisioning_jobs SET updated_at = :ts WHERE id = :jid"),
            {"ts": old_time, "jid": stuck_job.id},
        )
        session.execute(
            text("UPDATE public.outbox_events SET created_at = :ts WHERE id = :eid"),
            {"ts": old_time, "eid": delayed_evt.id},
        )

    # Unauthenticated blocked
    assert client.get("/api/v1/ops/queues").status_code == 401
    assert client.get("/api/v1/ops/jobs/summary").status_code == 401
    assert client.get("/api/v1/ops/jobs/stuck").status_code == 401

    # Tenant A sees exact queue counts, summary, and stuck/dead-letter/delayed items
    q_a = client.get("/api/v1/ops/queues", headers=hdr_a)
    assert q_a.status_code == 200
    by_q = {q["queue_name"]: q for q in q_a.json()["queues"]}
    assert by_q["outbox_events"]["pending"] == 1
    assert by_q["outbox_events"]["oldest_pending_age_seconds"] >= 600
    assert by_q["radius_provisioning"]["processing"] == 1
    assert by_q["coa_disconnect"]["dead_letter"] == 1

    sum_a = client.get("/api/v1/ops/jobs/summary", headers=hdr_a).json()
    assert sum_a["total_jobs"] == 2
    assert sum_a["running"] == 1
    assert sum_a["stuck_running"] == 1
    assert sum_a["dead_letter"] == 1

    stuck_a = client.get("/api/v1/ops/jobs/stuck", headers=hdr_a).json()
    reasons = {i["reason"] for i in stuck_a["items"]}
    assert {"stuck_in_running", "dead_letter", "outbox_processing_delayed"}.issubset(reasons)

    # Verify read-only: stuck job was NOT automatically requeued!
    with tenant_scoped_transaction(m11_3_session_factory, ctx_a) as session:
        persisted = session.scalar(
            select(ProvisioningJob).where(ProvisioningJob.id == stuck_job_id)
        )
        assert persisted is not None and persisted.status == "RUNNING"

    # Tenant B sees ZERO of Tenant A's operational data (strict RLS isolation)
    assert client.get("/api/v1/ops/jobs/summary", headers=hdr_b).json()["total_jobs"] == 0
    assert client.get("/api/v1/ops/jobs/stuck", headers=hdr_b).json()["items"] == []
    q_b = {
        q["queue_name"]: q for q in client.get("/api/v1/ops/queues", headers=hdr_b).json()["queues"]
    }
    assert q_b["outbox_events"]["pending"] == 0
    assert q_b["coa_disconnect"]["dead_letter"] == 0


def test_m11_3_process_level_worker_lifecycle_all_8_scenarios(
    m11_3_session_factory: sessionmaker[Session],
    m11_3_env: dict[str, object],
) -> None:
    """Verify independent process-level heartbeats across all 8 lifecycle scenarios."""
    import time

    from app.modules.monitoring.worker_lifecycle import WorkerLifecycleManager
    from app.modules.monitoring.worker_service import get_worker

    settings = m11_3_env["settings"]
    wids = m11_3_env["created_worker_ids"]
    assert isinstance(settings, Settings) and isinstance(wids, list)

    fast_settings = settings.model_copy(update={"worker_heartbeat_stale_seconds": 1})

    # Scenario 1 & 6: Two instances of same worker_name register unique UUIDs independently
    mgr_1 = WorkerLifecycleManager(
        m11_3_session_factory,
        worker_name="outbox-dispatcher",
        worker_type="OUTBOX",
        heartbeat_interval_seconds=0.1,
        hostname="node-alpha",
        pid=5001,
    )
    mgr_2 = WorkerLifecycleManager(
        m11_3_session_factory,
        worker_name="outbox-dispatcher",
        worker_type="OUTBOX",
        heartbeat_interval_seconds=0.1,
        hostname="node-beta",
        pid=5002,
    )
    id_1 = mgr_1.start()
    id_2 = mgr_2.start()
    wids.extend([id_1, id_2])
    assert id_1 != id_2

    try:
        # Scenario 2: Idle worker periodically refreshes its heartbeat independently
        hb_before = get_worker(m11_3_session_factory, settings=fast_settings, worker_id=id_1)
        assert hb_before.heartbeat.status == "IDLE"
        assert hb_before.liveness_status == "ALIVE"
        time.sleep(0.28)
        hb_after_idle = get_worker(m11_3_session_factory, settings=fast_settings, worker_id=id_1)
        assert hb_after_idle.heartbeat.last_heartbeat_at > hb_before.heartbeat.last_heartbeat_at
        assert hb_after_idle.liveness_status == "ALIVE"

        # Scenario 3 & 8: Long-running task (> stale_seconds=1s) keeps refreshing heartbeat
        # and is classified LONG_RUNNING + HEALTHY (NOT STALE/dead)!
        observed_during_task: list[tuple[str, str]] = []

        def _long_running_work() -> int:
            time.sleep(1.25)
            snap = get_worker(m11_3_session_factory, settings=fast_settings, worker_id=id_1)
            observed_during_task.append((snap.liveness_status, snap.execution_health))
            return 4

        result = mgr_1.run_task(
            "long_sync_job", _long_running_work, processed_count_extractor=lambda n: n
        )
        assert result == 4
        assert observed_during_task == [("LONG_RUNNING", "HEALTHY")]

        after_task = get_worker(m11_3_session_factory, settings=fast_settings, worker_id=id_1)
        assert after_task.heartbeat.status == "IDLE"
        assert after_task.heartbeat.last_processed_count == 4
        assert after_task.liveness_status == "ALIVE"
        assert after_task.execution_health == "HEALTHY"

        # Scenario 7: Task failure does NOT mark worker process STOPPED (remains ALIVE)
        with pytest.raises(RuntimeError, match="transient task failure"):
            mgr_1.run_task(
                "failing_job", lambda: (_ for _ in ()).throw(RuntimeError("transient task failure"))
            )
        after_fail = get_worker(m11_3_session_factory, settings=fast_settings, worker_id=id_1)
        assert after_fail.heartbeat.status == "DEGRADED"
        assert after_fail.heartbeat.status != "STOPPED"
        assert after_fail.liveness_status == "ALIVE"
        assert after_fail.execution_health == "DEGRADED"
        assert after_fail.heartbeat.consecutive_failures == 1

        # Scenario 4: Graceful shutdown records STOPPED state
        mgr_1.stop()
        stopped_ev = get_worker(m11_3_session_factory, settings=fast_settings, worker_id=id_1)
        assert stopped_ev.heartbeat.status == "STOPPED"
        assert stopped_ev.liveness_status == "STOPPED"

        # Scenario 5: Unexpected crash (no stop call) -> eventually becomes STALE / UNHEALTHY
        mgr_2.simulate_crash()
        crashed_ev = get_worker(
            m11_3_session_factory,
            settings=fast_settings,
            worker_id=id_2,
            now=datetime.now(UTC) + timedelta(seconds=5),
        )
        assert crashed_ev.heartbeat.status == "IDLE"
        assert crashed_ev.liveness_status == "STALE"
        assert crashed_ev.execution_health == "UNHEALTHY"
    finally:
        mgr_1.simulate_crash()
        mgr_2.simulate_crash()


def test_m11_3_celery_app_lifecycle_hooks_db_resilience_and_multi_process(
    m11_3_session_factory: sessionmaker[Session],
    m11_3_env: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Celery startup hooks, idempotent registration, DB resilience, and multi-process."""
    import json
    import os
    import subprocess
    import sys
    import time

    from celery import signals  # type: ignore[import-untyped]

    import app.modules.monitoring.worker_lifecycle as wl_mod
    import workers.celery_app as celery_module
    from app.modules.monitoring.worker_lifecycle import (
        attach_celery_lifecycle_hooks,
        detach_celery_lifecycle_hooks,
    )
    from app.modules.monitoring.worker_service import get_worker

    settings = m11_3_env["settings"]
    wids = m11_3_env["created_worker_ids"]
    assert isinstance(settings, Settings) and isinstance(wids, list)

    # 1 & 2. Celery app initializes and registers lifecycle hooks once per worker process
    uid = celery_module.LIFECYCLE_DISPATCH_UID
    ready_count_before = len(signals.worker_ready.receivers)
    shutdown_count_before = len(signals.worker_shutdown.receivers)
    assert ready_count_before >= 1
    assert shutdown_count_before >= 1

    # Re-attaching with the same dispatch_uid in the same process is idempotent (no duplicate hooks)
    duplicate_mgr = attach_celery_lifecycle_hooks(
        m11_3_session_factory,
        worker_name=celery_module.DEFAULT_WORKER_NAME,
        worker_type=celery_module.DEFAULT_WORKER_TYPE,
        dispatch_uid=uid,
    )
    assert duplicate_mgr is celery_module.worker_lifecycle_manager
    assert len(signals.worker_ready.receivers) == ready_count_before
    assert len(signals.worker_shutdown.receivers) == shutdown_count_before

    # 3 & 4. worker_ready starts the manager; worker_shutdown stops it and records STOPPED
    try:
        signals.worker_ready.send(sender="test-celery-worker")
        assert celery_module.worker_lifecycle_manager.is_running is True
        celery_wid = celery_module.worker_lifecycle_manager.worker_id
        wids.append(celery_wid)

        ev_ready = get_worker(m11_3_session_factory, settings=settings, worker_id=celery_wid)
        assert ev_ready.heartbeat.status == "IDLE"
        assert ev_ready.heartbeat.pid == os.getpid()
        assert ev_ready.liveness_status == "ALIVE"

        signals.worker_shutdown.send(sender="test-celery-worker")
        assert celery_module.worker_lifecycle_manager.is_running is False
        ev_stopped = get_worker(m11_3_session_factory, settings=settings, worker_id=celery_wid)
        assert ev_stopped.heartbeat.status == "STOPPED"
        assert ev_stopped.liveness_status == "STOPPED"
    finally:
        celery_module.worker_lifecycle_manager.simulate_crash()

    # 5. Transient DB failures during periodic heartbeat ticks must NOT permanently kill the thread
    resilience_uid = f"wiflow.test.resilience.{uuid4().hex[:8]}"
    resilience_mgr = attach_celery_lifecycle_hooks(
        m11_3_session_factory,
        worker_name="resilience-worker",
        worker_type="GENERAL",
        heartbeat_interval_seconds=0.06,
        dispatch_uid=resilience_uid,
    )
    real_refresh = wl_mod.refresh_worker_heartbeat_tick
    failure_budget = {"remaining": 3, "errors_seen": 0, "successes_after": 0}

    def _flaky_refresh(
        sf: sessionmaker[Session],
        *,
        worker_id: UUID,
        now: datetime | None = None,
    ) -> object:
        if worker_id == resilience_mgr.worker_id and failure_budget["remaining"] > 0:
            failure_budget["remaining"] -= 1
            failure_budget["errors_seen"] += 1
            raise RuntimeError("Simulated transient PostgreSQL outage")
        res = real_refresh(sf, worker_id=worker_id, now=now)
        if worker_id == resilience_mgr.worker_id:
            failure_budget["successes_after"] += 1
        return res

    try:
        monkeypatch.setattr(wl_mod, "refresh_worker_heartbeat_tick", _flaky_refresh)
        resilience_wid = resilience_mgr.start()
        wids.append(resilience_wid)
        initial_hb = get_worker(
            m11_3_session_factory, settings=settings, worker_id=resilience_wid
        ).heartbeat.last_heartbeat_at

        # Wait long enough for 3 failed ticks + subsequent recovery ticks
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and failure_budget["successes_after"] < 2:
            time.sleep(0.05)

        assert failure_budget["errors_seen"] == 3
        assert failure_budget["successes_after"] >= 2
        assert resilience_mgr.is_running is True

        recovered_hb = get_worker(
            m11_3_session_factory, settings=settings, worker_id=resilience_wid
        ).heartbeat.last_heartbeat_at
        assert recovered_hb > initial_hb

        resilience_mgr.stop()
        assert resilience_mgr.is_running is False
    finally:
        detach_celery_lifecycle_hooks(resilience_uid)

    # 6. Separate OS worker processes receive independent heartbeat managers, PIDs, and UUIDs
    child_script = (
        "import json, os; "
        "from celery import signals; "
        "import workers.celery_app as ca; "
        "signals.worker_ready.send(sender='child-worker'); "
        "wid = str(ca.worker_lifecycle_manager.worker_id); "
        "running = ca.worker_lifecycle_manager.is_running; "
        "signals.worker_shutdown.send(sender='child-worker'); "
        "stopped = not ca.worker_lifecycle_manager.is_running; "
        "print(json.dumps({'pid': os.getpid(), 'worker_id': wid, "
        "'running': running, 'stopped': stopped}))"
    )
    env = os.environ.copy()
    env["WIFLOW_WORKER_HEARTBEAT_INTERVAL_SECONDS"] = "0.2"
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    proc_1 = subprocess.run(
        [sys.executable, "-c", child_script],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    proc_2 = subprocess.run(
        [sys.executable, "-c", child_script],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    out_1 = json.loads(proc_1.stdout.strip().splitlines()[-1])
    out_2 = json.loads(proc_2.stdout.strip().splitlines()[-1])

    wid_1 = UUID(out_1["worker_id"])
    wid_2 = UUID(out_2["worker_id"])
    wids.extend([wid_1, wid_2])

    assert out_1["running"] is True and out_1["stopped"] is True
    assert out_2["running"] is True and out_2["stopped"] is True
    assert out_1["pid"] != out_2["pid"]
    assert wid_1 != wid_2

    ev_1 = get_worker(m11_3_session_factory, settings=settings, worker_id=wid_1)
    ev_2 = get_worker(m11_3_session_factory, settings=settings, worker_id=wid_2)
    assert ev_1.heartbeat.status == "STOPPED"
    assert ev_2.heartbeat.status == "STOPPED"
    assert ev_1.heartbeat.pid == out_1["pid"]
    assert ev_2.heartbeat.pid == out_2["pid"]
