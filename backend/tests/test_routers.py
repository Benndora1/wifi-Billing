import base64
import json
import os
from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.auth import get_login_throttler
from app.api.v1.routers import get_router_adapter
from app.core.config import Settings, get_settings
from app.core.encryption import (
    CredentialEncryptionError,
    build_credential_aad,
    decrypt_secret,
    encrypt_secret,
)
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    platform_admin_transaction,
)
from app.integrations.routers.base import RouterConnectionConfig, RouterHealthResult
from app.integrations.routers.mikrotik.adapter import MikroTikRouterAdapter
from app.main import create_app
from app.modules.audit.models import AuditLog
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler


class _FakeRouterAdapter:
    """Deterministic test adapter that records passed connection configs."""

    def __init__(self) -> None:
        self.last_config: RouterConnectionConfig | None = None
        self.next_result: RouterHealthResult = RouterHealthResult(
            reachable=True,
            status="ONLINE",
            latency_ms=14,
            cpu_load_pct=12,
            memory_used_pct=34,
            reported_identity="mikrotik-westlands-01",
            reported_version="7.16.2",
            identity_verified=True,
        )

    def check_health(self, config: RouterConnectionConfig) -> RouterHealthResult:
        self.last_config = config
        return self.next_result


@pytest.fixture(scope="module")
def m6_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=2, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for Milestone 6 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m6_session_factory(m6_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m6_engine)


@pytest.fixture()
def fake_adapter() -> _FakeRouterAdapter:
    return _FakeRouterAdapter()


@pytest.fixture()
def m6_client(
    m6_session_factory: sessionmaker[Session],
    fake_adapter: _FakeRouterAdapter,
) -> TestClient:
    base = get_settings()
    test_enc_key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    settings = Settings(
        app_name="WiFiFlow M6 Test API",
        app_env="test",
        database_url=base.database_url,
        redis_url="redis://127.0.0.1:1/0",
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        credential_encryption_key=test_enc_key,
        credential_key_version=1,
        router_healthcheck_timeout_seconds=1.0,
        cookie_secure=False,
        auth_expose_dev_tokens=True,
    )
    app = create_app(settings)
    throttler = LoginThrottler(settings)
    app.dependency_overrides[get_db_session_factory] = lambda: m6_session_factory
    app.dependency_overrides[get_login_throttler] = lambda: throttler
    app.dependency_overrides[get_router_adapter] = lambda: fake_adapter
    return TestClient(app)


@pytest.fixture()
def m6_two_isps(
    m6_client: TestClient,
    m6_session_factory: sessionmaker[Session],
) -> Iterator[dict[str, object]]:
    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m6-admin-{suffix}@example.com"
    owner_a_email = f"m6-owner-a-{suffix}@example.com"
    owner_b_email = f"m6-owner-b-{suffix}@example.com"
    plan_code = f"m6-plan-{suffix}"

    with m6_session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M6 Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        session.add(admin)
        session.flush()
        admin_id = admin.id

    admin_tok = m6_client.post(
        "/api/v1/auth/token", json={"email": admin_email, "password": password}
    ).json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    assert (
        m6_client.post(
            "/api/v1/platform/saas-plans",
            headers=admin_hdr,
            json={
                "code": plan_code,
                "name": "M6 Plan",
                "monthly_price": "3500.00",
                "currency_code": "KES",
            },
        ).status_code
        == 201
    )

    resp_a = m6_client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": f"M6 ISP A {suffix}",
            "slug": f"m6-isp-a-{suffix}",
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_a_email,
            "owner_full_name": "M6 Owner A",
            "owner_password": password,
        },
    )
    assert resp_a.status_code == 201
    tenant_a_id = UUID(resp_a.json()["tenant"]["id"])

    resp_b = m6_client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": f"M6 ISP B {suffix}",
            "slug": f"m6-isp-b-{suffix}",
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_b_email,
            "owner_full_name": "M6 Owner B",
            "owner_password": password,
        },
    )
    assert resp_b.status_code == 201
    tenant_b_id = UUID(resp_b.json()["tenant"]["id"])

    login_a = m6_client.post(
        "/api/v1/auth/token", json={"email": owner_a_email, "password": password}
    ).json()
    login_b = m6_client.post(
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
        reason=f"m6_cleanup_{suffix}",
    )
    with platform_admin_transaction(m6_session_factory, cleanup_ctx, record_audit=False) as session:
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
            "DELETE FROM network.router_health_metrics WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.router_credentials WHERE tenant_id = ANY(:tids)",
            "DELETE FROM network.routers WHERE tenant_id = ANY(:tids)",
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


def test_aead_credential_encryption_aad_binding_and_tamper_detection() -> None:
    key1 = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    key2 = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    tenant_a = uuid4()
    tenant_b = uuid4()
    router_id = uuid4()

    aad_a = build_credential_aad(
        tenant_id=tenant_a, router_id=router_id, credential_type="ROUTER_API", key_version=1
    )
    aad_b = build_credential_aad(
        tenant_id=tenant_b, router_id=router_id, credential_type="ROUTER_API", key_version=1
    )

    enc = encrypt_secret("SuperSecretRouterPass!", encoded_key=key1, key_version=1, aad=aad_a)
    assert decrypt_secret(
        ciphertext=enc.ciphertext, nonce=enc.nonce, encoded_key=key1, aad=aad_a
    ) == "SuperSecretRouterPass!"

    # Wrong key fails authentication
    with pytest.raises(CredentialEncryptionError):
        decrypt_secret(ciphertext=enc.ciphertext, nonce=enc.nonce, encoded_key=key2, aad=aad_a)

    # Cross-tenant AAD mismatch fails authentication
    with pytest.raises(CredentialEncryptionError):
        decrypt_secret(ciphertext=enc.ciphertext, nonce=enc.nonce, encoded_key=key1, aad=aad_b)

    # Tampered ciphertext fails authentication
    tampered = bytes([enc.ciphertext[0] ^ 0xFF]) + enc.ciphertext[1:]
    with pytest.raises(CredentialEncryptionError):
        decrypt_secret(ciphertext=tampered, nonce=enc.nonce, encoded_key=key1, aad=aad_a)


def test_real_mikrotik_adapter_handles_unreachable_router_gracefully() -> None:
    adapter = MikroTikRouterAdapter()
    # Port 1 on localhost is closed/refused; must return OFFLINE quickly without leaking password.
    result = adapter.check_health(
        RouterConnectionConfig(
            host="127.0.0.1",
            port=1,
            use_tls=True,
            username="wiflow-ro",
            password="NeverLeakThisSecretPassword!",
            timeout_seconds=0.5,
        )
    )
    assert result.reachable is False
    assert result.status == "OFFLINE"
    assert result.error_message is not None
    assert "NeverLeakThisSecretPassword!" not in result.error_message


def test_router_registration_redaction_isolation_rotation_health_and_audit(
    m6_client: TestClient,
    m6_session_factory: sessionmaker[Session],
    fake_adapter: _FakeRouterAdapter,
    m6_two_isps: dict[str, object],
) -> None:
    suffix = str(m6_two_isps["suffix"])
    admin_id = m6_two_isps["admin_id"]
    tenant_a_id = m6_two_isps["tenant_a"]
    hdr_a = m6_two_isps["hdr_a"]
    hdr_b = m6_two_isps["hdr_b"]
    assert isinstance(admin_id, UUID) and isinstance(tenant_a_id, UUID)
    assert isinstance(hdr_a, dict) and isinstance(hdr_b, dict)

    # 1. Tenant A creates a site and registers a MikroTik router
    site_id = m6_client.post(
        "/api/v1/network-sites",
        headers=hdr_a,
        json={"name": "Westlands Core", "code": f"wl-core-{suffix}"},
    ).json()["id"]

    api_secret_v1 = "InitialRouterApiPass99!"
    radius_secret_v1 = "InitialRadiusSharedSecret99!"
    nas_id = f"nas-wl-{suffix}"

    reg_res = m6_client.post(
        "/api/v1/routers",
        headers=hdr_a,
        json={
            "name": "Westlands CCR2004",
            "vendor": "MIKROTIK",
            "site_id": site_id,
            "model": "CCR2004-16G-2S+",
            "management_host": "10.200.0.10",
            "management_port": 8729,
            "use_tls": True,
            "identity_name": "mikrotik-westlands-01",
            "nas_identifier": nas_id,
            "nas_ip_address": "10.200.0.10",
            "api_username": "wiflow-ro",
            "api_password": api_secret_v1,
            "radius_shared_secret": radius_secret_v1,
        },
    )
    assert reg_res.status_code == 201
    router_body = reg_res.json()
    router_id = router_body["id"]

    # Router MUST NOT be marked ONLINE before a successful health check!
    assert router_body["status"] == "REGISTERED"
    assert router_body["last_seen_at"] is None

    # Secret redaction: NO plaintext secrets or ciphertext in API response!
    raw_json = json.dumps(router_body)
    assert api_secret_v1 not in raw_json
    assert radius_secret_v1 not in raw_json
    assert "secret_ciphertext" not in raw_json
    assert "secret_nonce" not in raw_json

    # 2. Duplicate NAS-Identifier across tenants must fail with 409 Conflict
    dup_nas = m6_client.post(
        "/api/v1/routers",
        headers=hdr_b,
        json={
            "name": "Hijack NAS",
            "management_host": "10.200.0.99",
            "nas_identifier": nas_id,
            "api_username": "ro",
            "api_password": "Password12345!",
            "radius_shared_secret": "SharedSecret12345!",
        },
    )
    assert dup_nas.status_code == 409

    # Tenant B cannot associate a router with Tenant A's site
    bad_site = m6_client.post(
        "/api/v1/routers",
        headers=hdr_b,
        json={
            "name": "Cross-Tenant Site Router",
            "site_id": site_id,
            "management_host": "10.200.0.98",
            "nas_identifier": f"nas-b-{suffix}",
            "api_username": "ro",
            "api_password": "Password12345!",
            "radius_shared_secret": "SharedSecret12345!",
        },
    )
    assert bad_site.status_code == 404

    # 3. Tenant B cannot view, rotate credentials, or health-check Tenant A's router
    assert m6_client.get("/api/v1/routers", headers=hdr_b).json() == []
    assert m6_client.get(f"/api/v1/routers/{router_id}", headers=hdr_b).status_code == 404
    assert (
        m6_client.post(f"/api/v1/routers/{router_id}/health-check", headers=hdr_b).status_code
        == 404
    )
    assert (
        m6_client.post(
            f"/api/v1/routers/{router_id}/credentials/rotate",
            headers=hdr_b,
            json={"credential_type": "ROUTER_API", "new_secret": "NewSecret12345!"},
        ).status_code
        == 404
    )

    # 4. Run health check (ONLINE) -> adapter receives decrypted v1 password, router becomes ONLINE
    hc1 = m6_client.post(f"/api/v1/routers/{router_id}/health-check", headers=hdr_a)
    assert hc1.status_code == 200
    assert hc1.json()["status"] == "ONLINE"
    assert fake_adapter.last_config is not None
    assert fake_adapter.last_config.password == api_secret_v1

    router_after_hc1 = m6_client.get(f"/api/v1/routers/{router_id}", headers=hdr_a).json()
    assert router_after_hc1["status"] == "ONLINE"
    assert router_after_hc1["last_seen_at"] is not None
    assert router_after_hc1["routeros_version"] == "7.16.2"

    # 5. Rotate ROUTER_API credential -> secret never exposed, next health check uses v2 password
    api_secret_v2 = "RotatedRouterApiPass88!"
    rot_res = m6_client.post(
        f"/api/v1/routers/{router_id}/credentials/rotate",
        headers=hdr_a,
        json={"credential_type": "ROUTER_API", "new_secret": api_secret_v2},
    )
    assert rot_res.status_code == 200
    assert api_secret_v2 not in json.dumps(rot_res.json())

    # Simulate timeout / OFFLINE on next check
    fake_adapter.next_result = RouterHealthResult(
        reachable=False,
        status="OFFLINE",
        latency_ms=1000,
        error_message="Router health check timed out.",
    )
    hc2 = m6_client.post(f"/api/v1/routers/{router_id}/health-check", headers=hdr_a)
    assert hc2.status_code == 200
    assert hc2.json()["status"] == "OFFLINE"
    assert fake_adapter.last_config.password == api_secret_v2

    metrics = m6_client.get(f"/api/v1/routers/{router_id}/health-metrics", headers=hdr_a).json()
    assert len(metrics) == 2

    # 6. Verify audit logs recorded all sensitive actions with ZERO plaintext secrets!
    admin_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="verify_m6_audits")
    with platform_admin_transaction(
        m6_session_factory, admin_ctx, record_audit=False
    ) as session:
        logs = list(
            session.scalars(select(AuditLog).where(AuditLog.tenant_id == tenant_a_id)).all()
        )
        actions = {log.action for log in logs}
        assert "network.router_registered" in actions
        assert "network.router_credential_rotated" in actions
        assert "network.router_health_checked" in actions
        serialized_meta = json.dumps([log.metadata_json for log in logs])
        assert api_secret_v1 not in serialized_meta
        assert api_secret_v2 not in serialized_meta
        assert radius_secret_v1 not in serialized_meta
