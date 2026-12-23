"""Milestone 11.6.5 tests: recovery APIs, RBAC separation & on-demand Celery task."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

import workers.celery_app as celery_mod
from app.api.v1.auth import get_login_throttler
from app.api.v1.routers import get_router_adapter
from app.api.v1.subscriptions import get_coa_adapter
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.integrations.radius.coa import CoaDisconnectRequest, CoaDisconnectResult
from app.integrations.routers.base import RouterConnectionConfig, RouterHealthResult
from app.main import create_app
from app.modules.customers.models import Customer, NetworkAccount
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import Role, TenantMembership, User, UserRole
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.packages.models import BandwidthProfile, InternetPackage, PackageSnapshot
from app.modules.payments.models import OutboxEvent
from app.modules.subscriptions.models import ProvisioningJob, Subscription
from app.modules.tenants.models import Tenant


class _StubCoaAdapter:
    def send_disconnect(self, request: CoaDisconnectRequest) -> CoaDisconnectResult:
        return CoaDisconnectResult(outcome="ACKED", latency_ms=10, error_code=None)


class _StubRouterAdapter:
    def check_health(self, config: RouterConnectionConfig) -> RouterHealthResult:
        return RouterHealthResult(
            reachable=True,
            status="ONLINE",
            latency_ms=15,
            cpu_load_pct=20,
            memory_used_pct=30,
            uptime_seconds=3600,
            reported_identity=config.expected_identity or "stub",
            reported_version="7.15",
            identity_verified=True,
            error_message=None,
        )


@pytest.fixture(scope="module")
def m11_6_5_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=6, max_overflow=6)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.6.5 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_6_5_session_factory(m11_6_5_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_6_5_engine)


def _login_headers(
    client: TestClient, email: str, password: str, tenant_id: UUID | None
) -> dict[str, str]:
    res = client.post("/api/v1/auth/token", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    token = res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    if tenant_id is not None:
        headers["X-Tenant-ID"] = str(tenant_id)
    return headers


def _seed_user_with_role(
    session_factory: sessionmaker[Session],
    *,
    email: str,
    password: str,
    tenant_id: UUID | None,
    role_code: str | None,
    is_platform_admin: bool = False,
) -> UUID:
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        user = User(
            email=email,
            password_hash=hash_password(password),
            full_name=email.split("@")[0],
            is_active=True,
            email_verified_at=datetime.now(UTC),
            is_platform_admin=is_platform_admin,
        )
        session.add(user)
        session.flush()
        if tenant_id is not None and role_code is not None:
            role = session.scalar(
                select(Role).where(Role.tenant_id.is_(None), Role.code == role_code)
            )
            assert role is not None
            membership = TenantMembership(
                tenant_id=tenant_id,
                user_id=user.id,
                status="ACTIVE",
            )
            session.add(membership)
            session.flush()
            session.add(
                UserRole(
                    tenant_id=tenant_id,
                    membership_id=membership.id,
                    role_id=role.id,
                )
            )
            session.flush()
        return user.id


def test_m11_6_5_api_rbac_separation_platform_admin_and_cross_tenant_isolation(
    m11_6_5_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M11.6.5 Recovery API",
        app_env="test",
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        login_max_attempts_per_window=100,
        cookie_secure=False,
        auth_expose_dev_tokens=True,
    )
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db_session_factory] = lambda: m11_6_5_session_factory
    app.dependency_overrides[get_login_throttler] = lambda: LoginThrottler(settings)
    app.dependency_overrides[get_coa_adapter] = lambda: _StubCoaAdapter()
    app.dependency_overrides[get_router_adapter] = lambda: _StubRouterAdapter()
    client = TestClient(app)

    suffix = uuid4().hex[:8]
    pw = "StrongPass!12345"

    with m11_6_5_session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        ta = Tenant(name=f"m1165-a-{suffix}", slug=f"m1165-a-{suffix}", status="ACTIVE")
        tb = Tenant(name=f"m1165-b-{suffix}", slug=f"m1165-b-{suffix}", status="ACTIVE")
        session.add_all([ta, tb])
        session.flush()
        ta_id, tb_id = ta.id, tb.id

    _seed_user_with_role(
        m11_6_5_session_factory,
        email=f"owner-a-{suffix}@example.com",
        password=pw,
        tenant_id=ta_id,
        role_code="isp_owner",
    )
    _seed_user_with_role(
        m11_6_5_session_factory,
        email=f"admin-a-{suffix}@example.com",
        password=pw,
        tenant_id=ta_id,
        role_code="isp_admin",
    )
    _seed_user_with_role(
        m11_6_5_session_factory,
        email=f"netadmin-a-{suffix}@example.com",
        password=pw,
        tenant_id=ta_id,
        role_code="network_admin",
    )
    _seed_user_with_role(
        m11_6_5_session_factory,
        email=f"owner-b-{suffix}@example.com",
        password=pw,
        tenant_id=tb_id,
        role_code="isp_owner",
    )
    _seed_user_with_role(
        m11_6_5_session_factory,
        email=f"platform-{suffix}@example.com",
        password=pw,
        tenant_id=None,
        role_code=None,
        is_platform_admin=True,
    )

    # Seed subscription + due FAILED job + DEAD_LETTER job + NETWORK_BLOCKED job + FAILED outbox
    ctx_a = VerifiedTenantContext(tenant_id=ta_id, user_id=UUID(int=0), membership_id=UUID(int=0))
    with tenant_scoped_transaction(m11_6_5_session_factory, ctx_a) as session:
        cust = Customer(tenant_id=ta_id, full_name=f"Cust {suffix}", status="ACTIVE")
        session.add(cust)
        session.flush()
        acct = NetworkAccount(
            tenant_id=ta_id,
            customer_id=cust.id,
            username=f"u_{suffix}",
            account_type="HOTSPOT",
            status="ACTIVE",
        )
        session.add(acct)
        session.flush()
        bp = BandwidthProfile(
            tenant_id=ta_id,
            name=f"BP {suffix}",
            code=f"BP-{suffix}",
            upload_kbps=5000,
            download_kbps=10000,
        )
        session.add(bp)
        session.flush()
        pkg = InternetPackage(
            tenant_id=ta_id,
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
            tenant_id=ta_id,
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
            tenant_id=ta_id,
            customer_id=cust.id,
            network_account_id=acct.id,
            package_snapshot_id=snap.id,
            status="PENDING_ACTIVATION",
            validity_start_policy="PAYMENT_CONFIRMATION",
        )
        session.add(sub)
        session.flush()

        now = datetime.now(UTC)
        due_job = ProvisioningJob(
            tenant_id=ta_id,
            subscription_id=sub.id,
            job_type="ACTIVATE_RADIUS",
            status="FAILED",
            idempotency_key=f"api-due-{suffix}",
            attempts=1,
            max_attempts=5,
            next_retry_at=now - timedelta(seconds=10),
        )
        dl_job = ProvisioningJob(
            tenant_id=ta_id,
            subscription_id=sub.id,
            job_type="ACTIVATE_RADIUS",
            status="DEAD_LETTER",
            idempotency_key=f"api-dl-{suffix}",
            attempts=3,
            max_attempts=3,
        )
        dl_job_platform = ProvisioningJob(
            tenant_id=ta_id,
            subscription_id=sub.id,
            job_type="ACTIVATE_RADIUS",
            status="DEAD_LETTER",
            idempotency_key=f"api-dl-plat-{suffix}",
            attempts=3,
            max_attempts=3,
        )
        nb_job = ProvisioningJob(
            tenant_id=ta_id,
            subscription_id=sub.id,
            job_type="DISCONNECT_SESSION",
            status="DEAD_LETTER",
            idempotency_key=f"api-nb-{suffix}",
            attempts=1,
            max_attempts=5,
            result_json={"outcome": "NETWORK_BLOCKED"},
        )
        failed_outbox = OutboxEvent(
            tenant_id=ta_id,
            event_type="payment.confirmed",
            aggregate_type="payment",
            aggregate_id=f"pay-{suffix}",
            payload_json={},
            status="FAILED",
        )
        session.add_all([due_job, dl_job, dl_job_platform, nb_job, failed_outbox])
        session.flush()
        dl_job_id = dl_job.id
        dl_job_plat_id = dl_job_platform.id
        nb_job_id = nb_job.id
        failed_outbox_id = failed_outbox.id

    hdr_owner_a = _login_headers(client, f"owner-a-{suffix}@example.com", pw, ta_id)
    hdr_admin_a = _login_headers(client, f"admin-a-{suffix}@example.com", pw, ta_id)
    hdr_netadmin_a = _login_headers(client, f"netadmin-a-{suffix}@example.com", pw, ta_id)
    hdr_owner_b = _login_headers(client, f"owner-b-{suffix}@example.com", pw, tb_id)
    hdr_platform = _login_headers(client, f"platform-{suffix}@example.com", pw, None)

    # 1. network_admin denied on ops.read, ops.recover, ops.recover.approve (403)
    assert client.get("/api/v1/ops/recovery/summary", headers=hdr_netadmin_a).status_code == 403
    assert client.post("/api/v1/ops/recovery/sweep", headers=hdr_netadmin_a).status_code == 403
    assert (
        client.post(
            f"/api/v1/ops/recovery/provisioning-jobs/{dl_job_id}/replay",
            json={"reason": "Should be forbidden"},
            headers=hdr_netadmin_a,
        ).status_code
        == 403
    )

    # 2. isp_admin has ops.read + ops.recover, but NOT ops.recover.approve!
    assert client.get("/api/v1/ops/recovery/summary", headers=hdr_admin_a).status_code == 200
    sweep_res = client.post(
        "/api/v1/ops/recovery/sweep", json={"max_operations": 10}, headers=hdr_admin_a
    )
    assert sweep_res.status_code == 200
    assert sweep_res.json()["execution"]["succeeded"] == 1
    assert (
        client.post(
            f"/api/v1/ops/recovery/provisioning-jobs/{dl_job_id}/replay",
            json={"reason": "Admin lacks approve perm"},
            headers=hdr_admin_a,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/ops/recovery/outbox-events/{failed_outbox_id}/replay",
            json={"reason": "Admin lacks approve perm"},
            headers=hdr_admin_a,
        ).status_code
        == 403
    )

    # 3. isp_owner has ops.recover.approve: NETWORK_BLOCKED -> 409, eligible replays -> 200
    nb_res = client.post(
        f"/api/v1/ops/recovery/provisioning-jobs/{nb_job_id}/replay",
        json={"reason": "Forbidden network blocked"},
        headers=hdr_owner_a,
    )
    assert nb_res.status_code == 409
    assert nb_res.json()["detail"]["code"] == "recovery_policy_rejected"

    dl_res = client.post(
        f"/api/v1/ops/recovery/provisioning-jobs/{dl_job_id}/replay",
        json={"reason": "Owner approved replay"},
        headers=hdr_owner_a,
    )
    assert dl_res.status_code == 200
    assert dl_res.json()["status"] == "SUCCEEDED"
    op_a_id = dl_res.json()["id"]

    outbox_res = client.post(
        f"/api/v1/ops/recovery/outbox-events/{failed_outbox_id}/replay",
        json={"reason": "Owner approved outbox replay"},
        headers=hdr_owner_a,
    )
    assert outbox_res.status_code == 200
    assert outbox_res.json()["status"] == "SUCCEEDED"

    # 4. Tenant B isolation + tenant user denied on platform endpoints (403)
    assert (
        client.get(
            f"/api/v1/ops/recovery/operations/{op_a_id}", headers=hdr_owner_b
        ).status_code
        == 404
    )
    assert client.get("/api/v1/ops/recovery/operations", headers=hdr_owner_b).json() == []
    assert (
        client.get(
            f"/api/v1/ops/platform/recovery/tenants/{ta_id}/operations",
            headers=hdr_owner_a,
        ).status_code
        == 403
    )

    # 5. Platform admin endpoints work with trigger_source=PLATFORM_API & actor_type=PLATFORM_ADMIN
    plat_ops = client.get(
        f"/api/v1/ops/platform/recovery/tenants/{ta_id}/operations",
        headers=hdr_platform,
    )
    assert plat_ops.status_code == 200
    assert len(plat_ops.json()) >= 3

    plat_replay = client.post(
        f"/api/v1/ops/platform/recovery/tenants/{ta_id}/provisioning-jobs/{dl_job_plat_id}/replay",
        json={"reason": "Platform admin approved replay"},
        headers=hdr_platform,
    )
    assert plat_replay.status_code == 200
    assert plat_replay.json()["trigger_source"] == "PLATFORM_API"
    assert plat_replay.json()["status"] == "SUCCEEDED"

    plat_events = client.get(
        f"/api/v1/ops/platform/recovery/tenants/{ta_id}/events",
        params={"operation_id": plat_replay.json()["id"]},
        headers=hdr_platform,
    )
    assert plat_events.status_code == 200
    replay_evts = plat_events.json()
    assert len(replay_evts) >= 4
    assert all(e["actor_type"] == "PLATFORM_ADMIN" for e in replay_evts)

    # Platform-triggered sweep must also attribute all recovery events to PLATFORM_ADMIN.
    with tenant_scoped_transaction(m11_6_5_session_factory, ctx_a) as session:
        plat_due_job = ProvisioningJob(
            tenant_id=ta_id,
            subscription_id=sub.id,
            job_type="ACTIVATE_RADIUS",
            status="FAILED",
            idempotency_key=f"api-plat-sweep-{suffix}",
            attempts=1,
            max_attempts=5,
            next_retry_at=datetime.now(UTC) - timedelta(seconds=10),
        )
        session.add(plat_due_job)
        session.flush()
        plat_due_job_id = plat_due_job.id

    plat_sweep = client.post(
        f"/api/v1/ops/platform/recovery/tenants/{ta_id}/sweep",
        json={"max_operations": 5},
        headers=hdr_platform,
    )
    assert plat_sweep.status_code == 200
    assert plat_sweep.json()["execution"]["succeeded"] == 1
    all_plat_evts = client.get(
        f"/api/v1/ops/platform/recovery/tenants/{ta_id}/events",
        headers=hdr_platform,
    ).json()
    sweep_job_evts = [
        e for e in all_plat_evts if e["target_resource_id"] == str(plat_due_job_id)
    ]
    assert len(sweep_job_evts) >= 4
    assert all(e["actor_type"] == "PLATFORM_ADMIN" for e in sweep_job_evts)


def test_m11_6_5_on_demand_celery_task_registered_without_beat_schedule(
    m11_6_5_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Task is registered on celery_app, and NO Beat schedule entry exists for recovery.
    assert "workers.celery_app.recover_tenant_task" in celery_mod.celery_app.tasks
    beat_tasks = {
        entry["task"] for entry in celery_mod.celery_app.conf.beat_schedule.values()
    }
    assert "workers.celery_app.recover_tenant_task" not in beat_tasks

    # 2. Executing recover_tenant_task runs a bounded tenant-scoped recovery sweep.
    suffix = uuid4().hex[:8]
    with m11_6_5_session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        t = Tenant(name=f"m1165-cel-{suffix}", slug=f"m1165-cel-{suffix}", status="ACTIVE")
        session.add(t)
        session.flush()
        tid = t.id

    monkeypatch.setattr(celery_mod, "_worker_session_factory", m11_6_5_session_factory)
    monkeypatch.setattr(celery_mod, "_get_worker_coa_adapter", lambda: _StubCoaAdapter())
    monkeypatch.setattr(celery_mod, "_get_worker_router_adapter", lambda: _StubRouterAdapter())

    res: dict[str, Any] = celery_mod.recover_tenant_task(str(tid), max_operations=5)
    assert res["tenant_id"] == str(tid)
    assert res["execution"]["executed"] == 0
    assert res["detection"]["circuit_open"] is False
