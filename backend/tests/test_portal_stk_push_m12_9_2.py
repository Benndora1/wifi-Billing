"""Milestone 12.9.2 real-PostgreSQL security, concurrency, and fail-closed throttling tests."""

import hashlib
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import pytest
import redis
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.payments import get_payment_adapter
from app.api.v1.vouchers import get_portal_payment_throttler
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    PublicPortalTenantContext,
    VerifiedTenantContext,
    public_portal_tenant_transaction,
    tenant_scoped_transaction,
)
from app.integrations.payments.base import (
    GatewayCredentialsConfig,
    ParsedPaymentCallback,
    ProviderInitiationResult,
    ProviderStatusResult,
    StkPushRequest,
)
from app.integrations.payments.mpesa.daraja import DarajaMpesaAdapter
from app.main import create_app
from app.modules.audit.models import AuditLog
from app.modules.customers.models import Customer
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import User
from app.modules.identity.security import hash_password
from app.modules.packages.models import BandwidthProfile, InternetPackage
from app.modules.payments.models import (
    PaymentIntent,
    PaymentReconciliation,
)
from app.modules.payments.service import (
    initiate_portal_stk_push_payment,
    register_gateway_account,
)
from app.modules.tenants.models import Tenant
from app.modules.vouchers.throttling import (
    PortalPaymentThrottler,
    PortalRateLimiterUnavailableError,
)


class _RecordingStkAdapter:
    """Thread-safe stub Daraja adapter verifying external I/O occurs outside DB transactions."""

    def __init__(
        self,
        *,
        mode: str = "accept",
        delay_seconds: float = 0.0,
        verify_lock_released_engine: Engine | None = None,
        lock_key: int | None = None,
    ) -> None:
        self.mode = mode
        self.delay_seconds = delay_seconds
        self.verify_lock_released_engine = verify_lock_released_engine
        self.lock_key = lock_key
        self.calls: list[StkPushRequest] = []
        self.lock_was_free_during_call: bool | None = None
        self._lock = threading.Lock()

    def initiate_stk_push(
        self,
        config: GatewayCredentialsConfig,
        request: StkPushRequest,
    ) -> ProviderInitiationResult:
        with self._lock:
            self.calls.append(request)

        # Prove TX 1 committed and released its advisory lock BEFORE external Daraja I/O.
        if self.verify_lock_released_engine is not None and self.lock_key is not None:
            with self.verify_lock_released_engine.connect() as conn:
                acquired = bool(
                    conn.execute(
                        text("SELECT pg_try_advisory_xact_lock(:k)"),
                        {"k": self.lock_key},
                    ).scalar_one()
                )
                conn.rollback()
                self.lock_was_free_during_call = acquired

        if self.delay_seconds > 0:
            time.sleep(self.delay_seconds)

        if self.mode == "accept":
            return ProviderInitiationResult(
                accepted=True,
                checkout_request_id=f"ws_CO_{uuid4().hex[:12]}",
                merchant_request_id=f"mr_{uuid4().hex[:8]}",
                response_code="0",
                response_description="Success. Request accepted for processing",
                ambiguous=False,
            )
        if self.mode == "reject":
            return ProviderInitiationResult(
                accepted=False,
                response_code="400",
                error_message="Invalid PhoneNumber",
                ambiguous=False,
            )
        if self.mode == "ambiguous":
            return ProviderInitiationResult(
                accepted=False,
                error_message="Daraja STK initiation failed: ReadTimeout",
                ambiguous=True,
            )
        raise RuntimeError("Unexpected adapter exception")

    def query_transaction_status(
        self, config: GatewayCredentialsConfig, checkout_request_id: str
    ) -> ProviderStatusResult:
        return ProviderStatusResult(reachable=True, settled=False, failed=False)

    def parse_stk_callback(self, raw_payload: dict[str, Any]) -> ParsedPaymentCallback:
        raise NotImplementedError


@pytest.fixture(scope="module")
def m12_9_2_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=10, max_overflow=10)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M12.9.2 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m12_9_2_session_factory(m12_9_2_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m12_9_2_engine)


def _make_settings(
    base: Settings,
    *,
    app_env: str = "test",
    redis_url: str | None = None,
) -> Settings:
    enc_key = (
        "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE="
        if app_env.lower() == "production"
        else base.credential_encryption_key
    )
    return Settings(
        app_name="WiFiFlow M12.9.2 Portal STK",
        app_env=app_env,
        database_url=base.database_url,
        redis_url=redis_url or base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        credential_encryption_key=enc_key,
        credential_key_version=base.credential_key_version,
        cookie_secure=False,
    )


def _seed_tenant_with_package_and_gateway(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    suffix: str,
    tenant_status: str = "ACTIVE",
    package_status: str = "ACTIVE",
    with_gateway: bool = True,
    price: Decimal = Decimal("150.00"),
) -> tuple[UUID, str, UUID, UUID]:
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        slug = f"portal-{suffix}"
        tenant = Tenant(
            name=f"Portal ISP {suffix}",
            slug=slug,
            status=tenant_status,
            currency_code="KES",
        )
        session.add(tenant)
        session.flush()
        user = User(
            email=f"owner-{suffix}@example.com",
            password_hash=hash_password("StrongPass!12345"),
            full_name="Owner",
            is_active=True,
        )
        session.add(user)
        session.flush()
        tenant_id, user_id = tenant.id, user.id

    ctx = VerifiedTenantContext(tenant_id=tenant_id, user_id=user_id, membership_id=UUID(int=0))
    with tenant_scoped_transaction(session_factory, ctx) as session:
        bw = BandwidthProfile(
            tenant_id=tenant_id,
            name=f"10M-{suffix}",
            code=f"BW-{suffix[:8]}",
            download_kbps=10000,
            upload_kbps=5000,
            status="ACTIVE",
        )
        session.add(bw)
        session.flush()
        pkg = InternetPackage(
            tenant_id=tenant_id,
            bandwidth_profile_id=bw.id,
            name=f"Daily Pass {suffix[:4]}",
            code=f"PKG-{suffix[:8]}",
            package_type="TIME_BASED",
            price=price,
            currency_code="KES",
            validity_minutes=1440,
            status=package_status,
        )
        session.add(pkg)
        session.flush()
        pkg_id = pkg.id

    if with_gateway:
        register_gateway_account(
            session_factory,
            settings=settings,
            tenant_ctx=ctx,
            provider_code="MPESA_DARAJA",
            environment="SANDBOX",
            shortcode="174379",
            shortcode_type="PAYBILL",
            callback_base_url="https://api.example.com",
            consumer_key="ck-test",
            consumer_secret="cs-test",
            passkey="pk-test",
        )

    return tenant_id, slug, pkg_id, user_id


def test_m12_9_2_isolation_registered_customer_safety_audit_and_outcomes(
    m12_9_2_engine: Engine,
    m12_9_2_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = _make_settings(base, app_env="test", redis_url="redis://127.0.0.1:1/0")
    suffix = uuid4().hex[:8]

    ta_id, slug_a, pkg_a_id, user_a_id = _seed_tenant_with_package_and_gateway(
        m12_9_2_session_factory, settings=settings, suffix=f"a-{suffix}"
    )
    _, _slug_b, pkg_b_id, _ = _seed_tenant_with_package_and_gateway(
        m12_9_2_session_factory, settings=settings, suffix=f"b-{suffix}"
    )
    _, slug_inactive, pkg_inact_t, _ = _seed_tenant_with_package_and_gateway(
        m12_9_2_session_factory,
        settings=settings,
        suffix=f"inact-{suffix}",
        tenant_status="SUSPENDED",
    )
    _, slug_draft, pkg_draft_id, _ = _seed_tenant_with_package_and_gateway(
        m12_9_2_session_factory,
        settings=settings,
        suffix=f"draft-{suffix}",
        package_status="DRAFT",
    )
    _, slug_nogw, pkg_nogw_id, _ = _seed_tenant_with_package_and_gateway(
        m12_9_2_session_factory,
        settings=settings,
        suffix=f"nogw-{suffix}",
        with_gateway=False,
    )

    # Seed an existing REGISTERED customer in Tenant A with the same phone number
    ctx_a = VerifiedTenantContext(tenant_id=ta_id, user_id=user_a_id, membership_id=UUID(int=0))
    phone = "+254712345678"
    with tenant_scoped_transaction(m12_9_2_session_factory, ctx_a) as session:
        reg_customer = Customer(
            tenant_id=ta_id,
            full_name="Existing Registered Subscriber",
            primary_phone_e164=phone,
            customer_type="REGISTERED",
            status="ACTIVE",
        )
        session.add(reg_customer)
        session.flush()
        reg_customer_id = reg_customer.id

    idem_ok = f"idem-ok-{suffix}"
    lock_digest = hashlib.blake2b(
        f"wiflow:stk_idem:{ta_id}:{idem_ok}".encode(), digest_size=8
    ).digest()
    lock_key = int.from_bytes(lock_digest, byteorder="big", signed=True)

    adapter = _RecordingStkAdapter(
        mode="accept",
        verify_lock_released_engine=m12_9_2_engine,
        lock_key=lock_key,
    )
    throttler = PortalPaymentThrottler(
        settings, ip_max_attempts=50, phone_max_attempts=50, window_seconds=300
    )

    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db_session_factory] = lambda: m12_9_2_session_factory
    app.dependency_overrides[get_payment_adapter] = lambda: adapter
    app.dependency_overrides[get_portal_payment_throttler] = lambda: throttler
    client = TestClient(app)

    # 1. Extra tampered fields (price/currency/gateway) rejected with 422
    r_tamper = client.post(
        f"/api/v1/portal/{slug_a}/payments/stk-push",
        headers={"Idempotency-Key": f"tamper-{suffix}"},
        json={
            "internet_package_id": str(pkg_a_id),
            "payer_phone_e164": phone,
            "expected_amount": "1.00",
        },
    )
    assert r_tamper.status_code == 422

    # 2. Cross-tenant package rejected with 404
    r_cross = client.post(
        f"/api/v1/portal/{slug_a}/payments/stk-push",
        headers={"Idempotency-Key": f"cross-{suffix}"},
        json={"internet_package_id": str(pkg_b_id), "payer_phone_e164": phone},
    )
    assert r_cross.status_code == 404

    # 3. Inactive tenant, inactive package, and missing gateway
    assert (
        client.post(
            f"/api/v1/portal/{slug_inactive}/payments/stk-push",
            headers={"Idempotency-Key": f"inact-{suffix}"},
            json={"internet_package_id": str(pkg_inact_t), "payer_phone_e164": phone},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/portal/{slug_draft}/payments/stk-push",
            headers={"Idempotency-Key": f"draft-{suffix}"},
            json={"internet_package_id": str(pkg_draft_id), "payer_phone_e164": phone},
        ).status_code
        == 404
    )
    r_nogw = client.post(
        f"/api/v1/portal/{slug_nogw}/payments/stk-push",
        headers={"Idempotency-Key": f"nogw-{suffix}"},
        json={"internet_package_id": str(pkg_nogw_id), "payer_phone_e164": phone},
    )
    assert r_nogw.status_code == 503
    assert r_nogw.json()["detail"]["code"] == "PORTAL_PAYMENT_UNAVAILABLE"

    # 4. Successful STK Push: server-authoritative amount, isolated GUEST customer,
    #    no DB transaction held during Daraja call, and actor_user_id=None audit log
    r_ok = client.post(
        f"/api/v1/portal/{slug_a}/payments/stk-push",
        headers={"Idempotency-Key": idem_ok},
        json={
            "internet_package_id": str(pkg_a_id),
            "payer_phone_e164": phone,
            "mac_address": "aa:bb:cc:dd:ee:ff",
        },
    )
    assert r_ok.status_code == 201, r_ok.text
    body = r_ok.json()
    assert body["status"] == "PENDING_CONFIRMATION"
    assert Decimal(body["expected_amount"]) == Decimal("150.00")
    assert body["currency_code"] == "KES"
    assert "customer_id" not in body
    assert "gateway_account_id" not in body
    assert adapter.lock_was_free_during_call is True

    intent_id = UUID(body["payment_intent_id"])
    with tenant_scoped_transaction(m12_9_2_session_factory, ctx_a) as session:
        intent = session.get(PaymentIntent, intent_id)
        assert intent is not None
        assert intent.customer_id is not None
        assert intent.customer_id != reg_customer_id
        guest = session.get(Customer, intent.customer_id)
        assert guest is not None and guest.customer_type == "GUEST"

        audit = session.scalar(
            select(AuditLog).where(
                AuditLog.action == "portal.stk_push_initiated",
                AuditLog.resource_id == str(intent_id),
            )
        )
        assert audit is not None
        assert audit.actor_user_id is None
        assert audit.metadata_json["actor_type"] == "CAPTIVE_PORTAL_GUEST"

    # 5. Idempotency fingerprint mismatch -> 409
    r_mismatch = client.post(
        f"/api/v1/portal/{slug_a}/payments/stk-push",
        headers={"Idempotency-Key": idem_ok},
        json={"internet_package_id": str(pkg_a_id), "payer_phone_e164": "+254799999999"},
    )
    assert r_mismatch.status_code == 409

    # 6. Definitive Daraja rejection -> FAILED
    adapter.mode = "reject"
    r_rej = client.post(
        f"/api/v1/portal/{slug_a}/payments/stk-push",
        headers={"Idempotency-Key": f"rej-{suffix}"},
        json={"internet_package_id": str(pkg_a_id), "payer_phone_e164": phone},
    )
    assert r_rej.status_code == 201
    assert r_rej.json()["status"] == "FAILED"

    # 7. Ambiguous network failure -> RECONCILIATION_REQUIRED + PaymentReconciliation row
    adapter.mode = "ambiguous"
    r_amb = client.post(
        f"/api/v1/portal/{slug_a}/payments/stk-push",
        headers={"Idempotency-Key": f"amb-{suffix}"},
        json={"internet_package_id": str(pkg_a_id), "payer_phone_e164": phone},
    )
    assert r_amb.status_code == 201
    assert r_amb.json()["status"] == "RECONCILIATION_REQUIRED"
    amb_id = UUID(r_amb.json()["payment_intent_id"])
    with tenant_scoped_transaction(m12_9_2_session_factory, ctx_a) as session:
        recon = session.scalar(
            select(PaymentReconciliation).where(PaymentReconciliation.payment_intent_id == amb_id)
        )
        assert recon is not None and recon.status == "OPEN"

    # 8. Crash between TX1 and Daraja -> intent stays INITIATING; retry does NOT call Daraja
    crash_idem = f"crash-{suffix}"
    calls_before = len(adapter.calls)
    with pytest.raises(RuntimeError, match="Simulated crash"):
        initiate_portal_stk_push_payment(
            m12_9_2_session_factory,
            settings=settings,
            adapter=adapter,
            tenant_slug=slug_a,
            idempotency_key=crash_idem,
            internet_package_id=pkg_a_id,
            payer_phone_e164=phone,
            _crash_after_tx1=True,
        )
    assert len(adapter.calls) == calls_before

    replayed_res = initiate_portal_stk_push_payment(
        m12_9_2_session_factory,
        settings=settings,
        adapter=adapter,
        tenant_slug=slug_a,
        idempotency_key=crash_idem,
        internet_package_id=pkg_a_id,
        payer_phone_e164=phone,
    )
    assert replayed_res.intent.status == "INITIATING"
    assert replayed_res.status_token is None and replayed_res.claim_token is None
    assert len(adapter.calls) == calls_before


def test_m12_9_2_concurrent_idempotency_and_distinct_purchases_real_postgres(
    m12_9_2_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = _make_settings(base, app_env="test")
    suffix = uuid4().hex[:8]

    ta_id, slug_a, pkg_a_id, _ = _seed_tenant_with_package_and_gateway(
        m12_9_2_session_factory, settings=settings, suffix=f"conc-{suffix}"
    )

    # 1. Five concurrent identical Idempotency-Key requests -> 1 Daraja call, 1 intent, 1 guest
    shared_idem = f"conc-same-{suffix}"
    adapter_same = _RecordingStkAdapter(mode="accept", delay_seconds=0.1)

    def _run_same(_idx: int) -> UUID:
        res = initiate_portal_stk_push_payment(
            m12_9_2_session_factory,
            settings=settings,
            adapter=adapter_same,
            tenant_slug=slug_a,
            idempotency_key=shared_idem,
            internet_package_id=pkg_a_id,
            payer_phone_e164="+254711000111",
        )
        return res.intent.id

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(_run_same, range(5)))

    assert len(set(results)) == 1
    assert len(adapter_same.calls) == 1

    portal_ctx = PublicPortalTenantContext(tenant_id=ta_id, tenant_slug=slug_a)
    with public_portal_tenant_transaction(m12_9_2_session_factory, portal_ctx) as session:
        guests = list(
            session.scalars(
                select(Customer).where(
                    Customer.tenant_id == ta_id,
                    Customer.primary_phone_e164 == "+254711000111",
                )
            ).all()
        )
        assert len(guests) == 1

    # 2. Three concurrent distinct purchases -> 3 intents, 3 isolated GUEST customers
    adapter_distinct = _RecordingStkAdapter(mode="accept")

    def _run_distinct(idx: int) -> UUID:
        res = initiate_portal_stk_push_payment(
            m12_9_2_session_factory,
            settings=settings,
            adapter=adapter_distinct,
            tenant_slug=slug_a,
            idempotency_key=f"conc-dist-{idx}-{suffix}",
            internet_package_id=pkg_a_id,
            payer_phone_e164=f"+25472200010{idx}",
        )
        return res.intent.id

    with ThreadPoolExecutor(max_workers=3) as pool:
        distinct_ids = list(pool.map(_run_distinct, range(3)))

    assert len(set(distinct_ids)) == 3
    assert len(adapter_distinct.calls) == 3


def test_m12_9_2_redis_fail_closed_in_production_and_dev_fallback(
    m12_9_2_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    suffix = uuid4().hex[:8]
    dead_redis_url = "redis://127.0.0.1:1/0"

    # Seed tenant with test settings
    seed_settings = _make_settings(base, app_env="test")
    _, slug, pkg_id, _ = _seed_tenant_with_package_and_gateway(
        m12_9_2_session_factory, settings=seed_settings, suffix=f"rl-{suffix}"
    )

    # 1. Production mode with unavailable Redis -> HTTP 503 PORTAL_RATE_LIMITER_UNAVAILABLE
    prod_settings = _make_settings(base, app_env="production", redis_url=dead_redis_url)
    prod_throttler = PortalPaymentThrottler(prod_settings)
    adapter = _RecordingStkAdapter(mode="accept")
    prod_app = create_app(prod_settings)
    prod_app.dependency_overrides[get_settings] = lambda: prod_settings
    prod_app.dependency_overrides[get_db_session_factory] = lambda: m12_9_2_session_factory
    prod_app.dependency_overrides[get_payment_adapter] = lambda: adapter
    prod_app.dependency_overrides[get_portal_payment_throttler] = lambda: prod_throttler
    prod_client = TestClient(prod_app)

    r_503 = prod_client.post(
        f"/api/v1/portal/{slug}/payments/stk-push",
        headers={"Idempotency-Key": f"prod-rl-{suffix}"},
        json={"internet_package_id": str(pkg_id), "payer_phone_e164": "+254733000111"},
    )
    assert r_503.status_code == 503
    assert r_503.json()["detail"]["code"] == "PORTAL_RATE_LIMITER_UNAVAILABLE"
    assert len(adapter.calls) == 0

    # 2. Non-production mode with unavailable Redis -> memory fallback enforces phone limit (3/5m)
    dev_settings = _make_settings(base, app_env="test", redis_url=dead_redis_url)
    dev_throttler = PortalPaymentThrottler(
        dev_settings, ip_max_attempts=10, phone_max_attempts=3, window_seconds=300
    )
    dev_app = create_app(dev_settings)
    dev_app.dependency_overrides[get_settings] = lambda: dev_settings
    dev_app.dependency_overrides[get_db_session_factory] = lambda: m12_9_2_session_factory
    dev_app.dependency_overrides[get_payment_adapter] = lambda: adapter
    dev_app.dependency_overrides[get_portal_payment_throttler] = lambda: dev_throttler
    dev_client = TestClient(dev_app)

    for idx in range(3):
        r = dev_client.post(
            f"/api/v1/portal/{slug}/payments/stk-push",
            headers={"Idempotency-Key": f"dev-rl-{idx}-{suffix}"},
            json={"internet_package_id": str(pkg_id), "payer_phone_e164": "+254744000111"},
        )
        assert r.status_code == 201, r.text

    r_429 = dev_client.post(
        f"/api/v1/portal/{slug}/payments/stk-push",
        headers={"Idempotency-Key": f"dev-rl-4-{suffix}"},
        json={"internet_package_id": str(pkg_id), "payer_phone_e164": "+254744000111"},
    )
    assert r_429.status_code == 429
    assert r_429.json()["detail"]["code"] == "PORTAL_RATE_LIMITED"


def test_m12_9_2_m1_hashed_phone_keys_and_l2_atomic_redis_fixed_window() -> None:
    base = get_settings()
    settings = _make_settings(base, app_env="production")
    throttler = PortalPaymentThrottler(
        settings, ip_max_attempts=5, phone_max_attempts=3, window_seconds=300
    )

    phone = "+254712345678"
    ip_a, phone_a = throttler.build_rate_limit_keys(
        client_ip="198.51.100.10", tenant_slug="tenant-a", normalized_phone_e164=phone
    )
    _, phone_b = throttler.build_rate_limit_keys(
        client_ip="198.51.100.10", tenant_slug="tenant-b", normalized_phone_e164=phone
    )

    # M1: Raw phone number or local digits must NEVER appear in Redis keys; tenant-scoped hash.
    assert "254712345678" not in phone_a
    assert "712345678" not in phone_a
    assert phone_a != phone_b
    assert ip_a.startswith("wiflow:portal:stk:ip:tenant-a:")

    # L2: Atomic Redis Lua fixed-window behavior (if local Redis is reachable) + fail-closed check.
    try:
        r_client = redis.Redis.from_url(base.redis_url, socket_connect_timeout=1.0)
        r_client.ping()
        redis_up = True
    except redis.RedisError:
        redis_up = False
        r_client = None

    if redis_up and r_client is not None:
        slug = f"lua-{uuid4().hex[:8]}"
        ip = "198.51.100.42"
        k_ip, k_phone = throttler.build_rate_limit_keys(
            client_ip=ip, tenant_slug=slug, normalized_phone_e164=phone
        )
        try:
            assert not throttler.is_throttled(
                client_ip=ip, tenant_slug=slug, normalized_phone_e164=phone
            )
            ttl_first = int(r_client.ttl(k_phone))  # type: ignore[arg-type]
            assert 1 <= ttl_first <= 300
            assert not throttler.is_throttled(
                client_ip=ip, tenant_slug=slug, normalized_phone_e164=phone
            )
            assert not throttler.is_throttled(
                client_ip=ip, tenant_slug=slug, normalized_phone_e164=phone
            )
            assert throttler.is_throttled(
                client_ip=ip, tenant_slug=slug, normalized_phone_e164=phone
            )
            ttl_after = int(r_client.ttl(k_phone))  # type: ignore[arg-type]
            assert ttl_after <= ttl_first
        finally:
            r_client.delete(k_ip, k_phone)
            r_client.close()  # type: ignore[no-untyped-call]

    # Production malformed Redis response fails closed
    class _BrokenEvalRedis:
        def eval(self, *_args: Any, **_kwargs: Any) -> Any:
            return "unexpected"

        def close(self) -> None:
            return None

    with (
        patch.object(throttler, "_redis_client", return_value=_BrokenEvalRedis()),
        pytest.raises(PortalRateLimiterUnavailableError),
    ):
        throttler.is_throttled(
            client_ip="198.51.100.10", tenant_slug="tenant-a", normalized_phone_e164=phone
        )


def test_m12_9_2_m2_daraja_all_nine_response_classifications() -> None:
    adapter = DarajaMpesaAdapter()
    cfg = GatewayCredentialsConfig(
        environment="SANDBOX",
        shortcode="174379",
        shortcode_type="PAYBILL",
        consumer_key="ck",
        consumer_secret="cs",
        passkey="pk",
        callback_url="https://api.example.com/cb",
        timeout_seconds=2.0,
    )
    req = StkPushRequest(
        amount=Decimal("100.00"),
        currency_code="KES",
        payer_phone_e164="+254712345678",
        account_reference="WF12345",
        transaction_desc="WiFi Daily",
    )

    def _run_with_response(response_or_exc: httpx.Response | Exception) -> ProviderInitiationResult:
        class _FakeClient:
            def __init__(self, **_kwargs: Any) -> None:
                pass

            def __enter__(self) -> "_FakeClient":
                return self

            def __exit__(self, *_args: Any) -> None:
                return None

            def post(self, *_args: Any, **_kwargs: Any) -> httpx.Response:
                if isinstance(response_or_exc, Exception):
                    raise response_or_exc
                return response_or_exc

        with (
            patch.object(adapter, "_fetch_oauth_token", return_value="tok-123"),
            patch("app.integrations.payments.mpesa.daraja.httpx.Client", _FakeClient),
        ):
            return adapter.initiate_stk_push(cfg, req)

    # 1. HTTP 200 valid acceptance
    r1 = _run_with_response(
        httpx.Response(
            200,
            json={
                "ResponseCode": "0",
                "CheckoutRequestID": "ws_CO_12345",
                "MerchantRequestID": "mr_123",
                "ResponseDescription": "Success",
            },
        )
    )
    assert r1.accepted is True and r1.ambiguous is False and r1.checkout_request_id == "ws_CO_12345"

    # 2. HTTP 200 explicit provider rejection
    r2 = _run_with_response(
        httpx.Response(200, json={"ResponseCode": "500.001.1001", "errorMessage": "Invalid phone"})
    )
    assert r2.accepted is False and r2.ambiguous is False

    # 3. HTTP 200 invalid JSON
    r3 = _run_with_response(httpx.Response(200, content=b"<html>gateway glitch</html>"))
    assert r3.accepted is False and r3.ambiguous is True

    # 4. HTTP 200 non-dictionary JSON body
    r4 = _run_with_response(httpx.Response(200, json=["unexpected", "list"]))
    assert r4.accepted is False and r4.ambiguous is True

    # 5. HTTP 200 missing/blank ResponseCode
    r5 = _run_with_response(httpx.Response(200, json={"ResponseDescription": "Incomplete"}))
    assert r5.accepted is False and r5.ambiguous is True

    # 6. HTTP 200 ResponseCode == "0" without CheckoutRequestID
    r6 = _run_with_response(httpx.Response(200, json={"ResponseCode": "0"}))
    assert r6.accepted is False and r6.ambiguous is True

    # 7. HTTP 4xx explicit rejection
    r7 = _run_with_response(
        httpx.Response(400, json={"errorCode": "400.002.02", "errorMessage": "Bad Request"})
    )
    assert r7.accepted is False and r7.ambiguous is False

    # 8. HTTP 5xx server error -> ambiguous
    r8 = _run_with_response(httpx.Response(503, text="Service Unavailable"))
    assert r8.accepted is False and r8.ambiguous is True

    # 9. Transport errors (timeout, connect/DNS/TLS, connection reset) -> ambiguous
    for exc in (
        httpx.ReadTimeout("read timed out"),
        httpx.ConnectTimeout("connect timed out"),
        httpx.ConnectError("DNS/TLS handshake failed"),
        httpx.RemoteProtocolError("connection reset by peer"),
    ):
        r9 = _run_with_response(exc)
        assert r9.accepted is False and r9.ambiguous is True


def test_m12_9_2_l1_stale_initiating_reconciliation_on_replay_without_retry(
    m12_9_2_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = _make_settings(base, app_env="test")
    suffix = uuid4().hex[:8]

    ta_id, slug, pkg_id, user_id = _seed_tenant_with_package_and_gateway(
        m12_9_2_session_factory, settings=settings, suffix=f"stale-{suffix}"
    )
    adapter = _RecordingStkAdapter(mode="accept")
    stale_idem = f"stale-idem-{suffix}"
    phone = "+254755000111"

    # Simulate crash after TX1 commit -> intent stuck in INITIATING with no CheckoutRequestID
    with pytest.raises(RuntimeError, match="Simulated crash"):
        initiate_portal_stk_push_payment(
            m12_9_2_session_factory,
            settings=settings,
            adapter=adapter,
            tenant_slug=slug,
            idempotency_key=stale_idem,
            internet_package_id=pkg_id,
            payer_phone_e164=phone,
            _crash_after_tx1=True,
        )
    assert len(adapter.calls) == 0

    # Backdate created_at beyond grace window (5 minutes ago)
    ctx = VerifiedTenantContext(tenant_id=ta_id, user_id=user_id, membership_id=UUID(int=0))
    with tenant_scoped_transaction(m12_9_2_session_factory, ctx) as session:
        intent = session.scalar(
            select(PaymentIntent).where(
                PaymentIntent.tenant_id == ta_id,
                PaymentIntent.idempotency_key == stale_idem,
            )
        )
        assert intent is not None and intent.status == "INITIATING"
        intent.created_at = datetime.now(UTC) - timedelta(minutes=5)
        intent_id = intent.id
        session.flush()

    # Replay 1: transitions stale INITIATING -> RECONCILIATION_REQUIRED without calling Daraja
    replayed1 = initiate_portal_stk_push_payment(
        m12_9_2_session_factory,
        settings=settings,
        adapter=adapter,
        tenant_slug=slug,
        idempotency_key=stale_idem,
        internet_package_id=pkg_id,
        payer_phone_e164=phone,
    )
    assert replayed1.intent.id == intent_id
    assert replayed1.intent.status == "RECONCILIATION_REQUIRED"
    assert len(adapter.calls) == 0

    # Replay 2: idempotent, still 1 OPEN reconciliation row and 0 Daraja calls
    replayed2 = initiate_portal_stk_push_payment(
        m12_9_2_session_factory,
        settings=settings,
        adapter=adapter,
        tenant_slug=slug,
        idempotency_key=stale_idem,
        internet_package_id=pkg_id,
        payer_phone_e164=phone,
    )
    assert replayed2.intent.status == "RECONCILIATION_REQUIRED"
    assert len(adapter.calls) == 0

    with tenant_scoped_transaction(m12_9_2_session_factory, ctx) as session:
        recons = list(
            session.scalars(
                select(PaymentReconciliation).where(
                    PaymentReconciliation.payment_intent_id == intent_id
                )
            ).all()
        )
        assert len(recons) == 1
        assert recons[0].reconciliation_type == "MANUAL_MATCH"
        assert recons[0].status == "OPEN"
        audit = session.scalar(
            select(AuditLog).where(
                AuditLog.action == "portal.stk_push_stale_reconciliation",
                AuditLog.resource_id == str(intent_id),
            )
        )
        assert audit is not None and audit.actor_user_id is None

