import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.encryption import build_credential_aad, decrypt_secret, encrypt_secret
from app.db.tenant_context import (
    PublicPortalTenantContext,
    VerifiedTenantContext,
    public_portal_tenant_transaction,
    tenant_scoped_transaction,
)
from app.integrations.payments.base import (
    GatewayCredentialsConfig,
    ParsedPaymentCallback,
    PaymentProviderAdapter,
    ProviderInitiationResult,
    ProviderStatusResult,
    StkPushRequest,
)
from app.modules.audit.models import AuditLog
from app.modules.customers.models import Customer, NetworkAccount
from app.modules.identity.service import AuthError, ConflictError, _internal_auth_system_tx
from app.modules.network.models import NetworkSession
from app.modules.packages.models import InternetPackage, PackageSnapshot
from app.modules.packages.service import create_package_snapshot, create_package_snapshot_in_tx
from app.modules.payments.models import (
    OutboxEvent,
    Payment,
    PaymentAllocation,
    PaymentCallback,
    PaymentGatewayAccount,
    PaymentIntent,
    PaymentReconciliation,
    PaymentRefund,
    PortalCredentialClaim,
    Receipt,
)
from app.modules.radius.models import RadCheck
from app.modules.radius.service import format_mikrotik_rate_limit
from app.modules.subscriptions.models import (
    ProvisioningJob,
    Subscription,
    SubscriptionAllocation,
)

_MPESA_RECEIPT_RE = re.compile(r"^[A-Z0-9]{6,32}$")
_E164_PHONE_RE = re.compile(r"^\+[1-9]\d{6,14}$")


@dataclass(frozen=True, slots=True)
class CallbackProcessingResult:
    already_processed: bool
    intent_status: str | None
    payment_id: UUID | None
    settlement_status: str | None
    verification_status: str | None = None


def _hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _build_gateway_aad(*, tenant_id: UUID, gateway_account_id: UUID, key_version: int) -> bytes:
    return build_credential_aad(
        tenant_id=tenant_id,
        router_id=gateway_account_id,
        credential_type="MPESA_DARAJA",
        key_version=key_version,
    )


def _build_callback_url(base_url: str, gateway_account_id: UUID, raw_secret: str) -> str:
    clean_base = base_url.rstrip("/")
    return f"{clean_base}/api/v1/payments/callbacks/mpesa/{gateway_account_id}/{raw_secret}"


def _decrypt_gateway_config(
    account: PaymentGatewayAccount,
    *,
    settings: Settings,
    callback_url_override: str | None = None,
) -> GatewayCredentialsConfig:
    if account.provider_code != "MPESA_DARAJA":
        raise AuthError(
            f"Gateway account provider {account.provider_code!r} is not MPESA_DARAJA.",
            status_code=400,
        )
    if not account.shortcode or not account.shortcode_type:
        raise AuthError(
            "Daraja gateway account is missing required shortcode configuration.",
            status_code=500,
        )
    aad = _build_gateway_aad(
        tenant_id=account.tenant_id,
        gateway_account_id=account.id,
        key_version=account.key_version,
    )
    raw_json = decrypt_secret(
        ciphertext=account.credentials_ciphertext,
        nonce=account.credentials_nonce,
        encoded_key=settings.credential_encryption_key,
        aad=aad,
    )
    data = json.loads(raw_json)
    meta = account.provider_config_json or {}
    party_b_raw = meta.get("party_b")
    party_b = str(party_b_raw).strip() if party_b_raw and str(party_b_raw).strip() else None
    secret_part = str(data.get("callback_secret") or "redacted")
    callback_url = callback_url_override or _build_callback_url(
        account.callback_base_url, account.id, secret_part
    )
    return GatewayCredentialsConfig(
        environment=cast(Literal["SANDBOX", "PRODUCTION"], account.environment),
        shortcode=account.shortcode,
        shortcode_type=cast(Literal["PAYBILL", "TILL"], account.shortcode_type),
        consumer_key=str(data["consumer_key"]),
        consumer_secret=str(data["consumer_secret"]),
        passkey=str(data["passkey"]),
        callback_url=callback_url,
        party_b=party_b,
    )


def register_gateway_account(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    tenant_ctx: VerifiedTenantContext,
    provider_code: str,
    environment: str,
    shortcode: str,
    shortcode_type: str,
    callback_base_url: str,
    consumer_key: str,
    consumer_secret: str,
    passkey: str,
    party_b: str | None = None,
    request_id: str | None = None,
) -> tuple[PaymentGatewayAccount, str]:
    clean_base = callback_base_url.strip().rstrip("/")
    if not clean_base:
        raise AuthError("callback_base_url is required.", status_code=400)
    if environment == "PRODUCTION" and not clean_base.startswith("https://"):
        raise AuthError("Production callback_base_url must use HTTPS.", status_code=400)

    clean_shortcode = shortcode.strip()
    clean_party_b = party_b.strip() if party_b and party_b.strip() else None
    if shortcode_type == "PAYBILL" and clean_party_b and clean_party_b != clean_shortcode:
        raise AuthError(
            "party_b override is only supported for TILL (BuyGoods) gateways.",
            status_code=400,
        )
    provider_config_json: dict[str, Any] | None = (
        {"party_b": clean_party_b} if (shortcode_type == "TILL" and clean_party_b) else None
    )

    gateway_id = uuid4()
    raw_callback_secret = secrets.token_urlsafe(32)
    callback_secret_hash = _hash_secret(raw_callback_secret)

    aad = _build_gateway_aad(
        tenant_id=tenant_ctx.tenant_id,
        gateway_account_id=gateway_id,
        key_version=settings.credential_key_version,
    )
    plaintext_blob = json.dumps(
        {
            "consumer_key": consumer_key.strip(),
            "consumer_secret": consumer_secret.strip(),
            "passkey": passkey.strip(),
            "callback_secret": raw_callback_secret,
        },
        separators=(",", ":"),
    )
    encrypted = encrypt_secret(
        plaintext_blob,
        encoded_key=settings.credential_encryption_key,
        key_version=settings.credential_key_version,
        aad=aad,
    )

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        account = PaymentGatewayAccount(
            id=gateway_id,
            tenant_id=tenant_ctx.tenant_id,
            provider_code=provider_code,
            environment=environment,
            shortcode=clean_shortcode,
            shortcode_type=shortcode_type,
            callback_base_url=clean_base,
            provider_config_json=provider_config_json,
            callback_secret_hash=callback_secret_hash,
            credentials_ciphertext=encrypted.ciphertext,
            credentials_nonce=encrypted.nonce,
            key_version=encrypted.key_version,
            is_active=True,
        )
        session.add(account)
        session.flush()
        session.refresh(account)

        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="payment.gateway_configured",
                resource_type="payment_gateway_account",
                resource_id=str(account.id),
                request_id=request_id,
                metadata_json={
                    "provider_code": account.provider_code,
                    "environment": account.environment,
                    "shortcode": account.shortcode,
                    "shortcode_type": account.shortcode_type,
                    "key_version": account.key_version,
                },
            )
        )
        callback_url = _build_callback_url(
            account.callback_base_url, account.id, raw_callback_secret
        )
        return account, callback_url


def list_gateway_accounts(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> list[PaymentGatewayAccount]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(
                select(PaymentGatewayAccount).order_by(PaymentGatewayAccount.created_at.desc())
            ).all()
        )


def _compute_intent_fingerprint(
    *,
    gateway_account_id: UUID,
    customer_id: UUID | None,
    internet_package_id: UUID | None,
    expected_amount: Decimal,
    currency_code: str,
    payer_phone_e164: str,
    description: str,
) -> str:
    canonical = json.dumps(
        {
            "gateway_account_id": str(gateway_account_id),
            "customer_id": str(customer_id) if customer_id else None,
            "internet_package_id": str(internet_package_id) if internet_package_id else None,
            "expected_amount": str(expected_amount.quantize(Decimal("0.01"))),
            "currency_code": currency_code.upper(),
            "payer_phone_e164": payer_phone_e164.strip(),
            "description": description.strip(),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def initiate_stk_push_payment(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    adapter: PaymentProviderAdapter,
    tenant_ctx: VerifiedTenantContext,
    idempotency_key: str,
    gateway_account_id: UUID,
    customer_id: UUID | None,
    internet_package_id: UUID | None,
    expected_amount: Decimal,
    currency_code: str,
    payer_phone_e164: str,
    description: str,
    request_id: str | None = None,
) -> PaymentIntent:
    clean_idem = idempotency_key.strip()
    if not clean_idem:
        raise AuthError("Idempotency-Key header is required.", status_code=400, code="missing_idem")

    quantized_amount = expected_amount.quantize(Decimal("0.01"))
    clean_currency = currency_code.strip().upper()
    clean_phone = payer_phone_e164.strip()
    fingerprint = _compute_intent_fingerprint(
        gateway_account_id=gateway_account_id,
        customer_id=customer_id,
        internet_package_id=internet_package_id,
        expected_amount=quantized_amount,
        currency_code=clean_currency,
        payer_phone_e164=clean_phone,
        description=description,
    )

    # Check idempotency before creating snapshots or calling Daraja.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        existing = session.scalar(
            select(PaymentIntent).where(
                PaymentIntent.tenant_id == tenant_ctx.tenant_id,
                PaymentIntent.idempotency_key == clean_idem,
            )
        )
        if existing is not None:
            if existing.request_fingerprint != fingerprint:
                raise ConflictError(
                    "Idempotency-Key already used with different payment parameters."
                )
            return existing

    snapshot_id: UUID | None = None
    if internet_package_id is not None:
        snapshot = create_package_snapshot(
            session_factory,
            tenant_ctx=tenant_ctx,
            package_id=internet_package_id,
            request_id=request_id,
        )
        snapshot_id = snapshot.id

    # Transaction 1: Persist PaymentIntent in INITIATING state and decrypt config.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        gateway = session.scalar(
            select(PaymentGatewayAccount).where(
                PaymentGatewayAccount.id == gateway_account_id,
                PaymentGatewayAccount.is_active.is_(True),
            )
        )
        if gateway is None:
            raise AuthError("Payment gateway account not found.", status_code=404)

        if customer_id is not None:
            customer = session.scalar(select(Customer).where(Customer.id == customer_id))
            if customer is None:
                raise AuthError("Customer not found.", status_code=404)

        gateway_config = _decrypt_gateway_config(gateway, settings=settings)

        internal_ref = f"WF{secrets.token_hex(5).upper()}"
        intent = PaymentIntent(
            tenant_id=tenant_ctx.tenant_id,
            gateway_account_id=gateway.id,
            customer_id=customer_id,
            package_snapshot_id=snapshot_id,
            idempotency_key=clean_idem,
            request_fingerprint=fingerprint,
            internal_reference=internal_ref,
            expected_amount=quantized_amount,
            currency_code=clean_currency,
            payer_phone_e164=clean_phone,
            provider_code=gateway.provider_code,
            status="INITIATING",
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        session.add(intent)
        session.flush()
        intent_id = intent.id

    # External Daraja network call strictly OUTSIDE any open DB transaction.
    stk_result = adapter.initiate_stk_push(
        gateway_config,
        StkPushRequest(
            amount=quantized_amount,
            currency_code=clean_currency,
            payer_phone_e164=clean_phone,
            account_reference=internal_ref,
            transaction_desc=description.strip(),
        ),
    )

    # Transaction 2: Transition to PENDING_CONFIRMATION (never CONFIRMED!) or FAILED.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        locked_intent = session.scalar(
            select(PaymentIntent).where(PaymentIntent.id == intent_id).with_for_update()
        )
        if locked_intent is None:
            raise AuthError("Payment intent disappeared during initiation.", status_code=500)

        if stk_result.accepted and stk_result.checkout_request_id:
            locked_intent.status = "PENDING_CONFIRMATION"
            locked_intent.provider_checkout_request_id = stk_result.checkout_request_id
            locked_intent.provider_merchant_request_id = stk_result.merchant_request_id
            locked_intent.failure_reason = None
        else:
            locked_intent.status = "FAILED"
            locked_intent.failure_reason = (
                stk_result.error_message
                or stk_result.response_description
                or "STK Push rejected by provider"
            )[:500]

        session.flush()
        session.refresh(locked_intent)
        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="payment.stk_push_initiated",
                resource_type="payment_intent",
                resource_id=str(locked_intent.id),
                request_id=request_id,
                metadata_json={
                    "status": locked_intent.status,
                    "internal_reference": locked_intent.internal_reference,
                    "expected_amount": str(locked_intent.expected_amount),
                    "currency_code": locked_intent.currency_code,
                    "checkout_request_id": locked_intent.provider_checkout_request_id,
                },
            )
        )
        return locked_intent


def _acquire_stk_idempotency_lock(
    session: Session,
    *,
    tenant_id: UUID,
    idempotency_key: str,
) -> None:
    """Serialize concurrent STK Push initiation for one (tenant_id, idempotency_key) in TX."""
    digest = hashlib.blake2b(
        f"wiflow:stk_idem:{tenant_id}:{idempotency_key}".encode(),
        digest_size=8,
    ).digest()
    lock_key = int.from_bytes(digest, byteorder="big", signed=True)
    session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": lock_key})


STALE_INITIATING_GRACE_SECONDS = 120
CLAIM_RECOVERY_WINDOW_SECONDS = 60
CLAIM_MAX_DISCLOSURES = 2
PAID_TOKEN_MAX_LIFETIME_MINUTES = 60


@dataclass(frozen=True, slots=True)
class PortalStkInitiationResult:
    intent: PaymentIntent
    package_name: str
    status_token: str | None = None
    claim_token: str | None = None


@dataclass(frozen=True, slots=True)
class PortalPaymentStatusResult:
    payment_intent_id: UUID
    portal_status: str
    package_name: str
    expected_amount: Decimal
    currency_code: str
    rate_limit: str | None
    session_timeout_seconds: int | None
    expires_at: datetime | None
    credentials_ready: bool
    credentials_claimed: bool
    status_token_expires_at: datetime
    message: str


@dataclass(frozen=True, slots=True)
class PortalCredentialClaimResult:
    hotspot_username: str
    hotspot_password: str
    package_name: str
    rate_limit: str
    session_timeout_seconds: int | None
    expires_at: datetime | None
    message: str


def initiate_portal_stk_push_payment(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    adapter: PaymentProviderAdapter,
    tenant_slug: str,
    idempotency_key: str,
    internet_package_id: UUID,
    payer_phone_e164: str,
    mac_address: str | None = None,
    request_id: str | None = None,
    client_ip: str | None = None,
    stale_initiating_grace_seconds: int = STALE_INITIATING_GRACE_SECONDS,
    _crash_after_tx1: bool = False,
) -> PortalStkInitiationResult:
    """Initiate an unauthenticated captive-portal M-Pesa STK Push strictly server-authoritatively.

    Security & concurrency invariants:
    - Resolves ACTIVE tenant (with ACTIVE/TRIAL SaaS subscription) via `tenant_slug`.
    - Uses `PublicPortalTenantContext` + `public_portal_tenant_transaction` (never fabricates
      staff user/membership UUIDs; writes `actor_user_id=None` on `AuditLog`).
    - Serializes `(tenant_id, idempotency_key)` with `pg_advisory_xact_lock` inside TX 1.
    - Creates one isolated `GUEST` customer per logical purchase inside TX 1 (never binds
      unauthenticated visitors to existing `REGISTERED` customers).
    - Derives `expected_amount`, `currency_code`, and active `MPESA_DARAJA` gateway strictly
      from PostgreSQL.
    - Commits TX 1 (`CREATED -> INITIATING`) completely BEFORE calling Daraja externally.
    - Transitions explicitly to `PENDING_CONFIRMATION` (accepted), `FAILED` (definitive
      rejection), or `RECONCILIATION_REQUIRED` (ambiguous network/5xx outcome — never auto-retried).
    """
    clean_idem = idempotency_key.strip()
    if not clean_idem or len(clean_idem) > 128:
        raise AuthError(
            "Idempotency-Key header is required (1–128 characters).",
            status_code=400,
            code="MISSING_IDEMPOTENCY_KEY",
        )

    clean_phone = payer_phone_e164.strip()
    if not _E164_PHONE_RE.match(clean_phone):
        raise AuthError(
            "Valid E.164 phone number is required (e.g. +254712345678).",
            status_code=422,
            code="INVALID_PHONE",
        )
    clean_mac = mac_address.strip().upper() if mac_address and mac_address.strip() else None

    # Step 0: Resolve ACTIVE public tenant + active/trial SaaS subscription.
    from app.modules.vouchers.service import _resolve_active_public_tenant

    with _internal_auth_system_tx(session_factory) as session:
        tenant = _resolve_active_public_tenant(session, tenant_slug)
        portal_ctx = PublicPortalTenantContext(tenant_id=tenant.id, tenant_slug=tenant.slug)

    # Step 1 (TX 1): Acquire advisory lock, validate package/gateway, check idempotency,
    # create isolated GUEST customer + PackageSnapshot + PaymentIntent(CREATED -> INITIATING).
    with public_portal_tenant_transaction(session_factory, portal_ctx) as session:
        _acquire_stk_idempotency_lock(
            session,
            tenant_id=portal_ctx.tenant_id,
            idempotency_key=clean_idem,
        )

        pkg = session.scalar(
            select(InternetPackage).where(
                InternetPackage.id == internet_package_id,
                InternetPackage.status == "ACTIVE",
            )
        )
        if pkg is None:
            raise AuthError(
                "Selected internet package is not available.",
                status_code=404,
                code="PACKAGE_NOT_AVAILABLE",
            )

        gateway = session.scalar(
            select(PaymentGatewayAccount)
            .where(
                PaymentGatewayAccount.provider_code == "MPESA_DARAJA",
                PaymentGatewayAccount.is_active.is_(True),
            )
            .order_by(PaymentGatewayAccount.created_at.desc())
            .limit(1)
        )
        if gateway is None:
            raise AuthError(
                "Mobile money checkout is currently unavailable for this hotspot.",
                status_code=503,
                code="PORTAL_PAYMENT_UNAVAILABLE",
            )

        quantized_amount = pkg.price.quantize(Decimal("0.01"))
        clean_currency = pkg.currency_code.strip().upper()
        description = f"WiFi {pkg.name[:24]}"
        pkg_name = pkg.name

        fingerprint = _compute_intent_fingerprint(
            gateway_account_id=gateway.id,
            customer_id=None,
            internet_package_id=pkg.id,
            expected_amount=quantized_amount,
            currency_code=clean_currency,
            payer_phone_e164=clean_phone,
            description=f"{description}|{clean_mac or ''}",
        )

        existing = session.scalar(
            select(PaymentIntent)
            .where(
                PaymentIntent.tenant_id == portal_ctx.tenant_id,
                PaymentIntent.idempotency_key == clean_idem,
            )
            .with_for_update()
        )
        if existing is not None:
            if existing.request_fingerprint != fingerprint:
                raise ConflictError(
                    "Idempotency-Key already used with different payment parameters."
                )
            # L1: Detect stale INITIATING intents using DB clock_timestamp() and transition
            # idempotently to RECONCILIATION_REQUIRED without ever retrying Daraja.
            if (
                existing.status == "INITIATING"
                and existing.provider_checkout_request_id is None
            ):
                db_now = session.execute(text("SELECT clock_timestamp()")).scalar_one()
                grace_cutoff = existing.created_at + timedelta(
                    seconds=max(1, stale_initiating_grace_seconds)
                )
                if db_now >= existing.expires_at or db_now >= grace_cutoff:
                    existing.status = "RECONCILIATION_REQUIRED"
                    existing.failure_reason = (
                        "STK Push initiation stalled past grace window without confirmed "
                        "CheckoutRequestID; manual reconciliation required."
                    )
                    _ensure_reconciliation_and_outbox(
                        session,
                        tenant_id=portal_ctx.tenant_id,
                        intent=existing,
                        reconciliation_type="MANUAL_MATCH",
                        reason=(
                            "Stale INITIATING payment intent detected past grace window "
                            "without CheckoutRequestID."
                        ),
                        outbox_reason="stale_stk_initiation",
                        checkout_request_id="UNAVAILABLE",
                    )
                    session.add(
                        AuditLog(
                            tenant_id=portal_ctx.tenant_id,
                            actor_user_id=None,
                            action="portal.stk_push_stale_reconciliation",
                            resource_type="payment_intent",
                            resource_id=str(existing.id),
                            request_id=request_id,
                            ip_address=client_ip,
                            metadata_json={
                                "actor_type": "CAPTIVE_PORTAL_GUEST",
                                "tenant_slug": portal_ctx.tenant_slug,
                                "internal_reference": existing.internal_reference,
                                "grace_seconds": max(1, stale_initiating_grace_seconds),
                            },
                        )
                    )
                    session.flush()
                    session.refresh(existing)
            return PortalStkInitiationResult(
                intent=existing,
                package_name=pkg_name,
                status_token=None,
                claim_token=None,
            )

        # Create isolated GUEST customer per logical purchase (never link to REGISTERED customer).
        guest = Customer(
            tenant_id=portal_ctx.tenant_id,
            full_name=f"Portal Guest {clean_phone[-4:]}",
            primary_phone_e164=clean_phone,
            customer_type="GUEST",
            status="ACTIVE",
            notes=f"Captive portal purchase ({clean_mac})" if clean_mac else "Captive portal guest",
        )
        session.add(guest)
        session.flush()

        snapshot = create_package_snapshot_in_tx(
            session,
            tenant_id=portal_ctx.tenant_id,
            package_id=pkg.id,
            actor_user_id=None,
            request_id=request_id,
        )

        gateway_config = _decrypt_gateway_config(gateway, settings=settings)
        internal_ref = f"WF{secrets.token_hex(5).upper()}"

        # Explicit lifecycle: CREATED -> INITIATING committed before external Daraja I/O.
        intent_expires_at = datetime.now(UTC) + timedelta(minutes=15)
        intent = PaymentIntent(
            tenant_id=portal_ctx.tenant_id,
            gateway_account_id=gateway.id,
            customer_id=guest.id,
            package_snapshot_id=snapshot.id,
            idempotency_key=clean_idem,
            request_fingerprint=fingerprint,
            internal_reference=internal_ref,
            expected_amount=quantized_amount,
            currency_code=clean_currency,
            payer_phone_e164=clean_phone,
            provider_code=gateway.provider_code,
            status="CREATED",
            expires_at=intent_expires_at,
        )
        session.add(intent)
        session.flush()
        intent.status = "INITIATING"
        session.flush()

        # M12.9.3: Create durable PortalCredentialClaim with two distinct opaque tokens
        # (status_token for GET /status; claim_token for POST /claim-credentials).
        raw_status_token = secrets.token_urlsafe(32)
        raw_claim_token = secrets.token_urlsafe(32)
        claim = PortalCredentialClaim(
            tenant_id=portal_ctx.tenant_id,
            payment_intent_id=intent.id,
            status="UNCLAIMED",
            status_token_hash=_hash_secret(raw_status_token),
            claim_token_hash=_hash_secret(raw_claim_token),
            status_token_expires_at=intent_expires_at,
            claim_token_expires_at=intent_expires_at,
        )
        session.add(claim)
        session.flush()
        intent_id = intent.id

    if _crash_after_tx1:
        raise RuntimeError("Simulated crash between TX1 commit and Daraja initiation.")

    # Step 2: External Daraja HTTP call strictly OUTSIDE any open DB transaction.
    try:
        stk_result = adapter.initiate_stk_push(
            gateway_config,
            StkPushRequest(
                amount=quantized_amount,
                currency_code=clean_currency,
                payer_phone_e164=clean_phone,
                account_reference=internal_ref,
                transaction_desc=description,
            ),
        )
    except Exception as exc:
        stk_result = ProviderInitiationResult(
            accepted=False,
            ambiguous=True,
            error_message=f"Ambiguous provider initiation exception: {type(exc).__name__}",
        )

    # Step 3 (TX 2): Persist outcome (PENDING_CONFIRMATION | FAILED | RECONCILIATION_REQUIRED).
    with public_portal_tenant_transaction(session_factory, portal_ctx) as session:
        locked_intent = session.scalar(
            select(PaymentIntent).where(PaymentIntent.id == intent_id).with_for_update()
        )
        if locked_intent is None:
            raise AuthError("Payment intent disappeared during initiation.", status_code=500)

        if stk_result.accepted and stk_result.checkout_request_id:
            locked_intent.status = "PENDING_CONFIRMATION"
            locked_intent.provider_checkout_request_id = stk_result.checkout_request_id
            locked_intent.provider_merchant_request_id = stk_result.merchant_request_id
            locked_intent.failure_reason = None
        elif stk_result.ambiguous or (stk_result.accepted and not stk_result.checkout_request_id):
            locked_intent.status = "RECONCILIATION_REQUIRED"
            locked_intent.failure_reason = (
                stk_result.error_message
                or "Ambiguous provider outcome during STK Push initiation."
            )[:500]
            _ensure_reconciliation_and_outbox(
                session,
                tenant_id=portal_ctx.tenant_id,
                intent=locked_intent,
                reconciliation_type="MANUAL_MATCH",
                reason=(
                    "Ambiguous Daraja STK initiation outcome without confirmed CheckoutRequestID; "
                    "manual reconciliation required."
                ),
                outbox_reason="ambiguous_stk_initiation",
                checkout_request_id=locked_intent.provider_checkout_request_id or "UNAVAILABLE",
            )
        else:
            locked_intent.status = "FAILED"
            locked_intent.failure_reason = (
                stk_result.error_message
                or stk_result.response_description
                or "STK Push rejected by provider"
            )[:500]

        session.flush()
        session.refresh(locked_intent)
        session.add(
            AuditLog(
                tenant_id=portal_ctx.tenant_id,
                actor_user_id=None,
                action="portal.stk_push_initiated",
                resource_type="payment_intent",
                resource_id=str(locked_intent.id),
                request_id=request_id,
                ip_address=client_ip,
                metadata_json={
                    "actor_type": "CAPTIVE_PORTAL_GUEST",
                    "tenant_slug": portal_ctx.tenant_slug,
                    "status": locked_intent.status,
                    "internal_reference": locked_intent.internal_reference,
                    "expected_amount": str(locked_intent.expected_amount),
                    "currency_code": locked_intent.currency_code,
                    "checkout_request_id": locked_intent.provider_checkout_request_id,
                    "ambiguous": stk_result.ambiguous,
                },
            )
        )
        return PortalStkInitiationResult(
            intent=locked_intent,
            package_name=pkg_name,
            status_token=raw_status_token,
            claim_token=raw_claim_token,
        )


def _evaluate_portal_intent_state_in_tx(
    session: Session,
    *,
    tenant_id: UUID,
    intent: PaymentIntent,
) -> tuple[
    str,
    Payment | None,
    Subscription | None,
    PackageSnapshot | None,
    tuple[NetworkAccount, str] | None,
]:
    """Authoritatively derive public portal status from verified payment & RADIUS provisioning."""
    snapshot = (
        session.get(PackageSnapshot, intent.package_snapshot_id)
        if intent.package_snapshot_id is not None
        else None
    )

    if intent.status in ("CREATED", "INITIATING", "PENDING_CONFIRMATION"):
        return "PENDING", None, None, snapshot, None
    if intent.status in ("FAILED", "EXPIRED"):
        return "FAILED", None, None, snapshot, None
    if intent.status == "RECONCILIATION_REQUIRED":
        return "RECONCILIATION_REQUIRED", None, None, snapshot, None

    # intent.status == "CONFIRMED": verify Payment -> Subscription -> ACTIVATE_RADIUS -> RadCheck
    payment = session.scalar(
        select(Payment).where(
            Payment.tenant_id == tenant_id,
            Payment.payment_intent_id == intent.id,
        )
    )
    if payment is None:
        return "CONFIRMED", None, None, snapshot, None

    alloc = session.scalar(
        select(PaymentAllocation).where(
            PaymentAllocation.tenant_id == tenant_id,
            PaymentAllocation.payment_id == payment.id,
            PaymentAllocation.allocation_type == "PACKAGE_PURCHASE",
        )
    )
    if alloc is None:
        return "CONFIRMED", payment, None, snapshot, None

    sub_link = session.scalar(
        select(SubscriptionAllocation).where(
            SubscriptionAllocation.tenant_id == tenant_id,
            SubscriptionAllocation.payment_allocation_id == alloc.id,
        )
    )
    if sub_link is None:
        return "CONFIRMED", payment, None, snapshot, None

    sub = session.get(Subscription, sub_link.subscription_id)
    if sub is None:
        return "CONFIRMED", payment, None, snapshot, None

    if snapshot is None:
        snapshot = session.get(PackageSnapshot, sub.package_snapshot_id)

    job = session.scalar(
        select(ProvisioningJob)
        .where(
            ProvisioningJob.tenant_id == tenant_id,
            ProvisioningJob.subscription_id == sub.id,
            ProvisioningJob.job_type == "ACTIVATE_RADIUS",
        )
        .order_by(ProvisioningJob.created_at.desc())
        .limit(1)
    )
    if job is None or job.status in ("PENDING", "RUNNING", "PARTIAL_RETRY"):
        return "PROVISIONING", payment, sub, snapshot, None
    if job.status in ("FAILED", "DEAD_LETTER"):
        return "RECONCILIATION_REQUIRED", payment, sub, snapshot, None

    if job.status == "SUCCEEDED" and sub.status in ("ACTIVE", "READY_FOR_FIRST_USE"):
        customer = session.get(Customer, sub.customer_id)
        account = session.get(NetworkAccount, sub.network_account_id)
        if customer is not None and customer.customer_type == "GUEST" and account is not None:
            pw_row = session.scalar(
                select(RadCheck).where(
                    RadCheck.tenant_id == tenant_id,
                    RadCheck.network_account_id == account.id,
                    RadCheck.attribute == "Cleartext-Password",
                )
            )
            if pw_row is not None and pw_row.value:
                return "ACTIVE", payment, sub, snapshot, (account, pw_row.value)

    return "PROVISIONING", payment, sub, snapshot, None


def get_portal_payment_status(
    session_factory: sessionmaker[Session],
    *,
    tenant_slug: str,
    payment_intent_id: UUID,
    status_token: str,
) -> PortalPaymentStatusResult:
    """Return authoritative captive-portal payment/provisioning status (NEVER returns password).

    Statefulness note: When payment is CONFIRMED and the claim is still UNCLAIMED, this
    endpoint deliberately slides `status_token_expires_at` / `claim_token_expires_at` forward
    by 15 minutes up to a hard ceiling of `payment.received_at + 60 minutes` under `FOR UPDATE`
    so delayed provisioning never locks out a paying customer. For `PENDING_CONFIRMATION` Pesapal
    intents, it also race-safely ensures a durable `PaymentVerificationJob` exists (`ON CONFLICT
    DO NOTHING`) so delayed IPNs are still verified. Zero payment or provisioning records are
    mutated.
    """
    clean_token = status_token.strip()
    if not clean_token:
        raise AuthError(
            "Invalid or expired status token.",
            status_code=401,
            code="PORTAL_STATUS_TOKEN_INVALID",
        )

    from app.modules.vouchers.service import _resolve_active_public_tenant

    with _internal_auth_system_tx(session_factory) as session:
        tenant = _resolve_active_public_tenant(session, tenant_slug)
        portal_ctx = PublicPortalTenantContext(tenant_id=tenant.id, tenant_slug=tenant.slug)

    token_hash = _hash_secret(clean_token)
    with public_portal_tenant_transaction(session_factory, portal_ctx) as session:
        db_now = session.execute(text("SELECT clock_timestamp()")).scalar_one()
        claim = session.scalar(
            select(PortalCredentialClaim)
            .where(
                PortalCredentialClaim.tenant_id == portal_ctx.tenant_id,
                PortalCredentialClaim.payment_intent_id == payment_intent_id,
            )
            .with_for_update()
        )
        if (
            claim is None
            or not hmac.compare_digest(claim.status_token_hash, token_hash)
            or db_now > claim.status_token_expires_at
        ):
            raise AuthError(
                "Invalid or expired status token.",
                status_code=401,
                code="PORTAL_STATUS_TOKEN_INVALID",
            )

        intent = session.get(PaymentIntent, payment_intent_id)
        if intent is None:
            raise AuthError(
                "Invalid or expired status token.",
                status_code=401,
                code="PORTAL_STATUS_TOKEN_INVALID",
            )

        portal_status, payment, sub, snapshot, _creds = _evaluate_portal_intent_state_in_tx(
            session, tenant_id=portal_ctx.tenant_id, intent=intent
        )

        # If a Pesapal intent is still PENDING_CONFIRMATION on customer return, race-safely
        # ensure a durable verification job exists so delayed IPNs are still reconciled.
        if (
            intent.provider_code == "PESAPAL"
            and intent.status == "PENDING_CONFIRMATION"
            and intent.provider_checkout_request_id
        ):
            from sqlalchemy.dialects.postgresql import insert as pg_insert

            from app.modules.payments.models import PaymentVerificationJob

            session.execute(
                pg_insert(PaymentVerificationJob)
                .values(
                    id=uuid4(),
                    tenant_id=portal_ctx.tenant_id,
                    gateway_account_id=intent.gateway_account_id,
                    payment_intent_id=intent.id,
                    provider_code="PESAPAL",
                    provider_checkout_id=intent.provider_checkout_request_id,
                    status="PENDING",
                    attempts=0,
                    max_attempts=5,
                    next_attempt_at=db_now,
                )
                .on_conflict_do_nothing(constraint="uq_payment_verification_jobs_tenant_intent")
            )

        # Bounded sliding token renewal ONLY after payment confirmation while unclaimed.
        if (
            intent.status == "CONFIRMED"
            and payment is not None
            and portal_status in ("CONFIRMED", "PROVISIONING", "ACTIVE")
            and claim.status == "UNCLAIMED"
        ):
            hard_ceiling = payment.received_at + timedelta(
                minutes=PAID_TOKEN_MAX_LIFETIME_MINUTES
            )
            proposed = min(db_now + timedelta(minutes=15), hard_ceiling)
            if proposed > claim.status_token_expires_at:
                claim.status_token_expires_at = proposed
                claim.claim_token_expires_at = max(claim.claim_token_expires_at, proposed)
                session.flush()

        rate_limit = (
            format_mikrotik_rate_limit(
                upload_kbps=snapshot.upload_kbps, download_kbps=snapshot.download_kbps
            )
            if snapshot is not None
            else None
        )
        timeout_sec = (
            snapshot.validity_minutes * 60
            if snapshot is not None and snapshot.validity_minutes
            else None
        )
        pkg_name = snapshot.package_name if snapshot is not None else "Wi-Fi Package"
        sub_expires = sub.expires_at if sub is not None else None

        pending_msg = (
            "Waiting for authoritative Pesapal payment verification."
            if intent.provider_code == "PESAPAL"
            else "Waiting for M-Pesa payment confirmation."
        )
        msg_map = {
            "PENDING": pending_msg,
            "CONFIRMED": "Payment verified. Preparing your Wi-Fi access...",
            "PROVISIONING": "Provisioning your Wi-Fi session...",
            "ACTIVE": "Wi-Fi access is ready. Claim credentials to connect.",
            "FAILED": intent.failure_reason or "Payment failed or expired.",
            "RECONCILIATION_REQUIRED": (
                "Payment requires operator verification. Please contact hotspot support."
            ),
        }

        return PortalPaymentStatusResult(
            payment_intent_id=intent.id,
            portal_status=portal_status,
            package_name=pkg_name,
            expected_amount=intent.expected_amount,
            currency_code=intent.currency_code,
            rate_limit=rate_limit,
            session_timeout_seconds=timeout_sec,
            expires_at=sub_expires,
            credentials_ready=(portal_status == "ACTIVE" and claim.status == "UNCLAIMED"),
            credentials_claimed=(claim.status == "CLAIMED"),
            status_token_expires_at=claim.status_token_expires_at,
            message=msg_map.get(portal_status, "Checking payment status..."),
        )


def claim_portal_credentials(
    session_factory: sessionmaker[Session],
    *,
    tenant_slug: str,
    payment_intent_id: UUID,
    claim_token: str,
    claim_idempotency_key: str,
    request_id: str | None = None,
    client_ip: str | None = None,
) -> PortalCredentialClaimResult:
    """Atomically claim ephemeral hotspot credentials for a verified, provisioned portal purchase.

    - Requires the dedicated `claim_token` (distinct from `status_token`).
    - Serializes concurrent claims via `SELECT ... FOR UPDATE` on `portal_credential_claims`.
    - Succeeds ONLY when `portal_status == 'ACTIVE'` (verified payment + succeeded RADIUS job).
    - Allows at most 1 bounded lost-response recovery retry within 60 seconds with the exact
      same `X-Claim-Idempotency-Key` and zero `NetworkSession` rows; all other retries fail
      permanently with 410 GONE (`CREDENTIALS_ALREADY_CLAIMED`).
    """
    clean_token = claim_token.strip()
    clean_nonce = claim_idempotency_key.strip()
    if not clean_token:
        raise AuthError(
            "Invalid or expired credential claim token.",
            status_code=401,
            code="PORTAL_CLAIM_TOKEN_INVALID",
        )
    if not clean_nonce or len(clean_nonce) > 128:
        raise AuthError(
            "X-Claim-Idempotency-Key header is required (1–128 characters).",
            status_code=400,
            code="MISSING_CLAIM_IDEMPOTENCY_KEY",
        )

    from app.modules.vouchers.service import _resolve_active_public_tenant

    with _internal_auth_system_tx(session_factory) as session:
        tenant = _resolve_active_public_tenant(session, tenant_slug)
        portal_ctx = PublicPortalTenantContext(tenant_id=tenant.id, tenant_slug=tenant.slug)

    token_hash = _hash_secret(clean_token)
    with public_portal_tenant_transaction(session_factory, portal_ctx) as session:
        db_now = session.execute(text("SELECT clock_timestamp()")).scalar_one()
        claim = session.scalar(
            select(PortalCredentialClaim)
            .where(
                PortalCredentialClaim.tenant_id == portal_ctx.tenant_id,
                PortalCredentialClaim.payment_intent_id == payment_intent_id,
            )
            .with_for_update()
        )
        if (
            claim is None
            or not hmac.compare_digest(claim.claim_token_hash, token_hash)
            or db_now > claim.claim_token_expires_at
        ):
            raise AuthError(
                "Invalid or expired credential claim token.",
                status_code=401,
                code="PORTAL_CLAIM_TOKEN_INVALID",
            )

        if claim.status == "REVOKED":
            raise AuthError(
                "Credential claim has been revoked.",
                status_code=410,
                code="CREDENTIALS_REVOKED",
            )

        intent = session.get(PaymentIntent, payment_intent_id)
        if intent is None:
            raise AuthError(
                "Invalid or expired credential claim token.",
                status_code=401,
                code="PORTAL_CLAIM_TOKEN_INVALID",
            )

        portal_status, _payment, sub, snapshot, creds = _evaluate_portal_intent_state_in_tx(
            session, tenant_id=portal_ctx.tenant_id, intent=intent
        )
        if portal_status != "ACTIVE" or creds is None or snapshot is None:
            raise AuthError(
                "Wi-Fi credentials are not ready yet; payment and provisioning must finish first.",
                status_code=409,
                code="CREDENTIALS_NOT_READY",
            )

        account, hotspot_password = creds
        is_recovery_replay = False

        if claim.status == "UNCLAIMED":
            claim.status = "CLAIMED"
            claim.claim_nonce = clean_nonce
            claim.claim_attempts = 1
            claim.first_claimed_at = db_now
            claim.last_claimed_at = db_now
        elif claim.status == "CLAIMED":
            has_session = (
                session.scalar(
                    select(NetworkSession.id)
                    .where(
                        NetworkSession.tenant_id == portal_ctx.tenant_id,
                        NetworkSession.network_account_id == account.id,
                    )
                    .limit(1)
                )
                is not None
            )
            within_window = (
                claim.first_claimed_at is not None
                and db_now <= claim.first_claimed_at + timedelta(
                    seconds=CLAIM_RECOVERY_WINDOW_SECONDS
                )
            )
            same_nonce = claim.claim_nonce is not None and hmac.compare_digest(
                claim.claim_nonce, clean_nonce
            )
            if (
                same_nonce
                and within_window
                and claim.claim_attempts < CLAIM_MAX_DISCLOSURES
                and not has_session
            ):
                claim.claim_attempts += 1
                claim.last_claimed_at = db_now
                is_recovery_replay = True
            else:
                raise AuthError(
                    "Wi-Fi credentials for this purchase have already been claimed.",
                    status_code=410,
                    code="CREDENTIALS_ALREADY_CLAIMED",
                )

        session.add(
            AuditLog(
                tenant_id=portal_ctx.tenant_id,
                actor_user_id=None,
                action="portal.credentials_claimed",
                resource_type="payment_intent",
                resource_id=str(intent.id),
                request_id=request_id,
                ip_address=client_ip,
                metadata_json={
                    "actor_type": "CAPTIVE_PORTAL_GUEST",
                    "tenant_slug": portal_ctx.tenant_slug,
                    "claim_attempt": claim.claim_attempts,
                    "recovery_replay": is_recovery_replay,
                },
            )
        )
        session.flush()

        rate_limit = format_mikrotik_rate_limit(
            upload_kbps=snapshot.upload_kbps, download_kbps=snapshot.download_kbps
        )
        timeout_sec = snapshot.validity_minutes * 60 if snapshot.validity_minutes else None
        return PortalCredentialClaimResult(
            hotspot_username=account.username,
            hotspot_password=hotspot_password,
            package_name=snapshot.package_name,
            rate_limit=rate_limit,
            session_timeout_seconds=timeout_sec,
            expires_at=sub.expires_at if sub is not None else None,
            message="Wi-Fi credentials issued. Completing hotspot login...",
        )


def _settle_confirmed_provider_payment(
    session: Session,
    *,
    intent: PaymentIntent,
    provider_transaction_ref: str,
    callback_receipt_number: str | None,
    receipt_verification_status: str,
    paid_amount: Decimal,
    authoritative_payer_phone_e164: str | None,
    now: datetime,
    actor_user_id: UUID | None = None,
    request_id: str | None = None,
) -> tuple[Payment, bool]:
    """Atomically settle a verified provider payment inside an active tenant transaction.

    Uses `provider_transaction_ref` (the provider-verified CheckoutRequestID for STK Push,
    or authoritative provider reference when independently returned) as the primary external
    transaction identity, preserving `callback_receipt_number` separately with explicit
    `receipt_verification_status`.
    """
    existing_by_intent = session.scalar(
        select(Payment).where(
            Payment.tenant_id == intent.tenant_id,
            Payment.payment_intent_id == intent.id,
        )
    )
    if existing_by_intent is not None:
        return existing_by_intent, True

    existing_payment = session.scalar(
        select(Payment).where(
            Payment.tenant_id == intent.tenant_id,
            Payment.provider_code == intent.provider_code,
            Payment.provider_transaction_ref == provider_transaction_ref,
        )
    )
    if existing_payment is not None:
        return existing_payment, True

    quantized_paid = paid_amount.quantize(Decimal("0.01"))
    expected = intent.expected_amount.quantize(Decimal("0.01"))
    is_late = intent.status == "EXPIRED" or (
        intent.status == "PENDING_CONFIRMATION" and intent.expires_at < now
    )

    if quantized_paid == expected:
        settlement_status = "CONFIRMED"
    elif quantized_paid > expected:
        settlement_status = "OVERPAID"
    else:
        settlement_status = "UNDERPAID"

    payment = Payment(
        tenant_id=intent.tenant_id,
        payment_intent_id=intent.id,
        gateway_account_id=intent.gateway_account_id,
        customer_id=intent.customer_id,
        provider_code=intent.provider_code,
        provider_transaction_ref=provider_transaction_ref,
        callback_receipt_number=callback_receipt_number,
        receipt_verification_status=receipt_verification_status,
        amount=quantized_paid,
        currency_code=intent.currency_code,
        payer_phone_e164=authoritative_payer_phone_e164 or intent.payer_phone_e164,
        settlement_status=settlement_status,
        received_at=now,
    )
    session.add(payment)
    session.flush()

    target_type = "package_snapshot" if intent.package_snapshot_id else "payment_intent"
    target_id = str(intent.package_snapshot_id or intent.id)

    if is_late:
        intent.status = "RECONCILIATION_REQUIRED"
        session.add(
            PaymentReconciliation(
                tenant_id=intent.tenant_id,
                payment_intent_id=intent.id,
                payment_id=payment.id,
                reconciliation_type="LATE_CALLBACK",
                status="OPEN",
                discrepancy_amount=(quantized_paid - expected).quantize(Decimal("0.01")),
                currency_code=intent.currency_code,
                reason="Provider settlement callback arrived after payment intent expired.",
            )
        )
        session.add(
            OutboxEvent(
                tenant_id=intent.tenant_id,
                event_type="payment.reconciliation_required",
                aggregate_type="payment",
                aggregate_id=str(payment.id),
                payload_json={
                    "payment_id": str(payment.id),
                    "payment_intent_id": str(intent.id),
                    "reconciliation_type": "LATE_CALLBACK",
                    "provider_transaction_ref": provider_transaction_ref,
                    "expected_amount": str(expected),
                    "paid_amount": str(quantized_paid),
                    "currency_code": intent.currency_code,
                },
                status="PENDING",
            )
        )
    elif settlement_status == "UNDERPAID":
        shortfall = (expected - quantized_paid).quantize(Decimal("0.01"))
        intent.status = "RECONCILIATION_REQUIRED"
        session.add(
            PaymentReconciliation(
                tenant_id=intent.tenant_id,
                payment_intent_id=intent.id,
                payment_id=payment.id,
                reconciliation_type="UNDERPAYMENT_SHORTFALL",
                status="OPEN",
                discrepancy_amount=shortfall,
                currency_code=intent.currency_code,
                reason=f"Paid {quantized_paid} {intent.currency_code} < expected {expected}.",
            )
        )
        session.add(
            OutboxEvent(
                tenant_id=intent.tenant_id,
                event_type="payment.reconciliation_required",
                aggregate_type="payment",
                aggregate_id=str(payment.id),
                payload_json={
                    "payment_id": str(payment.id),
                    "payment_intent_id": str(intent.id),
                    "reconciliation_type": "UNDERPAYMENT_SHORTFALL",
                    "provider_transaction_ref": provider_transaction_ref,
                    "expected_amount": str(expected),
                    "paid_amount": str(quantized_paid),
                    "shortfall_amount": str(shortfall),
                    "currency_code": intent.currency_code,
                },
                status="PENDING",
            )
        )
    elif settlement_status == "OVERPAID":
        # Approved Option 1: Confirmed purchase + unconsumed customer overpayment credit +
        # open excess reconciliation item + payment.confirmed outbox event.
        excess = (quantized_paid - expected).quantize(Decimal("0.01"))
        intent.status = "CONFIRMED"
        session.add(
            PaymentAllocation(
                tenant_id=intent.tenant_id,
                payment_id=payment.id,
                customer_id=intent.customer_id,
                allocation_type="PACKAGE_PURCHASE",
                amount=expected,
                currency_code=intent.currency_code,
                target_resource_type=target_type,
                target_resource_id=target_id,
                notes="Allocated expected amount toward package purchase.",
            )
        )
        session.add(
            PaymentAllocation(
                tenant_id=intent.tenant_id,
                payment_id=payment.id,
                customer_id=intent.customer_id,
                allocation_type="OVERPAYMENT_CREDIT",
                amount=excess,
                currency_code=intent.currency_code,
                target_resource_type="customer_credit",
                target_resource_id=str(intent.customer_id)
                if intent.customer_id
                else str(intent.id),
                notes="Excess overpayment preserved as unconsumed customer credit pending action.",
            )
        )
        session.add(
            Receipt(
                tenant_id=intent.tenant_id,
                payment_id=payment.id,
                receipt_number=f"RCP-{secrets.token_hex(4).upper()}",
                amount=quantized_paid,
                currency_code=intent.currency_code,
                issued_at=now,
                metadata_json={
                    "provider_transaction_ref": provider_transaction_ref,
                    "settlement_status": "OVERPAID",
                    "package_purchase_amount": str(expected),
                    "overpayment_credit_amount": str(excess),
                    "currency_code": intent.currency_code,
                },
            )
        )
        session.add(
            PaymentReconciliation(
                tenant_id=intent.tenant_id,
                payment_intent_id=intent.id,
                payment_id=payment.id,
                reconciliation_type="OVERPAYMENT_EXCESS",
                status="OPEN",
                discrepancy_amount=excess,
                currency_code=intent.currency_code,
                reason=(
                    f"Overpayment of {excess} {intent.currency_code} held as customer credit "
                    "for explicit auditable resolution."
                ),
            )
        )
        session.add(
            OutboxEvent(
                tenant_id=intent.tenant_id,
                event_type="payment.confirmed",
                aggregate_type="payment",
                aggregate_id=str(payment.id),
                payload_json={
                    "payment_id": str(payment.id),
                    "payment_intent_id": str(intent.id),
                    "customer_id": str(intent.customer_id) if intent.customer_id else None,
                    "package_snapshot_id": (
                        str(intent.package_snapshot_id) if intent.package_snapshot_id else None
                    ),
                    "provider_transaction_ref": provider_transaction_ref,
                    "settlement_status": "OVERPAID",
                    "expected_amount": str(expected),
                    "paid_amount": str(quantized_paid),
                    "overpayment_credit_amount": str(excess),
                    "currency_code": intent.currency_code,
                },
                status="PENDING",
            )
        )
    else:
        # Exact match (CONFIRMED).
        intent.status = "CONFIRMED"
        session.add(
            PaymentAllocation(
                tenant_id=intent.tenant_id,
                payment_id=payment.id,
                customer_id=intent.customer_id,
                allocation_type="PACKAGE_PURCHASE",
                amount=quantized_paid,
                currency_code=intent.currency_code,
                target_resource_type=target_type,
                target_resource_id=target_id,
                notes="Exact payment allocated to package purchase.",
            )
        )
        session.add(
            Receipt(
                tenant_id=intent.tenant_id,
                payment_id=payment.id,
                receipt_number=f"RCP-{secrets.token_hex(4).upper()}",
                amount=quantized_paid,
                currency_code=intent.currency_code,
                issued_at=now,
                metadata_json={
                    "provider_transaction_ref": provider_transaction_ref,
                    "settlement_status": "CONFIRMED",
                    "package_purchase_amount": str(quantized_paid),
                    "currency_code": intent.currency_code,
                },
            )
        )
        session.add(
            OutboxEvent(
                tenant_id=intent.tenant_id,
                event_type="payment.confirmed",
                aggregate_type="payment",
                aggregate_id=str(payment.id),
                payload_json={
                    "payment_id": str(payment.id),
                    "payment_intent_id": str(intent.id),
                    "customer_id": str(intent.customer_id) if intent.customer_id else None,
                    "package_snapshot_id": (
                        str(intent.package_snapshot_id) if intent.package_snapshot_id else None
                    ),
                    "provider_transaction_ref": provider_transaction_ref,
                    "settlement_status": "CONFIRMED",
                    "expected_amount": str(expected),
                    "paid_amount": str(quantized_paid),
                    "currency_code": intent.currency_code,
                },
                status="PENDING",
            )
        )

    if not is_late and settlement_status in ("CONFIRMED", "OVERPAID"):
        from app.modules.subscriptions.service import enqueue_scheduler_tenant

        enqueue_scheduler_tenant(
            session,
            tenant_id=intent.tenant_id,
            queue_kind="OUTBOX_PENDING",
            due_at=now,
        )

    session.add(
        AuditLog(
            tenant_id=intent.tenant_id,
            actor_user_id=actor_user_id,
            action="payment.settled",
            resource_type="payment",
            resource_id=str(payment.id),
            request_id=request_id,
            metadata_json={
                "payment_intent_id": str(intent.id),
                "provider_transaction_ref": provider_transaction_ref,
                "settlement_status": settlement_status,
                "is_late": is_late,
                "amount": str(quantized_paid),
                "currency_code": intent.currency_code,
            },
        )
    )
    return payment, False


def _ensure_reconciliation_and_outbox(
    session: Session,
    *,
    tenant_id: UUID,
    intent: PaymentIntent,
    reconciliation_type: str,
    reason: str,
    outbox_reason: str,
    checkout_request_id: str,
    discrepancy_amount: Decimal | None = None,
    extra_payload: dict[str, Any] | None = None,
) -> None:
    """Idempotently open a reconciliation record and outbox event without duplicating them."""
    existing_recon = session.scalar(
        select(PaymentReconciliation).where(
            PaymentReconciliation.tenant_id == tenant_id,
            PaymentReconciliation.payment_intent_id == intent.id,
            PaymentReconciliation.reconciliation_type == reconciliation_type,
            PaymentReconciliation.status == "OPEN",
        )
    )
    if existing_recon is None:
        session.add(
            PaymentReconciliation(
                tenant_id=tenant_id,
                payment_intent_id=intent.id,
                payment_id=None,
                reconciliation_type=reconciliation_type,
                status="OPEN",
                discrepancy_amount=discrepancy_amount,
                currency_code=intent.currency_code,
                reason=reason,
            )
        )

    existing_outbox = session.scalar(
        select(OutboxEvent).where(
            OutboxEvent.tenant_id == tenant_id,
            OutboxEvent.event_type == "payment.reconciliation_required",
            OutboxEvent.aggregate_type == "payment_intent",
            OutboxEvent.aggregate_id == str(intent.id),
            OutboxEvent.status == "PENDING",
        )
    )
    if existing_outbox is None:
        payload: dict[str, Any] = {
            "payment_intent_id": str(intent.id),
            "checkout_request_id": checkout_request_id,
            "reconciliation_type": reconciliation_type,
            "reason": outbox_reason,
            **(extra_payload or {}),
        }
        session.add(
            OutboxEvent(
                tenant_id=tenant_id,
                event_type="payment.reconciliation_required",
                aggregate_type="payment_intent",
                aggregate_id=str(intent.id),
                payload_json=payload,
                status="PENDING",
            )
        )


def process_mpesa_callback(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    adapter: PaymentProviderAdapter,
    gateway_account_id: UUID,
    callback_secret: str,
    raw_payload: dict[str, Any],
    request_id: str | None = None,
) -> CallbackProcessingResult:
    """Authenticate, validate, independently verify with Daraja, and settle idempotently.

    Trust model:
    - The URL-embedded `callback_secret` is a bearer routing/filtering credential only;
      it does NOT independently prove Safaricom originated the request.
    - Before creating any confirmed payment, allocation, receipt, or `payment.confirmed`
      outbox event, the transaction is independently verified via Daraja STK Push Query
      strictly OUTSIDE any open database transaction.
    - Unavailable or inconclusive provider verification is handled as
      `RECONCILIATION_REQUIRED` (never treated as successful).
    """
    # Step 1: Authenticate gateway_account_id + callback_secret and decrypt gateway config.
    with _internal_auth_system_tx(session_factory) as session:
        account = session.scalar(
            select(PaymentGatewayAccount).where(
                PaymentGatewayAccount.id == gateway_account_id,
                PaymentGatewayAccount.is_active.is_(True),
            )
        )
        if account is None:
            raise AuthError(
                "Invalid payment callback credentials.",
                status_code=401,
                code="invalid_callback_auth",
            )
        presented_hash = _hash_secret(callback_secret)
        if not hmac.compare_digest(presented_hash, account.callback_secret_hash):
            raise AuthError(
                "Invalid payment callback credentials.",
                status_code=401,
                code="invalid_callback_auth",
            )
        tenant_id = account.tenant_id
        provider_code = account.provider_code
        gateway_config = _decrypt_gateway_config(account, settings=settings)

    # Step 2: Parse and strictly validate callback fields (pure CPU, no DB tx).
    try:
        parsed: ParsedPaymentCallback = adapter.parse_stk_callback(raw_payload)
    except ValueError as exc:
        raise AuthError(str(exc), status_code=400, code="invalid_callback_payload") from exc

    if len(parsed.checkout_request_id) > 128:
        raise AuthError(
            "Invalid CheckoutRequestID length.",
            status_code=400,
            code="invalid_checkout_request_id",
        )
    if parsed.payer_phone_e164 is not None and not _E164_PHONE_RE.match(parsed.payer_phone_e164):
        raise AuthError(
            "Invalid payer phone format in callback.",
            status_code=400,
            code="invalid_payer_phone",
        )

    normalized_ref: str | None = None
    if parsed.provider_transaction_ref is not None:
        normalized_ref = parsed.provider_transaction_ref.strip().upper()

    ref_valid = bool(normalized_ref and _MPESA_RECEIPT_RE.match(normalized_ref))
    amount_valid = parsed.paid_amount is not None and parsed.paid_amount > Decimal("0.00")
    metadata_complete = ref_valid and amount_valid

    callback_ctx = VerifiedTenantContext(
        tenant_id=tenant_id,
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    event_key = f"{parsed.checkout_request_id}:{parsed.result_code}:{normalized_ref or 'NONE'}"

    # Step 3: Short tenant-scoped pre-check (idempotency & gateway/intent ownership).
    # Closed completely BEFORE making any external provider verification HTTP call.
    with tenant_scoped_transaction(session_factory, callback_ctx) as session:
        existing_cb = session.scalar(
            select(PaymentCallback).where(
                PaymentCallback.tenant_id == tenant_id,
                PaymentCallback.provider_code == provider_code,
                PaymentCallback.provider_event_key == event_key,
            )
        )
        if existing_cb is not None and existing_cb.processed_at is not None:
            existing_intent = (
                session.scalar(
                    select(PaymentIntent).where(PaymentIntent.id == existing_cb.payment_intent_id)
                )
                if existing_cb.payment_intent_id
                else None
            )
            existing_payment = (
                session.scalar(
                    select(Payment).where(
                        Payment.tenant_id == tenant_id,
                        Payment.payment_intent_id == existing_cb.payment_intent_id,
                    )
                )
                if existing_cb.payment_intent_id
                else None
            )
            return CallbackProcessingResult(
                already_processed=True,
                intent_status=existing_intent.status if existing_intent else None,
                payment_id=existing_payment.id if existing_payment else None,
                settlement_status=existing_payment.settlement_status if existing_payment else None,
                verification_status="VERIFIED",
            )

        pre_intent = session.scalar(
            select(PaymentIntent).where(
                PaymentIntent.provider_checkout_request_id == parsed.checkout_request_id,
                PaymentIntent.gateway_account_id == gateway_account_id,
            )
        )
        if pre_intent is None:
            raise AuthError(
                "Payment intent not found for gateway tenant.",
                status_code=404,
                code="payment_intent_not_found",
            )
        if (
            pre_intent.provider_merchant_request_id
            and parsed.merchant_request_id
            and pre_intent.provider_merchant_request_id != parsed.merchant_request_id
        ):
            raise AuthError(
                "Callback MerchantRequestID does not match payment intent.",
                status_code=400,
                code="merchant_request_mismatch",
            )

        # Check if this payment intent / CheckoutRequestID is already settled (even if a
        # replay arrives with a different callback-supplied MpesaReceiptNumber).
        existing_intent_payment = session.scalar(
            select(Payment).where(
                Payment.tenant_id == tenant_id,
                Payment.payment_intent_id == pre_intent.id,
            )
        )
        if existing_intent_payment is not None:
            return CallbackProcessingResult(
                already_processed=True,
                intent_status=pre_intent.status,
                payment_id=existing_intent_payment.id,
                settlement_status=existing_intent_payment.settlement_status,
                verification_status="VERIFIED",
            )

        if normalized_ref:
            existing_payment = session.scalar(
                select(Payment).where(
                    Payment.provider_code == provider_code,
                    Payment.provider_transaction_ref == normalized_ref,
                )
            )
            if existing_payment is not None:
                return CallbackProcessingResult(
                    already_processed=True,
                    intent_status=pre_intent.status,
                    payment_id=existing_payment.id,
                    settlement_status=existing_payment.settlement_status,
                    verification_status="VERIFIED",
                )

    # Step 4: Independent provider verification strictly OUTSIDE any open DB transaction.
    try:
        verification = adapter.query_transaction_status(gateway_config, parsed.checkout_request_id)
    except Exception as exc:
        verification = ProviderStatusResult(
            reachable=False,
            settled=False,
            failed=False,
            result_desc=f"Provider verification error: {type(exc).__name__}",
        )
    now = datetime.now(UTC)

    # Step 5: Atomic tenant-scoped persistence of verified settlement or reconciliation.
    with tenant_scoped_transaction(session_factory, callback_ctx) as session:
        intent = session.scalar(
            select(PaymentIntent)
            .where(
                PaymentIntent.provider_checkout_request_id == parsed.checkout_request_id,
                PaymentIntent.gateway_account_id == gateway_account_id,
            )
            .with_for_update()
        )
        if intent is None:
            raise AuthError(
                "Payment intent not found for gateway tenant.",
                status_code=404,
                code="payment_intent_not_found",
            )

        cb_row = session.scalar(
            select(PaymentCallback).where(
                PaymentCallback.tenant_id == tenant_id,
                PaymentCallback.provider_code == provider_code,
                PaymentCallback.provider_event_key == event_key,
            )
        )
        if cb_row is not None and cb_row.processed_at is not None:
            existing_payment = (
                session.scalar(
                    select(Payment).where(
                        Payment.tenant_id == tenant_id,
                        Payment.payment_intent_id == cb_row.payment_intent_id,
                    )
                )
                if cb_row.payment_intent_id
                else None
            )
            return CallbackProcessingResult(
                already_processed=True,
                intent_status=intent.status,
                payment_id=existing_payment.id if existing_payment else None,
                settlement_status=existing_payment.settlement_status if existing_payment else None,
                verification_status="VERIFIED",
            )

        # Final idempotency check inside the FOR UPDATE settlement transaction by intent
        # and verified CheckoutRequestID (blocks duplicate payments even with fabricated refs).
        locked_intent_payment = session.scalar(
            select(Payment).where(
                Payment.tenant_id == tenant_id,
                Payment.payment_intent_id == intent.id,
            )
        )
        if locked_intent_payment is not None:
            return CallbackProcessingResult(
                already_processed=True,
                intent_status=intent.status,
                payment_id=locked_intent_payment.id,
                settlement_status=locked_intent_payment.settlement_status,
                verification_status="VERIFIED",
            )

        if normalized_ref:
            locked_existing_payment = session.scalar(
                select(Payment).where(
                    Payment.tenant_id == tenant_id,
                    Payment.provider_code == provider_code,
                    Payment.provider_transaction_ref == normalized_ref,
                )
            )
            if locked_existing_payment is not None:
                return CallbackProcessingResult(
                    already_processed=True,
                    intent_status=intent.status,
                    payment_id=locked_existing_payment.id,
                    settlement_status=locked_existing_payment.settlement_status,
                    verification_status="VERIFIED",
                )

        phone_matches_intent = (
            parsed.payer_phone_e164 is None or parsed.payer_phone_e164 == intent.payer_phone_e164
        )
        merchant_verified = (
            verification.merchant_request_id is None
            or intent.provider_merchant_request_id is None
            or verification.merchant_request_id == intent.provider_merchant_request_id
        )
        enriched_payload: dict[str, Any] = {
            "callback_supplied_metadata": {
                **parsed.sanitized_payload,
                "payer_phone_e164": parsed.payer_phone_e164,
                "payer_phone_matches_intent": phone_matches_intent,
            },
            "provider_verified_status": {
                "source": "DARAJA_STK_PUSH_QUERY",
                "reachable": verification.reachable,
                "settled": verification.settled,
                "failed": verification.failed,
                "result_code": verification.result_code,
                "result_desc": verification.result_desc,
                "checkout_request_id_verified": verification.reachable,
                "merchant_request_id_verified": merchant_verified,
                "authoritative_amount_supplied": verification.amount is not None,
                "authoritative_ref_supplied": verification.provider_transaction_ref is not None,
                "authoritative_phone_supplied": verification.payer_phone_e164 is not None,
            },
        }

        if cb_row is None:
            cb_row = PaymentCallback(
                tenant_id=tenant_id,
                gateway_account_id=gateway_account_id,
                payment_intent_id=intent.id,
                provider_code=provider_code,
                provider_event_key=event_key,
                checkout_request_id=parsed.checkout_request_id,
                provider_transaction_ref=normalized_ref,
                result_code=parsed.result_code,
                result_desc=parsed.result_desc[:500] if parsed.result_desc else None,
                sanitized_payload_json=enriched_payload,
                received_at=now,
                processed_at=None,
            )
            session.add(cb_row)
        else:
            cb_row.sanitized_payload_json = enriched_payload

        # Case A: Callback reports ResultCode == 0 (must pass independent provider verification).
        if parsed.result_code == 0:
            if not verification.reachable or (not verification.settled and not verification.failed):
                if intent.status in ("CREATED", "INITIATING", "PENDING_CONFIRMATION"):
                    intent.status = "RECONCILIATION_REQUIRED"
                _ensure_reconciliation_and_outbox(
                    session,
                    tenant_id=tenant_id,
                    intent=intent,
                    reconciliation_type="STATUS_QUERY",
                    reason=(
                        "Daraja provider verification unavailable or inconclusive for "
                        f"CheckoutRequestID {parsed.checkout_request_id}: "
                        f"{verification.result_desc or 'pending/unreachable'}"
                    ),
                    outbox_reason="provider_verification_inconclusive",
                    checkout_request_id=parsed.checkout_request_id,
                    extra_payload={"reachable": verification.reachable},
                )
                session.add(
                    AuditLog(
                        tenant_id=tenant_id,
                        actor_user_id=None,
                        action="payment.callback_verification_inconclusive",
                        resource_type="payment_intent",
                        resource_id=str(intent.id),
                        request_id=request_id,
                        metadata_json={
                            "checkout_request_id": parsed.checkout_request_id,
                            "reachable": verification.reachable,
                            "result_desc": (verification.result_desc or "")[:200],
                        },
                    )
                )
                session.flush()
                return CallbackProcessingResult(
                    already_processed=False,
                    intent_status=intent.status,
                    payment_id=None,
                    settlement_status=None,
                    verification_status="INCONCLUSIVE",
                )

            if (
                verification.failed
                or (verification.result_code is not None and verification.result_code != 0)
                or not merchant_verified
            ):
                cb_row.processed_at = now
                if intent.status != "CONFIRMED":
                    intent.status = "RECONCILIATION_REQUIRED"
                _ensure_reconciliation_and_outbox(
                    session,
                    tenant_id=tenant_id,
                    intent=intent,
                    reconciliation_type="STATUS_QUERY",
                    reason=(
                        "Provider verification contradicted callback: "
                        f"failed={verification.failed}, result_code={verification.result_code}, "
                        f"merchant_verified={merchant_verified}."
                    ),
                    outbox_reason="provider_verification_failed",
                    checkout_request_id=parsed.checkout_request_id,
                    extra_payload={"merchant_verified": merchant_verified},
                )
                session.add(
                    AuditLog(
                        tenant_id=tenant_id,
                        actor_user_id=None,
                        action="payment.callback_verification_failed",
                        resource_type="payment_intent",
                        resource_id=str(intent.id),
                        request_id=request_id,
                        metadata_json={
                            "checkout_request_id": parsed.checkout_request_id,
                            "provider_failed": verification.failed,
                            "provider_result_code": verification.result_code,
                            "merchant_verified": merchant_verified,
                        },
                    )
                )
                session.flush()
                return CallbackProcessingResult(
                    already_processed=False,
                    intent_status=intent.status,
                    payment_id=None,
                    settlement_status=None,
                    verification_status="REJECTED",
                )

            # Provider confirmed ResultCode=0! Never discard a confirmed transaction if
            # callback metadata is missing/malformed: route to reconciliation instead.
            if not metadata_complete:
                cb_row.processed_at = now
                if intent.status != "CONFIRMED":
                    intent.status = "RECONCILIATION_REQUIRED"
                _ensure_reconciliation_and_outbox(
                    session,
                    tenant_id=tenant_id,
                    intent=intent,
                    reconciliation_type="STATUS_QUERY",
                    reason=(
                        "Daraja confirmed transaction success, but callback metadata "
                        "(Amount or MpesaReceiptNumber) is missing or malformed; "
                        "operator must confirm actual M-Pesa amount and receipt."
                    ),
                    outbox_reason="callback_metadata_incomplete",
                    checkout_request_id=parsed.checkout_request_id,
                    extra_payload={"ref_valid": ref_valid, "amount_valid": amount_valid},
                )
                session.add(
                    AuditLog(
                        tenant_id=tenant_id,
                        actor_user_id=None,
                        action="payment.callback_metadata_incomplete",
                        resource_type="payment_intent",
                        resource_id=str(intent.id),
                        request_id=request_id,
                        metadata_json={
                            "checkout_request_id": parsed.checkout_request_id,
                            "ref_valid": ref_valid,
                            "amount_valid": amount_valid,
                        },
                    )
                )
                session.flush()
                return CallbackProcessingResult(
                    already_processed=False,
                    intent_status=intent.status,
                    payment_id=None,
                    settlement_status=None,
                    verification_status="RECONCILIATION_REQUIRED",
                )

            assert normalized_ref is not None and parsed.paid_amount is not None
            quantized_cb_amount = parsed.paid_amount.quantize(Decimal("0.01"))
            expected_amt = intent.expected_amount.quantize(Decimal("0.01"))

            ref_mismatch = (
                verification.provider_transaction_ref is not None
                and verification.provider_transaction_ref.strip().upper() != normalized_ref
            )
            amount_mismatch = (
                verification.amount is not None
                and verification.amount.quantize(Decimal("0.01")) != quantized_cb_amount
            )
            phone_mismatch = (
                verification.payer_phone_e164 is not None
                and parsed.payer_phone_e164 is not None
                and verification.payer_phone_e164 != parsed.payer_phone_e164
            )

            if ref_mismatch or amount_mismatch or phone_mismatch:
                cb_row.processed_at = now
                if intent.status != "CONFIRMED":
                    intent.status = "RECONCILIATION_REQUIRED"
                discrepancy = (
                    (quantized_cb_amount - verification.amount.quantize(Decimal("0.01")))
                    if amount_mismatch and verification.amount is not None
                    else None
                )
                _ensure_reconciliation_and_outbox(
                    session,
                    tenant_id=tenant_id,
                    intent=intent,
                    reconciliation_type="STATUS_QUERY",
                    reason=(
                        "Provider authoritative metadata contradicted callback: "
                        f"ref_mismatch={ref_mismatch}, amount_mismatch={amount_mismatch}, "
                        f"phone_mismatch={phone_mismatch}."
                    ),
                    outbox_reason="provider_verification_failed",
                    checkout_request_id=parsed.checkout_request_id,
                    discrepancy_amount=discrepancy,
                    extra_payload={
                        "ref_mismatch": ref_mismatch,
                        "amount_mismatch": amount_mismatch,
                        "phone_mismatch": phone_mismatch,
                    },
                )
                session.add(
                    AuditLog(
                        tenant_id=tenant_id,
                        actor_user_id=None,
                        action="payment.callback_verification_failed",
                        resource_type="payment_intent",
                        resource_id=str(intent.id),
                        request_id=request_id,
                        metadata_json={
                            "checkout_request_id": parsed.checkout_request_id,
                            "ref_mismatch": ref_mismatch,
                            "amount_mismatch": amount_mismatch,
                            "phone_mismatch": phone_mismatch,
                        },
                    )
                )
                session.flush()
                return CallbackProcessingResult(
                    already_processed=False,
                    intent_status=intent.status,
                    payment_id=None,
                    settlement_status=None,
                    verification_status="REJECTED",
                )

            # Safeguard: never allow unverified callback phone to override server-side intent.
            if not phone_matches_intent and verification.payer_phone_e164 is None:
                cb_row.processed_at = now
                if intent.status != "CONFIRMED":
                    intent.status = "RECONCILIATION_REQUIRED"
                _ensure_reconciliation_and_outbox(
                    session,
                    tenant_id=tenant_id,
                    intent=intent,
                    reconciliation_type="STATUS_QUERY",
                    reason=(
                        "Daraja confirmed transaction success, but callback PhoneNumber "
                        "differs from PaymentIntent payer_phone_e164 without independent "
                        "provider verification; operator reconciliation required."
                    ),
                    outbox_reason="callback_unverified_phone_mismatch",
                    checkout_request_id=parsed.checkout_request_id,
                )
                session.add(
                    AuditLog(
                        tenant_id=tenant_id,
                        actor_user_id=None,
                        action="payment.callback_unverified_phone_mismatch",
                        resource_type="payment_intent",
                        resource_id=str(intent.id),
                        request_id=request_id,
                        metadata_json={"checkout_request_id": parsed.checkout_request_id},
                    )
                )
                session.flush()
                return CallbackProcessingResult(
                    already_processed=False,
                    intent_status=intent.status,
                    payment_id=None,
                    settlement_status=None,
                    verification_status="RECONCILIATION_REQUIRED",
                )

            # Safeguard: NEVER create OVERPAYMENT_CREDIT from an unverified callback amount.
            if quantized_cb_amount > expected_amt and verification.amount is None:
                cb_row.processed_at = now
                if intent.status != "CONFIRMED":
                    intent.status = "RECONCILIATION_REQUIRED"
                claimed_excess = (quantized_cb_amount - expected_amt).quantize(Decimal("0.01"))
                _ensure_reconciliation_and_outbox(
                    session,
                    tenant_id=tenant_id,
                    intent=intent,
                    reconciliation_type="OVERPAYMENT_EXCESS",
                    reason=(
                        "Daraja confirmed transaction success, but callback overpayment "
                        f"amount ({quantized_cb_amount} vs expected {expected_amt}) was not "
                        "independently verified by provider; operator must confirm actual "
                        "M-Pesa amount and receipt before creating overpayment credit."
                    ),
                    outbox_reason="callback_unverified_overpayment",
                    checkout_request_id=parsed.checkout_request_id,
                    discrepancy_amount=claimed_excess,
                    extra_payload={
                        "expected_amount": str(expected_amt),
                        "callback_claimed_amount": str(quantized_cb_amount),
                    },
                )
                session.add(
                    AuditLog(
                        tenant_id=tenant_id,
                        actor_user_id=None,
                        action="payment.callback_unverified_overpayment",
                        resource_type="payment_intent",
                        resource_id=str(intent.id),
                        request_id=request_id,
                        metadata_json={
                            "checkout_request_id": parsed.checkout_request_id,
                            "expected_amount": str(expected_amt),
                            "callback_claimed_amount": str(quantized_cb_amount),
                        },
                    )
                )
                session.flush()
                return CallbackProcessingResult(
                    already_processed=False,
                    intent_status=intent.status,
                    payment_id=None,
                    settlement_status=None,
                    verification_status="RECONCILIATION_REQUIRED",
                )

            # Safeguard: unverified callback underpayment claim also routes to reconciliation.
            if quantized_cb_amount < expected_amt and verification.amount is None:
                cb_row.processed_at = now
                if intent.status != "CONFIRMED":
                    intent.status = "RECONCILIATION_REQUIRED"
                claimed_shortfall = (expected_amt - quantized_cb_amount).quantize(Decimal("0.01"))
                _ensure_reconciliation_and_outbox(
                    session,
                    tenant_id=tenant_id,
                    intent=intent,
                    reconciliation_type="UNDERPAYMENT_SHORTFALL",
                    reason=(
                        "Daraja confirmed transaction success, but callback underpayment "
                        f"amount ({quantized_cb_amount} vs expected {expected_amt}) was not "
                        "independently verified by provider; operator reconciliation required."
                    ),
                    outbox_reason="callback_unverified_underpayment",
                    checkout_request_id=parsed.checkout_request_id,
                    discrepancy_amount=claimed_shortfall,
                    extra_payload={
                        "expected_amount": str(expected_amt),
                        "callback_claimed_amount": str(quantized_cb_amount),
                    },
                )
                session.add(
                    AuditLog(
                        tenant_id=tenant_id,
                        actor_user_id=None,
                        action="payment.callback_unverified_underpayment",
                        resource_type="payment_intent",
                        resource_id=str(intent.id),
                        request_id=request_id,
                        metadata_json={
                            "checkout_request_id": parsed.checkout_request_id,
                            "expected_amount": str(expected_amt),
                            "callback_claimed_amount": str(quantized_cb_amount),
                        },
                    )
                )
                session.flush()
                return CallbackProcessingResult(
                    already_processed=False,
                    intent_status=intent.status,
                    payment_id=None,
                    settlement_status=None,
                    verification_status="RECONCILIATION_REQUIRED",
                )

            # Provider verification & financial integrity checks succeeded! Settle atomically.
            # Primary external transaction identity is the provider-verified CheckoutRequestID
            # (never an unverified callback MpesaReceiptNumber). Callback receipt is preserved
            # separately with explicit verification status.
            cb_row.processed_at = now
            settled_amount = (
                verification.amount.quantize(Decimal("0.01"))
                if verification.amount is not None
                else expected_amt
            )
            primary_verified_ref = intent.provider_checkout_request_id or parsed.checkout_request_id
            if verification.provider_transaction_ref is not None:
                receipt_verif_status = "PROVIDER_VERIFIED"
                stored_cb_receipt = verification.provider_transaction_ref.strip().upper()
            else:
                receipt_verif_status = "UNVERIFIED_CALLBACK_METADATA"
                stored_cb_receipt = normalized_ref
            payment, already_settled = _settle_confirmed_provider_payment(
                session,
                intent=intent,
                provider_transaction_ref=primary_verified_ref,
                callback_receipt_number=stored_cb_receipt,
                receipt_verification_status=receipt_verif_status,
                paid_amount=settled_amount,
                authoritative_payer_phone_e164=verification.payer_phone_e164,
                now=now,
                actor_user_id=None,
                request_id=request_id,
            )
            session.flush()
            return CallbackProcessingResult(
                already_processed=already_settled,
                intent_status=intent.status,
                payment_id=payment.id,
                settlement_status=payment.settlement_status,
                verification_status="VERIFIED",
            )

        # Case B: Callback reports ResultCode != 0 (verify before failing intent).
        if not verification.reachable or (not verification.settled and not verification.failed):
            session.add(
                PaymentReconciliation(
                    tenant_id=tenant_id,
                    payment_intent_id=intent.id,
                    payment_id=None,
                    reconciliation_type="STATUS_QUERY",
                    status="OPEN",
                    currency_code=intent.currency_code,
                    reason=(
                        "Provider verification inconclusive for non-zero callback "
                        f"(ResultCode={parsed.result_code}); intent not failed."
                    ),
                )
            )
            session.add(
                AuditLog(
                    tenant_id=tenant_id,
                    actor_user_id=None,
                    action="payment.callback_verification_inconclusive",
                    resource_type="payment_intent",
                    resource_id=str(intent.id),
                    request_id=request_id,
                    metadata_json={
                        "checkout_request_id": parsed.checkout_request_id,
                        "callback_result_code": parsed.result_code,
                    },
                )
            )
            session.flush()
            return CallbackProcessingResult(
                already_processed=False,
                intent_status=intent.status,
                payment_id=None,
                settlement_status=None,
                verification_status="INCONCLUSIVE",
            )

        if verification.settled:
            cb_row.processed_at = now
            if intent.status != "CONFIRMED":
                intent.status = "RECONCILIATION_REQUIRED"
            session.add(
                PaymentReconciliation(
                    tenant_id=tenant_id,
                    payment_intent_id=intent.id,
                    payment_id=None,
                    reconciliation_type="STATUS_QUERY",
                    status="OPEN",
                    currency_code=intent.currency_code,
                    reason=(
                        "Failure callback contradicted by provider settlement status; "
                        "flagged for reconciliation."
                    ),
                )
            )
            session.add(
                AuditLog(
                    tenant_id=tenant_id,
                    actor_user_id=None,
                    action="payment.callback_verification_failed",
                    resource_type="payment_intent",
                    resource_id=str(intent.id),
                    request_id=request_id,
                    metadata_json={
                        "checkout_request_id": parsed.checkout_request_id,
                        "callback_result_code": parsed.result_code,
                        "provider_settled": True,
                    },
                )
            )
            session.flush()
            return CallbackProcessingResult(
                already_processed=False,
                intent_status=intent.status,
                payment_id=None,
                settlement_status=None,
                verification_status="REJECTED",
            )

        # Provider confirmed failure.
        cb_row.processed_at = now
        if intent.status in ("CREATED", "INITIATING", "PENDING_CONFIRMATION"):
            intent.status = "FAILED"
            intent.failure_reason = (parsed.result_desc or f"Provider error {parsed.result_code}")[
                :500
            ]
        session.flush()
        session.add(
            AuditLog(
                tenant_id=tenant_id,
                actor_user_id=None,
                action="payment.callback_failed",
                resource_type="payment_intent",
                resource_id=str(intent.id),
                request_id=request_id,
                metadata_json={
                    "result_code": parsed.result_code,
                    "result_desc": parsed.result_desc[:200],
                },
            )
        )
        return CallbackProcessingResult(
            already_processed=False,
            intent_status=intent.status,
            payment_id=None,
            settlement_status=None,
            verification_status="VERIFIED",
        )


def reconcile_intent_via_status_query(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    adapter: PaymentProviderAdapter,
    tenant_ctx: VerifiedTenantContext,
    intent_id: UUID,
    request_id: str | None = None,
) -> PaymentReconciliation:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        intent = session.scalar(select(PaymentIntent).where(PaymentIntent.id == intent_id))
        if intent is None:
            raise AuthError("Payment intent not found.", status_code=404)
        if not intent.provider_checkout_request_id:
            raise AuthError(
                "Payment intent has no provider CheckoutRequestID to query.",
                status_code=422,
            )
        gateway = session.scalar(
            select(PaymentGatewayAccount).where(
                PaymentGatewayAccount.id == intent.gateway_account_id
            )
        )
        if gateway is None:
            raise AuthError("Gateway account not found.", status_code=404)
        gateway_config = _decrypt_gateway_config(gateway, settings=settings)
        checkout_id = intent.provider_checkout_request_id

    # External query strictly outside DB transaction.
    status_res = adapter.query_transaction_status(gateway_config, checkout_id)
    now = datetime.now(UTC)

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        locked_intent = session.scalar(
            select(PaymentIntent).where(PaymentIntent.id == intent_id).with_for_update()
        )
        if locked_intent is None:
            raise AuthError("Payment intent not found.", status_code=404)

        payment_id: UUID | None = None
        recon_status = "OPEN"
        reason = status_res.result_desc or "Provider status query executed."

        if status_res.settled and status_res.provider_transaction_ref:
            paid_amt = status_res.amount or locked_intent.expected_amount
            payment, _ = _settle_confirmed_provider_payment(
                session,
                intent=locked_intent,
                provider_transaction_ref=locked_intent.provider_checkout_request_id
                or status_res.provider_transaction_ref,
                callback_receipt_number=status_res.provider_transaction_ref,
                receipt_verification_status="PROVIDER_VERIFIED",
                paid_amount=paid_amt,
                authoritative_payer_phone_e164=status_res.payer_phone_e164,
                now=now,
                actor_user_id=tenant_ctx.user_id,
                request_id=request_id,
            )
            payment_id = payment.id
            recon_status = "RESOLVED"
            reason = f"Settled via provider status query ({status_res.provider_transaction_ref})."
        elif status_res.failed:
            if locked_intent.status in ("CREATED", "INITIATING", "PENDING_CONFIRMATION"):
                locked_intent.status = "FAILED"
                locked_intent.failure_reason = reason[:500]
            recon_status = "RESOLVED"

        recon = PaymentReconciliation(
            tenant_id=tenant_ctx.tenant_id,
            payment_intent_id=locked_intent.id,
            payment_id=payment_id,
            reconciliation_type="STATUS_QUERY",
            status=recon_status,
            currency_code=locked_intent.currency_code,
            reason=reason,
            resolved_by_user_id=tenant_ctx.user_id if recon_status == "RESOLVED" else None,
            resolved_at=now if recon_status == "RESOLVED" else None,
        )
        session.add(recon)
        session.flush()
        session.refresh(recon)
        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="payment.reconciliation_status_query",
                resource_type="payment_reconciliation",
                resource_id=str(recon.id),
                request_id=request_id,
                metadata_json={
                    "payment_intent_id": str(locked_intent.id),
                    "reachable": status_res.reachable,
                    "settled": status_res.settled,
                    "failed": status_res.failed,
                    "status": recon.status,
                },
            )
        )
        return recon


def record_manual_reconciliation(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    reconciliation_id: UUID | None,
    payment_intent_id: UUID | None,
    payment_id: UUID | None,
    status: str,
    discrepancy_amount: Decimal | None,
    currency_code: str,
    reason: str,
    request_id: str | None = None,
) -> PaymentReconciliation:
    now = datetime.now(UTC)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        if reconciliation_id is not None:
            recon = session.scalar(
                select(PaymentReconciliation)
                .where(PaymentReconciliation.id == reconciliation_id)
                .with_for_update()
            )
            if recon is None:
                raise AuthError("Reconciliation record not found.", status_code=404)
            recon.status = status
            recon.reason = reason.strip()
            if status in ("RESOLVED", "DISPUTED"):
                recon.resolved_by_user_id = tenant_ctx.user_id
                recon.resolved_at = now
            session.flush()
            session.refresh(recon)
        else:
            if payment_intent_id is not None:
                intent = session.scalar(
                    select(PaymentIntent).where(PaymentIntent.id == payment_intent_id)
                )
                if intent is None:
                    raise AuthError("Payment intent not found.", status_code=404)
            if payment_id is not None:
                payment = session.scalar(select(Payment).where(Payment.id == payment_id))
                if payment is None:
                    raise AuthError("Payment not found.", status_code=404)
            recon = PaymentReconciliation(
                tenant_id=tenant_ctx.tenant_id,
                payment_intent_id=payment_intent_id,
                payment_id=payment_id,
                reconciliation_type="MANUAL_MATCH",
                status=status,
                discrepancy_amount=(
                    discrepancy_amount.quantize(Decimal("0.01"))
                    if discrepancy_amount is not None
                    else None
                ),
                currency_code=currency_code.strip().upper(),
                reason=reason.strip(),
                resolved_by_user_id=tenant_ctx.user_id
                if status in ("RESOLVED", "DISPUTED")
                else None,
                resolved_at=now if status in ("RESOLVED", "DISPUTED") else None,
            )
            session.add(recon)
            session.flush()
            session.refresh(recon)

        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="payment.reconciliation_manual",
                resource_type="payment_reconciliation",
                resource_id=str(recon.id),
                request_id=request_id,
                metadata_json={"status": recon.status, "reason": recon.reason[:200]},
            )
        )
        return recon


def record_payment_refund(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    payment_id: UUID,
    refund_type: str,
    amount: Decimal,
    reason: str,
    provider_reference: str | None,
    request_id: str | None = None,
) -> PaymentRefund:
    quantized = amount.quantize(Decimal("0.01"))
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        payment = session.scalar(select(Payment).where(Payment.id == payment_id))
        if payment is None:
            raise AuthError("Payment not found.", status_code=404)

        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": f"refund_pay:{tenant_ctx.tenant_id}:{payment.id}"},
        )

        already_refunded = session.scalar(
            select(func.coalesce(func.sum(PaymentRefund.amount), Decimal("0.00"))).where(
                PaymentRefund.payment_id == payment.id,
                PaymentRefund.status != "FAILED",
            )
        ) or Decimal("0.00")

        if already_refunded + quantized > payment.amount:
            raise AuthError(
                "Total refunded amount cannot exceed original payment amount.",
                status_code=422,
                code="refund_exceeds_payment",
            )

        refund = PaymentRefund(
            tenant_id=tenant_ctx.tenant_id,
            payment_id=payment.id,
            refund_type=refund_type,
            amount=quantized,
            currency_code=payment.currency_code,
            reason=reason.strip(),
            status="RECORDED",
            provider_reference=provider_reference.strip() if provider_reference else None,
            approved_by_user_id=tenant_ctx.user_id,
        )
        session.add(refund)
        session.flush()
        session.refresh(refund)

        session.add(
            OutboxEvent(
                tenant_id=tenant_ctx.tenant_id,
                event_type="payment.refund_recorded",
                aggregate_type="payment_refund",
                aggregate_id=str(refund.id),
                payload_json={
                    "refund_id": str(refund.id),
                    "payment_id": str(payment.id),
                    "refund_type": refund.refund_type,
                    "amount": str(refund.amount),
                    "currency_code": refund.currency_code,
                    "provider_reference": refund.provider_reference,
                },
                status="PENDING",
            )
        )
        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="payment.refund_recorded",
                resource_type="payment_refund",
                resource_id=str(refund.id),
                request_id=request_id,
                metadata_json={
                    "payment_id": str(payment.id),
                    "refund_type": refund.refund_type,
                    "amount": str(refund.amount),
                    "currency_code": refund.currency_code,
                },
            )
        )
        return refund


def list_payments(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> list[Payment]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(session.scalars(select(Payment).order_by(Payment.created_at.desc())).all())


def list_payment_allocations(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    payment_id: UUID,
) -> list[PaymentAllocation]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        payment = session.scalar(select(Payment).where(Payment.id == payment_id))
        if payment is None:
            raise AuthError("Payment not found.", status_code=404)

        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": f"refund_pay:{tenant_ctx.tenant_id}:{payment.id}"},
        )
        return list(
            session.scalars(
                select(PaymentAllocation)
                .where(PaymentAllocation.payment_id == payment_id)
                .order_by(PaymentAllocation.created_at.asc())
            ).all()
        )


def list_reconciliations(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> list[PaymentReconciliation]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(
                select(PaymentReconciliation).order_by(PaymentReconciliation.created_at.desc())
            ).all()
        )


def list_outbox_events(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> list[OutboxEvent]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(select(OutboxEvent).order_by(OutboxEvent.created_at.desc())).all()
        )
