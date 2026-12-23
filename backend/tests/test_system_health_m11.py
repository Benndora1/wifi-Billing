import time
from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1 import health as health_api
from app.api.v1.auth import get_login_throttler
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import VerifiedPlatformAdminContext, platform_admin_transaction
from app.main import create_app
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.monitoring import health_service


@pytest.fixture(scope="module")
def m11_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=2, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.2 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_session_factory(m11_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_engine)


@pytest.fixture()
def m11_auth_context(
    m11_engine: Engine,
    m11_session_factory: sessionmaker[Session],
) -> Iterator[dict[str, object]]:
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M11.2 Health API",
        app_env="test",
        database_url=base.database_url,
        redis_url=base.redis_url,
        healthcheck_timeout_seconds=1.5,
        login_max_attempts_per_window=100,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        cookie_secure=False,
        auth_expose_dev_tokens=True,
    )
    app = create_app(settings)
    throttler = LoginThrottler(settings)
    app.dependency_overrides[get_db_session_factory] = lambda: m11_session_factory
    app.dependency_overrides[get_login_throttler] = lambda: throttler
    app.dependency_overrides[health_api.get_health_db_engine] = lambda: m11_engine
    client = TestClient(app)

    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m11-admin-{suffix}@example.com"
    owner_email = f"m11-owner-{suffix}@example.com"
    plan_code = f"m11-plan-{suffix}"
    slug = f"m11-isp-{suffix}"

    with m11_session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M11 Platform Admin",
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
            "name": "M11 Plan",
            "monthly_price": "5000.00",
            "currency_code": "KES",
        },
    ).json()["id"]

    t_res = client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": "M11 ISP",
            "slug": slug,
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_email,
            "owner_full_name": "Tenant Owner",
            "owner_password": password,
        },
    ).json()
    tenant_id = UUID(t_res["tenant"]["id"])

    owner_tok = client.post(
        "/api/v1/auth/token", json={"email": owner_email, "password": password}
    ).json()["access_token"]
    owner_hdr = {"Authorization": f"Bearer {owner_tok}"}

    yield {
        "app": app,
        "client": client,
        "settings": settings,
        "admin_hdr": admin_hdr,
        "owner_hdr": owner_hdr,
        "engine": m11_engine,
    }

    admin_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M11.2 test cleanup")
    with platform_admin_transaction(m11_session_factory, admin_ctx, record_audit=False) as session:
        for stmt in [
            "DELETE FROM public.tenant_subscriptions WHERE tenant_id = :tid",
            "DELETE FROM public.tenant_settings WHERE tenant_id = :tid",
            "DELETE FROM public.tenant_domains WHERE tenant_id = :tid",
            "DELETE FROM public.user_roles WHERE tenant_id = :tid",
            "DELETE FROM public.tenant_memberships WHERE tenant_id = :tid",
            "DELETE FROM audit.audit_logs WHERE tenant_id = :tid",
            "DELETE FROM public.tenants WHERE id = :tid",
        ]:
            session.execute(text(stmt), {"tid": tenant_id})
        session.execute(
            text("DELETE FROM public.saas_plans WHERE id = :pid"), {"pid": UUID(plan_id)}
        )


def test_m11_2_health_endpoints_auth_and_healthy_dependencies(
    m11_auth_context: dict[str, object],
) -> None:
    client = m11_auth_context["client"]
    admin_hdr = m11_auth_context["admin_hdr"]
    owner_hdr = m11_auth_context["owner_hdr"]
    assert isinstance(client, TestClient)
    assert isinstance(admin_hdr, dict) and isinstance(owner_hdr, dict)

    # 1. Unauthorized / ordinary tenant admin blocked from operational diagnostics
    assert client.get("/api/v1/health/dependencies").status_code == 401
    tenant_denied = client.get("/api/v1/health/dependencies", headers=owner_hdr)
    assert tenant_denied.status_code == 403
    assert tenant_denied.json()["detail"]["code"] == "PLATFORM_ADMIN_REQUIRED"

    # 2. Platform admin receives full operational diagnostics (all 5 components healthy)
    deps_res = client.get("/api/v1/health/dependencies", headers=admin_hdr)
    assert deps_res.status_code == 200
    body = deps_res.json()
    assert body["status"] == "HEALTHY"
    by_name = {c["name"]: c for c in body["components"]}
    assert set(by_name.keys()) == {
        "application",
        "postgresql",
        "sqlalchemy_pool",
        "redis",
        "background_infrastructure",
    }
    assert by_name["postgresql"]["status"] == "HEALTHY"
    assert by_name["postgresql"]["latency_ms"] is not None
    assert by_name["postgresql"]["last_successful_check"] is not None
    assert by_name["redis"]["status"] == "HEALTHY"
    assert by_name["redis"]["latency_ms"] is not None
    assert by_name["sqlalchemy_pool"]["details"]["pool_size"] >= 1
    assert by_name["background_infrastructure"]["status"] == "HEALTHY"

    # 3. Public readiness endpoint returns minimal sanitized state (no pool details/secrets)
    ready_res = client.get("/api/v1/health/ready")
    assert ready_res.status_code == 200
    ready_body = ready_res.json()
    assert ready_body["ready"] is True
    assert ready_body["status"] == "HEALTHY"
    assert all("details" not in c for c in ready_body["components"])


def test_m11_2_liveness_readiness_and_diagnostics_during_dependency_failures(
    m11_auth_context: dict[str, object],
    monkeypatch: MonkeyPatch,
) -> None:
    client = m11_auth_context["client"]
    admin_hdr = m11_auth_context["admin_hdr"]
    assert isinstance(client, TestClient) and isinstance(admin_hdr, dict)

    # Simulate PostgreSQL unavailable + Redis unavailable
    monkeypatch.setattr(
        health_api,
        "probe_postgresql",
        lambda _s, engine=None: health_service.ComponentHealth(
            name="postgresql",
            status="UNAVAILABLE",
            latency_ms=12.5,
            last_successful_check=None,
            error="postgresql check failed (OperationalError).",
        ),
    )
    monkeypatch.setattr(
        health_api,
        "probe_redis",
        lambda _s: health_service.ComponentHealth(
            name="redis",
            status="UNAVAILABLE",
            latency_ms=8.1,
            last_successful_check=None,
            error="redis check failed (ConnectionError).",
        ),
    )

    # Liveness MUST still return 200 OK during dependency failure!
    live_res = client.get("/api/v1/health/live")
    assert live_res.status_code == 200
    assert live_res.json()["status"] == "ok"

    # Readiness MUST return 503 UNAVAILABLE
    ready_res = client.get("/api/v1/health/ready")
    assert ready_res.status_code == 503
    assert ready_res.json()["ready"] is False
    assert ready_res.json()["status"] == "UNAVAILABLE"

    # Diagnostics MUST return 503 UNAVAILABLE with sanitized component errors
    deps_res = client.get("/api/v1/health/dependencies", headers=admin_hdr)
    assert deps_res.status_code == 503
    assert deps_res.json()["status"] == "UNAVAILABLE"


def test_m11_2_dependency_timeout_pool_exhaustion_and_error_sanitization() -> None:
    base = get_settings()

    # 1. Dependency timeout: slow check is bounded by timeout_seconds and does not hang
    import threading

    unblock_hung = threading.Event()
    hung_done = threading.Event()

    def _hung_probe() -> health_service.ComponentHealth:
        try:
            unblock_hung.wait(timeout=2.0)
            return health_service.ComponentHealth(
                name="redis",
                status="HEALTHY",
                latency_ms=2000.0,
                last_successful_check=datetime.now(UTC),
            )
        finally:
            hung_done.set()

    try:
        started = time.monotonic()
        timed_out = health_service._run_bounded(_hung_probe, timeout_seconds=0.15, name="redis")
        elapsed = time.monotonic() - started
        assert elapsed < 1.0
        assert timed_out.status == "UNAVAILABLE"
        assert timed_out.error == "redis check timed out."
    finally:
        unblock_hung.set()
        assert hung_done.wait(timeout=2.0)
        # Allow _wrapped's finally block to release the semaphore permit before next test
        time.sleep(0.05)

    # 2. Connection pool exhaustion: small QueuePool(1, max_overflow=0) with 1 checked-out conn
    tiny_engine = create_db_engine(base.database_url, pool_size=1, max_overflow=0)
    try:
        with tiny_engine.connect():
            pool_health = health_service.inspect_sqlalchemy_pool(tiny_engine)
            assert pool_health.status == "UNAVAILABLE"
            assert pool_health.error == "SQLAlchemy connection pool exhausted."
            assert pool_health.details is not None
            assert pool_health.details["checked_out"] == 1
            assert pool_health.details["total_capacity"] == 1
    finally:
        tiny_engine.dispose()

    # 3. Error sanitization: connection strings, passwords, and IPs never leak
    raw_err = OperationalError(
        "SELECT 1",
        {},
        Exception(
            "FATAL: password authentication failed for postgresql+psycopg://wiflow:SUPER_SECRET_PW@10.20.30.40:5432/wiflow"
        ),
    )
    sanitized_exc = health_service.sanitize_infra_error(raw_err, component="postgresql")
    assert "SUPER_SECRET_PW" not in sanitized_exc
    assert "10.20.30.40" not in sanitized_exc
    assert "postgresql+psycopg://" not in sanitized_exc
    assert sanitized_exc == "postgresql check failed (OperationalError)."

    sanitized_str = health_service.sanitize_infra_error(
        "Failed connecting to redis://:MY_REDIS_SECRET@192.168.1.50:6379/0",
        component="redis",
    )
    assert "MY_REDIS_SECRET" not in sanitized_str
    assert "192.168.1.50" not in sanitized_str
    assert "[REDACTED_URI]" in sanitized_str


def test_m11_2_bounded_probe_executor_retains_permits_until_underlying_futures_complete() -> None:
    """Prove timed-out probes keep semaphore permits until completion & bound submission queue."""
    import threading

    release_event = threading.Event()
    entered_lock = threading.Lock()
    entered_count = 0
    all_four_entered = threading.Event()

    def _blocking_probe() -> health_service.ComponentHealth:
        nonlocal entered_count
        with entered_lock:
            entered_count += 1
            if entered_count == health_service._MAX_CONCURRENT_PROBES:
                all_four_entered.set()
        release_event.wait(timeout=5.0)
        return health_service.ComponentHealth(
            name="redis",
            status="HEALTHY",
            latency_ms=10.0,
            last_successful_check=datetime.now(UTC),
        )

    try:
        # Fire 4 probes that time out at 0.08s while underlying futures remain blocked
        for _ in range(health_service._MAX_CONCURRENT_PROBES):
            res = health_service._run_bounded(_blocking_probe, timeout_seconds=0.08, name="redis")
            assert res.status == "UNAVAILABLE"
            assert res.error == "redis check timed out."

        assert all_four_entered.wait(timeout=2.0)

        # 5th probe MUST be immediately rejected (permit NOT prematurely released on timeout!)
        fifth_started = time.monotonic()
        fifth = health_service._run_bounded(_blocking_probe, timeout_seconds=0.5, name="redis")
        fifth_elapsed = time.monotonic() - fifth_started
        assert fifth.status == "UNAVAILABLE"
        assert fifth.error == "redis probe skipped (probe pool saturated)."
        assert fifth_elapsed < 0.1
        assert entered_count == health_service._MAX_CONCURRENT_PROBES
    finally:
        release_event.set()

    # Wait briefly for the 4 underlying futures to finish and release their permits
    deadline = time.monotonic() + 2.0
    recovered: health_service.ComponentHealth | None = None
    while time.monotonic() < deadline:
        candidate = health_service._run_bounded(
            lambda: health_service.ComponentHealth(
                name="redis",
                status="HEALTHY",
                latency_ms=1.0,
                last_successful_check=datetime.now(UTC),
            ),
            timeout_seconds=1.0,
            name="redis",
        )
        if candidate.status == "HEALTHY":
            recovered = candidate
            break
        time.sleep(0.05)

    assert recovered is not None and recovered.status == "HEALTHY"
