"""Milestone 12.9.3 real-PostgreSQL tests: status polling, token separation & atomic claim."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.payments import get_payment_adapter
from app.api.v1.vouchers import get_portal_payment_throttler
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.integrations.payments.base import (
    GatewayCredentialsConfig,
    ParsedPaymentCallback,
    ProviderInitiationResult,
    ProviderStatusResult,
    StkPushRequest,
)
from app.integrations.radius.coa import CoaDisconnectRequest, CoaDisconnectResult
from app.main import create_app
from app.modules.audit.models import AuditLog
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import User
from app.modules.identity.security import hash_password
from app.modules.network.models import NetworkSession, Router
from app.modules.packages.models import BandwidthProfile, InternetPackage
from app.modules.payments.models import PaymentIntent, PortalCredentialClaim
from app.modules.payments.service import (
    claim_portal_credentials,
    process_mpesa_callback,
    register_gateway_account,
)
from app.modules.subscriptions.models import Subscription
from app.modules.subscriptions.service import (
    activate_subscriptions_from_payment_in_tx,
    process_tenant_outbox_events,
)
from app.modules.tenants.models import Tenant
from app.modules.vouchers.throttling import PortalPaymentThrottler


class _StubCoaAdapter:
    def send_disconnect(self, request: CoaDisconnectRequest) -> CoaDisconnectResult:
        return CoaDisconnectResult(outcome="ACKED", latency_ms=10, error_code=None)


class _VerifiedMpesaAdapter:
    """Stub Daraja adapter supporting both STK initiation and independent status verification."""

    def __init__(self) -> None:
        self.checkouts: dict[str, tuple[Decimal, str, str, str]] = {}

    def initiate_stk_push(
        self, config: GatewayCredentialsConfig, request: StkPushRequest
    ) -> ProviderInitiationResult:
        cid = f"ws_CO_{uuid4().hex[:12]}"
        mid = f"mr_{uuid4().hex[:8]}"
        rcpt = f"QWE{uuid4().hex[:7].upper()}"
        self.checkouts[cid] = (request.amount, request.payer_phone_e164, mid, rcpt)
        return ProviderInitiationResult(
            accepted=True,
            checkout_request_id=cid,
            merchant_request_id=mid,
            response_code="0",
            response_description="Success",
            ambiguous=False,
        )

    def query_transaction_status(
        self, config: GatewayCredentialsConfig, checkout_request_id: str
    ) -> ProviderStatusResult:
        amt, phone, mid, rcpt = self.checkouts[checkout_request_id]
        return ProviderStatusResult(
            reachable=True,
            settled=True,
            failed=False,
            result_code=0,
            result_desc="The service request is processed successfully.",
            merchant_request_id=mid,
            provider_transaction_ref=rcpt,
            amount=amt,
            payer_phone_e164=phone,
        )

    def parse_stk_callback(self, raw_payload: dict[str, Any]) -> ParsedPaymentCallback:
        cid = str(raw_payload["checkout_request_id"])
        _, _, mid, rcpt = self.checkouts[cid]
        return ParsedPaymentCallback(
            checkout_request_id=cid,
            merchant_request_id=mid,
            result_code=0,
            result_desc="Success",
            provider_transaction_ref=rcpt,
            paid_amount=Decimal(str(raw_payload["amount"])),
            payer_phone_e164=str(raw_payload["phone"]),
            sanitized_payload={"ok": True},
        )


@pytest.fixture(scope="module")
def m12_9_3_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=10, max_overflow=10)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M12.9.3 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m12_9_3_session_factory(m12_9_3_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m12_9_3_engine)


def _seed_tenant(
    session_factory: sessionmaker[Session], *, settings: Settings, suffix: str
) -> tuple[UUID, str, UUID, UUID, UUID, str]:
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        slug = f"p1293-{suffix}"
        tenant = Tenant(
            name=f"Portal 1293 {suffix}", slug=slug, status="ACTIVE", currency_code="KES"
        )
        session.add(tenant)
        session.flush()
        user = User(
            email=f"p1293-{suffix}@example.com",
            password_hash=hash_password("StrongPass!12345"),
            full_name="Owner",
            is_active=True,
        )
        session.add(user)
        session.flush()
        tid, uid = tenant.id, user.id

    ctx = VerifiedTenantContext(tenant_id=tid, user_id=uid, membership_id=UUID(int=0))
    with tenant_scoped_transaction(session_factory, ctx) as session:
        bw = BandwidthProfile(
            tenant_id=tid,
            name=f"10M-{suffix}",
            code=f"BW-{suffix[:8]}",
            download_kbps=10000,
            upload_kbps=5000,
            status="ACTIVE",
        )
        session.add(bw)
        session.flush()
        pkg = InternetPackage(
            tenant_id=tid,
            bandwidth_profile_id=bw.id,
            name=f"1Hr Pass {suffix[:4]}",
            code=f"PKG-{suffix[:8]}",
            package_type="TIME_BASED",
            price=Decimal("50.00"),
            currency_code="KES",
            validity_minutes=60,
            status="ACTIVE",
        )
        session.add(pkg)
        session.flush()
        pkg_id = pkg.id

    gw, cb_url = register_gateway_account(
        session_factory,
        settings=settings,
        tenant_ctx=ctx,
        provider_code="MPESA_DARAJA",
        environment="SANDBOX",
        shortcode="174379",
        shortcode_type="PAYBILL",
        callback_base_url="https://api.example.com",
        consumer_key="ck",
        consumer_secret="cs",
        passkey="pk",
    )
    cb_secret = cb_url.rsplit("/", 1)[-1]
    return tid, slug, pkg_id, uid, gw.id, cb_secret


def test_m12_9_3_authoritative_lifecycle_token_separation_concurrency_and_recovery(
    m12_9_3_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M12.9.3",
        app_env="test",
        database_url=base.database_url,
        redis_url="redis://127.0.0.1:1/0",
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        credential_encryption_key=base.credential_encryption_key,
        credential_key_version=base.credential_key_version,
        cookie_secure=False,
    )
    suffix = uuid4().hex[:8]
    ta_id, slug_a, pkg_a_id, uid_a, gw_a_id, cb_secret_a = _seed_tenant(
        m12_9_3_session_factory, settings=settings, suffix=f"a-{suffix}"
    )
    _, slug_b, _, _, _, _ = _seed_tenant(
        m12_9_3_session_factory, settings=settings, suffix=f"b-{suffix}"
    )

    adapter = _VerifiedMpesaAdapter()
    throttler = PortalPaymentThrottler(
        settings, ip_max_attempts=50, phone_max_attempts=50, window_seconds=300
    )
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db_session_factory] = lambda: m12_9_3_session_factory
    app.dependency_overrides[get_payment_adapter] = lambda: adapter
    app.dependency_overrides[get_portal_payment_throttler] = lambda: throttler
    client = TestClient(app)

    phone = "+254712345678"
    idem = f"m1293-{suffix}"

    # 1. STK Push returns two distinct opaque tokens; Idempotency-Key replay omits them
    r_init = client.post(
        f"/api/v1/portal/{slug_a}/payments/stk-push",
        headers={"Idempotency-Key": idem},
        json={"internet_package_id": str(pkg_a_id), "payer_phone_e164": phone},
    )
    assert r_init.status_code == 201, r_init.text
    assert "no-store" in r_init.headers.get("cache-control", "")
    init_body = r_init.json()
    intent_id = init_body["payment_intent_id"]
    status_token = init_body["status_token"]
    claim_token = init_body["claim_token"]
    assert status_token and claim_token and status_token != claim_token

    r_replay = client.post(
        f"/api/v1/portal/{slug_a}/payments/stk-push",
        headers={"Idempotency-Key": idem},
        json={"internet_package_id": str(pkg_a_id), "payer_phone_e164": phone},
    )
    assert r_replay.status_code == 201
    assert r_replay.json()["status_token"] is None
    assert r_replay.json()["claim_token"] is None

    # 2. Token separation & cross-tenant isolation
    assert (
        client.get(
            f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/status",
            headers={"X-Portal-Status-Token": claim_token},
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/claim-credentials",
            headers={
                "X-Portal-Claim-Token": status_token,
                "X-Claim-Idempotency-Key": "ck-wrong-tok",
            },
        ).status_code
        == 401
    )
    assert (
        client.get(
            f"/api/v1/portal/{slug_b}/payments/intents/{intent_id}/status",
            headers={"X-Portal-Status-Token": status_token},
        ).status_code
        == 401
    )

    # 3. PENDING state -> status returns PENDING (no password), claim returns 409
    r_pend = client.get(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/status",
        headers={"X-Portal-Status-Token": status_token},
    )
    assert r_pend.status_code == 200
    assert r_pend.json()["portal_status"] == "PENDING"
    assert r_pend.json()["credentials_ready"] is False
    assert "hotspot_password" not in r_pend.json()

    assert (
        client.post(
            f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/claim-credentials",
            headers={"X-Portal-Claim-Token": claim_token, "X-Claim-Idempotency-Key": "ck-early"},
        ).status_code
        == 409
    )

    # 4. Callback verifies payment -> CONFIRMED (still NOT claimable before provisioning!)
    ctx_a = VerifiedTenantContext(tenant_id=ta_id, user_id=uid_a, membership_id=UUID(int=0))
    with tenant_scoped_transaction(m12_9_3_session_factory, ctx_a) as session:
        db_intent = session.get(PaymentIntent, UUID(intent_id))
        assert db_intent is not None and db_intent.provider_checkout_request_id is not None
        checkout_id = db_intent.provider_checkout_request_id

    cb_res = process_mpesa_callback(
        m12_9_3_session_factory,
        settings=settings,
        adapter=adapter,
        gateway_account_id=gw_a_id,
        callback_secret=cb_secret_a,
        raw_payload={
            "checkout_request_id": checkout_id,
            "receipt": f"QWE{uuid4().hex[:7].upper()}",
            "amount": "50.00",
            "phone": phone,
        },
    )
    assert cb_res.intent_status == "CONFIRMED" and cb_res.payment_id is not None

    # Pull status_token_expires_at close to now to verify bounded sliding renewal on CONFIRMED
    with tenant_scoped_transaction(m12_9_3_session_factory, ctx_a) as session:
        claim_row = session.scalar(
            select(PortalCredentialClaim).where(
                PortalCredentialClaim.payment_intent_id == UUID(intent_id)
            )
        )
        assert claim_row is not None
        near_exp = datetime.now(UTC) + timedelta(minutes=2)
        claim_row.status_token_expires_at = near_exp
        session.flush()

    r_conf = client.get(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/status",
        headers={"X-Portal-Status-Token": status_token},
    )
    assert r_conf.status_code == 200
    assert r_conf.json()["portal_status"] == "CONFIRMED"
    assert r_conf.json()["credentials_ready"] is False
    renewed_exp = datetime.fromisoformat(r_conf.json()["status_token_expires_at"])
    assert renewed_exp > near_exp

    # Callback alone MUST NOT grant credentials
    assert (
        client.post(
            f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/claim-credentials",
            headers={"X-Portal-Claim-Token": claim_token, "X-Claim-Idempotency-Key": "ck-conf"},
        ).status_code
        == 409
    )

    # 5. Subscription created with PENDING ACTIVATE_RADIUS job -> PROVISIONING (still 409)
    with tenant_scoped_transaction(m12_9_3_session_factory, ctx_a) as session:
        activate_subscriptions_from_payment_in_tx(
            session, tenant_id=ta_id, payment_id=cb_res.payment_id
        )

    r_prov = client.get(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/status",
        headers={"X-Portal-Status-Token": status_token},
    )
    assert r_prov.status_code == 200
    assert r_prov.json()["portal_status"] == "PROVISIONING"
    assert (
        client.post(
            f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/claim-credentials",
            headers={"X-Portal-Claim-Token": claim_token, "X-Claim-Idempotency-Key": "ck-prov"},
        ).status_code
        == 409
    )

    # 6. Execute M10 outbox + RADIUS provisioning -> ACTIVE; status STILL omits password!
    process_tenant_outbox_events(
        m12_9_3_session_factory,
        tenant_id=ta_id,
        coa_adapter=_StubCoaAdapter(),
        settings=settings,
    )
    r_act = client.get(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/status",
        headers={"X-Portal-Status-Token": status_token},
    )
    assert r_act.status_code == 200
    assert r_act.json()["portal_status"] == "ACTIVE"
    assert r_act.json()["credentials_ready"] is True
    assert "hotspot_password" not in r_act.json()

    # 7. Real-PostgreSQL concurrent claim race: 5 threads with distinct nonces -> ONLY 1 succeeds!
    def _attempt_claim(idx: int) -> tuple[int, str | None, str]:
        nonce = f"race-nonce-{idx}-{suffix}"
        try:
            res = claim_portal_credentials(
                m12_9_3_session_factory,
                tenant_slug=slug_a,
                payment_intent_id=UUID(intent_id),
                claim_token=claim_token,
                claim_idempotency_key=nonce,
            )
            return 200, res.hotspot_password, nonce
        except Exception as exc:
            return getattr(exc, "status_code", 500), None, nonce

    with ThreadPoolExecutor(max_workers=5) as pool:
        outcomes = list(pool.map(_attempt_claim, range(5)))

    winners = [o for o in outcomes if o[0] == 200]
    losers = [o for o in outcomes if o[0] == 410]
    assert len(winners) == 1 and len(losers) == 4
    winning_pw, winning_nonce = winners[0][1], winners[0][2]
    assert winning_pw is not None

    # 8. Bounded lost-response recovery: exact same nonce within 60s succeeds ONCE, then 410
    r_rec = client.post(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/claim-credentials",
        headers={
            "X-Portal-Claim-Token": claim_token,
            "X-Claim-Idempotency-Key": winning_nonce,
        },
    )
    assert r_rec.status_code == 200
    assert "no-store" in r_rec.headers.get("cache-control", "")
    assert r_rec.json()["hotspot_password"] == winning_pw

    # 3rd attempt (even with same nonce) permanently rejected with 410 GONE
    r_gone = client.post(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/claim-credentials",
        headers={
            "X-Portal-Claim-Token": claim_token,
            "X-Claim-Idempotency-Key": winning_nonce,
        },
    )
    assert r_gone.status_code == 410
    assert r_gone.json()["detail"]["code"] == "CREDENTIALS_ALREADY_CLAIMED"

    # Audit log records guest claim without leaking password or raw tokens
    with tenant_scoped_transaction(m12_9_3_session_factory, ctx_a) as session:
        audits = list(
            session.scalars(
                select(AuditLog).where(
                    AuditLog.action == "portal.credentials_claimed",
                    AuditLog.resource_id == intent_id,
                )
            ).all()
        )
        assert len(audits) == 2
        for a in audits:
            assert a.actor_user_id is None
            assert winning_pw not in str(a.metadata_json)
            assert claim_token not in str(a.metadata_json)


def test_m12_9_3_post_session_cutoff_blocks_recovery_replay(
    m12_9_3_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M12.9.3 Cutoff",
        app_env="test",
        database_url=base.database_url,
        redis_url="redis://127.0.0.1:1/0",
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        credential_encryption_key=base.credential_encryption_key,
        credential_key_version=base.credential_key_version,
        cookie_secure=False,
    )
    suffix = uuid4().hex[:8]
    ta_id, slug_a, pkg_a_id, uid_a, gw_a_id, cb_secret_a = _seed_tenant(
        m12_9_3_session_factory, settings=settings, suffix=f"cut-{suffix}"
    )
    adapter = _VerifiedMpesaAdapter()
    throttler = PortalPaymentThrottler(
        settings, ip_max_attempts=50, phone_max_attempts=50, window_seconds=300
    )
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db_session_factory] = lambda: m12_9_3_session_factory
    app.dependency_overrides[get_payment_adapter] = lambda: adapter
    app.dependency_overrides[get_portal_payment_throttler] = lambda: throttler
    client = TestClient(app)

    phone = "+254799111222"
    r_init = client.post(
        f"/api/v1/portal/{slug_a}/payments/stk-push",
        headers={"Idempotency-Key": f"cut-{suffix}"},
        json={"internet_package_id": str(pkg_a_id), "payer_phone_e164": phone},
    )
    intent_id = r_init.json()["payment_intent_id"]
    claim_token = r_init.json()["claim_token"]

    ctx_a = VerifiedTenantContext(tenant_id=ta_id, user_id=uid_a, membership_id=UUID(int=0))
    with tenant_scoped_transaction(m12_9_3_session_factory, ctx_a) as session:
        checkout_id = session.get(PaymentIntent, UUID(intent_id)).provider_checkout_request_id  # type: ignore[union-attr]
        assert checkout_id is not None

    process_mpesa_callback(
        m12_9_3_session_factory,
        settings=settings,
        adapter=adapter,
        gateway_account_id=gw_a_id,
        callback_secret=cb_secret_a,
        raw_payload={
            "checkout_request_id": checkout_id,
            "receipt": f"CUT{uuid4().hex[:7].upper()}",
            "amount": "50.00",
            "phone": phone,
        },
    )
    process_tenant_outbox_events(
        m12_9_3_session_factory,
        tenant_id=ta_id,
        coa_adapter=_StubCoaAdapter(),
        settings=settings,
    )

    nonce = f"cut-nonce-{suffix}"
    r_first = client.post(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/claim-credentials",
        headers={"X-Portal-Claim-Token": claim_token, "X-Claim-Idempotency-Key": nonce},
    )
    assert r_first.status_code == 200
    username = r_first.json()["hotspot_username"]

    # Simulate RADIUS Acct-Start session created -> even 1st recovery retry is immediately blocked
    with tenant_scoped_transaction(m12_9_3_session_factory, ctx_a) as session:
        sub = session.scalar(select(Subscription).where(Subscription.tenant_id == ta_id))
        assert sub is not None
        router = Router(
            tenant_id=ta_id,
            name=f"R-{suffix}",
            vendor="MIKROTIK",
            nas_identifier=f"nas-{suffix}",
            management_host="10.0.0.1",
            status="ONLINE",
        )
        session.add(router)
        session.flush()
        session.add(
            NetworkSession(
                tenant_id=ta_id,
                router_id=router.id,
                network_account_id=sub.network_account_id,
                acct_unique_id=f"uniq-{suffix}",
                acct_session_id=f"sess-{suffix}",
                username=username,
                nas_ip_address="10.0.0.1",
                status="ACTIVE",
            )
        )
        session.flush()

    r_blocked = client.post(
        f"/api/v1/portal/{slug_a}/payments/intents/{intent_id}/claim-credentials",
        headers={"X-Portal-Claim-Token": claim_token, "X-Claim-Idempotency-Key": nonce},
    )
    assert r_blocked.status_code == 410
    assert r_blocked.json()["detail"]["code"] == "CREDENTIALS_ALREADY_CLAIMED"
