import base64
import json
import os
from collections.abc import Iterator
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
    platform_admin_transaction,
)
from app.main import create_app
from app.modules.audit.models import AuditLog
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.radius.service import (
    combine_octets_64bit,
    evaluate_access_request,
    format_mikrotik_rate_limit,
    ingest_accounting_event,
)


@pytest.fixture(scope="module")
def m7_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=2, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for Milestone 7 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m7_session_factory(m7_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m7_engine)


@pytest.fixture()
def m7_client(m7_session_factory: sessionmaker[Session]) -> TestClient:
    base = get_settings()
    enc_key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    settings = Settings(
        app_name="WiFiFlow M7 Test API",
        app_env="test",
        database_url=base.database_url,
        redis_url="redis://127.0.0.1:1/0",
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        credential_encryption_key=enc_key,
        credential_key_version=1,
        cookie_secure=False,
        auth_expose_dev_tokens=True,
    )
    app = create_app(settings)
    throttler = LoginThrottler(settings)
    app.dependency_overrides[get_db_session_factory] = lambda: m7_session_factory
    app.dependency_overrides[get_login_throttler] = lambda: throttler
    return TestClient(app)


@pytest.fixture()
def m7_two_isps(
    m7_client: TestClient,
    m7_session_factory: sessionmaker[Session],
) -> Iterator[dict[str, object]]:
    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m7-admin-{suffix}@example.com"
    owner_a_email = f"m7-owner-a-{suffix}@example.com"
    owner_b_email = f"m7-owner-b-{suffix}@example.com"
    plan_code = f"m7-plan-{suffix}"

    with m7_session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M7 Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        session.add(admin)
        session.flush()
        admin_id = admin.id

    admin_tok = m7_client.post(
        "/api/v1/auth/token", json={"email": admin_email, "password": password}
    ).json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    assert (
        m7_client.post(
            "/api/v1/platform/saas-plans",
            headers=admin_hdr,
            json={
                "code": plan_code,
                "name": "M7 Plan",
                "monthly_price": "4000.00",
                "currency_code": "KES",
            },
        ).status_code
        == 201
    )

    resp_a = m7_client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": f"M7 ISP A {suffix}",
            "slug": f"m7-isp-a-{suffix}",
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_a_email,
            "owner_full_name": "M7 Owner A",
            "owner_password": password,
        },
    )
    resp_b = m7_client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": f"M7 ISP B {suffix}",
            "slug": f"m7-isp-b-{suffix}",
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_b_email,
            "owner_full_name": "M7 Owner B",
            "owner_password": password,
        },
    )
    assert resp_a.status_code == 201 and resp_b.status_code == 201
    tenant_a_id = UUID(resp_a.json()["tenant"]["id"])
    tenant_b_id = UUID(resp_b.json()["tenant"]["id"])

    login_a = m7_client.post(
        "/api/v1/auth/token", json={"email": owner_a_email, "password": password}
    ).json()
    login_b = m7_client.post(
        "/api/v1/auth/token", json={"email": owner_b_email, "password": password}
    ).json()

    yield {
        "suffix": suffix,
        "admin_id": admin_id,
        "tenant_a": tenant_a_id,
        "tenant_b": tenant_b_id,
        "hdr_a": {"Authorization": f"Bearer {login_a['access_token']}"},
        "hdr_b": {"Authorization": f"Bearer {login_b['access_token']}"},
    }

    cleanup_ctx = VerifiedPlatformAdminContext(
        actor_user_id=admin_id,
        reason=f"m7_cleanup_{suffix}",
    )
    with platform_admin_transaction(m7_session_factory, cleanup_ctx, record_audit=False) as session:
        tids = [tenant_a_id, tenant_b_id]
        uids = list(
            session.scalars(
                select(User.id).where(User.email.in_([admin_email, owner_a_email, owner_b_email]))
            ).all()
        )
        session.execute(
            text(
                "DELETE FROM audit.audit_logs "
                "WHERE tenant_id = ANY(:tids) OR actor_user_id = ANY(:uids)"
            ),
            {"tids": tids, "uids": uids},
        )
        for stmt in [
            "DELETE FROM radius.radpostauth WHERE tenant_id = ANY(:tids) OR tenant_id IS NULL",
            "DELETE FROM radius.radacct WHERE tenant_id = ANY(:tids)",
            "DELETE FROM radius.radreply WHERE tenant_id = ANY(:tids)",
            "DELETE FROM radius.radcheck WHERE tenant_id = ANY(:tids)",
            "DELETE FROM radius.nas WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.usage_aggregates WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.network_sessions WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.router_health_metrics WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.router_credentials WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.routers WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.bandwidth_profiles WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.network_accounts WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.customers WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.network_sites WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_domains WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_settings WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_subscriptions WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.user_roles WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_memberships WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenants WHERE id = ANY(:tids)",
        ]:
            session.execute(text(stmt), {"tids": tids})
        session.execute(text("DELETE FROM public.saas_plans WHERE code = :c"), {"c": plan_code})
        session.execute(text("DELETE FROM public.users WHERE id = ANY(:uids)"), {"uids": uids})


def test_mikrotik_rate_limit_direction_and_gigaword_math() -> None:
    # rx-rate = client upload (5000k), tx-rate = client download (10000k)
    assert format_mikrotik_rate_limit(upload_kbps=5000, download_kbps=10000) == "5000k/10000k"
    with pytest.raises(ValueError):
        format_mikrotik_rate_limit(upload_kbps=0, download_kbps=10000)
    with pytest.raises(ValueError):
        format_mikrotik_rate_limit(upload_kbps=5000, download_kbps=-10)

    # 64-bit gigawords math: 2 * 2^32 + 500
    assert combine_octets_64bit(octets=500, gigawords=2) == (2 << 32) + 500


def test_radius_aaa_nas_isolation_accounting_idempotency_and_usage(
    m7_client: TestClient,
    m7_session_factory: sessionmaker[Session],
    m7_two_isps: dict[str, object],
) -> None:
    suffix = str(m7_two_isps["suffix"])
    admin_id = m7_two_isps["admin_id"]
    tenant_a_id = m7_two_isps["tenant_a"]
    hdr_a = m7_two_isps["hdr_a"]
    hdr_b = m7_two_isps["hdr_b"]
    assert isinstance(admin_id, UUID) and isinstance(tenant_a_id, UUID)
    assert isinstance(hdr_a, dict) and isinstance(hdr_b, dict)

    # 1. Register Router A (Tenant A) and Router B (Tenant B), sync both to radius.nas
    secret_a = f"RadiusSecretA_{suffix}"
    secret_b = f"RadiusSecretB_{suffix}"
    nas_ip_a = "10.250.1.10"
    nas_ip_b = "10.250.2.10"

    r_a = m7_client.post(
        "/api/v1/routers",
        headers=hdr_a,
        json={
            "name": "Tenant A NAS",
            "management_host": nas_ip_a,
            "nas_identifier": f"nas-a-{suffix}",
            "nas_ip_address": nas_ip_a,
            "api_username": "ro",
            "api_password": "RouterApiPass123!",
            "radius_shared_secret": secret_a,
        },
    ).json()
    r_b = m7_client.post(
        "/api/v1/routers",
        headers=hdr_b,
        json={
            "name": "Tenant B NAS",
            "management_host": nas_ip_b,
            "nas_identifier": f"nas-b-{suffix}",
            "nas_ip_address": nas_ip_b,
            "api_username": "ro",
            "api_password": "RouterApiPass123!",
            "radius_shared_secret": secret_b,
        },
    ).json()

    sync_nas_a = m7_client.post(f"/api/v1/radius/routers/{r_a['id']}/sync-nas", headers=hdr_a)
    assert sync_nas_a.status_code == 200
    assert secret_a not in json.dumps(sync_nas_a.json())

    # Tenant B cannot sync Tenant A's router
    assert (
        m7_client.post(f"/api/v1/radius/routers/{r_a['id']}/sync-nas", headers=hdr_b).status_code
        == 404
    )
    assert (
        m7_client.post(f"/api/v1/radius/routers/{r_b['id']}/sync-nas", headers=hdr_b).status_code
        == 200
    )

    # 2. Create BandwidthProfile (5Mbps up / 10Mbps down), Customer, and NetworkAccount in Tenant A
    bw_id = m7_client.post(
        "/api/v1/bandwidth-profiles",
        headers=hdr_a,
        json={
            "name": "10M/5M",
            "code": f"10m5m-{suffix}",
            "download_kbps": 10000,
            "upload_kbps": 5000,
        },
    ).json()["id"]
    cust_id = m7_client.post(
        "/api/v1/customers",
        headers=hdr_a,
        json={"full_name": "Alice Subscriber"},
    ).json()["id"]
    username = f"alice_{suffix}"
    acc_id = m7_client.post(
        f"/api/v1/customers/{cust_id}/network-accounts",
        headers=hdr_a,
        json={"account_type": "HOTSPOT", "username": username},
    ).json()["id"]

    # 3. Sync account to RADIUS with Cleartext-Password + bandwidth profile + future expiry
    net_pw = f"NetPass_{suffix}"
    sync_acc = m7_client.post(
        f"/api/v1/radius/accounts/{acc_id}/sync",
        headers=hdr_a,
        json={
            "network_password": net_pw,
            "password_attribute": "Cleartext-Password",
            "bandwidth_profile_id": bw_id,
            "session_timeout_seconds": 3600,
            "simultaneous_use": 2,
            "expires_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
        },
    )
    assert sync_acc.status_code == 200
    assert sync_acc.json()["authorized"] is True
    assert sync_acc.json()["rate_limit"] == "5000k/10000k"
    assert net_pw not in json.dumps(sync_acc.json())

    # 4. Evaluate Access-Request:
    #    (a) Valid active subscriber on Tenant A's NAS -> Access-Accept with Mikrotik-Rate-Limit
    ok_auth = evaluate_access_request(
        m7_session_factory,
        nas_ip=nas_ip_a,
        nas_secret=secret_a,
        username=username,
        presented_password=net_pw,
    )
    assert ok_auth.accepted is True
    assert ok_auth.reply_attributes["Mikrotik-Rate-Limit"] == "5000k/10000k"
    assert ok_auth.reply_attributes["Session-Timeout"] == "3600"

    #    (b) Wrong NAS shared secret -> Access-Reject
    bad_nas = evaluate_access_request(
        m7_session_factory,
        nas_ip=nas_ip_a,
        nas_secret="WrongSecret",
        username=username,
        presented_password=net_pw,
    )
    assert bad_nas.accepted is False

    #    (c) Cross-tenant NAS isolation: Tenant B's NAS cannot authenticate Tenant A's user!
    cross_nas = evaluate_access_request(
        m7_session_factory,
        nas_ip=nas_ip_b,
        nas_secret=secret_b,
        username=username,
        presented_password=net_pw,
    )
    assert cross_nas.accepted is False

    #    (d) Expired entitlement -> synced as Auth-Type := Reject -> Access-Reject!
    exp_sync = m7_client.post(
        f"/api/v1/radius/accounts/{acc_id}/sync",
        headers=hdr_a,
        json={
            "network_password": net_pw,
            "expires_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
        },
    )
    assert exp_sync.status_code == 200
    assert exp_sync.json()["authorized"] is False
    exp_auth = evaluate_access_request(
        m7_session_factory,
        nas_ip=nas_ip_a,
        nas_secret=secret_a,
        username=username,
        presented_password=net_pw,
    )
    assert exp_auth.accepted is False

    # 5. Accounting lifecycle: Start -> duplicate Start -> Interim (gigawords) -> duplicate Interim
    #    -> Stop -> out-of-order late Interim -> Stop-before-Start!
    t0 = datetime.now(UTC)
    acct_uid = f"acct-uid-{suffix}"

    s1 = ingest_accounting_event(
        m7_session_factory,
        nas_ip=nas_ip_a,
        nas_secret=secret_a,
        acct_status_type="Start",
        acct_unique_id=acct_uid,
        acct_session_id="sess-1",
        username=username,
        event_time=t0,
        framed_ip_address="100.64.0.25",
        calling_station_id="AA:BB:CC:DD:EE:FF",
    )
    assert s1.status == "ACTIVE"

    # Duplicate Start must not create a second session
    s1_dup = ingest_accounting_event(
        m7_session_factory,
        nas_ip=nas_ip_a,
        nas_secret=secret_a,
        acct_status_type="Start",
        acct_unique_id=acct_uid,
        acct_session_id="sess-1",
        username=username,
        event_time=t0,
    )
    assert s1_dup.id == s1.id

    # Interim-Update with 1 gigaword + 1000 bytes download
    s2 = ingest_accounting_event(
        m7_session_factory,
        nas_ip=nas_ip_a,
        nas_secret=secret_a,
        acct_status_type="Interim-Update",
        acct_unique_id=acct_uid,
        acct_session_id="sess-1",
        username=username,
        event_time=t0 + timedelta(minutes=5),
        session_duration_seconds=300,
        input_octets=50000,
        output_octets=1000,
        output_gigawords=1,
    )
    expected_out_interim = (1 << 32) + 1000
    assert s2.output_octets == expected_out_interim

    # Stop with final counters
    s3 = ingest_accounting_event(
        m7_session_factory,
        nas_ip=nas_ip_a,
        nas_secret=secret_a,
        acct_status_type="Stop",
        acct_unique_id=acct_uid,
        acct_session_id="sess-1",
        username=username,
        event_time=t0 + timedelta(minutes=10),
        session_duration_seconds=600,
        input_octets=80000,
        output_octets=2500,
        output_gigawords=1,
        termination_cause="User-Request",
    )
    expected_out_final = (1 << 32) + 2500
    assert s3.status == "CLOSED"
    assert s3.output_octets == expected_out_final

    # Out-of-order delayed Interim-Update arriving AFTER Stop with smaller counters:
    # MUST NOT reopen session and MUST NOT reduce counters or alter usage aggregates!
    s_late = ingest_accounting_event(
        m7_session_factory,
        nas_ip=nas_ip_a,
        nas_secret=secret_a,
        acct_status_type="Interim-Update",
        acct_unique_id=acct_uid,
        acct_session_id="sess-1",
        username=username,
        event_time=t0 + timedelta(minutes=3),
        session_duration_seconds=180,
        input_octets=10000,
        output_octets=500,
    )
    assert s_late.status == "CLOSED"
    assert s_late.input_octets == 80000
    assert s_late.output_octets == expected_out_final

    # Stop-before-Start: still records closed session & usage
    s_stop_only = ingest_accounting_event(
        m7_session_factory,
        nas_ip=nas_ip_a,
        nas_secret=secret_a,
        acct_status_type="Stop",
        acct_unique_id=f"acct-stop-only-{suffix}",
        acct_session_id="sess-2",
        username=username,
        event_time=t0 + timedelta(minutes=15),
        session_duration_seconds=120,
        input_octets=5000,
        output_octets=10000,
        termination_cause="Session-Timeout",
    )
    assert s_stop_only.status == "CLOSED"

    # 6. Verify tenant-scoped API endpoints & strict cross-tenant RLS isolation
    sessions_a = m7_client.get("/api/v1/network/sessions", headers=hdr_a).json()
    assert len(sessions_a) == 2
    assert m7_client.get("/api/v1/network/sessions", headers=hdr_b).json() == []

    usage_a = m7_client.get("/api/v1/network/usage", headers=hdr_a).json()
    assert len(usage_a) == 1
    assert usage_a[0]["total_input_octets"] == 80000 + 5000
    assert usage_a[0]["total_output_octets"] == expected_out_final + 10000
    assert usage_a[0]["total_session_seconds"] == 600 + 120
    assert usage_a[0]["session_count"] == 2
    assert m7_client.get("/api/v1/network/usage", headers=hdr_b).json() == []

    # 7. Verify audit logs contain ZERO secrets/passwords
    admin_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="verify_m7_audits")
    with platform_admin_transaction(m7_session_factory, admin_ctx, record_audit=False) as session:
        logs = list(
            session.scalars(select(AuditLog).where(AuditLog.tenant_id == tenant_a_id)).all()
        )
        actions = {log.action for log in logs}
        assert "radius.nas_synced" in actions
        assert "radius.account_synced" in actions
        serialized = json.dumps([log.metadata_json for log in logs])
        assert secret_a not in serialized
        assert net_pw not in serialized
