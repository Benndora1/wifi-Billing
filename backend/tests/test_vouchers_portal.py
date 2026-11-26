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
from app.api.v1.vouchers import get_portal_throttler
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
from app.modules.radius.service import evaluate_access_request
from app.modules.vouchers.throttling import PortalRedeemThrottler


@pytest.fixture(scope="module")
def m8_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=2, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for Milestone 8 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m8_session_factory(m8_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m8_engine)


@pytest.fixture()
def m8_client(m8_session_factory: sessionmaker[Session]) -> TestClient:
    base = get_settings()
    enc_key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    settings = Settings(
        app_name="WiFiFlow M8 Test API",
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
    login_throttler = LoginThrottler(settings)
    portal_throttler = PortalRedeemThrottler(settings, max_attempts=6, window_seconds=300)
    app.dependency_overrides[get_db_session_factory] = lambda: m8_session_factory
    app.dependency_overrides[get_login_throttler] = lambda: login_throttler
    app.dependency_overrides[get_portal_throttler] = lambda: portal_throttler
    return TestClient(app)


@pytest.fixture()
def m8_two_isps(
    m8_client: TestClient,
    m8_session_factory: sessionmaker[Session],
) -> Iterator[dict[str, object]]:
    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m8-admin-{suffix}@example.com"
    owner_a_email = f"m8-owner-a-{suffix}@example.com"
    owner_b_email = f"m8-owner-b-{suffix}@example.com"
    plan_code = f"m8-plan-{suffix}"
    slug_a = f"m8-isp-a-{suffix}"
    slug_b = f"m8-isp-b-{suffix}"

    with m8_session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M8 Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        session.add(admin)
        session.flush()
        admin_id = admin.id

    admin_tok = m8_client.post(
        "/api/v1/auth/token", json={"email": admin_email, "password": password}
    ).json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    assert (
        m8_client.post(
            "/api/v1/platform/saas-plans",
            headers=admin_hdr,
            json={
                "code": plan_code,
                "name": "M8 Plan",
                "monthly_price": "4000.00",
                "currency_code": "KES",
            },
        ).status_code
        == 201
    )

    resp_a = m8_client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": f"M8 ISP A {suffix}",
            "slug": slug_a,
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_a_email,
            "owner_full_name": "M8 Owner A",
            "owner_password": password,
        },
    )
    resp_b = m8_client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": f"M8 ISP B {suffix}",
            "slug": slug_b,
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_b_email,
            "owner_full_name": "M8 Owner B",
            "owner_password": password,
        },
    )
    assert resp_a.status_code == 201 and resp_b.status_code == 201
    tenant_a_id = UUID(resp_a.json()["tenant"]["id"])
    tenant_b_id = UUID(resp_b.json()["tenant"]["id"])

    login_a = m8_client.post(
        "/api/v1/auth/token", json={"email": owner_a_email, "password": password}
    ).json()
    login_b = m8_client.post(
        "/api/v1/auth/token", json={"email": owner_b_email, "password": password}
    ).json()

    yield {
        "suffix": suffix,
        "admin_id": admin_id,
        "admin_hdr": admin_hdr,
        "tenant_a": tenant_a_id,
        "tenant_b": tenant_b_id,
        "slug_a": slug_a,
        "slug_b": slug_b,
        "hdr_a": {"Authorization": f"Bearer {login_a['access_token']}"},
        "hdr_b": {"Authorization": f"Bearer {login_b['access_token']}"},
    }

    cleanup_ctx = VerifiedPlatformAdminContext(
        actor_user_id=admin_id,
        reason=f"m8_cleanup_{suffix}",
    )
    with platform_admin_transaction(m8_session_factory, cleanup_ctx, record_audit=False) as session:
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
            "DELETE FROM public.vouchers WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.voucher_batches WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.package_snapshots WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.internet_packages WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.bandwidth_profiles WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.network_accounts WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.customers WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.router_credentials WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.routers WHERE tenant_id = ANY(:tids)",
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


def test_captive_portal_vouchers_radius_handoff_isolation_and_throttling(
    m8_client: TestClient,
    m8_session_factory: sessionmaker[Session],
    m8_two_isps: dict[str, object],
) -> None:
    suffix = str(m8_two_isps["suffix"])
    admin_id = m8_two_isps["admin_id"]
    admin_hdr = m8_two_isps["admin_hdr"]
    tenant_a_id = m8_two_isps["tenant_a"]
    slug_a = str(m8_two_isps["slug_a"])
    slug_b = str(m8_two_isps["slug_b"])
    hdr_a = m8_two_isps["hdr_a"]
    hdr_b = m8_two_isps["hdr_b"]
    assert isinstance(admin_id, UUID) and isinstance(tenant_a_id, UUID)
    assert isinstance(admin_hdr, dict) and isinstance(hdr_a, dict) and isinstance(hdr_b, dict)

    # 1. Setup Tenant A NAS, BandwidthProfile (2M up / 8M down), and InternetPackage (1 hr)
    nas_ip = "10.251.1.10"
    nas_secret = f"M8NasSecret_{suffix}"
    router_a = m8_client.post(
        "/api/v1/routers",
        headers=hdr_a,
        json={
            "name": "Hotspot GW",
            "management_host": nas_ip,
            "nas_identifier": f"m8-nas-{suffix}",
            "nas_ip_address": nas_ip,
            "api_username": "ro",
            "api_password": "RouterApiPass123!",
            "radius_shared_secret": nas_secret,
        },
    ).json()
    sync_res = m8_client.post(f"/api/v1/radius/routers/{router_a['id']}/sync-nas", headers=hdr_a)
    assert sync_res.status_code == 200

    bw_id = m8_client.post(
        "/api/v1/bandwidth-profiles",
        headers=hdr_a,
        json={
            "name": "8M/2M Hotspot",
            "code": f"8m2m-{suffix}",
            "download_kbps": 8000,
            "upload_kbps": 2000,
        },
    ).json()["id"]

    pkg_id = m8_client.post(
        "/api/v1/internet-packages",
        headers=hdr_a,
        json={
            "bandwidth_profile_id": bw_id,
            "name": "1 Hour Express",
            "code": f"1hr-{suffix}",
            "package_type": "TIME_BASED",
            "price": "50.00",
            "currency_code": "KES",
            "validity_minutes": 60,
        },
    ).json()["id"]

    # 2. Public portal config returns Tenant A branding & active package (no secrets!)
    portal_cfg = m8_client.get(f"/api/v1/portal/{slug_a}/config")
    assert portal_cfg.status_code == 200
    assert portal_cfg.json()["tenant_slug"] == slug_a
    assert len(portal_cfg.json()["packages"]) == 1
    assert portal_cfg.json()["packages"][0]["price"] == "50.00"

    # 3. Generate voucher batch of 3 vouchers; printable codes returned once
    batch_res = m8_client.post(
        "/api/v1/vouchers/batches",
        headers=hdr_a,
        json={
            "internet_package_id": pkg_id,
            "name": "Morning Batch",
            "code_prefix": "WF",
            "quantity": 3,
            "code_length": 10,
            "expires_at": (datetime.now(UTC) + timedelta(days=7)).isoformat(),
        },
    )
    assert batch_res.status_code == 201
    batch_id = batch_res.json()["batch"]["id"]
    codes = batch_res.json()["printable_codes"]
    assert len(codes) == 3

    # Listing vouchers returns masked code_hint ONLY (never raw codes or code_hash)
    listed = m8_client.get(f"/api/v1/vouchers/batches/{batch_id}/vouchers", headers=hdr_a)
    assert listed.status_code == 200
    assert codes[0] not in json.dumps(listed.json())
    assert "code_hash" not in json.dumps(listed.json())

    # Tenant B cannot see Tenant A's voucher batches
    assert m8_client.get("/api/v1/vouchers/batches", headers=hdr_b).json() == []

    # 4. Revoke voucher #2 so it cannot be redeemed
    v2_id = listed.json()[1]["id"]
    assert m8_client.post(f"/api/v1/vouchers/{v2_id}/revoke", headers=hdr_a).status_code == 200

    # 5. Cross-tenant redemption attempt: Tenant A's voucher on Tenant B's portal fails (400)
    cross_redeem = m8_client.post(
        f"/api/v1/portal/{slug_b}/vouchers/redeem",
        json={"code": codes[0]},
    )
    assert cross_redeem.status_code == 400

    # 6. Valid redemption on Tenant A's portal -> returns hotspot credentials & syncs RADIUS!
    redeem_ok = m8_client.post(
        f"/api/v1/portal/{slug_a}/vouchers/redeem",
        json={"code": codes[0], "phone_e164": "+254712345678", "mac_address": "11:22:33:44:55:66"},
    )
    assert redeem_ok.status_code == 200
    handoff = redeem_ok.json()
    assert handoff["rate_limit"] == "2000k/8000k"
    assert handoff["session_timeout_seconds"] == 3600

    # Verify FreeRADIUS Access-Request accepts the redeemed hotspot credentials immediately!
    aaa = evaluate_access_request(
        m8_session_factory,
        nas_ip=nas_ip,
        nas_secret=nas_secret,
        username=handoff["hotspot_username"],
        presented_password=handoff["hotspot_password"],
    )
    assert aaa.accepted is True
    assert aaa.reply_attributes["Mikrotik-Rate-Limit"] == "2000k/8000k"
    assert aaa.reply_attributes["Session-Timeout"] == "3600"

    # 7. Replay / double-redemption of the same voucher returns 409 Conflict!
    replay = m8_client.post(f"/api/v1/portal/{slug_a}/vouchers/redeem", json={"code": codes[0]})
    assert replay.status_code == 409

    # 8. Rate-limiting triggers 429 Too Many Requests on brute-force attempts
    statuses = [
        m8_client.post(
            f"/api/v1/portal/{slug_a}/vouchers/redeem",
            json={"code": f"INVALID{i}9999"},
        ).status_code
        for i in range(6)
    ]
    assert 429 in statuses

    # 9. Suspending Tenant A makes public captive portal return 404
    assert (
        m8_client.patch(
            f"/api/v1/platform/tenants/{tenant_a_id}/status",
            headers=admin_hdr,
            json={"status": "SUSPENDED", "reason": "test_portal_suspension"},
        ).status_code
        == 200
    )
    assert m8_client.get(f"/api/v1/portal/{slug_a}/config").status_code == 404

    # 10. Audit logs contain voucher events with ZERO raw codes or passwords
    admin_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="verify_m8_audits")
    with platform_admin_transaction(m8_session_factory, admin_ctx, record_audit=False) as session:
        logs = list(
            session.scalars(select(AuditLog).where(AuditLog.tenant_id == tenant_a_id)).all()
        )
        actions = {log.action for log in logs}
        assert "voucher.batch_created" in actions
        assert "voucher.redeemed" in actions
        serialized = json.dumps([log.metadata_json for log in logs])
        assert codes[0] not in serialized
        assert handoff["hotspot_password"] not in serialized
