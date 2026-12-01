"""Milestone 13.2: Pesapal API 3.0 gateway registration, hosted checkout, async IPN & verification.

Invariants:
  - Never executes external Pesapal HTTP requests inside an open database transaction.
  - Reuses WiFlow's existing immutable `payments` ledger, `_settle_confirmed_provider_payment()`,
    `payment_reconciliations`, and transactional `outbox_events` (zero parallel ledger).
  - Enforces PostgreSQL RLS (`tenant_scoped_transaction`) on all tenant-owned reads and writes.
  - Never logs consumer keys, consumer secrets, callback secrets, or Bearer tokens.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.encryption import decrypt_secret, encrypt_secret
from app.db.tenant_context import (
    VerifiedTenantContext,
    tenant_scoped_transaction,
)
from app.integrations.payments.base import (
    CheckoutInitiationRequest,
    PesapalCredentialsConfig,
)
from app.integrations.payments.pesapal.adapter import (
    PesapalAdapter,
    PesapalApiError,
    PesapalIpnMethod,
)
from app.modules.identity.service import AuthError, _internal_auth_system_tx
from app.modules.payments.models import (
    PaymentCallback,
    PaymentGatewayAccount,
    PaymentIntent,
    PaymentReconciliation,
    PaymentVerificationJob,
)
from app.modules.payments.service import (
    _hash_secret,
    _settle_confirmed_provider_payment,
)

logger = logging.getLogger(__name__)

DEFAULT_VERIFICATION_MAX_ATTEMPTS = 5
INTENT_EXPIRY_MINUTES = 30
_SAFE_PHONE_RE = re.compile(r"^\+?[0-9]{7,19}$")


def _safe_payer_phone(raw: str | None) -> str | None:
    """Return raw only if it is a clean phone number fitting VARCHAR(20); otherwise None."""
    if not raw:
        return None
    cleaned = raw.strip()
    if len(cleaned) <= 20 and _SAFE_PHONE_RE.match(cleaned):
        return cleaned
    return None


@dataclass(frozen=True, slots=True)
class PesapalCheckoutResult:
    intent: PaymentIntent
    redirect_url: str | None
    accepted: bool
    ambiguous: bool = False
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class PesapalIpnAckResult:
    accepted: bool
    already_processed: bool
    order_notification_type: str
    order_tracking_id: str
    order_merchant_reference: str
    payment_intent_id: UUID | None = None
    verification_job_id: UUID | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class PesapalVerificationOutcome:
    job_status: str
    intent_status: str
    provider_status: str | None
    settled: bool = False
    already_settled: bool = False
    payment_id: UUID | None = None
    reconciliation_opened: bool = False
    error: str | None = None


def _build_pesapal_gateway_aad(
    *,
    tenant_id: UUID,
    gateway_account_id: UUID,
    key_version: int,
) -> bytes:
    return (
        f"tenant:{tenant_id}|gateway:{gateway_account_id}|"
        f"kv:{key_version}|credential_type:PESAPAL"
    ).encode()


def _build_pesapal_ipn_url(
    base_url: str,
    gateway_account_id: UUID,
    raw_secret: str,
) -> str:
    clean_base = base_url.rstrip("/")
    return f"{clean_base}/api/v1/payments/callbacks/pesapal/{gateway_account_id}/{raw_secret}"


def _decrypt_pesapal_gateway_config(
    account: PaymentGatewayAccount,
    *,
    settings: Settings,
) -> PesapalCredentialsConfig:
    if account.provider_code != "PESAPAL":
        raise AuthError(
            f"Gateway account provider {account.provider_code!r} is not PESAPAL.",
            status_code=400,
        )
    aad = _build_pesapal_gateway_aad(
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
    return PesapalCredentialsConfig(
        environment=cast(Literal["SANDBOX", "PRODUCTION"], account.environment),
        consumer_key=str(data["consumer_key"]),
        consumer_secret=str(data["consumer_secret"]),
        ipn_id=str(meta["ipn_id"]) if meta.get("ipn_id") else None,
        ipn_url=str(meta["ipn_url"]) if meta.get("ipn_url") else None,
        branch=str(meta["branch"]) if meta.get("branch") else None,
    )


def register_pesapal_gateway_account(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    settings: Settings,
    adapter: PesapalAdapter,
    environment: Literal["SANDBOX", "PRODUCTION"],
    consumer_key: str,
    consumer_secret: str,
    callback_base_url: str,
    ipn_notification_type: PesapalIpnMethod = "GET",
    branch: str | None = None,
    register_ipn_immediately: bool = True,
) -> tuple[PaymentGatewayAccount, str]:
    """Create a tenant-owned Pesapal gateway account and optionally register its IPN URL.

    Never executes external Pesapal HTTP calls while holding a database transaction open.
    If IPN registration fails, the gateway remains `is_active=False` (not ready).
    """
    clean_base = callback_base_url.strip().rstrip("/")
    if not clean_base:
        raise AuthError("callback_base_url is required.", status_code=400)
    if environment == "PRODUCTION" and not clean_base.startswith("https://"):
        raise AuthError("Production callback_base_url must use HTTPS.", status_code=400)

    gateway_id = uuid4()
    raw_callback_secret = secrets.token_urlsafe(32)
    ipn_url = _build_pesapal_ipn_url(clean_base, gateway_id, raw_callback_secret)

    # Validate credentials before persisting anything.
    pesapal_cfg = PesapalCredentialsConfig(
        environment=environment,
        consumer_key=consumer_key.strip(),
        consumer_secret=consumer_secret.strip(),
        ipn_url=ipn_url,
        branch=branch.strip() if branch and branch.strip() else None,
    )
    try:
        adapter.validate_credentials(pesapal_cfg)
    except (TypeError, ValueError) as exc:
        raise AuthError(str(exc), status_code=400) from exc

    secret_blob = json.dumps(
        {
            "consumer_key": pesapal_cfg.consumer_key,
            "consumer_secret": pesapal_cfg.consumer_secret,
            "callback_secret": raw_callback_secret,
        }
    )
    enc = encrypt_secret(
        secret_blob,
        encoded_key=settings.credential_encryption_key,
        key_version=1,
        aad=_build_pesapal_gateway_aad(
            tenant_id=tenant_ctx.tenant_id,
            gateway_account_id=gateway_id,
            key_version=1,
        ),
    )

    non_secret_meta: dict[str, Any] = {
        "ipn_notification_type": ipn_notification_type.upper(),
    }
    if pesapal_cfg.branch:
        non_secret_meta["branch"] = pesapal_cfg.branch

    # TX1: Persist gateway in inactive state until IPN is registered.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        account = PaymentGatewayAccount(
            id=gateway_id,
            tenant_id=tenant_ctx.tenant_id,
            provider_code="PESAPAL",
            environment=environment,
            shortcode=None,
            shortcode_type=None,
            callback_base_url=clean_base,
            provider_config_json=non_secret_meta,
            callback_secret_hash=_hash_secret(raw_callback_secret),
            credentials_ciphertext=enc.ciphertext,
            credentials_nonce=enc.nonce,
            key_version=1,
            is_active=False,
        )
        session.add(account)
        session.flush()
        session.expunge(account)

    if not register_ipn_immediately:
        return account, ipn_url

    # External HTTP call strictly outside any DB transaction.
    try:
        ipn_reg = adapter.register_ipn(
            pesapal_cfg,
            ipn_url=ipn_url,
            notification_type=ipn_notification_type,
        )
    except (PesapalApiError, ValueError) as exc:
        logger.warning(
            "Pesapal IPN registration failed tenant=%s gateway=%s; leaving gateway inactive",
            tenant_ctx.tenant_id,
            gateway_id,
        )
        raise AuthError(f"Pesapal IPN registration failed: {exc}", status_code=502) from exc

    # TX2: Persist returned ipn_id and mark gateway active/ready.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        persisted = session.scalar(
            select(PaymentGatewayAccount).where(
                PaymentGatewayAccount.tenant_id == tenant_ctx.tenant_id,
                PaymentGatewayAccount.id == gateway_id,
            )
        )
        if persisted is None:
            raise AuthError("Gateway account not found after registration.", status_code=404)
        updated_meta = dict(persisted.provider_config_json or {})
        updated_meta["ipn_id"] = ipn_reg.ipn_id
        updated_meta["ipn_notification_type"] = ipn_reg.notification_type
        persisted.provider_config_json = updated_meta
        persisted.is_active = True
        session.flush()
        session.expunge(persisted)
        return persisted, ipn_url


def sync_pesapal_gateway_ipn(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    settings: Settings,
    adapter: PesapalAdapter,
    gateway_account_id: UUID,
    ipn_notification_type: PesapalIpnMethod | None = None,
) -> PaymentGatewayAccount:
    """Register or reuse Pesapal IPN for an existing tenant gateway account."""
    # TX1: Read gateway & decrypt credentials once.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        account = session.scalar(
            select(PaymentGatewayAccount).where(
                PaymentGatewayAccount.tenant_id == tenant_ctx.tenant_id,
                PaymentGatewayAccount.id == gateway_account_id,
            )
        )
        if account is None:
            raise AuthError("Pesapal gateway account not found.", status_code=404)
        if account.provider_code != "PESAPAL":
            raise AuthError("Gateway account is not configured for PESAPAL.", status_code=400)
        aad = _build_pesapal_gateway_aad(
            tenant_id=account.tenant_id,
            gateway_account_id=account.id,
            key_version=account.key_version,
        )
        raw_blob = json.loads(
            decrypt_secret(
                ciphertext=account.credentials_ciphertext,
                nonce=account.credentials_nonce,
                encoded_key=settings.credential_encryption_key,
                aad=aad,
            )
        )
        meta = account.provider_config_json or {}
        effective_method = cast(
            PesapalIpnMethod,
            (ipn_notification_type or str(meta.get("ipn_notification_type") or "GET")).upper(),
        )
        ipn_url = _build_pesapal_ipn_url(
            account.callback_base_url,
            account.id,
            str(raw_blob["callback_secret"]),
        )
        pesapal_cfg = PesapalCredentialsConfig(
            environment=cast(Literal["SANDBOX", "PRODUCTION"], account.environment),
            consumer_key=str(raw_blob["consumer_key"]),
            consumer_secret=str(raw_blob["consumer_secret"]),
            ipn_id=str(meta["ipn_id"]) if meta.get("ipn_id") else None,
            ipn_url=ipn_url,
            branch=str(meta["branch"]) if meta.get("branch") else None,
        )

    # External HTTP strictly outside DB transaction.
    try:
        ipn_reg = adapter.register_ipn(
            pesapal_cfg,
            ipn_url=ipn_url,
            notification_type=effective_method,
        )
    except (PesapalApiError, ValueError) as exc:
        raise AuthError(f"Pesapal IPN registration failed: {exc}", status_code=502) from exc

    # TX2: Persist ipn_id and mark active.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        persisted = session.scalar(
            select(PaymentGatewayAccount).where(
                PaymentGatewayAccount.tenant_id == tenant_ctx.tenant_id,
                PaymentGatewayAccount.id == gateway_account_id,
            )
        )
        if persisted is None:
            raise AuthError("Pesapal gateway account not found.", status_code=404)
        meta = dict(persisted.provider_config_json or {})
        meta["ipn_id"] = ipn_reg.ipn_id
        meta["ipn_notification_type"] = ipn_reg.notification_type
        persisted.provider_config_json = meta
        persisted.is_active = True
        session.flush()
        session.expunge(persisted)
        return persisted


def _pesapal_request_fingerprint(
    *,
    gateway_account_id: UUID,
    expected_amount: Decimal,
    currency_code: str,
    payer_phone_e164: str | None,
    payer_email: str | None,
    customer_id: UUID | None,
    package_snapshot_id: UUID | None,
) -> str:
    raw = (
        f"PESAPAL|{gateway_account_id}|{expected_amount.quantize(Decimal('0.01'))}|"
        f"{currency_code.upper()}|{(payer_phone_e164 or '').strip()}|"
        f"{(payer_email or '').strip().lower()}|{customer_id or ''}|{package_snapshot_id or ''}"
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def initiate_pesapal_checkout(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    settings: Settings,
    adapter: PesapalAdapter,
    gateway_account_id: UUID,
    idempotency_key: str,
    expected_amount: Decimal,
    currency_code: str,
    description: str,
    callback_url: str,
    cancellation_url: str | None = None,
    payer_phone_e164: str | None = None,
    payer_email: str | None = None,
    customer_id: UUID | None = None,
    package_snapshot_id: UUID | None = None,
) -> PesapalCheckoutResult:
    """Create a Pesapal PaymentIntent and initiate hosted checkout via SubmitOrderRequest.

    Persists `order_tracking_id` and transitions to `PENDING_CONFIRMATION` only.
    Never activates a subscription on checkout acceptance.
    """
    clean_idem = (idempotency_key or "").strip()
    if not clean_idem:
        raise AuthError("Idempotency-Key is required.", status_code=400)
    clean_phone = (
        payer_phone_e164.strip() if payer_phone_e164 and payer_phone_e164.strip() else None
    )
    clean_email = payer_email.strip() if payer_email and payer_email.strip() else None
    if not clean_phone and not clean_email:
        raise AuthError(
            "Pesapal checkout requires at least payer_phone_e164 or payer_email.",
            status_code=400,
        )
    if expected_amount <= 0:
        raise AuthError("expected_amount must be positive.", status_code=400)
    clean_curr = (currency_code or "").strip().upper()
    if len(clean_curr) != 3:
        raise AuthError("currency_code must be a 3-letter ISO code.", status_code=400)
    clean_cb = (callback_url or "").strip()
    if not clean_cb:
        raise AuthError("callback_url is required for Pesapal hosted checkout.", status_code=400)

    fingerprint = _pesapal_request_fingerprint(
        gateway_account_id=gateway_account_id,
        expected_amount=expected_amount,
        currency_code=clean_curr,
        payer_phone_e164=clean_phone,
        payer_email=clean_email,
        customer_id=customer_id,
        package_snapshot_id=package_snapshot_id,
    )
    now = datetime.now(UTC)

    # TX1: Validate gateway, handle idempotency, create INITIATING intent.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        existing = session.scalar(
            select(PaymentIntent).where(
                PaymentIntent.tenant_id == tenant_ctx.tenant_id,
                PaymentIntent.idempotency_key == clean_idem,
            )
        )
        if existing is not None:
            if existing.request_fingerprint != fingerprint:
                raise AuthError(
                    "Idempotency-Key was already used with different checkout parameters.",
                    status_code=409,
                )
            session.expunge(existing)
            return PesapalCheckoutResult(
                intent=existing,
                redirect_url=None,
                accepted=existing.status in ("PENDING_CONFIRMATION", "CONFIRMED"),
                ambiguous=existing.status == "RECONCILIATION_REQUIRED",
            )

        gateway = session.scalar(
            select(PaymentGatewayAccount).where(
                PaymentGatewayAccount.tenant_id == tenant_ctx.tenant_id,
                PaymentGatewayAccount.id == gateway_account_id,
            )
        )
        if gateway is None:
            raise AuthError("Pesapal gateway account not found.", status_code=404)
        if gateway.provider_code != "PESAPAL":
            raise AuthError("Gateway account is not configured for PESAPAL.", status_code=400)
        if not gateway.is_active:
            raise AuthError("Pesapal gateway account is not active/ready.", status_code=400)

        pesapal_cfg = _decrypt_pesapal_gateway_config(gateway, settings=settings)
        if not pesapal_cfg.ipn_id:
            raise AuthError(
                "Pesapal gateway has no registered ipn_id. Register IPN first.",
                status_code=400,
            )

        internal_ref = f"WFPP-{uuid4().hex[:16].upper()}"
        intent = PaymentIntent(
            tenant_id=tenant_ctx.tenant_id,
            gateway_account_id=gateway.id,
            customer_id=customer_id,
            package_snapshot_id=package_snapshot_id,
            idempotency_key=clean_idem,
            request_fingerprint=fingerprint,
            internal_reference=internal_ref,
            expected_amount=expected_amount.quantize(Decimal("0.01")),
            currency_code=clean_curr,
            payer_phone_e164=clean_phone,
            payer_email=clean_email,
            provider_code="PESAPAL",
            status="INITIATING",
            expires_at=now + timedelta(minutes=INTENT_EXPIRY_MINUTES),
        )
        session.add(intent)
        session.flush()
        intent_id = intent.id

    # External HTTP call strictly outside any DB transaction.
    checkout_req = CheckoutInitiationRequest(
        amount=expected_amount.quantize(Decimal("0.01")),
        currency_code=clean_curr,
        internal_reference=internal_ref,
        description=description.strip(),
        payer_phone_e164=clean_phone,
        payer_email=clean_email,
        callback_url=clean_cb,
        cancellation_url=cancellation_url.strip() if cancellation_url else None,
    )
    init_res = adapter.initiate_checkout(pesapal_cfg, checkout_req)

    # TX2: Persist tracking ID association before returning redirect URL to caller.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        persisted = session.scalar(
            select(PaymentIntent).where(
                PaymentIntent.tenant_id == tenant_ctx.tenant_id,
                PaymentIntent.id == intent_id,
            )
        )
        if persisted is None:
            raise AuthError("Payment intent disappeared during initiation.", status_code=500)

        if init_res.accepted and init_res.provider_checkout_id and init_res.redirect_url:
            persisted.provider_checkout_request_id = init_res.provider_checkout_id
            persisted.provider_merchant_request_id = init_res.provider_merchant_ref or internal_ref
            persisted.status = "PENDING_CONFIRMATION"
            persisted.failure_reason = None
        elif init_res.ambiguous:
            persisted.status = "RECONCILIATION_REQUIRED"
            persisted.failure_reason = (init_res.error_message or "Ambiguous provider response")[
                :500
            ]
        else:
            persisted.status = "FAILED"
            persisted.failure_reason = (init_res.error_message or "Pesapal checkout rejected")[:500]

        session.flush()
        session.expunge(persisted)
        return PesapalCheckoutResult(
            intent=persisted,
            redirect_url=init_res.redirect_url if init_res.accepted else None,
            accepted=init_res.accepted,
            ambiguous=init_res.ambiguous,
            error_message=init_res.error_message,
        )


def ingest_pesapal_ipn(
    session_factory: sessionmaker[Session],
    *,
    gateway_account_id: UUID,
    callback_secret: str,
    order_tracking_id: str | None,
    order_merchant_reference: str | None,
    order_notification_type: str | None,
    enqueue_verification_fn: Callable[[UUID, UUID], None] | None = None,
    request_id: str | None = None,
) -> PesapalIpnAckResult:
    """Ingest a public Pesapal IPN notification durably and queue async verification.

    Security invariants:
      - Zero outbound Pesapal HTTP calls inside this handler.
      - Validates `callback_secret` in constant time against `callback_secret_hash`.
      - Treats all incoming fields as untrusted; correlates strictly against persisted
        `(tenant_id, gateway_account_id, provider_checkout_request_id, internal_reference)`.
      - Unknown/mismatched notifications never confirm payment or trigger outbound calls.
    """
    tracking_id = (order_tracking_id or "").strip()
    merchant_ref = (order_merchant_reference or "").strip()
    notif_type = (order_notification_type or "IPNCHANGE").strip().upper() or "IPNCHANGE"

    if not tracking_id or not merchant_ref:
        raise AuthError(
            "OrderTrackingId and OrderMerchantReference are required.",
            status_code=400,
        )

    # Step 1: Bounded internal lookup to authenticate gateway_account_id + secret.
    with _internal_auth_system_tx(session_factory) as session:
        gateway = session.scalar(
            select(PaymentGatewayAccount).where(
                PaymentGatewayAccount.id == gateway_account_id,
                PaymentGatewayAccount.provider_code == "PESAPAL",
            )
        )
        if gateway is None:
            raise AuthError("Invalid Pesapal callback target.", status_code=403)
        expected_hash = gateway.callback_secret_hash
        tenant_id = gateway.tenant_id

    provided_hash = _hash_secret(callback_secret)
    if not hmac.compare_digest(provided_hash, expected_hash):
        raise AuthError("Invalid Pesapal callback secret.", status_code=403)

    # Step 2: Tenant-scoped RLS transaction to correlate intent, deduplicate IPN, and queue job.
    tenant_ctx = VerifiedTenantContext(
        tenant_id=tenant_id,
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    now = datetime.now(UTC)
    event_key = hashlib.sha256(
        f"PESAPAL|{gateway_account_id}|{tracking_id}|{merchant_ref}|{notif_type}".encode()
    ).hexdigest()

    should_enqueue = False
    intent_id: UUID | None = None
    job_id: UUID | None = None
    already_processed = False

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        intent = session.scalar(
            select(PaymentIntent).where(
                PaymentIntent.tenant_id == tenant_id,
                PaymentIntent.gateway_account_id == gateway_account_id,
                PaymentIntent.provider_code == "PESAPAL",
                PaymentIntent.provider_checkout_request_id == tracking_id,
            )
        )
        if intent is None:
            logger.warning(
                "Pesapal IPN rejected: unknown tracking_id=%s gateway=%s req=%s",
                tracking_id,
                gateway_account_id,
                request_id,
            )
            return PesapalIpnAckResult(
                accepted=False,
                already_processed=False,
                order_notification_type=notif_type,
                order_tracking_id=tracking_id,
                order_merchant_reference=merchant_ref,
                reason="unknown_tracking_id",
            )

        if intent.internal_reference != merchant_ref:
            logger.warning(
                "Pesapal IPN rejected: merchant_ref mismatch tracking_id=%s gateway=%s req=%s",
                tracking_id,
                gateway_account_id,
                request_id,
            )
            return PesapalIpnAckResult(
                accepted=False,
                already_processed=False,
                order_notification_type=notif_type,
                order_tracking_id=tracking_id,
                order_merchant_reference=merchant_ref,
                reason="merchant_reference_mismatch",
            )

        intent_id = intent.id

        # Deduplicate IPN callback persistence via ON CONFLICT DO NOTHING.
        cb_insert = (
            pg_insert(PaymentCallback)
            .values(
                id=uuid4(),
                tenant_id=tenant_id,
                gateway_account_id=gateway_account_id,
                payment_intent_id=intent.id,
                provider_code="PESAPAL",
                provider_event_key=event_key,
                checkout_request_id=tracking_id,
                provider_transaction_ref=None,
                result_code=0,
                result_desc=f"IPN received ({notif_type}); pending authoritative verification",
                sanitized_payload_json={
                    "OrderNotificationType": notif_type,
                    "OrderTrackingId": tracking_id,
                    "OrderMerchantReference": merchant_ref,
                },
                received_at=now,
                processed_at=None,
            )
            .on_conflict_do_nothing(constraint="uq_payment_callbacks_event_key")
            .returning(PaymentCallback.id)
        )
        inserted_cb_id = session.execute(cb_insert).scalar_one_or_none()
        already_processed = inserted_cb_id is None

        # Race-safe upsert of a single durable verification job per (tenant_id, payment_intent_id).
        job_insert = (
            pg_insert(PaymentVerificationJob)
            .values(
                id=uuid4(),
                tenant_id=tenant_id,
                gateway_account_id=gateway_account_id,
                payment_intent_id=intent.id,
                provider_code="PESAPAL",
                provider_checkout_id=tracking_id,
                status="PENDING",
                attempts=0,
                max_attempts=DEFAULT_VERIFICATION_MAX_ATTEMPTS,
                next_attempt_at=now,
            )
            .on_conflict_do_nothing(constraint="uq_payment_verification_jobs_tenant_intent")
            .returning(PaymentVerificationJob.id)
        )
        inserted_job_id = session.execute(job_insert).scalar_one_or_none()
        if inserted_job_id is not None:
            job_id = inserted_job_id
            should_enqueue = True
        else:
            existing_job = session.scalar(
                select(PaymentVerificationJob).where(
                    PaymentVerificationJob.tenant_id == tenant_id,
                    PaymentVerificationJob.payment_intent_id == intent.id,
                )
            )
            if existing_job is not None:
                job_id = existing_job.id
                if existing_job.status == "PENDING":
                    existing_job.next_attempt_at = now
                    should_enqueue = True

    if should_enqueue and enqueue_verification_fn is not None and intent_id is not None:
        try:
            enqueue_verification_fn(tenant_id, intent_id)
        except Exception:
            # Durable DB job already exists and will be picked up by the periodic sweeper.
            logger.warning(
                "Async enqueue callback failed for pesapal intent=%s; durable job remains PENDING",
                intent_id,
            )

    return PesapalIpnAckResult(
        accepted=True,
        already_processed=already_processed,
        order_notification_type=notif_type,
        order_tracking_id=tracking_id,
        order_merchant_reference=merchant_ref,
        payment_intent_id=intent_id,
        verification_job_id=job_id,
    )


def _open_reconciliation_if_missing(
    session: Session,
    *,
    tenant_id: UUID,
    payment_intent_id: UUID,
    currency_code: str,
    reason: str,
) -> bool:
    existing = session.scalar(
        select(PaymentReconciliation).where(
            PaymentReconciliation.tenant_id == tenant_id,
            PaymentReconciliation.payment_intent_id == payment_intent_id,
            PaymentReconciliation.reason == reason,
            PaymentReconciliation.status == "OPEN",
        )
    )
    if existing is not None:
        return False
    session.add(
        PaymentReconciliation(
            tenant_id=tenant_id,
            payment_intent_id=payment_intent_id,
            reconciliation_type="STATUS_QUERY",
            status="OPEN",
            currency_code=currency_code,
            reason=reason[:1000],
        )
    )
    return True


def verify_pesapal_payment_intent(
    session_factory: sessionmaker[Session],
    *,
    tenant_id: UUID,
    payment_intent_id: UUID,
    settings: Settings,
    adapter: PesapalAdapter,
    request_id: str | None = None,
) -> PesapalVerificationOutcome:
    """Authoritatively verify a Pesapal PaymentIntent via GetTransactionStatus.

    Strictly separates DB transactions from external HTTP calls:
      TX1 (read + decrypt) -> HTTP GetTransactionStatus -> TX2 (settle / retry / reconcile).
    """
    tenant_ctx = VerifiedTenantContext(
        tenant_id=tenant_id,
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    now = datetime.now(UTC)

    # TX1: Load intent, verification job, and decrypt gateway credentials.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        intent = session.scalar(
            select(PaymentIntent).where(
                PaymentIntent.tenant_id == tenant_id,
                PaymentIntent.id == payment_intent_id,
                PaymentIntent.provider_code == "PESAPAL",
            )
        )
        if intent is None:
            raise AuthError("Pesapal payment intent not found.", status_code=404)

        job = session.scalar(
            select(PaymentVerificationJob).where(
                PaymentVerificationJob.tenant_id == tenant_id,
                PaymentVerificationJob.payment_intent_id == payment_intent_id,
            )
        )

        # Already confirmed -> idempotent short-circuit (no redundant outbound HTTP call).
        if intent.status == "CONFIRMED":
            if job is not None and job.status != "COMPLETED":
                job.status = "COMPLETED"
                job.completed_at = now
                job.last_provider_status = "COMPLETED"
            return PesapalVerificationOutcome(
                job_status="COMPLETED",
                intent_status="CONFIRMED",
                provider_status="COMPLETED",
                settled=True,
                already_settled=True,
            )

        tracking_id = intent.provider_checkout_request_id
        if not tracking_id:
            if job is not None:
                job.status = "FAILED"
                job.last_error = "Missing Pesapal order_tracking_id on payment intent."
            return PesapalVerificationOutcome(
                job_status="FAILED",
                intent_status=intent.status,
                provider_status=None,
                error="Missing Pesapal order_tracking_id on payment intent.",
            )

        gateway = session.scalar(
            select(PaymentGatewayAccount).where(
                PaymentGatewayAccount.tenant_id == tenant_id,
                PaymentGatewayAccount.id == intent.gateway_account_id,
            )
        )
        if gateway is None:
            raise AuthError("Associated Pesapal gateway account not found.", status_code=404)

        pesapal_cfg = _decrypt_pesapal_gateway_config(gateway, settings=settings)

    # External HTTP call strictly outside any DB transaction.
    status_res = adapter.query_transaction_status(pesapal_cfg, tracking_id)
    now = datetime.now(UTC)

    # TX2: Apply authoritative verification outcome under tenant RLS.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        intent = session.scalar(
            select(PaymentIntent)
            .where(
                PaymentIntent.tenant_id == tenant_id,
                PaymentIntent.id == payment_intent_id,
            )
            .with_for_update()
        )
        if intent is None:
            raise AuthError("Pesapal payment intent not found.", status_code=404)

        job = session.scalar(
            select(PaymentVerificationJob)
            .where(
                PaymentVerificationJob.tenant_id == tenant_id,
                PaymentVerificationJob.payment_intent_id == payment_intent_id,
            )
            .with_for_update()
        )
        if job is None:
            job = PaymentVerificationJob(
                tenant_id=tenant_id,
                gateway_account_id=intent.gateway_account_id,
                payment_intent_id=intent.id,
                provider_code="PESAPAL",
                provider_checkout_id=tracking_id,
                status="PENDING",
                attempts=0,
                max_attempts=DEFAULT_VERIFICATION_MAX_ATTEMPTS,
                next_attempt_at=now,
            )
            session.add(job)
            session.flush()

        # Re-check under row lock for concurrent worker idempotency.
        if intent.status == "CONFIRMED":
            job.status = "COMPLETED"
            job.completed_at = now
            job.last_provider_status = "COMPLETED"
            return PesapalVerificationOutcome(
                job_status="COMPLETED",
                intent_status="CONFIRMED",
                provider_status="COMPLETED",
                settled=True,
                already_settled=True,
            )

        job.attempts += 1

        # Transient network/5xx/429 failure -> bounded retry backoff; never confirm.
        if not status_res.reachable:
            job.last_error = (status_res.result_desc or "Pesapal unreachable")[:500]
            if job.attempts >= job.max_attempts:
                job.status = "DEAD_LETTER"
            else:
                backoff_secs = min(300, 15 * (2 ** (job.attempts - 1)))
                job.status = "PENDING"
                job.next_attempt_at = now + timedelta(seconds=backoff_secs)
            return PesapalVerificationOutcome(
                job_status=job.status,
                intent_status=intent.status,
                provider_status=None,
                error=job.last_error,
            )

        provider_label = status_res.provider_status_label or "UNKNOWN"
        job.last_provider_status = provider_label

        # Validate merchant reference match whenever provider returns one.
        if (
            status_res.merchant_request_id
            and status_res.merchant_request_id != intent.internal_reference
        ):
            intent.status = "RECONCILIATION_REQUIRED"
            intent.failure_reason = "Pesapal merchant_reference mismatch during verification."
            job.status = "FAILED"
            job.last_error = intent.failure_reason
            opened = _open_reconciliation_if_missing(
                session,
                tenant_id=tenant_id,
                payment_intent_id=intent.id,
                currency_code=intent.currency_code,
                reason=(
                    f"PESAPAL_MERCHANT_REFERENCE_MISMATCH: expected {intent.internal_reference}, "
                    f"got {status_res.merchant_request_id}"
                ),
            )
            return PesapalVerificationOutcome(
                job_status="FAILED",
                intent_status=intent.status,
                provider_status=provider_label,
                reconciliation_opened=opened,
                error=intent.failure_reason,
            )

        # Validate currency match whenever provider returns one.
        if (
            status_res.currency_code
            and status_res.currency_code.upper() != intent.currency_code.upper()
        ):
            intent.status = "RECONCILIATION_REQUIRED"
            intent.failure_reason = (
                f"Pesapal currency mismatch: expected {intent.currency_code}, "
                f"got {status_res.currency_code}."
            )
            job.status = "FAILED"
            job.last_error = intent.failure_reason
            opened = _open_reconciliation_if_missing(
                session,
                tenant_id=tenant_id,
                payment_intent_id=intent.id,
                currency_code=intent.currency_code,
                reason=f"PESAPAL_CURRENCY_MISMATCH: {intent.failure_reason}",
            )
            return PesapalVerificationOutcome(
                job_status="FAILED",
                intent_status=intent.status,
                provider_status=provider_label,
                reconciliation_opened=opened,
                error=intent.failure_reason,
            )

        # Status 3: REVERSED -> never enters ordinary successful settlement; deferred to M13.3.
        if status_res.reversed:
            intent.status = "RECONCILIATION_REQUIRED"
            intent.failure_reason = "Pesapal transaction reported REVERSED."
            job.status = "COMPLETED"
            job.completed_at = now
            job.last_error = None
            opened = _open_reconciliation_if_missing(
                session,
                tenant_id=tenant_id,
                payment_intent_id=intent.id,
                currency_code=intent.currency_code,
                reason=f"PESAPAL_PROVIDER_REVERSAL_DEFERRED_M13_3: tracking_id={tracking_id}",
            )
            return PesapalVerificationOutcome(
                job_status="COMPLETED",
                intent_status=intent.status,
                provider_status="REVERSED",
                reconciliation_opened=opened,
            )

        # Status 2: FAILED -> mark intent FAILED, never activate subscription.
        if status_res.failed:
            intent.status = "FAILED"
            intent.failure_reason = (status_res.result_desc or "Pesapal payment failed")[:500]
            job.status = "COMPLETED"
            job.completed_at = now
            job.last_error = None
            return PesapalVerificationOutcome(
                job_status="COMPLETED",
                intent_status="FAILED",
                provider_status="FAILED",
            )

        # Status 1: COMPLETED -> fail closed unless merchant_reference, currency, and amount are
        # all present and valid; then settle via the shared immutable ledger.
        if status_res.settled:
            if not status_res.merchant_request_id:
                intent.status = "RECONCILIATION_REQUIRED"
                intent.failure_reason = "Pesapal COMPLETED response missing merchant_reference."
                job.status = "FAILED"
                job.last_error = intent.failure_reason
                opened = _open_reconciliation_if_missing(
                    session,
                    tenant_id=tenant_id,
                    payment_intent_id=intent.id,
                    currency_code=intent.currency_code,
                    reason=f"PESAPAL_MISSING_MERCHANT_REFERENCE: {intent.failure_reason}",
                )
                return PesapalVerificationOutcome(
                    job_status="FAILED",
                    intent_status=intent.status,
                    provider_status="COMPLETED",
                    reconciliation_opened=opened,
                    error=intent.failure_reason,
                )

            if not status_res.currency_code:
                intent.status = "RECONCILIATION_REQUIRED"
                intent.failure_reason = "Pesapal COMPLETED response missing currency."
                job.status = "FAILED"
                job.last_error = intent.failure_reason
                opened = _open_reconciliation_if_missing(
                    session,
                    tenant_id=tenant_id,
                    payment_intent_id=intent.id,
                    currency_code=intent.currency_code,
                    reason=f"PESAPAL_MISSING_CURRENCY: {intent.failure_reason}",
                )
                return PesapalVerificationOutcome(
                    job_status="FAILED",
                    intent_status=intent.status,
                    provider_status="COMPLETED",
                    reconciliation_opened=opened,
                    error=intent.failure_reason,
                )

            if status_res.amount is None or status_res.amount <= 0:
                intent.status = "RECONCILIATION_REQUIRED"
                intent.failure_reason = "Pesapal COMPLETED response missing positive amount."
                job.status = "FAILED"
                job.last_error = intent.failure_reason
                opened = _open_reconciliation_if_missing(
                    session,
                    tenant_id=tenant_id,
                    payment_intent_id=intent.id,
                    currency_code=intent.currency_code,
                    reason=f"PESAPAL_INVALID_AMOUNT: {intent.failure_reason}",
                )
                return PesapalVerificationOutcome(
                    job_status="FAILED",
                    intent_status=intent.status,
                    provider_status="COMPLETED",
                    reconciliation_opened=opened,
                    error=intent.failure_reason,
                )

            payment, already_settled = _settle_confirmed_provider_payment(
                session,
                intent=intent,
                provider_transaction_ref=status_res.provider_transaction_ref or tracking_id,
                callback_receipt_number=status_res.provider_transaction_ref,
                receipt_verification_status="PROVIDER_VERIFIED",
                paid_amount=status_res.amount,
                authoritative_payer_phone_e164=_safe_payer_phone(status_res.payer_phone_e164),
                now=now,
                request_id=request_id,
            )
            job.status = "COMPLETED"
            job.completed_at = now
            job.last_error = None

            # Mark any pending callbacks for this intent as processed.
            callbacks = session.scalars(
                select(PaymentCallback).where(
                    PaymentCallback.tenant_id == tenant_id,
                    PaymentCallback.payment_intent_id == intent.id,
                    PaymentCallback.processed_at.is_(None),
                )
            ).all()
            for cb in callbacks:
                cb.processed_at = now
                cb.provider_transaction_ref = payment.provider_transaction_ref

            return PesapalVerificationOutcome(
                job_status="COMPLETED",
                intent_status=intent.status,
                provider_status="COMPLETED",
                settled=True,
                already_settled=already_settled,
                payment_id=payment.id,
            )

        # Status 0 (INVALID), pending, or unrecognized -> never confirm; bounded retry.
        job.last_error = f"Non-terminal Pesapal status: {provider_label}"
        if job.attempts >= job.max_attempts:
            job.status = "DEAD_LETTER"
        else:
            backoff_secs = min(300, 15 * (2 ** (job.attempts - 1)))
            job.status = "PENDING"
            job.next_attempt_at = now + timedelta(seconds=backoff_secs)
        return PesapalVerificationOutcome(
            job_status=job.status,
            intent_status=intent.status,
            provider_status=provider_label,
        )


def process_due_pesapal_verification_jobs(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    adapter: PesapalAdapter,
    limit: int = 50,
) -> dict[str, int]:
    """Discover and process due Pesapal verification jobs under strict per-tenant RLS."""
    now = datetime.now(UTC)
    with _internal_auth_system_tx(session_factory) as session:
        due_rows = session.execute(
            select(
                PaymentVerificationJob.tenant_id,
                PaymentVerificationJob.payment_intent_id,
            )
            .where(
                PaymentVerificationJob.provider_code == "PESAPAL",
                PaymentVerificationJob.status == "PENDING",
                PaymentVerificationJob.next_attempt_at <= now,
            )
            .order_by(PaymentVerificationJob.next_attempt_at.asc())
            .limit(limit)
        ).all()

    summary = {"discovered": len(due_rows), "completed": 0, "retried": 0, "failed": 0}
    for tid, intent_id in due_rows:
        try:
            outcome = verify_pesapal_payment_intent(
                session_factory,
                tenant_id=tid,
                payment_intent_id=intent_id,
                settings=settings,
                adapter=adapter,
            )
            if outcome.job_status == "COMPLETED":
                summary["completed"] += 1
            elif outcome.job_status == "PENDING":
                summary["retried"] += 1
            else:
                summary["failed"] += 1
        except Exception:
            logger.exception(
                "Unhandled error verifying pesapal intent=%s tenant=%s",
                intent_id,
                tid,
            )
            summary["failed"] += 1
    return summary


def get_pesapal_intent_return_status(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    payment_intent_id: UUID,
    cancelled_by_browser: bool = False,
) -> dict[str, Any]:
    """Informational-only browser callback/cancellation return status lookup.

    Never trusts browser-supplied status/amount/currency and never marks a valid transaction
    as FAILED merely because the customer clicked cancel or closed the browser.
    """
    now = datetime.now(UTC)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        intent = session.scalar(
            select(PaymentIntent).where(
                PaymentIntent.tenant_id == tenant_ctx.tenant_id,
                PaymentIntent.id == payment_intent_id,
                PaymentIntent.provider_code == "PESAPAL",
            )
        )
        if intent is None:
            raise AuthError("Pesapal payment intent not found.", status_code=404)

        # If still pending with a tracking ID, race-safely ensure a durable verification job exists.
        if (
            intent.status == "PENDING_CONFIRMATION"
            and intent.provider_checkout_request_id
        ):
            session.execute(
                pg_insert(PaymentVerificationJob)
                .values(
                    id=uuid4(),
                    tenant_id=tenant_ctx.tenant_id,
                    gateway_account_id=intent.gateway_account_id,
                    payment_intent_id=intent.id,
                    provider_code="PESAPAL",
                    provider_checkout_id=intent.provider_checkout_request_id,
                    status="PENDING",
                    attempts=0,
                    max_attempts=DEFAULT_VERIFICATION_MAX_ATTEMPTS,
                    next_attempt_at=now,
                )
                .on_conflict_do_nothing(constraint="uq_payment_verification_jobs_tenant_intent")
            )

        return {
            "payment_intent_id": str(intent.id),
            "internal_reference": intent.internal_reference,
            "provider_code": intent.provider_code,
            "order_tracking_id": intent.provider_checkout_request_id,
            "status": intent.status,
            "expected_amount": str(intent.expected_amount),
            "currency_code": intent.currency_code,
            "browser_cancelled_hint": cancelled_by_browser,
            "authoritative": intent.status in ("CONFIRMED", "FAILED"),
            "message": (
                "Payment confirmed via authoritative provider verification."
                if intent.status == "CONFIRMED"
                else "Payment failed."
                if intent.status == "FAILED"
                else "Payment is pending authoritative verification from Pesapal."
            ),
        }
