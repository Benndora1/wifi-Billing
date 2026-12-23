"""Milestone 13.1: Pesapal architecture, DB constraints, and provider registry tests.

Zero live Pesapal HTTP calls. Exercises real PostgreSQL constraints + RLS for DB tests
and deterministic in-memory checks for provider registry & credential isolation.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TypedDict
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.auth import get_login_throttler
from app.core.config import Settings, get_settings
from app.core.encryption import encrypt_secret
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.integrations.payments.base import (
    CheckoutInitiationRequest,
    GatewayCredentialsConfig,
    PesapalCredentialsConfig,
    ProviderInitiationResult,
)
from app.integrations.payments.mpesa.daraja import DarajaMpesaAdapter
from app.integrations.payments.pesapal import (
    PESAPAL_TOKEN_MAX_LIFETIME_SECONDS,
    PesapalAdapter,
    map_pesapal_status_code,
)
from app.integrations.payments.registry import (
    UnsupportedPaymentProviderError,
    build_default_payment_provider_registry,
)
from app.main import create_app
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import TenantMembership, User
from app.modules.identity.security import hash_password
from app.modules.identity.service import AuthError
from app.modules.identity.throttling import LoginThrottler
from app.modules.payments.models import PaymentGatewayAccount, PaymentIntent
from app.modules.payments.service import _build_gateway_aad, _decrypt_gateway_config


class M131DbEnv(TypedDict):
    session_factory: sessionmaker[Session]
    settings: Settings
    tenant_a_id: UUID
    tenant_b_id: UUID
    owner_a_id: UUID
    owner_a_mem_id: UUID
    owner_b_id: UUID
    owner_b_mem_id: UUID


# ---------------------------------------------------------------------------
# Unit tests: provider registry, credential isolation, and Pesapal contract
# ---------------------------------------------------------------------------


def test_provider_registry_dispatch_and_modes() -> None:
    registry = build_default_payment_provider_registry()
    assert registry.supported_providers() == ("MPESA_DARAJA", "PESAPAL")

    daraja = registry.get("MPESA_DARAJA")
    pesapal = registry.get("PESAPAL")
    assert daraja.provider_code == "MPESA_DARAJA"
    assert daraja.checkout_mode == "PUSH_PROMPT"
    assert pesapal.provider_code == "PESAPAL"
    assert pesapal.checkout_mode == "HOSTED_REDIRECT"
    assert PESAPAL_TOKEN_MAX_LIFETIME_SECONDS == 300

    with pytest.raises(UnsupportedPaymentProviderError):
        registry.get("UNKNOWN_PROVIDER")


def test_provider_credential_isolation_and_validation() -> None:
    daraja_cfg = GatewayCredentialsConfig(
        environment="SANDBOX",
        shortcode="174379",
        shortcode_type="PAYBILL",
        consumer_key="ck",
        consumer_secret="cs",
        passkey="pk",
        callback_url="https://api.example.com/cb",
    )
    pesapal_cfg = PesapalCredentialsConfig(
        environment="SANDBOX",
        consumer_key="p-ck",
        consumer_secret="p-cs",
        ipn_id="e32182ca-0983-4fa0-91bc-c3bb813ba750",
        ipn_url="https://api.example.com/api/v1/payments/callbacks/pesapal/gw/sec",
        branch="Nairobi HQ",
    )

    daraja = DarajaMpesaAdapter()
    pesapal = PesapalAdapter()

    # Valid configs pass their own adapter.
    daraja.validate_credentials(daraja_cfg)
    pesapal.validate_credentials(pesapal_cfg)

    # Cross-provider credentials must be rejected (no Daraja fields forced onto Pesapal).
    with pytest.raises(TypeError, match="PESAPAL requires PesapalCredentialsConfig"):
        pesapal.validate_credentials(daraja_cfg)
    with pytest.raises(TypeError, match="MPESA_DARAJA requires GatewayCredentialsConfig"):
        daraja.validate_credentials(pesapal_cfg)

    # Pesapal production IPN URL must use HTTPS.
    with pytest.raises(ValueError, match="HTTPS"):
        pesapal.validate_credentials(
            PesapalCredentialsConfig(
                environment="PRODUCTION",
                consumer_key="p-ck",
                consumer_secret="p-cs",
                ipn_url="http://insecure.example.com/ipn",
            )
        )

    # Pesapal blank secrets rejected.
    with pytest.raises(ValueError, match="consumer_key"):
        pesapal.validate_credentials(
            PesapalCredentialsConfig(
                environment="SANDBOX",
                consumer_key="   ",
                consumer_secret="p-cs",
            )
        )


def test_pesapal_adapter_validation_and_ipn_requirement() -> None:
    pesapal = PesapalAdapter()
    cfg = PesapalCredentialsConfig(
        environment="SANDBOX",
        consumer_key="p-ck",
        consumer_secret="p-cs",
    )

    # Missing both phone and email must fail validation before any HTTP call.
    with pytest.raises(ValueError, match="payer_phone_e164 or payer_email"):
        pesapal.initiate_checkout(
            cfg,
            CheckoutInitiationRequest(
                amount=Decimal("500.00"),
                currency_code="KES",
                internal_reference="WF-TEST-1",
                description="Daily WiFi",
                callback_url="https://portal.example.com/return",
            ),
        )

    # Valid email-only Pesapal request without a registered ipn_id must fail closed before HTTP.
    with pytest.raises(ValueError, match="ipn_id"):
        pesapal.initiate_checkout(
            cfg,
            CheckoutInitiationRequest(
                amount=Decimal("500.00"),
                currency_code="KES",
                internal_reference="WF-TEST-2",
                description="Daily WiFi",
                payer_email="subscriber@example.com",
                callback_url="https://portal.example.com/return",
            ),
        )

    with pytest.raises(ValueError, match="order_tracking_id"):
        pesapal.query_transaction_status(cfg, "   ")


def test_pesapal_status_code_mapping() -> None:
    assert map_pesapal_status_code(0) == "INVALID"
    assert map_pesapal_status_code(1) == "COMPLETED"
    assert map_pesapal_status_code(2) == "FAILED"
    assert map_pesapal_status_code(3) == "REVERSED"
    with pytest.raises(ValueError, match="Unsupported Pesapal status_code"):
        map_pesapal_status_code(99)


def test_daraja_unified_checkout_delegates_and_enforces_phone() -> None:
    daraja = DarajaMpesaAdapter()
    cfg = GatewayCredentialsConfig(
        environment="SANDBOX",
        shortcode="174379",
        shortcode_type="PAYBILL",
        consumer_key="ck",
        consumer_secret="cs",
        passkey="pk",
        callback_url="https://api.example.com/cb",
    )

    with pytest.raises(ValueError, match="payer_phone_e164"):
        daraja.initiate_checkout(
            cfg,
            CheckoutInitiationRequest(
                amount=Decimal("200.00"),
                currency_code="KES",
                internal_reference="WF-DAR-1",
                description="Hotspot Pass",
                payer_email="only-email@example.com",
            ),
        )

    daraja.initiate_stk_push = MagicMock(  # type: ignore[method-assign]
        return_value=ProviderInitiationResult(
            accepted=True,
            checkout_request_id="ws_CO_12345",
            merchant_request_id="mr_12345",
            response_code="0",
            response_description="Success",
        )
    )
    registry = build_default_payment_provider_registry()
    registry.register(daraja)

    res = registry.initiate_checkout(
        "MPESA_DARAJA",
        cfg,
        CheckoutInitiationRequest(
            amount=Decimal("200.00"),
            currency_code="KES",
            internal_reference="WF-DAR-2",
            description="Hotspot Pass",
            payer_phone_e164="+254712345678",
        ),
    )
    assert res.accepted is True
    assert res.checkout_mode == "PUSH_PROMPT"
    assert res.provider_checkout_id == "ws_CO_12345"
    assert res.redirect_url is None


# ---------------------------------------------------------------------------
# PostgreSQL constraint & RLS tests
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def m131_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=2, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M13.1 DB constraint tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m131_db_env(m131_engine: Engine) -> Iterator[M131DbEnv]:
    session_factory = create_session_factory(m131_engine)
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M13.1 Constraints",
        app_env="test",
        database_url=base.database_url,
        redis_url=base.redis_url,
        login_max_attempts_per_window=100,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        cookie_secure=False,
        auth_expose_dev_tokens=True,
    )
    app = create_app(settings)
    app.dependency_overrides[get_db_session_factory] = lambda: session_factory
    app.dependency_overrides[get_login_throttler] = lambda: LoginThrottler(settings)
    client = TestClient(app)

    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m131-admin-{suffix}@example.com"
    owner_a_email = f"m131-a-{suffix}@example.com"
    owner_b_email = f"m131-b-{suffix}@example.com"
    plan_code = f"m131-plan-{suffix}"

    with session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M13.1 Admin",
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

    plan_id = UUID(
        client.post(
            "/api/v1/platform/saas-plans",
            headers=admin_hdr,
            json={
                "code": plan_code,
                "name": "M13.1 Plan",
                "monthly_price": "5000.00",
                "currency_code": "KES",
            },
        ).json()["id"]
    )

    def _onboard(name: str, slug: str, email: str) -> UUID:
        resp = client.post(
            "/api/v1/platform/tenants",
            headers=admin_hdr,
            json={
                "name": name,
                "slug": slug,
                "saas_plan_code": plan_code,
                "subscription_status": "ACTIVE",
                "owner_email": email,
                "owner_full_name": f"{name} Owner",
                "owner_password": password,
            },
        )
        assert resp.status_code == 201, resp.text
        return UUID(resp.json()["tenant"]["id"])

    tenant_a_id = _onboard("M13.1 Tenant A", f"m131-a-{suffix}", owner_a_email)
    tenant_b_id = _onboard("M13.1 Tenant B", f"m131-b-{suffix}", owner_b_email)

    ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M13.1 setup")
    with platform_admin_transaction(session_factory, ctx, record_audit=False) as session:
        owner_a = session.execute(select(User).where(User.email == owner_a_email)).scalar_one()
        owner_b = session.execute(select(User).where(User.email == owner_b_email)).scalar_one()
        mem_a = session.execute(
            select(TenantMembership).where(
                TenantMembership.tenant_id == tenant_a_id,
                TenantMembership.user_id == owner_a.id,
            )
        ).scalar_one()
        mem_b = session.execute(
            select(TenantMembership).where(
                TenantMembership.tenant_id == tenant_b_id,
                TenantMembership.user_id == owner_b.id,
            )
        ).scalar_one()
        owner_a_id, owner_a_mem_id = owner_a.id, mem_a.id
        owner_b_id, owner_b_mem_id = owner_b.id, mem_b.id

    yield {
        "session_factory": session_factory,
        "settings": settings,
        "tenant_a_id": tenant_a_id,
        "tenant_b_id": tenant_b_id,
        "owner_a_id": owner_a_id,
        "owner_a_mem_id": owner_a_mem_id,
        "owner_b_id": owner_b_id,
        "owner_b_mem_id": owner_b_mem_id,
    }

    cleanup_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M13.1 cleanup")
    with platform_admin_transaction(session_factory, cleanup_ctx, record_audit=False) as session:
        for tid in (tenant_a_id, tenant_b_id):
            for stmt in [
                "DELETE FROM public.payment_intents WHERE tenant_id = :tid",
                "DELETE FROM public.payment_gateway_accounts WHERE tenant_id = :tid",
                "DELETE FROM public.tenant_subscriptions WHERE tenant_id = :tid",
                "DELETE FROM public.tenant_settings WHERE tenant_id = :tid",
                "DELETE FROM public.tenant_domains WHERE tenant_id = :tid",
                "DELETE FROM public.user_roles WHERE tenant_id = :tid",
                "DELETE FROM public.tenant_memberships WHERE tenant_id = :tid",
                "DELETE FROM audit.audit_logs WHERE tenant_id = :tid",
                "DELETE FROM public.tenants WHERE id = :tid",
            ]:
                session.execute(text(stmt), {"tid": tid})
        session.execute(text("DELETE FROM public.saas_plans WHERE id = :pid"), {"pid": plan_id})
        uids = [
            row[0]
            for row in session.execute(
                select(User.id).where(User.email.in_([admin_email, owner_a_email, owner_b_email]))
            ).all()
        ]
        if uids:
            for stmt in [
                "DELETE FROM public.refresh_tokens WHERE user_id = ANY(:uids)",
                "DELETE FROM public.auth_sessions WHERE user_id = ANY(:uids)",
                "DELETE FROM audit.audit_logs WHERE actor_user_id = ANY(:uids)",
                "DELETE FROM public.users WHERE id = ANY(:uids)",
            ]:
                session.execute(text(stmt), {"uids": uids})


def test_provider_aware_gateway_and_intent_constraints_with_rls(m131_db_env: M131DbEnv) -> None:
    session_factory = m131_db_env["session_factory"]
    settings = m131_db_env["settings"]
    tenant_a_id = m131_db_env["tenant_a_id"]
    tenant_b_id = m131_db_env["tenant_b_id"]
    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id,
        user_id=m131_db_env["owner_a_id"],
        membership_id=m131_db_env["owner_a_mem_id"],
    )
    ctx_b = VerifiedTenantContext(
        tenant_id=tenant_b_id,
        user_id=m131_db_env["owner_b_id"],
        membership_id=m131_db_env["owner_b_mem_id"],
    )

    # 1. PESAPAL gateway succeeds with NULL shortcode/shortcode_type + encrypted creds + JSONB meta.
    gw_id = uuid4()
    enc = encrypt_secret(
        '{"consumer_key":"p-ck","consumer_secret":"p-cs","callback_secret":"cb-sec"}',
        encoded_key=settings.credential_encryption_key,
        key_version=1,
        aad=_build_gateway_aad(tenant_id=tenant_a_id, gateway_account_id=gw_id, key_version=1),
    )
    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        pesapal_gw = PaymentGatewayAccount(
            id=gw_id,
            tenant_id=tenant_a_id,
            provider_code="PESAPAL",
            environment="SANDBOX",
            shortcode=None,
            shortcode_type=None,
            callback_base_url="https://api.example.com",
            provider_config_json={"ipn_id": "ipn-guid-1", "branch": "Westlands"},
            callback_secret_hash="0" * 64,
            credentials_ciphertext=enc.ciphertext,
            credentials_nonce=enc.nonce,
            key_version=1,
        )
        session.add(pesapal_gw)
        session.flush()
        # Daraja-specific decrypt helper must fail closed on a PESAPAL gateway account.
        with pytest.raises(AuthError, match="not MPESA_DARAJA"):
            _decrypt_gateway_config(pesapal_gw, settings=settings)

    # RLS: Tenant B must see zero gateway accounts belonging to Tenant A.
    with tenant_scoped_transaction(session_factory, ctx_b) as session:
        visible = session.execute(select(PaymentGatewayAccount)).scalars().all()
        assert visible == []

    # 2. MPESA_DARAJA gateway MUST fail DB constraint if shortcode is NULL.
    with (
        pytest.raises(IntegrityError),
        tenant_scoped_transaction(session_factory, ctx_a) as session,
    ):
        session.add(
            PaymentGatewayAccount(
                tenant_id=tenant_a_id,
                provider_code="MPESA_DARAJA",
                environment="SANDBOX",
                shortcode=None,
                shortcode_type="PAYBILL",
                callback_base_url="https://api.example.com",
                callback_secret_hash="1" * 64,
                credentials_ciphertext=b"c",
                credentials_nonce=b"123456789012",
            )
        )
        session.flush()

    # 3. Unknown provider_code MUST fail DB constraint.
    with (
        pytest.raises(IntegrityError),
        tenant_scoped_transaction(session_factory, ctx_a) as session,
    ):
        session.add(
            PaymentGatewayAccount(
                tenant_id=tenant_a_id,
                provider_code="UNSUPPORTED",
                environment="SANDBOX",
                shortcode=None,
                shortcode_type=None,
                callback_base_url="https://api.example.com",
                callback_secret_hash="2" * 64,
                credentials_ciphertext=b"c",
                credentials_nonce=b"123456789012",
            )
        )
        session.flush()

    # Create a valid Daraja gateway for intent tests.
    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        daraja_gw = PaymentGatewayAccount(
            tenant_id=tenant_a_id,
            provider_code="MPESA_DARAJA",
            environment="SANDBOX",
            shortcode="174379",
            shortcode_type="PAYBILL",
            callback_base_url="https://api.example.com",
            callback_secret_hash="3" * 64,
            credentials_ciphertext=b"c",
            credentials_nonce=b"123456789012",
        )
        session.add(daraja_gw)
        session.flush()
        daraja_gw_id = daraja_gw.id

    expires = datetime.now(UTC) + timedelta(minutes=15)

    # 4. Daraja intent MUST fail DB constraint without payer_phone_e164 (even with payer_email).
    with (
        pytest.raises(IntegrityError),
        tenant_scoped_transaction(session_factory, ctx_a) as session,
    ):
        session.add(
            PaymentIntent(
                tenant_id=tenant_a_id,
                gateway_account_id=daraja_gw_id,
                provider_code="MPESA_DARAJA",
                idempotency_key=f"dar-no-phone-{uuid4().hex[:6]}",
                request_fingerprint="a" * 64,
                internal_reference=f"REF-DNP-{uuid4().hex[:6]}",
                expected_amount=Decimal("100.00"),
                currency_code="KES",
                payer_phone_e164=None,
                payer_email="user@example.com",
                expires_at=expires,
            )
        )
        session.flush()

    # 5. Pesapal intent succeeds with email-only AND with phone-only.
    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        session.add_all(
            [
                PaymentIntent(
                    tenant_id=tenant_a_id,
                    gateway_account_id=gw_id,
                    provider_code="PESAPAL",
                    idempotency_key=f"pp-email-{uuid4().hex[:6]}",
                    request_fingerprint="b" * 64,
                    internal_reference=f"REF-PPE-{uuid4().hex[:6]}",
                    expected_amount=Decimal("250.00"),
                    currency_code="KES",
                    payer_phone_e164=None,
                    payer_email="card-payer@example.com",
                    expires_at=expires,
                ),
                PaymentIntent(
                    tenant_id=tenant_a_id,
                    gateway_account_id=gw_id,
                    provider_code="PESAPAL",
                    idempotency_key=f"pp-phone-{uuid4().hex[:6]}",
                    request_fingerprint="c" * 64,
                    internal_reference=f"REF-PPP-{uuid4().hex[:6]}",
                    expected_amount=Decimal("250.00"),
                    currency_code="KES",
                    payer_phone_e164="+254712345678",
                    payer_email=None,
                    expires_at=expires,
                ),
            ]
        )
        session.flush()

    # 6. Pesapal intent MUST fail DB constraint if both phone and email are missing.
    with (
        pytest.raises(IntegrityError),
        tenant_scoped_transaction(session_factory, ctx_a) as session,
    ):
        session.add(
            PaymentIntent(
                tenant_id=tenant_a_id,
                gateway_account_id=gw_id,
                provider_code="PESAPAL",
                idempotency_key=f"pp-none-{uuid4().hex[:6]}",
                request_fingerprint="d" * 64,
                internal_reference=f"REF-PPN-{uuid4().hex[:6]}",
                expected_amount=Decimal("250.00"),
                currency_code="KES",
                payer_phone_e164=None,
                payer_email=None,
                expires_at=expires,
            )
        )
        session.flush()
