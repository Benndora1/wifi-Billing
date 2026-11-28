"""Milestone 11.7.6 integration tests: Incident & Alerting HTTP API, RBAC & dual-scope RLS."""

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
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.main import create_app
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import Role, TenantMembership, User, UserRole
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.monitoring.alerting_service import (
    decrypt_channel_secret,
    deliver_tenant_notifications,
)
from app.modules.monitoring.incident_service import (
    SignalDraft,
    upsert_incident_from_signal_in_tx,
)
from app.modules.monitoring.models import AlertChannel
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def m11_7_6_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=6, max_overflow=6)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.7.6 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_7_6_session_factory(m11_7_6_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_7_6_engine)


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
            assert role is not None, f"Seeded role {role_code!r} not found"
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


def _make_test_client(
    session_factory: sessionmaker[Session],
) -> tuple[TestClient, Settings]:
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M11.7.6 Incident & Alerting API",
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
    app.dependency_overrides[get_db_session_factory] = lambda: session_factory
    app.dependency_overrides[get_login_throttler] = lambda: LoginThrottler(settings)
    return TestClient(app), settings


def _seed_tenant_incident(
    session_factory: sessionmaker[Session],
    *,
    tenant_id: UUID,
    user_id: UUID,
    dedup_key: str,
    subsystem: str = "NETWORK",
    resource_type: str = "router",
    resource_id: str | None = None,
    severity: str = "HIGH",
    settings: Settings,
) -> UUID:
    ctx = VerifiedTenantContext(tenant_id=tenant_id, user_id=user_id, membership_id=UUID(int=0))
    rid = resource_id or str(uuid4())
    with tenant_scoped_transaction(session_factory, ctx) as session:
        inc, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tenant_id,
                dedup_key=dedup_key,
                source_subsystem=subsystem,
                category="ROUTER_OFFLINE",
                resource_type=resource_type,
                resource_id=rid,
                severity=severity,
                title=f"Router {rid[:8]} unreachable",
                summary="Health check failed consecutively.",
                evidence_json={"consecutive_failures": 3},
            ),
            settings=settings,
        )
        return inc.id


def test_m11_7_6_incident_lifecycle_scoped_suppression_rls_and_rbac(
    m11_7_6_session_factory: sessionmaker[Session],
) -> None:
    client, settings = _make_test_client(m11_7_6_session_factory)
    suffix = uuid4().hex[:8]
    pw = "StrongPass!12345"

    with m11_7_6_session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        ta = Tenant(name=f"m1176-a-{suffix}", slug=f"m1176-a-{suffix}", status="ACTIVE")
        tb = Tenant(name=f"m1176-b-{suffix}", slug=f"m1176-b-{suffix}", status="ACTIVE")
        session.add_all([ta, tb])
        session.flush()
        ta_id, tb_id = ta.id, tb.id

    owner_a_id = _seed_user_with_role(
        m11_7_6_session_factory,
        email=f"owner-a-{suffix}@example.com",
        password=pw,
        tenant_id=ta_id,
        role_code="isp_owner",
    )
    admin_a_id = _seed_user_with_role(
        m11_7_6_session_factory,
        email=f"admin-a-{suffix}@example.com",
        password=pw,
        tenant_id=ta_id,
        role_code="isp_admin",
    )
    _seed_user_with_role(
        m11_7_6_session_factory,
        email=f"netop-a-{suffix}@example.com",
        password=pw,
        tenant_id=ta_id,
        role_code="network_admin",
    )
    owner_b_id = _seed_user_with_role(
        m11_7_6_session_factory,
        email=f"owner-b-{suffix}@example.com",
        password=pw,
        tenant_id=tb_id,
        role_code="isp_owner",
    )

    h_owner_a = _login_headers(client, f"owner-a-{suffix}@example.com", pw, ta_id)
    h_admin_a = _login_headers(client, f"admin-a-{suffix}@example.com", pw, ta_id)
    h_netop_a = _login_headers(client, f"netop-a-{suffix}@example.com", pw, ta_id)
    h_owner_b = _login_headers(client, f"owner-b-{suffix}@example.com", pw, tb_id)

    inc_a1 = _seed_tenant_incident(
        m11_7_6_session_factory,
        tenant_id=ta_id,
        user_id=owner_a_id,
        dedup_key=f"net:r1:{suffix}",
        settings=settings,
    )
    inc_b1 = _seed_tenant_incident(
        m11_7_6_session_factory,
        tenant_id=tb_id,
        user_id=owner_b_id,
        dedup_key=f"net:rb:{suffix}",
        settings=settings,
    )

    # 1. Listing & cross-tenant RLS isolation
    res = client.get("/api/v1/ops/incidents", headers=h_admin_a)
    assert res.status_code == 200, res.text
    ids_a = {item["id"] for item in res.json()}
    assert str(inc_a1) in ids_a
    assert str(inc_b1) not in ids_a

    # Tenant B cannot read Tenant A's incident or events
    assert client.get(f"/api/v1/ops/incidents/{inc_a1}", headers=h_owner_b).status_code == 404
    assert (
        client.get(f"/api/v1/ops/incidents/{inc_a1}/events", headers=h_owner_b).status_code == 404
    )

    # 2. Independent RBAC: network_engineer has ops.read (if granted) or lacks ops.incidents.manage
    ack_forbidden = client.post(
        f"/api/v1/ops/incidents/{inc_a1}/acknowledge",
        json={"reason": "Should fail"},
        headers=h_netop_a,
    )
    assert ack_forbidden.status_code == 403

    # 3. Full incident lifecycle transitions via isp_admin (has ops.incidents.manage)
    r_ack = client.post(
        f"/api/v1/ops/incidents/{inc_a1}/acknowledge",
        json={"reason": "On-call acknowledged"},
        headers=h_admin_a,
    )
    assert r_ack.status_code == 200 and r_ack.json()["status"] == "ACKNOWLEDGED"

    r_inv = client.post(
        f"/api/v1/ops/incidents/{inc_a1}/investigate",
        json={"assigned_to_user_id": str(admin_a_id), "reason": "Checking BGP link"},
        headers=h_admin_a,
    )
    assert r_inv.status_code == 200
    assert r_inv.json()["status"] == "INVESTIGATING"
    assert r_inv.json()["assigned_to_user_id"] == str(admin_a_id)

    r_cmt = client.post(
        f"/api/v1/ops/incidents/{inc_a1}/comments",
        json={"comment": "Upstream fiber cut confirmed"},
        headers=h_admin_a,
    )
    assert r_cmt.status_code == 201 and r_cmt.json()["event_type"] == "COMMENTED"

    until = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    r_sup = client.post(
        f"/api/v1/ops/incidents/{inc_a1}/suppress",
        json={"suppressed_until": until, "reason": "Fiber splice maintenance window"},
        headers=h_admin_a,
    )
    assert r_sup.status_code == 200 and r_sup.json()["status"] == "SUPPRESSED"

    # Invalid transition on SUPPRESSED returns 409 incident_transition_error
    r_bad = client.post(
        f"/api/v1/ops/incidents/{inc_a1}/acknowledge",
        json={"reason": "Invalid state"},
        headers=h_admin_a,
    )
    assert r_bad.status_code == 409
    assert r_bad.json()["detail"]["code"] == "incident_transition_error"

    r_unsup = client.post(
        f"/api/v1/ops/incidents/{inc_a1}/unsuppress",
        json={"reason": "Maintenance finished early"},
        headers=h_admin_a,
    )
    assert r_unsup.status_code == 200 and r_unsup.json()["status"] == "OPEN"

    r_res = client.post(
        f"/api/v1/ops/incidents/{inc_a1}/resolve",
        json={"reason": "Link restored and stable"},
        headers=h_admin_a,
    )
    assert r_res.status_code == 200 and r_res.json()["status"] == "RESOLVED"

    r_reopen = client.post(
        f"/api/v1/ops/incidents/{inc_a1}/reopen",
        json={"reason": "Packet loss resumed"},
        headers=h_admin_a,
    )
    assert r_reopen.status_code == 200 and r_reopen.json()["status"] == "OPEN"

    assert (
        client.post(
            f"/api/v1/ops/incidents/{inc_a1}/resolve",
            json={"reason": "Replaced SFP transceiver"},
            headers=h_admin_a,
        ).status_code
        == 200
    )
    r_close = client.post(
        f"/api/v1/ops/incidents/{inc_a1}/close",
        json={"reason": "Post-mortem completed"},
        headers=h_admin_a,
    )
    assert r_close.status_code == 200 and r_close.json()["status"] == "CLOSED"

    # Terminal CLOSED state rejects comments with 409
    assert (
        client.post(
            f"/api/v1/ops/incidents/{inc_a1}/comments",
            json={"comment": "Too late"},
            headers=h_admin_a,
        ).status_code
        == 409
    )

    # Timeline preserves full append-only event audit
    r_ev = client.get(f"/api/v1/ops/incidents/{inc_a1}/events", headers=h_owner_a)
    assert r_ev.status_code == 200
    ev_types = [e["event_type"] for e in r_ev.json()]
    assert "DETECTED" in ev_types and "CLOSED" in ev_types and "COMMENTED" in ev_types

    # 4. Scoped maintenance suppression with L2 `truncated` indicator
    for idx in range(3):
        _seed_tenant_incident(
            m11_7_6_session_factory,
            tenant_id=ta_id,
            user_id=owner_a_id,
            dedup_key=f"net:scoped-{idx}:{suffix}",
            subsystem="NETWORK",
            settings=settings,
        )

    r_scoped1 = client.post(
        "/api/v1/ops/incidents/suppress-scoped",
        json={
            "source_subsystem": "NETWORK",
            "suppressed_until": until,
            "reason": "Core router firmware upgrade",
            "max_items": 2,
        },
        headers=h_admin_a,
    )
    assert r_scoped1.status_code == 200, r_scoped1.text
    body1 = r_scoped1.json()
    assert body1["suppressed_count"] == 2
    assert body1["truncated"] is True

    r_scoped2 = client.post(
        "/api/v1/ops/incidents/suppress-scoped",
        json={
            "source_subsystem": "NETWORK",
            "suppressed_until": until,
            "reason": "Core router firmware upgrade (batch 2)",
            "max_items": 10,
        },
        headers=h_admin_a,
    )
    assert r_scoped2.status_code == 200, r_scoped2.text
    body2 = r_scoped2.json()
    assert body2["suppressed_count"] == 1
    assert body2["truncated"] is False

    # Tenant B's incident must remain OPEN
    r_b1 = client.get(f"/api/v1/ops/incidents/{inc_b1}", headers=h_owner_b)
    assert r_b1.status_code == 200 and r_b1.json()["status"] == "OPEN"


def test_m11_7_6_alert_channels_write_only_secrets_inbox_and_platform_isolation(
    m11_7_6_session_factory: sessionmaker[Session],
) -> None:
    client, settings = _make_test_client(m11_7_6_session_factory)
    suffix = uuid4().hex[:8]
    pw = "StrongPass!12345"

    with m11_7_6_session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        ta = Tenant(name=f"m1176-al-{suffix}", slug=f"m1176-al-{suffix}", status="ACTIVE")
        session.add(ta)
        session.flush()
        ta_id = ta.id

    owner_id = _seed_user_with_role(
        m11_7_6_session_factory,
        email=f"al-owner-{suffix}@example.com",
        password=pw,
        tenant_id=ta_id,
        role_code="isp_owner",
    )
    _seed_user_with_role(
        m11_7_6_session_factory,
        email=f"al-admin-{suffix}@example.com",
        password=pw,
        tenant_id=ta_id,
        role_code="isp_admin",
    )
    _seed_user_with_role(
        m11_7_6_session_factory,
        email=f"al-plat-{suffix}@example.com",
        password=pw,
        tenant_id=None,
        role_code=None,
        is_platform_admin=True,
    )

    h_owner = _login_headers(client, f"al-owner-{suffix}@example.com", pw, ta_id)
    h_admin = _login_headers(client, f"al-admin-{suffix}@example.com", pw, ta_id)
    h_plat = _login_headers(client, f"al-plat-{suffix}@example.com", pw, None)

    # 1. isp_admin CANNOT manage alert channels (ops.alerts.manage is isp_owner ONLY)
    r_forbid = client.post(
        "/api/v1/ops/alerts/channels",
        json={
            "name": f"NOC Inbox {suffix}",
            "channel_type": "IN_APP",
            "min_severity": "LOW",
        },
        headers=h_admin,
    )
    assert r_forbid.status_code == 403

    # 2. isp_owner creates IN_APP channel and WEBHOOK channel with write-only secret
    r_inapp = client.post(
        "/api/v1/ops/alerts/channels",
        json={
            "name": f"NOC Inbox {suffix}",
            "channel_type": "IN_APP",
            "min_severity": "LOW",
        },
        headers=h_owner,
    )
    assert r_inapp.status_code == 201, r_inapp.text
    inapp_ch_id = r_inapp.json()["id"]

    # Duplicate channel name -> 409 alert_channel_conflict
    r_dup = client.post(
        "/api/v1/ops/alerts/channels",
        json={
            "name": f"NOC Inbox {suffix}",
            "channel_type": "IN_APP",
            "min_severity": "LOW",
        },
        headers=h_owner,
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["detail"]["code"] == "alert_channel_conflict"

    # Invalid quiet hours (start == end) -> 422 alert_configuration_error
    r_bad_qh = client.post(
        "/api/v1/ops/alerts/channels",
        json={
            "name": f"Bad QH {suffix}",
            "channel_type": "IN_APP",
            "config_json": {
                "quiet_hours": {"enabled": True, "start_hour_utc": 10, "end_hour_utc": 10}
            },
        },
        headers=h_owner,
    )
    assert r_bad_qh.status_code == 422
    assert r_bad_qh.json()["detail"]["code"] == "alert_configuration_error"

    secret_v1 = "whsec_initial_top_secret_value_12345"
    r_wh = client.post(
        "/api/v1/ops/alerts/channels",
        json={
            "name": f"Ops Webhook {suffix}",
            "channel_type": "WEBHOOK",
            "min_severity": "HIGH",
            "config_json": {"url": "https://alerts.example.com/hook"},
            "secret": secret_v1,
        },
        headers=h_owner,
    )
    assert r_wh.status_code == 201, r_wh.text
    wh_body = r_wh.json()
    wh_id = wh_body["id"]
    assert wh_body["has_secret"] is True
    assert wh_body["secret_key_version"] == 1
    assert secret_v1 not in r_wh.text
    assert "secret_ciphertext" not in wh_body
    assert "secret_nonce" not in wh_body

    # GET endpoints NEVER expose secret material
    r_get_wh = client.get(f"/api/v1/ops/alerts/channels/{wh_id}", headers=h_admin)
    assert r_get_wh.status_code == 200
    assert r_get_wh.json()["has_secret"] is True
    assert secret_v1 not in r_get_wh.text

    # Rotate secret via PATCH and verify AES-256-GCM AAD decryption matches rotated secret
    secret_v2 = "whsec_rotated_secret_value_67890"
    r_rot = client.patch(
        f"/api/v1/ops/alerts/channels/{wh_id}",
        json={"secret": secret_v2, "min_severity": "CRITICAL"},
        headers=h_owner,
    )
    assert r_rot.status_code == 200, r_rot.text
    assert secret_v2 not in r_rot.text
    assert r_rot.json()["min_severity"] == "CRITICAL"

    ctx = VerifiedTenantContext(tenant_id=ta_id, user_id=owner_id, membership_id=UUID(int=0))
    with tenant_scoped_transaction(m11_7_6_session_factory, ctx) as session:
        db_ch = session.get(AlertChannel, UUID(wh_id))
        assert db_ch is not None
        assert decrypt_channel_secret(channel=db_ch, settings=settings) == secret_v2

    # 3. Shared Tenant NOC Inbox & Notification Delivery Audit
    inc_id = _seed_tenant_incident(
        m11_7_6_session_factory,
        tenant_id=ta_id,
        user_id=owner_id,
        dedup_key=f"inbox-test:{suffix}",
        severity="HIGH",
        settings=settings,
    )
    deliver_tenant_notifications(
        m11_7_6_session_factory,
        settings=settings,
        tenant_ctx=ctx,
    )

    r_inbox = client.get("/api/v1/ops/alerts/inbox?unread_only=true", headers=h_admin)
    assert r_inbox.status_code == 200, r_inbox.text
    inbox_items = r_inbox.json()
    assert len(inbox_items) >= 1
    notif_id = inbox_items[0]["id"]
    assert inbox_items[0]["channel_id"] == inapp_ch_id
    assert inbox_items[0]["read_at"] is None

    r_read = client.post(f"/api/v1/ops/alerts/inbox/{notif_id}/read", headers=h_admin)
    assert r_read.status_code == 200
    assert r_read.json()["read_at"] is not None

    r_audit = client.get(
        f"/api/v1/ops/alerts/notifications?incident_id={inc_id}", headers=h_admin
    )
    assert r_audit.status_code == 200
    assert any(n["id"] == notif_id for n in r_audit.json())

    # 4. Platform Admin Isolation: tenant user gets 403; platform admin sees ONLY PLATFORM scope
    assert client.get("/api/v1/ops/platform/alerts/channels", headers=h_owner).status_code == 403

    r_plat_ch = client.post(
        "/api/v1/ops/platform/alerts/channels",
        json={
            "name": f"Platform NOC {suffix}",
            "channel_type": "IN_APP",
            "min_severity": "HIGH",
        },
        headers=h_plat,
    )
    assert r_plat_ch.status_code == 201, r_plat_ch.text
    plat_ch_id = r_plat_ch.json()["id"]
    assert r_plat_ch.json()["scope"] == "PLATFORM"
    assert r_plat_ch.json()["tenant_id"] is None

    r_plat_list = client.get("/api/v1/ops/platform/alerts/channels", headers=h_plat)
    assert r_plat_list.status_code == 200
    plat_ids = {c["id"] for c in r_plat_list.json()}
    assert plat_ch_id in plat_ids
    assert inapp_ch_id not in plat_ids
    assert wh_id not in plat_ids

    # Platform inbox never returns tenant notifications
    r_plat_inbox = client.get("/api/v1/ops/platform/alerts/inbox", headers=h_plat)
    assert r_plat_inbox.status_code == 200
    assert all(n["id"] != notif_id for n in r_plat_inbox.json())
