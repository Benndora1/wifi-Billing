import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

import workers.celery_app as celery_mod
from app.api.v1.auth import get_login_throttler
from app.api.v1.routers import get_router_adapter
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.integrations.routers.base import RouterConnectionConfig, RouterHealthResult
from app.main import create_app
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.monitoring.network_monitoring_service import poll_tenant_routers_health
from app.modules.network.models import (
    NetworkSession,
    NetworkSite,
    Router,
    RouterHealthMetric,
)
from app.modules.radius.models import RadiusNas
from app.modules.subscriptions.models import (
    AccountingAnomaly,
    AccountingEventReceipt,
    DisconnectAttempt,
    Subscription,
)


class _StubRouterAdapter:
    """Deterministic in-memory RouterAdapter for bounded polling & overlap tests."""

    def __init__(
        self,
        *,
        slow_host: str | None = None,
        delay_seconds: float = 0.0,
        fail_host: str | None = None,
        entered_event: threading.Event | None = None,
    ) -> None:
        self.slow_host = slow_host
        self.delay_seconds = delay_seconds
        self.fail_host = fail_host
        self.entered_event = entered_event
        self.seen_hosts: list[str] = []
        self._lock = threading.Lock()

    def check_health(self, config: RouterConnectionConfig) -> RouterHealthResult:
        with self._lock:
            self.seen_hosts.append(config.host)
        if self.slow_host and config.host == self.slow_host:
            if self.entered_event is not None:
                self.entered_event.set()
            time.sleep(self.delay_seconds)
        if self.fail_host and config.host == self.fail_host:
            raise RuntimeError(
                f"Failed connecting to https://admin:TOP_SECRET_PW@{config.host}:8729/rest"
            )
        return RouterHealthResult(
            reachable=True,
            status="ONLINE",
            latency_ms=28,
            cpu_load_pct=22,
            memory_used_pct=41,
            uptime_seconds=86400,
            reported_identity=config.expected_identity or "mt-stub",
            reported_version="7.16.1",
            identity_verified=True,
        )


@pytest.fixture(scope="module")
def m11_5_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=6, max_overflow=6)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.5 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_5_session_factory(m11_5_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_5_engine)


@pytest.fixture()
def m11_5_env(
    m11_5_session_factory: sessionmaker[Session],
) -> Iterator[dict[str, object]]:
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M11.5 Network Monitoring API",
        app_env="test",
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        login_max_attempts_per_window=100,
        router_health_stale_seconds=300,
        router_cpu_warning_pct=85,
        router_memory_warning_pct=85,
        router_latency_warning_ms=500,
        network_session_interim_stale_seconds=600,
        coa_metrics_window_hours=24,
        cookie_secure=False,
        auth_expose_dev_tokens=True,
    )
    stub_adapter = _StubRouterAdapter()
    app = create_app(settings)
    throttler = LoginThrottler(settings)
    app.dependency_overrides[get_db_session_factory] = lambda: m11_5_session_factory
    app.dependency_overrides[get_login_throttler] = lambda: throttler
    app.dependency_overrides[get_router_adapter] = lambda: stub_adapter
    client = TestClient(app)

    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m115-admin-{suffix}@example.com"
    owner_a_email = f"m115-owner-a-{suffix}@example.com"
    owner_b_email = f"m115-owner-b-{suffix}@example.com"
    plan_code = f"m115-plan-{suffix}"

    with m11_5_session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M11.5 Admin",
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
            "name": "M11.5 Plan",
            "monthly_price": "5000.00",
            "currency_code": "KES",
        },
    ).json()["id"]

    t_a = client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": "M11.5 ISP A",
            "slug": f"m115-a-{suffix}",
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
            "name": "M11.5 ISP B",
            "slug": f"m115-b-{suffix}",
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

    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    ctx_b = VerifiedTenantContext(
        tenant_id=tenant_b_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )

    yield {
        "app": app,
        "client": client,
        "settings": settings,
        "stub_adapter": stub_adapter,
        "hdr_a": hdr_a,
        "hdr_b": hdr_b,
        "tenant_a_id": tenant_a_id,
        "tenant_b_id": tenant_b_id,
        "ctx_a": ctx_a,
        "ctx_b": ctx_b,
        "suffix": suffix,
        "password": password,
    }

    admin_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M11.5 test cleanup")
    with platform_admin_transaction(
        m11_5_session_factory, admin_ctx, record_audit=False
    ) as session:
        tids = [tenant_a_id, tenant_b_id]
        for stmt in [
            "DELETE FROM public.disconnect_attempts WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.accounting_anomalies WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.accounting_event_receipts WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.subscriptions WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.package_snapshots WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.internet_packages WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.bandwidth_profiles WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.network_sessions WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.router_health_metrics WHERE tenant_id = ANY(:tids)",
            "DELETE FROM radius.nas WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.router_credentials WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.routers WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.network_sites WHERE tenant_id = ANY(:tids)",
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


def test_m11_5_fleet_summary_diagnostics_reboot_radius_and_security(
    m11_5_session_factory: sessionmaker[Session],
    m11_5_env: dict[str, object],
) -> None:
    """Verify fleet summary, pagination, diagnostics, reboot detection, RADIUS/CoA & RLS."""
    client = m11_5_env["client"]
    hdr_a = m11_5_env["hdr_a"]
    hdr_b = m11_5_env["hdr_b"]
    tenant_a_id = m11_5_env["tenant_a_id"]
    ctx_a = m11_5_env["ctx_a"]
    suffix = str(m11_5_env["suffix"])
    assert isinstance(client, TestClient) and isinstance(hdr_a, dict) and isinstance(hdr_b, dict)
    assert isinstance(tenant_a_id, UUID) and isinstance(ctx_a, VerifiedTenantContext)

    # Seed customer/account/package/snapshot/subscription for DisconnectAttempt FK
    cust_id = UUID(
        client.post(
            "/api/v1/customers",
            headers=hdr_a,
            json={
                "customer_code": f"M115-{suffix}",
                "customer_type": "REGISTERED",
                "full_name": "NetOps User",
            },
        ).json()["id"]
    )
    acct_id = UUID(
        client.post(
            f"/api/v1/customers/{cust_id}/network-accounts",
            headers=hdr_a,
            json={"account_type": "HOTSPOT", "username": f"m115u_{suffix}"},
        ).json()["id"]
    )
    bw_id = client.post(
        "/api/v1/bandwidth-profiles",
        headers=hdr_a,
        json={
            "name": "M11.5 10M",
            "code": f"m115-10m-{suffix}",
            "download_kbps": 10240,
            "upload_kbps": 5120,
        },
    ).json()["id"]
    pkg_id = client.post(
        "/api/v1/internet-packages",
        headers=hdr_a,
        json={
            "bandwidth_profile_id": bw_id,
            "name": "M11.5 Daily",
            "code": f"m115-day-{suffix}",
            "package_type": "TIME_BASED",
            "price": "100.00",
            "currency_code": "KES",
            "validity_minutes": 1440,
            "validity_start_policy": "PAYMENT_CONFIRMATION",
            "is_unlimited": False,
        },
    ).json()["id"]
    snap_id = UUID(
        client.post(f"/api/v1/internet-packages/{pkg_id}/snapshots", headers=hdr_a).json()["id"]
    )

    with tenant_scoped_transaction(m11_5_session_factory, ctx_a) as session:
        site_1 = NetworkSite(
            tenant_id=tenant_a_id,
            name="POP Nairobi West",
            code=f"pop-nw-{suffix}",
            status="ACTIVE",
        )
        session.add(site_1)
        session.flush()
        site_1_id = site_1.id

    # Register 3 routers via real API (AES-256-GCM encrypted credentials)
    api_secret = "ULTRA_SECRET_ROUTER_PW_999"
    rad_secret = "ULTRA_SECRET_RADIUS_KEY_888"

    def _reg_router(name: str, nas_id: str, ip: str, site: UUID | None) -> UUID:
        res = client.post(
            "/api/v1/routers",
            headers=hdr_a,
            json={
                "name": name,
                "vendor": "MIKROTIK",
                "site_id": str(site) if site else None,
                "management_host": ip,
                "management_port": 8729,
                "use_tls": True,
                "nas_identifier": nas_id,
                "nas_ip_address": ip,
                "coa_port": 3799,
                "api_username": "wiflow_ro",
                "api_password": api_secret,
                "radius_shared_secret": rad_secret,
            },
        )
        assert res.status_code == 201
        return UUID(res.json()["id"])

    r_ok_id = _reg_router("Core-A", f"nas-ok-{suffix}", "10.10.0.1", site_1_id)
    r_warn_id = _reg_router("Edge-B", f"nas-warn-{suffix}", "10.10.0.2", site_1_id)
    r_off_id = _reg_router("Relay-C", f"nas-off-{suffix}", "10.10.0.3", None)
    r_maint_id = _reg_router("Spare-D", f"nas-maint-{suffix}", "10.10.0.4", None)

    now = datetime.now(UTC)
    with tenant_scoped_transaction(m11_5_session_factory, ctx_a) as session:
        sub = Subscription(
            tenant_id=tenant_a_id,
            customer_id=cust_id,
            network_account_id=acct_id,
            package_snapshot_id=snap_id,
            status="ACTIVE",
            validity_start_policy="PAYMENT_CONFIRMATION",
        )
        session.add(sub)
        session.flush()

        # Sync radius.nas ONLY for r_ok and r_warn (leave r_off unsynced)
        session.add_all(
            [
                RadiusNas(
                    nasname="10.10.0.1",
                    shortname=f"nas-ok-{suffix}",
                    type="other",
                    secret=rad_secret,
                    tenant_id=tenant_a_id,
                    router_id=r_ok_id,
                ),
                RadiusNas(
                    nasname="10.10.0.2",
                    shortname=f"nas-warn-{suffix}",
                    type="other",
                    secret=rad_secret,
                    tenant_id=tenant_a_id,
                    router_id=r_warn_id,
                ),
            ]
        )

        # Update router states
        for rid, st, lhc, err in [
            (r_ok_id, "ONLINE", now - timedelta(seconds=30), None),
            (r_warn_id, "ONLINE", now - timedelta(seconds=20), None),
            (
                r_off_id,
                "OFFLINE",
                now - timedelta(minutes=15),
                f"Failed connecting to https://wiflow_ro:{api_secret}@10.10.0.3:8729/rest",
            ),
            (r_maint_id, "MAINTENANCE", None, None),
        ]:
            row = session.scalar(select(Router).where(Router.id == rid))
            assert row is not None
            row.status = st
            row.last_health_check_at = lhc
            row.last_health_error = err

        # Metrics:
        # - r_ok: 2 consecutive ONLINE checks with increasing uptime (NO reboot!)
        # - r_warn: 2 consecutive ONLINE checks with uptime DROP (50000 -> 120) + pressure
        # - r_off: 2 consecutive OFFLINE checks (consecutive_failures == 2, NO false reboot!)
        session.add_all(
            [
                RouterHealthMetric(
                    tenant_id=tenant_a_id,
                    router_id=r_ok_id,
                    status="ONLINE",
                    latency_ms=15,
                    cpu_load_pct=20,
                    memory_used_pct=30,
                    uptime_seconds=1000,
                    checked_at=now - timedelta(minutes=2),
                ),
                RouterHealthMetric(
                    tenant_id=tenant_a_id,
                    router_id=r_ok_id,
                    status="ONLINE",
                    latency_ms=18,
                    cpu_load_pct=25,
                    memory_used_pct=35,
                    uptime_seconds=1120,
                    checked_at=now - timedelta(seconds=30),
                ),
                RouterHealthMetric(
                    tenant_id=tenant_a_id,
                    router_id=r_warn_id,
                    status="ONLINE",
                    latency_ms=120,
                    cpu_load_pct=50,
                    memory_used_pct=60,
                    uptime_seconds=50000,
                    checked_at=now - timedelta(minutes=3),
                ),
                RouterHealthMetric(
                    tenant_id=tenant_a_id,
                    router_id=r_warn_id,
                    status="ONLINE",
                    latency_ms=650,
                    cpu_load_pct=92,
                    memory_used_pct=88,
                    uptime_seconds=120,
                    checked_at=now - timedelta(seconds=20),
                ),
                RouterHealthMetric(
                    tenant_id=tenant_a_id,
                    router_id=r_off_id,
                    status="OFFLINE",
                    error_message=f"Timeout for https://user:{api_secret}@10.10.0.3:8729",
                    checked_at=now - timedelta(minutes=20),
                ),
                RouterHealthMetric(
                    tenant_id=tenant_a_id,
                    router_id=r_off_id,
                    status="OFFLINE",
                    error_message=f"Timeout for https://user:{api_secret}@10.10.0.3:8729",
                    checked_at=now - timedelta(minutes=15),
                ),
            ]
        )

        # Active sessions: 1 fresh on r_ok, 1 suspected stale on r_warn
        session.add_all(
            [
                NetworkSession(
                    tenant_id=tenant_a_id,
                    router_id=r_ok_id,
                    network_account_id=acct_id,
                    acct_unique_id=f"u-fresh-{suffix}",
                    acct_session_id="s-fresh",
                    username=f"m115u_{suffix}",
                    nas_ip_address="10.10.0.1",
                    status="ACTIVE",
                    started_at=now - timedelta(minutes=5),
                    last_interim_at=now - timedelta(seconds=60),
                ),
                NetworkSession(
                    tenant_id=tenant_a_id,
                    router_id=r_warn_id,
                    network_account_id=acct_id,
                    acct_unique_id=f"u-stale-{suffix}",
                    acct_session_id="s-stale",
                    username=f"m115u_{suffix}",
                    nas_ip_address="10.10.0.2",
                    status="ACTIVE",
                    started_at=now - timedelta(hours=2),
                    last_interim_at=now - timedelta(minutes=30),
                ),
            ]
        )

        # Accounting receipts (T1 & T3) + 1 open anomaly on r_warn
        session.add_all(
            [
                AccountingEventReceipt(
                    tenant_id=tenant_a_id,
                    router_id=r_ok_id,
                    event_key=f"ev-t1-{suffix}",
                    tier="T1",
                    confidence_level="DETERMINISTIC",
                    acct_status_type="Interim-Update",
                    acct_session_id="s-fresh",
                    processing_status="APPLIED",
                    received_at=now - timedelta(seconds=60),
                ),
                AccountingEventReceipt(
                    tenant_id=tenant_a_id,
                    router_id=r_warn_id,
                    event_key=f"ev-t3-{suffix}",
                    tier="T3",
                    confidence_level="BEST_EFFORT_HEURISTIC",
                    acct_status_type="Interim-Update",
                    acct_session_id="s-stale",
                    processing_status="APPLIED",
                    received_at=now - timedelta(minutes=10),
                ),
                AccountingAnomaly(
                    tenant_id=tenant_a_id,
                    router_id=r_warn_id,
                    subscription_id=sub.id,
                    anomaly_type="AMBIGUOUS_COUNTER_REGRESSION",
                    resolution_status="OPEN",
                ),
            ]
        )

        # CoA attempts in 24h window: 1 ACKED (40ms) on r_ok, 1 TIMED_OUT (3000ms) on r_warn
        session.add_all(
            [
                DisconnectAttempt(
                    tenant_id=tenant_a_id,
                    subscription_id=sub.id,
                    router_id=r_ok_id,
                    acct_session_id="s-fresh",
                    outcome="ACKED",
                    latency_ms=40,
                    created_at=now - timedelta(minutes=5),
                ),
                DisconnectAttempt(
                    tenant_id=tenant_a_id,
                    subscription_id=sub.id,
                    router_id=r_warn_id,
                    acct_session_id="s-stale",
                    outcome="TIMED_OUT",
                    latency_ms=3000,
                    created_at=now - timedelta(minutes=4),
                ),
            ]
        )

    # 1. Fleet & site summary
    sum_res = client.get("/api/v1/ops/network/summary", headers=hdr_a)
    assert sum_res.status_code == 200
    body = sum_res.json()
    assert body["overall_status"] == "DEGRADED"
    assert body["total_routers"] == 4
    assert body["online_routers"] == 2
    assert body["offline_routers"] == 1
    assert body["maintenance_routers"] == 1
    assert body["stale_health_check_routers"] == 1  # r_off only (MAINTENANCE excluded)
    assert body["resource_pressure_routers"] == 1  # r_warn
    assert body["active_sessions"] == 2
    assert body["suspected_stale_sessions"] == 1
    assert body["suspected_stale_session_threshold_seconds"] == 600
    assert body["open_accounting_anomalies"] == 1
    assert body["coa_summary"]["window_hours"] == 24
    assert body["coa_summary"]["total_attempts"] == 2
    assert body["coa_summary"]["acked"] == 1
    assert body["coa_summary"]["timed_out"] == 1
    assert body["coa_summary"]["ack_rate_pct"] == 50.0
    assert len(body["sites"]) == 2

    # 2. Paginated router list & filters
    page1 = client.get("/api/v1/ops/network/routers?limit=2&offset=0", headers=hdr_a).json()
    page2 = client.get("/api/v1/ops/network/routers?limit=2&offset=2", headers=hdr_a).json()
    assert page1["total"] == 4
    assert len(page1["items"]) == 2 and len(page2["items"]) == 2
    unhealthy = client.get(
        "/api/v1/ops/network/routers?only_unhealthy=true", headers=hdr_a
    ).json()
    assert {UUID(i["router_id"]) for i in unhealthy["items"]} == {r_warn_id, r_off_id}
    site_filtered = client.get(
        f"/api/v1/ops/network/routers?site_id={site_1_id}", headers=hdr_a
    ).json()
    assert {UUID(i["router_id"]) for i in site_filtered["items"]} == {r_ok_id, r_warn_id}

    # 3. Detailed per-router diagnostics: reboot, pressure, consecutive failures, secret redaction
    diag_warn = client.get(f"/api/v1/ops/network/routers/{r_warn_id}", headers=hdr_a).json()
    assert diag_warn["reboot_detected"] is True
    assert diag_warn["previous_uptime_seconds"] == 50000
    assert diag_warn["current_uptime_seconds"] == 120
    assert diag_warn["cpu_pressure"] is True
    assert diag_warn["memory_pressure"] is True
    assert diag_warn["latency_pressure"] is True
    assert diag_warn["suspected_stale_sessions"] == 1
    assert diag_warn["credential_readiness"]["has_api_credential"] is True
    assert diag_warn["credential_readiness"]["has_radius_nas_secret"] is True
    assert diag_warn["credential_readiness"]["nas_synchronized"] is True

    diag_ok = client.get(f"/api/v1/ops/network/routers/{r_ok_id}", headers=hdr_a).json()
    assert diag_ok["reboot_detected"] is False
    assert diag_ok["consecutive_failures"] == 0

    diag_off_res = client.get(f"/api/v1/ops/network/routers/{r_off_id}", headers=hdr_a)
    assert diag_off_res.status_code == 200
    diag_off = diag_off_res.json()
    assert diag_off["consecutive_failures"] == 2
    assert diag_off["reboot_detected"] is False
    assert diag_off["credential_readiness"]["nas_synchronized"] is False
    # Zero secrets or passwords leaked in ANY response!
    raw_text = diag_off_res.text + sum_res.text
    assert api_secret not in raw_text
    assert rad_secret not in raw_text

    # 4. FreeRADIUS, accounting, NAS sync & CoA summary
    rad_res = client.get("/api/v1/ops/network/radius", headers=hdr_a)
    assert rad_res.status_code == 200
    rad_body = rad_res.json()
    assert rad_body["total_non_maintenance_routers"] == 3
    assert rad_body["nas_synchronized_routers"] == 2
    assert rad_body["nas_unsynchronized_router_ids"] == [str(r_off_id)]
    assert rad_body["accounting_receipts_in_window"] == 2
    assert rad_body["accounting_receipts_by_tier"] == {"T1": 1, "T3": 1}
    assert rad_body["open_accounting_anomalies"] == 1
    assert rad_body["open_anomalies_by_type"] == {"AMBIGUOUS_COUNTER_REGRESSION": 1}
    assert rad_body["coa_summary"]["total_attempts"] == 2

    # 5. Strict tenant isolation & unauthenticated rejection
    for path in [
        "/api/v1/ops/network/summary",
        "/api/v1/ops/network/routers",
        f"/api/v1/ops/network/routers/{r_ok_id}",
        "/api/v1/ops/network/radius",
    ]:
        assert client.get(path).status_code == 401
    assert client.post("/api/v1/ops/network/routers/poll").status_code == 401

    assert client.get(f"/api/v1/ops/network/routers/{r_ok_id}", headers=hdr_b).status_code == 404
    assert client.get("/api/v1/ops/network/summary", headers=hdr_b).json()["total_routers"] == 0
    assert client.get("/api/v1/ops/network/routers", headers=hdr_b).json()["items"] == []
    assert (
        client.get("/api/v1/ops/network/radius", headers=hdr_b).json()[
            "total_non_maintenance_routers"
        ]
        == 0
    )


def test_m11_5_bounded_polling_overlap_protection_and_celery_task(
    m11_5_session_factory: sessionmaker[Session],
    m11_5_env: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify bounded polling, MAINTENANCE skip, overlap protection, error sanitization & Celery."""
    client = m11_5_env["client"]
    settings = m11_5_env["settings"]
    hdr_a = m11_5_env["hdr_a"]
    hdr_b = m11_5_env["hdr_b"]
    tenant_a_id = m11_5_env["tenant_a_id"]
    ctx_a = m11_5_env["ctx_a"]
    suffix = str(m11_5_env["suffix"])
    assert isinstance(client, TestClient) and isinstance(settings, Settings)
    assert isinstance(hdr_a, dict) and isinstance(hdr_b, dict)
    assert isinstance(tenant_a_id, UUID) and isinstance(ctx_a, VerifiedTenantContext)

    # Verify Celery task is registered and discoverable (and NOT on beat_schedule!)
    task_name = "workers.celery_app.poll_tenant_routers_health_task"
    assert task_name in celery_mod.celery_app.tasks
    assert celery_mod.celery_app.tasks[task_name].name == task_name
    assert all(
        entry.get("task") != task_name
        for entry in celery_mod.celery_app.conf.beat_schedule.values()
    )

    # Seed 3 routers in Tenant A (1 slow, 1 failing, 1 MAINTENANCE) + 1 router in Tenant B
    def _reg(hdr: dict[str, str], name: str, nas: str, ip: str) -> UUID:
        res = client.post(
            "/api/v1/routers",
            headers=hdr,
            json={
                "name": name,
                "vendor": "MIKROTIK",
                "management_host": ip,
                "management_port": 8729,
                "use_tls": True,
                "nas_identifier": nas,
                "nas_ip_address": ip,
                "coa_port": 3799,
                "api_username": "ro",
                "api_password": "POLL_SECRET_PASSWORD_777",
                "radius_shared_secret": "POLL_RADIUS_SECRET_777",
            },
        )
        assert res.status_code == 201
        return UUID(res.json()["id"])

    _reg(hdr_a, "Poll-1", f"p1-{suffix}", "10.20.0.1")
    _reg(hdr_a, "Poll-2", f"p2-{suffix}", "10.20.0.2")
    r_maint_id = _reg(hdr_a, "Poll-Maint", f"pm-{suffix}", "10.20.0.3")
    _reg(hdr_b, "TenantB-Router", f"pb-{suffix}", "10.30.0.1")

    with tenant_scoped_transaction(m11_5_session_factory, ctx_a) as session:
        rm = session.scalar(select(Router).where(Router.id == r_maint_id))
        assert rm is not None
        rm.status = "MAINTENANCE"

    # 1. On-demand API poll with max_routers=1 enforces invocation bound & sets truncated_by_limit
    poll_res = client.post(
        "/api/v1/ops/network/routers/poll",
        headers=hdr_a,
        json={"batch_size": 1, "max_routers": 1, "max_concurrency": 1},
    )
    assert poll_res.status_code == 200
    poll_body = poll_res.json()
    assert poll_body["total_eligible"] == 1
    assert poll_body["polled"] == 1
    assert poll_body["online"] == 1
    assert poll_body["truncated_by_limit"] is True

    # 2. Overlapping polls on the same router skip in-progress checks cleanly (zero overlap!)
    entered = threading.Event()
    slow_adapter = _StubRouterAdapter(
        slow_host="10.20.0.1",
        delay_seconds=0.5,
        fail_host="10.20.0.2",
        entered_event=entered,
    )

    def _run_second_poll() -> dict[str, Any]:
        assert entered.wait(timeout=5.0)
        return poll_tenant_routers_health(
            m11_5_session_factory,
            settings=settings,
            adapter=slow_adapter,
            tenant_ctx=ctx_a,
            batch_size=10,
            max_routers=10,
            max_concurrency=2,
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(_run_second_poll)
        first_sweep = poll_tenant_routers_health(
            m11_5_session_factory,
            settings=settings,
            adapter=slow_adapter,
            tenant_ctx=ctx_a,
            batch_size=10,
            max_routers=10,
            max_concurrency=2,
        )
        second_sweep = fut.result()

    # Poll-Maint was skipped; Poll-2 error sanitized (no password leak); Poll-1 skipped on overlap!
    assert first_sweep["total_eligible"] == 2
    assert first_sweep["online"] == 1
    assert first_sweep["errors"] == 1
    assert "TOP_SECRET_PW" not in str(first_sweep["results"])
    assert "POLL_SECRET_PASSWORD_777" not in str(first_sweep["results"])
    assert second_sweep["skipped_in_progress"] >= 1

    # 3. Actual Celery task execution polls ONLY Tenant A (never touches Tenant B's router!)
    celery_adapter = _StubRouterAdapter()
    monkeypatch.setattr(celery_mod, "_worker_session_factory", m11_5_session_factory)
    monkeypatch.setattr(celery_mod, "_get_worker_router_adapter", lambda: celery_adapter)
    cel_res = celery_mod.poll_tenant_routers_health_task.apply(
        args=[str(tenant_a_id), 10, 50, 2]
    ).get()
    assert cel_res["tenant_id"] == str(tenant_a_id)
    assert cel_res["total_eligible"] == 2
    assert cel_res["polled"] == 2
    assert cel_res["online"] == 2
    assert "10.30.0.1" not in celery_adapter.seen_hosts


def test_m11_5_concurrent_dual_tenant_polling_and_fail_closed_distributed_lock(
    m11_5_session_factory: sessionmaker[Session],
    m11_5_env: dict[str, object],
) -> None:
    """Verify concurrent dual-tenant executor isolation, fail-closed Redis lock & atomic release."""
    import redis

    from app.modules.monitoring.network_monitoring_service import _release_router_poll_lock

    client = m11_5_env["client"]
    settings = m11_5_env["settings"]
    hdr_a = m11_5_env["hdr_a"]
    hdr_b = m11_5_env["hdr_b"]
    tenant_a_id = m11_5_env["tenant_a_id"]
    tenant_b_id = m11_5_env["tenant_b_id"]
    ctx_a = m11_5_env["ctx_a"]
    ctx_b = m11_5_env["ctx_b"]
    suffix = str(m11_5_env["suffix"])
    assert isinstance(client, TestClient) and isinstance(settings, Settings)
    assert isinstance(hdr_a, dict) and isinstance(hdr_b, dict)
    assert isinstance(tenant_a_id, UUID) and isinstance(tenant_b_id, UUID)
    assert isinstance(ctx_a, VerifiedTenantContext) and isinstance(ctx_b, VerifiedTenantContext)

    def _reg(hdr: dict[str, str], name: str, nas: str, ip: str) -> UUID:
        res = client.post(
            "/api/v1/routers",
            headers=hdr,
            json={
                "name": name,
                "vendor": "MIKROTIK",
                "management_host": ip,
                "management_port": 8729,
                "use_tls": True,
                "nas_identifier": nas,
                "nas_ip_address": ip,
                "coa_port": 3799,
                "api_username": "ro",
                "api_password": "DUAL_TENANT_SECRET_123",
                "radius_shared_secret": "DUAL_TENANT_RAD_123",
            },
        )
        assert res.status_code == 201
        return UUID(res.json()["id"])

    r_a1 = _reg(hdr_a, "DualA-1", f"da1-{suffix}", "10.40.0.1")
    _reg(hdr_a, "DualA-2", f"da2-{suffix}", "10.40.0.2")
    _reg(hdr_b, "DualB-1", f"db1-{suffix}", "10.50.0.1")
    _reg(hdr_b, "DualB-2", f"db2-{suffix}", "10.50.0.2")

    # 1. Concurrent dual-tenant polling on shared session_factory & ThreadPoolExecutor
    adapter_a = _StubRouterAdapter()
    adapter_b = _StubRouterAdapter()
    barrier = threading.Barrier(2)

    def _poll_tenant(
        ctx: VerifiedTenantContext, adapter: _StubRouterAdapter
    ) -> dict[str, Any]:
        barrier.wait(timeout=5.0)
        return poll_tenant_routers_health(
            m11_5_session_factory,
            settings=settings,
            adapter=adapter,
            tenant_ctx=ctx,
            batch_size=1,
            max_routers=10,
            max_concurrency=2,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(_poll_tenant, ctx_a, adapter_a)
        fb = pool.submit(_poll_tenant, ctx_b, adapter_b)
        res_a = fa.result()
        res_b = fb.result()

    assert res_a["online"] == 2 and res_b["online"] == 2
    assert set(adapter_a.seen_hosts) == {"10.40.0.1", "10.40.0.2"}
    assert set(adapter_b.seen_hosts) == {"10.50.0.1", "10.50.0.2"}

    # 2. Fail-closed when Redis is unavailable: ZERO network calls executed!
    down_settings = settings.model_copy(update={"redis_url": "redis://127.0.0.1:1/0"})
    down_adapter = _StubRouterAdapter()
    down_sweep = poll_tenant_routers_health(
        m11_5_session_factory,
        settings=down_settings,
        adapter=down_adapter,
        tenant_ctx=ctx_a,
        batch_size=10,
        max_routers=10,
        max_concurrency=2,
    )
    assert down_sweep["total_eligible"] == 2
    assert down_sweep["polled"] == 0
    assert down_sweep["skipped_lock_unavailable"] == 2
    assert down_adapter.seen_hosts == []

    # 3. Cross-process Redis lock & atomic Lua release (cannot delete another process's lock!)
    r_client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    lock_key = f"wiflow:router_poll_lock:{tenant_a_id}:{r_a1}"
    other_process_token = f"proc-b-{uuid4().hex}"
    try:
        r_client.set(lock_key, other_process_token, ex=30)

        # Polling while another process holds the Redis lock skips r_a1 cleanly
        cross_adapter = _StubRouterAdapter()
        cross_sweep = poll_tenant_routers_health(
            m11_5_session_factory,
            settings=settings,
            adapter=cross_adapter,
            tenant_ctx=ctx_a,
            batch_size=10,
            max_routers=10,
            max_concurrency=2,
        )
        assert cross_sweep["skipped_in_progress"] == 1
        assert cross_sweep["online"] == 1
        assert cross_adapter.seen_hosts == ["10.40.0.2"]

        # Delayed release with a stale/different token MUST NOT delete Process B's lock!
        _release_router_poll_lock(
            tenant_id=tenant_a_id,
            router_id=r_a1,
            token="stale-token-from-process-a",
            client=redis.Redis.from_url(settings.redis_url, decode_responses=True),
        )
        assert r_client.get(lock_key) == other_process_token

        # Release with the actual owner's token deletes the lock cleanly
        _release_router_poll_lock(
            tenant_id=tenant_a_id,
            router_id=r_a1,
            token=other_process_token,
            client=redis.Redis.from_url(settings.redis_url, decode_responses=True),
        )
        assert r_client.get(lock_key) is None
    finally:
        r_client.delete(lock_key)
        close_fn: Any = getattr(r_client, "close", None)
        if callable(close_fn):
            close_fn()


def test_m11_5_router_poll_lock_renewal_prevents_overlap_past_initial_ttl(
    m11_5_session_factory: sessionmaker[Session],
    m11_5_env: dict[str, object],
) -> None:
    """Lock renewal keeps ownership alive past initial TTL so concurrent polls cannot overlap."""
    import redis

    from app.modules.monitoring.network_monitoring_service import _renew_router_poll_lock

    client = m11_5_env["client"]
    settings = m11_5_env["settings"]
    hdr_a = m11_5_env["hdr_a"]
    tenant_a_id = m11_5_env["tenant_a_id"]
    ctx_a = m11_5_env["ctx_a"]
    suffix = str(m11_5_env["suffix"])
    assert isinstance(client, TestClient) and isinstance(settings, Settings)
    assert isinstance(hdr_a, dict) and isinstance(tenant_a_id, UUID)
    assert isinstance(ctx_a, VerifiedTenantContext)

    res = client.post(
        "/api/v1/routers",
        headers=hdr_a,
        json={
            "name": "SlowRenew-1",
            "vendor": "MIKROTIK",
            "management_host": "10.60.0.1",
            "management_port": 8729,
            "use_tls": True,
            "nas_identifier": f"sr1-{suffix}",
            "nas_ip_address": "10.60.0.1",
            "coa_port": 3799,
            "api_username": "ro",
            "api_password": "RENEW_SECRET_PASSWORD_123",
            "radius_shared_secret": "RENEW_RAD_SECRET_123",
        },
    )
    assert res.status_code == 201
    router_id = UUID(res.json()["id"])

    short_ttl_settings = settings.model_copy(update={"router_poll_lock_ttl_seconds": 1})
    lock_key = f"wiflow:router_poll_lock:{tenant_a_id}:{router_id}"
    entered = threading.Event()
    slow_adapter = _StubRouterAdapter(
        slow_host="10.60.0.1",
        delay_seconds=1.6,  # Exceeds initial 1s TTL!
        entered_event=entered,
    )
    rival_adapter = _StubRouterAdapter()
    rival_results: dict[str, Any] = {}

    def _competing_check_past_initial_ttl() -> None:
        assert entered.wait(timeout=5.0)
        # Wait 1.2s — strictly past the initial 1s TTL while check #1 is STILL executing!
        time.sleep(1.2)
        r_client = redis.Redis.from_url(short_ttl_settings.redis_url, decode_responses=True)
        try:
            # 1. Redis key MUST still be alive (renewed by background renewal thread)
            held_token = r_client.get(lock_key)
            rival_results["held_token_after_ttl"] = held_token
            # 2. A second process attempting raw Redis SET NX MUST be rejected!
            rival_results["cross_process_nx_acquired"] = bool(
                r_client.set(lock_key, "other-proc-token", nx=True, ex=10)
            )
            # 3. Ownership-verified renewal with wrong token MUST return OWNERSHIP_LOST!
            rival_results["wrong_token_renew_status"] = _renew_router_poll_lock(
                redis_url=short_ttl_settings.redis_url,
                tenant_id=tenant_a_id,
                router_id=router_id,
                token="wrong-token",
                ttl_seconds=10,
            )
        finally:
            close_fn: Any = getattr(r_client, "close", None)
            if callable(close_fn):
                close_fn()
        # 4. Concurrent poll_tenant_routers_health MUST skip the router cleanly!
        rival_results["rival_sweep"] = poll_tenant_routers_health(
            m11_5_session_factory,
            settings=short_ttl_settings,
            adapter=rival_adapter,
            tenant_ctx=ctx_a,
            batch_size=5,
            max_routers=5,
            max_concurrency=1,
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(_competing_check_past_initial_ttl)
        first_sweep = poll_tenant_routers_health(
            m11_5_session_factory,
            settings=short_ttl_settings,
            adapter=slow_adapter,
            tenant_ctx=ctx_a,
            batch_size=5,
            max_routers=5,
            max_concurrency=1,
        )
        fut.result()

    assert first_sweep["online"] == 1
    assert rival_results["held_token_after_ttl"] is not None
    assert rival_results["cross_process_nx_acquired"] is False
    assert rival_results["wrong_token_renew_status"] == "OWNERSHIP_LOST"
    assert rival_results["rival_sweep"]["skipped_in_progress"] == 1
    assert rival_results["rival_sweep"]["polled"] == 0
    assert rival_adapter.seen_hosts == []

    # After check #1 finishes, the lock is cleanly released and a subsequent poll succeeds
    r_check = redis.Redis.from_url(short_ttl_settings.redis_url, decode_responses=True)
    try:
        assert r_check.get(lock_key) is None
    finally:
        close_fn2: Any = getattr(r_check, "close", None)
        if callable(close_fn2):
            close_fn2()

    after_adapter = _StubRouterAdapter()
    after_sweep = poll_tenant_routers_health(
        m11_5_session_factory,
        settings=short_ttl_settings,
        adapter=after_adapter,
        tenant_ctx=ctx_a,
        batch_size=5,
        max_routers=5,
        max_concurrency=1,
    )
    assert after_sweep["online"] == 1
    assert after_adapter.seen_hosts == ["10.60.0.1"]


def test_m11_5_redis_outage_recovery_lease_loss_abort_and_total_deadline(
    m11_5_session_factory: sessionmaker[Session],
    m11_5_env: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify renewal retries on transient Redis outage, lease-loss abort, and total deadline."""
    import contextlib
    import socket

    import app.modules.monitoring.network_monitoring_service as nm_mod
    from app.integrations.routers.mikrotik.adapter import MikroTikRouterAdapter

    client = m11_5_env["client"]
    settings = m11_5_env["settings"]
    hdr_a = m11_5_env["hdr_a"]
    tenant_a_id = m11_5_env["tenant_a_id"]
    ctx_a = m11_5_env["ctx_a"]
    suffix = str(m11_5_env["suffix"])
    assert isinstance(client, TestClient) and isinstance(settings, Settings)
    assert isinstance(hdr_a, dict) and isinstance(tenant_a_id, UUID)
    assert isinstance(ctx_a, VerifiedTenantContext)

    res = client.post(
        "/api/v1/routers",
        headers=hdr_a,
        json={
            "name": "OutageRouter-1",
            "vendor": "MIKROTIK",
            "management_host": "10.70.0.1",
            "management_port": 8729,
            "use_tls": True,
            "nas_identifier": f"or1-{suffix}",
            "nas_ip_address": "10.70.0.1",
            "coa_port": 3799,
            "api_username": "ro",
            "api_password": "OUTAGE_SECRET_PASSWORD_123",
            "radius_shared_secret": "OUTAGE_RAD_SECRET_123",
        },
    )
    assert res.status_code == 201
    router_id = UUID(res.json()["id"])

    # A. Transient Redis outage & recovery during active lease: retries and succeeds!
    real_renew = nm_mod._renew_router_poll_lock
    renew_calls = {"transient_left": 2, "errors": 0, "recovered": 0}

    def _flaky_renew(**kwargs: Any) -> nm_mod.LockRenewStatus:
        if renew_calls["transient_left"] > 0:
            renew_calls["transient_left"] -= 1
            renew_calls["errors"] += 1
            return "TRANSIENT_ERROR"
        status = real_renew(**kwargs)
        if status == "RENEWED":
            renew_calls["recovered"] += 1
        return status

    monkeypatch.setattr(nm_mod, "_renew_router_poll_lock", _flaky_renew)
    retry_settings = settings.model_copy(update={"router_poll_lock_ttl_seconds": 2})
    transient_adapter = _StubRouterAdapter(slow_host="10.70.0.1", delay_seconds=1.4)
    sweep_recovered = poll_tenant_routers_health(
        m11_5_session_factory,
        settings=retry_settings,
        adapter=transient_adapter,
        tenant_ctx=ctx_a,
        batch_size=5,
        max_routers=5,
        max_concurrency=1,
    )
    monkeypatch.undo()

    assert renew_calls["errors"] == 2
    assert renew_calls["recovered"] >= 1
    assert sweep_recovered["online"] == 1

    with tenant_scoped_transaction(m11_5_session_factory, ctx_a) as session:
        metrics_before_loss = len(
            session.scalars(
                select(RouterHealthMetric).where(RouterHealthMetric.router_id == router_id)
            ).all()
        )
    assert metrics_before_loss == 1

    # B. Lease lost during active check (prolonged outage past TTL): aborts before TX 2 persistence!
    monkeypatch.setattr(
        nm_mod,
        "_renew_router_poll_lock",
        lambda **_kwargs: "TRANSIENT_ERROR",
    )
    lost_settings = settings.model_copy(update={"router_poll_lock_ttl_seconds": 1})
    lost_adapter = _StubRouterAdapter(slow_host="10.70.0.1", delay_seconds=1.35)
    sweep_lost = poll_tenant_routers_health(
        m11_5_session_factory,
        settings=lost_settings,
        adapter=lost_adapter,
        tenant_ctx=ctx_a,
        batch_size=5,
        max_routers=5,
        max_concurrency=1,
    )
    monkeypatch.undo()

    assert sweep_lost["polled"] == 0
    assert sweep_lost["skipped_lock_unavailable"] == 1
    assert "lease lost" in str(sweep_lost["results"][0]["error"]).lower()
    # Confirm zero stale RouterHealthMetric rows were persisted after lease loss!
    with tenant_scoped_transaction(m11_5_session_factory, ctx_a) as session:
        metrics_after_loss = len(
            session.scalars(
                select(RouterHealthMetric).where(RouterHealthMetric.router_id == router_id)
            ).all()
        )
    assert metrics_after_loss == metrics_before_loss

    # C. Total wall-clock health-check deadline defeats slow-trickle router responses
    stop_srv = threading.Event()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(1)

    def _trickle_server() -> None:
        try:
            srv.settimeout(3.0)
            conn, _ = srv.accept()
            with conn:
                conn.settimeout(1.0)
                with contextlib.suppress(OSError):
                    conn.recv(1024)
                # Trickle 1 byte every 0.12s (shorter than 0.45s timeout) to test TOTAL deadline!
                for _ in range(20):
                    if stop_srv.is_set():
                        break
                    try:
                        conn.sendall(b"\x01a")
                    except OSError:
                        break
                    time.sleep(0.12)
        except OSError:
            pass
        finally:
            srv.close()

    srv_thread = threading.Thread(target=_trickle_server, daemon=True)
    srv_thread.start()
    try:
        started = time.monotonic()
        res_deadline = MikroTikRouterAdapter().check_health(
            RouterConnectionConfig(
                host="127.0.0.1",
                port=port,
                use_tls=False,
                username="ro",
                password="pw",
                timeout_seconds=0.45,
            )
        )
        elapsed = time.monotonic() - started
    finally:
        stop_srv.set()
        srv_thread.join(timeout=2.0)

    assert elapsed < 1.2
    assert res_deadline.reachable is False
    assert res_deadline.status == "OFFLINE"
    assert res_deadline.error_message is not None
    assert "timed out" in res_deadline.error_message.lower()


def test_m11_5_lease_loss_boundary_during_io_tx2_and_worker_b_recovery(
    m11_5_session_factory: sessionmaker[Session],
    m11_5_env: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify TX2 pre-commit lease fence across IO outage, TX2 outage, and Worker B takeover."""
    import redis

    import app.modules.monitoring.network_monitoring_service as nm_mod

    client = m11_5_env["client"]
    settings = m11_5_env["settings"]
    hdr_a = m11_5_env["hdr_a"]
    tenant_a_id = m11_5_env["tenant_a_id"]
    ctx_a = m11_5_env["ctx_a"]
    suffix = str(m11_5_env["suffix"])
    assert isinstance(client, TestClient) and isinstance(settings, Settings)
    assert isinstance(hdr_a, dict) and isinstance(tenant_a_id, UUID)
    assert isinstance(ctx_a, VerifiedTenantContext)

    res = client.post(
        "/api/v1/routers",
        headers=hdr_a,
        json={
            "name": "BoundaryRouter-1",
            "vendor": "MIKROTIK",
            "management_host": "10.80.0.1",
            "management_port": 8729,
            "use_tls": True,
            "nas_identifier": f"br1-{suffix}",
            "nas_ip_address": "10.80.0.1",
            "coa_port": 3799,
            "api_username": "ro",
            "api_password": "BOUNDARY_SECRET_PASSWORD_123",
            "radius_shared_secret": "BOUNDARY_RAD_SECRET_123",
        },
    )
    assert res.status_code == 201
    router_id = UUID(res.json()["id"])
    lock_key = f"wiflow:router_poll_lock:{tenant_a_id}:{router_id}"

    # 1. Redis outage right as Worker A enters/executes TX2 (AFTER should_abort() passed!):
    #    verify_lease_before_commit fails closed -> TX2 rolls back completely (0 metrics saved).
    class _OutageAtTx2Adapter(_StubRouterAdapter):
        def check_health(self, config: RouterConnectionConfig) -> RouterHealthResult:
            # Network I/O completes while lease is still valid; then Redis goes down before TX2!
            monkeypatch.setattr(
                nm_mod, "_renew_router_poll_lock", lambda **_kwargs: "TRANSIENT_ERROR"
            )
            return super().check_health(config)

    sweep_tx2_outage = poll_tenant_routers_health(
        m11_5_session_factory,
        settings=settings,
        adapter=_OutageAtTx2Adapter(),
        tenant_ctx=ctx_a,
        batch_size=5,
        max_routers=5,
        max_concurrency=1,
    )
    monkeypatch.undo()

    assert sweep_tx2_outage["polled"] == 0
    assert sweep_tx2_outage["skipped_lock_unavailable"] == 1
    with tenant_scoped_transaction(m11_5_session_factory, ctx_a) as session:
        r_row = session.scalar(select(Router).where(Router.id == router_id))
        assert r_row is not None and r_row.status == "REGISTERED"
        m_rows = session.scalars(
            select(RouterHealthMetric).where(RouterHealthMetric.router_id == router_id)
        ).all()
        assert m_rows == []

    # 2. Redis recovers and Worker B takes over lock (token_B) while Worker A is mid-IO/TX2:
    #    Worker A's pre-commit fence sees OWNERSHIP_LOST and rolls back TX2 without overwriting
    #    Worker B's fresh check; Worker B's lock remains intact until Worker B releases it.
    worker_b_token = f"worker-b-{uuid4().hex}"
    r_client = redis.Redis.from_url(settings.redis_url, decode_responses=True)

    class _TakeoverDuringIoAdapter(_StubRouterAdapter):
        def check_health(self, config: RouterConnectionConfig) -> RouterHealthResult:
            # Simulate Redis recovery + Worker B acquiring the lock with worker_b_token
            r_client.set(lock_key, worker_b_token, ex=30)
            return RouterHealthResult(
                reachable=False,
                status="OFFLINE",
                latency_ms=4999,
                error_message="Stale Worker A result that must NOT be persisted",
            )

    try:
        sweep_takeover = poll_tenant_routers_health(
            m11_5_session_factory,
            settings=settings,
            adapter=_TakeoverDuringIoAdapter(),
            tenant_ctx=ctx_a,
            batch_size=5,
            max_routers=5,
            max_concurrency=1,
        )
        assert sweep_takeover["polled"] == 0
        assert sweep_takeover["skipped_lock_unavailable"] == 1
        # Worker A MUST NOT have deleted Worker B's lock on release!
        assert r_client.get(lock_key) == worker_b_token
        # Worker A MUST NOT have persisted its stale OFFLINE result!
        with tenant_scoped_transaction(m11_5_session_factory, ctx_a) as session:
            r_row2 = session.scalar(select(Router).where(Router.id == router_id))
            assert r_row2 is not None and r_row2.status == "REGISTERED"
            m_rows2 = session.scalars(
                select(RouterHealthMetric).where(RouterHealthMetric.router_id == router_id)
            ).all()
            assert m_rows2 == []

        # Worker B releases its lock and runs a fresh poll -> persists cleanly as ONLINE
        r_client.delete(lock_key)
        sweep_b = poll_tenant_routers_health(
            m11_5_session_factory,
            settings=settings,
            adapter=_StubRouterAdapter(),
            tenant_ctx=ctx_a,
            batch_size=5,
            max_routers=5,
            max_concurrency=1,
        )
        assert sweep_b["online"] == 1
        with tenant_scoped_transaction(m11_5_session_factory, ctx_a) as session:
            r_row3 = session.scalar(select(Router).where(Router.id == router_id))
            assert r_row3 is not None and r_row3.status == "ONLINE"
    finally:
        r_client.delete(lock_key)
        close_fn: Any = getattr(r_client, "close", None)
        if callable(close_fn):
            close_fn()


def test_m11_5_db_fencing_epoch_prevents_stale_commit_after_worker_b_takeover(
    m11_5_session_factory: sessionmaker[Session],
    m11_5_env: dict[str, object],
) -> None:
    """DB health_poll_epoch fence rejects Worker A's stale TX2 even if Redis check passed."""
    from app.modules.audit.models import AuditLog
    from app.modules.network.router_service import (
        RouterPollLeaseLostError,
        run_router_health_check,
    )

    client = m11_5_env["client"]
    settings = m11_5_env["settings"]
    hdr_a = m11_5_env["hdr_a"]
    tenant_a_id = m11_5_env["tenant_a_id"]
    ctx_a = m11_5_env["ctx_a"]
    suffix = str(m11_5_env["suffix"])
    assert isinstance(client, TestClient) and isinstance(settings, Settings)
    assert isinstance(hdr_a, dict) and isinstance(tenant_a_id, UUID)
    assert isinstance(ctx_a, VerifiedTenantContext)

    res = client.post(
        "/api/v1/routers",
        headers=hdr_a,
        json={
            "name": "FencedRouter-1",
            "vendor": "MIKROTIK",
            "management_host": "10.90.0.1",
            "management_port": 8729,
            "use_tls": True,
            "nas_identifier": f"fr1-{suffix}",
            "nas_ip_address": "10.90.0.1",
            "coa_port": 3799,
            "api_username": "ro",
            "api_password": "FENCED_SECRET_PASSWORD_123",
            "radius_shared_secret": "FENCED_RAD_SECRET_123",
        },
    )
    assert res.status_code == 201
    router_id = UUID(res.json()["id"])

    # 1. Worker A claims epoch=1 in TX1; during network I/O, Worker B runs and claims epoch=2
    #    and persists ONLINE (latency=12ms). Worker A then tries to commit stale OFFLINE even
    #    with verify_lease_before_commit=lambda: True -> DB epoch fence MUST reject & roll back!
    eff_settings: Settings = settings
    eff_ctx: VerifiedTenantContext = ctx_a

    class _WorkerBTakeoverAdapter:
        def check_health(self, config: RouterConnectionConfig) -> RouterHealthResult:
            del config
            # Worker B executes a full health check, incrementing health_poll_epoch 1 -> 2
            worker_b_adapter = _StubRouterAdapter()
            run_router_health_check(
                m11_5_session_factory,
                eff_settings,
                worker_b_adapter,
                tenant_ctx=eff_ctx,
                router_id=router_id,
            )
            return RouterHealthResult(
                reachable=False,
                status="OFFLINE",
                latency_ms=9999,
                error_message="Stale Worker A result that DB fencing MUST reject",
            )

    with pytest.raises(RouterPollLeaseLostError, match="DB fencing epoch 1 was superseded"):
        run_router_health_check(
            m11_5_session_factory,
            settings,
            _WorkerBTakeoverAdapter(),
            tenant_ctx=ctx_a,
            router_id=router_id,
            verify_lease_before_commit=lambda: True,
        )

    # Confirm ONLY Worker B's ONLINE state, 1 metric, and 1 health_checked audit row exist!
    with tenant_scoped_transaction(m11_5_session_factory, ctx_a) as session:
        r_row = session.scalar(select(Router).where(Router.id == router_id))
        assert r_row is not None
        assert r_row.status == "ONLINE"
        assert r_row.health_poll_epoch == 2
        metrics = session.scalars(
            select(RouterHealthMetric).where(RouterHealthMetric.router_id == router_id)
        ).all()
        assert len(metrics) == 1
        assert metrics[0].status == "ONLINE"
        assert metrics[0].latency_ms == 28
        audits = session.scalars(
            select(AuditLog).where(
                AuditLog.tenant_id == tenant_a_id,
                AuditLog.action == "network.router_health_checked",
                AuditLog.resource_id == str(router_id),
            )
        ).all()
        assert len(audits) == 1

    # 2. Normal uncontended completion advances health_poll_epoch 2 -> 3 and persists cleanly
    r_ok, m_ok = run_router_health_check(
        m11_5_session_factory,
        settings,
        _StubRouterAdapter(),
        tenant_ctx=ctx_a,
        router_id=router_id,
        verify_lease_before_commit=lambda: True,
    )
    assert r_ok.status == "ONLINE"
    assert r_ok.health_poll_epoch == 3
    assert m_ok.status == "ONLINE"
