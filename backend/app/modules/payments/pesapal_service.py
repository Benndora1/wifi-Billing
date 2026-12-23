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
import ipaddress
import json
import logging
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, cast
from urllib.parse import quote, unquote, urlencode, urlparse
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.encryption import decrypt_secret, encrypt_secret
from app.db.tenant_context import (
    PublicPortalTenantContext,
    VerifiedTenantContext,
    public_portal_tenant_transaction,
    tenant_scoped_transaction,
)
from app.integrations.payments.base import (
    CheckoutInitiationRequest,
    CheckoutInitiationResult,
    PesapalCredentialsConfig,
)
from app.integrations.payments.pesapal.adapter import (
    PesapalAdapter,
    PesapalApiError,
    PesapalIpnMethod,
)
from app.modules.audit.models import AuditLog
from app.modules.customers.models import Customer
from app.modules.identity.service import AuthError, _internal_auth_system_tx
from app.modules.packages.models import InternetPackage, PackageSnapshot
from app.modules.packages.service import create_package_snapshot_in_tx
from app.modules.payments.models import (
    Payment,
    PaymentCallback,
    PaymentGatewayAccount,
    PaymentIntent,
    PaymentReconciliation,
    PaymentRefund,
    PaymentVerificationJob,
    PortalCredentialClaim,
)
from app.modules.payments.service import (
    _hash_secret,
    _settle_confirmed_provider_payment,
)

logger = logging.getLogger(__name__)

DEFAULT_VERIFICATION_MAX_ATTEMPTS = 5
DEFAULT_VERIFICATION_LEASE_SECONDS = 120
INTENT_EXPIRY_MINUTES = 30
_SAFE_PHONE_RE = re.compile(r"^\+?[0-9]{7,19}$")

PesapalGatewayReadinessStatus = Literal[
    "CONFIGURATION_INCOMPLETE",
    "CREDENTIALS_INVALID",
    "IPN_REGISTRATION_MISSING",
    "IPN_REGISTRATION_FAILED",
    "SANDBOX_READY",
    "PRODUCTION_PENDING_APPROVAL",
    "PRODUCTION_READY",
]

_ALLOWED_RECON_TRANSITIONS: dict[str, set[str]] = {
    "OPEN": {"INVESTIGATING", "RESOLVED", "DISMISSED", "DISPUTED"},
    "INVESTIGATING": {"RESOLVED", "DISMISSED", "DISPUTED"},
    "DISPUTED": {"INVESTIGATING", "RESOLVED", "DISMISSED"},
    "RESOLVED": set(),
    "DISMISSED": set(),
}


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
    reversal_recorded: bool = False
    refund_id: UUID | None = None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class PesapalGatewayReadiness:
    gateway_account_id: UUID
    environment: str
    status: PesapalGatewayReadinessStatus
    checkout_allowed: bool
    is_active: bool
    has_ipn_id: bool
    ipn_id: str | None
    ipn_notification_type: str | None
    ipn_last_error: str | None
    production_approval_granted: bool
    key_version: int
    reason: str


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

    # Fail closed: never initiate outbound production OAuth/IPN calls before SaaS approval.
    if environment == "PRODUCTION" and not settings.pesapal_production_saas_approval_granted:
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
        with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
            failed_gw = session.scalar(
                select(PaymentGatewayAccount).where(
                    PaymentGatewayAccount.tenant_id == tenant_ctx.tenant_id,
                    PaymentGatewayAccount.id == gateway_id,
                )
            )
            if failed_gw is not None:
                err_meta = dict(failed_gw.provider_config_json or {})
                err_meta["ipn_last_error"] = str(exc)[:300]
                err_meta["ipn_last_attempt_at"] = datetime.now(UTC).isoformat()
                failed_gw.provider_config_json = err_meta
                failed_gw.is_active = False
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
        updated_meta["ipn_registered_at"] = datetime.now(UTC).isoformat()
        updated_meta.pop("ipn_last_error", None)
        persisted.provider_config_json = updated_meta
        persisted.is_active = True
        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id if tenant_ctx.user_id != UUID(int=0) else None,
                action="payment.gateway_ipn_registered",
                resource_type="payment_gateway_account",
                resource_id=str(persisted.id),
                metadata_json={
                    "provider_code": "PESAPAL",
                    "environment": persisted.environment,
                    "ipn_id": ipn_reg.ipn_id,
                    "ipn_notification_type": ipn_reg.notification_type,
                },
            )
        )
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
        if (
            account.environment == "PRODUCTION"
            and not settings.pesapal_production_saas_approval_granted
        ):
            raise AuthError(
                "Pesapal production IPN registration is blocked pending Pesapal SaaS/multi-tenant "
                "production approval.",
                status_code=403,
                code="PESAPAL_PRODUCTION_APPROVAL_REQUIRED",
            )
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
        with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
            failed_gw = session.scalar(
                select(PaymentGatewayAccount).where(
                    PaymentGatewayAccount.tenant_id == tenant_ctx.tenant_id,
                    PaymentGatewayAccount.id == gateway_account_id,
                )
            )
            if failed_gw is not None:
                err_meta = dict(failed_gw.provider_config_json or {})
                err_meta["ipn_last_error"] = str(exc)[:300]
                err_meta["ipn_last_attempt_at"] = datetime.now(UTC).isoformat()
                failed_gw.provider_config_json = err_meta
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
        meta["ipn_registered_at"] = datetime.now(UTC).isoformat()
        meta.pop("ipn_last_error", None)
        persisted.provider_config_json = meta
        persisted.is_active = True
        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id if tenant_ctx.user_id != UUID(int=0) else None,
                action="payment.gateway_ipn_registered",
                resource_type="payment_gateway_account",
                resource_id=str(persisted.id),
                metadata_json={
                    "provider_code": "PESAPAL",
                    "environment": persisted.environment,
                    "ipn_id": ipn_reg.ipn_id,
                    "ipn_notification_type": ipn_reg.notification_type,
                },
            )
        )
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
        if (
            gateway.environment == "PRODUCTION"
            and not settings.pesapal_production_saas_approval_granted
        ):
            raise AuthError(
                "Pesapal production checkout is blocked pending Pesapal SaaS/multi-tenant "
                "production approval.",
                status_code=403,
                code="PESAPAL_PRODUCTION_APPROVAL_REQUIRED",
            )
        if not gateway.is_active:
            raise AuthError("Pesapal gateway account is not active/ready.", status_code=400)

        pesapal_cfg = _decrypt_pesapal_gateway_config(gateway, settings=settings)
        if not pesapal_cfg.ipn_id:
            raise AuthError(
                "Pesapal gateway has no registered ipn_id. Register IPN first.",
                status_code=400,
            )

        require_https = gateway.environment == "PRODUCTION"
        clean_cb = _validate_trusted_return_url(
            clean_cb,
            settings=settings,
            require_https=require_https,
            field_name="callback_url",
        )
        clean_cancel = (
            _validate_trusted_return_url(
                cancellation_url,
                settings=settings,
                require_https=require_https,
                field_name="cancellation_url",
            )
            if cancellation_url and cancellation_url.strip()
            else None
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
        cancellation_url=clean_cancel,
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
            _open_reconciliation_if_missing(
                session,
                tenant_id=tenant_id,
                payment_intent_id=None,
                currency_code="KES",
                reconciliation_type="VERIFICATION_FAILURE",
                dedup_key=f"IPN_UNKNOWN_TRACKING:{gateway_account_id}:{tracking_id[:100]}",
                reason=(
                    f"PESAPAL_IPN_UNKNOWN_TRACKING_ID: tracking_id={tracking_id}, "
                    f"merchant_ref={merchant_ref}"
                ),
                request_id=request_id,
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
            _open_reconciliation_if_missing(
                session,
                tenant_id=tenant_id,
                payment_intent_id=intent.id,
                currency_code=intent.currency_code,
                reconciliation_type="VERIFICATION_FAILURE",
                dedup_key=f"IPN_MERCHANT_MISMATCH:{intent.id}:{merchant_ref[:80]}",
                reason=(
                    f"PESAPAL_IPN_MERCHANT_REF_MISMATCH: expected {intent.internal_reference}, "
                    f"got {merchant_ref}"
                ),
                request_id=request_id,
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
                elif (
                    intent.status in ("CONFIRMED", "RECONCILIATION_REQUIRED")
                    and existing_job.status == "COMPLETED"
                    and existing_job.last_provider_status != "REVERSED"
                ):
                    # Post-settlement IPN (e.g. provider reversal notification):
                    # schedule a single authoritative status recheck without ever re-settling.
                    existing_job.status = "PENDING"
                    existing_job.attempts = 0
                    existing_job.next_attempt_at = now
                    existing_job.claimed_at = None
                    existing_job.claimed_by = None
                    existing_job.lease_expires_at = None
                    existing_job.last_provider_status = "POST_SETTLEMENT_CHECK"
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


def _clear_job_lease(job: PaymentVerificationJob) -> None:
    job.claimed_at = None
    job.claimed_by = None
    job.lease_expires_at = None


def _open_reconciliation_if_missing(
    session: Session,
    *,
    tenant_id: UUID,
    currency_code: str,
    reason: str,
    payment_intent_id: UUID | None = None,
    payment_id: UUID | None = None,
    reconciliation_type: str = "STATUS_QUERY",
    discrepancy_amount: Decimal | None = None,
    dedup_key: str | None = None,
    request_id: str | None = None,
) -> bool:
    """Idempotently open a tenant-scoped reconciliation finding with AuditLog recording."""
    effective_dedup = (
        dedup_key[:200]
        if dedup_key
        else f"{reconciliation_type}:{payment_intent_id or payment_id or 'none'}:"
        f"{hashlib.sha256(reason.encode()).hexdigest()[:24]}"
    )
    recon_insert = (
        pg_insert(PaymentReconciliation)
        .values(
            id=uuid4(),
            tenant_id=tenant_id,
            payment_intent_id=payment_intent_id,
            payment_id=payment_id,
            reconciliation_type=reconciliation_type,
            status="OPEN",
            discrepancy_amount=discrepancy_amount,
            currency_code=currency_code.upper()[:3],
            reason=reason[:1000],
            dedup_key=effective_dedup,
        )
        .on_conflict_do_nothing(
            index_elements=["tenant_id", "dedup_key"],
            index_where=text("status IN ('OPEN', 'INVESTIGATING') AND dedup_key IS NOT NULL"),
        )
        .returning(PaymentReconciliation.id)
    )
    inserted_id = session.execute(recon_insert).scalar_one_or_none()
    if inserted_id is None:
        return False

    session.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_user_id=None,
            action="payment.reconciliation_opened",
            resource_type="payment_reconciliation",
            resource_id=str(inserted_id),
            request_id=request_id,
            metadata_json={
                "reconciliation_type": reconciliation_type,
                "payment_intent_id": str(payment_intent_id) if payment_intent_id else None,
                "payment_id": str(payment_id) if payment_id else None,
                "dedup_key": effective_dedup,
                "currency_code": currency_code.upper()[:3],
                "discrepancy_amount": str(discrepancy_amount)
                if discrepancy_amount is not None
                else None,
            },
        )
    )
    return True


def _handle_pesapal_reversal_in_tx(
    session: Session,
    *,
    tenant_id: UUID,
    intent: PaymentIntent,
    job: PaymentVerificationJob,
    tracking_id: str,
    provider_transaction_ref: str | None,
    reported_merchant_reference: str | None,
    reported_amount: Decimal | None,
    reported_currency: str | None,
    now: datetime,
    request_id: str | None = None,
) -> PesapalVerificationOutcome:
    """Record an authoritative Pesapal provider reversal without mutating `public.payments`.

    Invariants:
      - Never mutates `public.payments`.
      - Never emits `payment.confirmed` or triggers subscription activation.
      - Fails closed: requires non-empty matching merchant_reference, currency, and positive
        amount against the settled payment; missing or mismatched fields open a reconciliation
        finding without recording a `PaymentRefund`.
      - Idempotent via `uq_payment_refunds_provider_reversal_idempotency` and open reconciliation
        deduplication.
    """
    payment = session.scalar(
        select(Payment).where(
            Payment.tenant_id == tenant_id,
            Payment.payment_intent_id == intent.id,
        )
    )
    _clear_job_lease(job)
    job.status = "COMPLETED"
    job.completed_at = now
    job.last_provider_status = "REVERSED"
    job.last_error = None

    # Pre-settlement reversal (no settled payment exists): open reconciliation only.
    if payment is None:
        intent.status = "RECONCILIATION_REQUIRED"
        intent.failure_reason = "Pesapal transaction reported REVERSED."
        opened = _open_reconciliation_if_missing(
            session,
            tenant_id=tenant_id,
            payment_intent_id=intent.id,
            currency_code=intent.currency_code,
            reconciliation_type="PROVIDER_REVERSAL",
            dedup_key=f"PROVIDER_REVERSAL:INTENT:{intent.id}",
            reason=f"PESAPAL_PROVIDER_REVERSAL: tracking_id={tracking_id} (no settled payment)",
            request_id=request_id,
        )
        return PesapalVerificationOutcome(
            job_status="COMPLETED",
            intent_status=intent.status,
            provider_status="REVERSED",
            reconciliation_opened=opened,
            reversal_recorded=False,
        )

    # Settled payment exists: fail closed unless merchant_reference, currency, and positive
    # amount are all present and match the original payment.
    if not reported_merchant_reference or reported_merchant_reference != intent.internal_reference:
        opened = _open_reconciliation_if_missing(
            session,
            tenant_id=tenant_id,
            payment_intent_id=intent.id,
            payment_id=payment.id,
            currency_code=payment.currency_code,
            reconciliation_type="PROVIDER_REVERSAL",
            discrepancy_amount=payment.amount,
            dedup_key=f"PROVIDER_REVERSAL_MERCHANT_REF_MISSING:{payment.id}",
            reason=(
                f"PESAPAL_REVERSAL_MERCHANT_REF_INVALID: expected={intent.internal_reference}, "
                f"provider reported={reported_merchant_reference!r}"
            ),
            request_id=request_id,
        )
        return PesapalVerificationOutcome(
            job_status="COMPLETED",
            intent_status=intent.status,
            provider_status="REVERSED",
            payment_id=payment.id,
            reconciliation_opened=opened,
            reversal_recorded=False,
            error="Provider reversal missing or mismatched merchant_reference.",
        )

    if not reported_currency or reported_currency.upper() != payment.currency_code.upper():
        opened = _open_reconciliation_if_missing(
            session,
            tenant_id=tenant_id,
            payment_intent_id=intent.id,
            payment_id=payment.id,
            currency_code=payment.currency_code,
            reconciliation_type="PROVIDER_REVERSAL",
            discrepancy_amount=payment.amount,
            dedup_key=f"PROVIDER_REVERSAL_CURRENCY_MISMATCH:{payment.id}",
            reason=(
                f"PESAPAL_REVERSAL_CURRENCY_MISMATCH: payment currency={payment.currency_code}, "
                f"provider reported={reported_currency!r}"
            ),
            request_id=request_id,
        )
        return PesapalVerificationOutcome(
            job_status="COMPLETED",
            intent_status=intent.status,
            provider_status="REVERSED",
            payment_id=payment.id,
            reconciliation_opened=opened,
            reversal_recorded=False,
            error="Provider reversal missing or mismatched currency against original payment.",
        )

    if (
        reported_amount is None
        or reported_amount <= 0
        or reported_amount.quantize(Decimal("0.01")) != payment.amount.quantize(Decimal("0.01"))
    ):
        discrepancy = (
            abs(payment.amount - reported_amount)
            if reported_amount is not None
            else payment.amount
        )
        opened = _open_reconciliation_if_missing(
            session,
            tenant_id=tenant_id,
            payment_intent_id=intent.id,
            payment_id=payment.id,
            currency_code=payment.currency_code,
            reconciliation_type="PROVIDER_REVERSAL",
            discrepancy_amount=discrepancy,
            dedup_key=f"PROVIDER_REVERSAL_AMOUNT_MISMATCH:{payment.id}",
            reason=(
                f"PESAPAL_REVERSAL_AMOUNT_MISMATCH: original={payment.amount}, "
                f"provider reported={reported_amount!r}"
            ),
            request_id=request_id,
        )
        return PesapalVerificationOutcome(
            job_status="COMPLETED",
            intent_status=intent.status,
            provider_status="REVERSED",
            payment_id=payment.id,
            reconciliation_opened=opened,
            reversal_recorded=False,
            error="Provider reversal missing or mismatched amount against original payment.",
        )

    reversal_ref = (provider_transaction_ref or tracking_id).strip()[:128]
    refund_insert = (
        pg_insert(PaymentRefund)
        .values(
            id=uuid4(),
            tenant_id=tenant_id,
            payment_id=payment.id,
            refund_type="PROVIDER_REVERSAL",
            amount=payment.amount,
            currency_code=payment.currency_code,
            reason=f"Authoritative Pesapal provider reversal (tracking_id={tracking_id})",
            status="RECORDED",
            provider_reference=reversal_ref,
            approved_by_user_id=None,
        )
        .on_conflict_do_nothing(
            index_elements=["tenant_id", "payment_id", "provider_reference"],
            index_where=text(
                "refund_type = 'PROVIDER_REVERSAL' AND provider_reference IS NOT NULL"
            ),
        )
        .returning(PaymentRefund.id)
    )
    inserted_refund_id = session.execute(refund_insert).scalar_one_or_none()
    reversal_recorded = inserted_refund_id is not None

    if inserted_refund_id is None:
        existing_refund = session.scalar(
            select(PaymentRefund).where(
                PaymentRefund.tenant_id == tenant_id,
                PaymentRefund.payment_id == payment.id,
                PaymentRefund.refund_type == "PROVIDER_REVERSAL",
                PaymentRefund.provider_reference == reversal_ref,
            )
        )
        effective_refund_id = existing_refund.id if existing_refund is not None else None
    else:
        effective_refund_id = inserted_refund_id
        session.add(
            AuditLog(
                tenant_id=tenant_id,
                actor_user_id=None,
                action="payment.provider_reversal_recorded",
                resource_type="payment_refund",
                resource_id=str(inserted_refund_id),
                request_id=request_id,
                metadata_json={
                    "payment_id": str(payment.id),
                    "payment_intent_id": str(intent.id),
                    "refund_type": "PROVIDER_REVERSAL",
                    "amount": str(payment.amount),
                    "currency_code": payment.currency_code,
                    "provider_reference": reversal_ref,
                    "tracking_id": tracking_id,
                },
            )
        )

    opened = _open_reconciliation_if_missing(
        session,
        tenant_id=tenant_id,
        payment_intent_id=intent.id,
        payment_id=payment.id,
        currency_code=payment.currency_code,
        reconciliation_type="PROVIDER_REVERSAL",
        discrepancy_amount=payment.amount,
        dedup_key=f"PROVIDER_REVERSAL:{payment.id}:{reversal_ref[:80]}",
        reason=(
            f"PESAPAL_PROVIDER_REVERSAL: payment_id={payment.id}, "
            f"tracking_id={tracking_id}, provider_ref={reversal_ref}"
        ),
        request_id=request_id,
    )

    return PesapalVerificationOutcome(
        job_status="COMPLETED",
        intent_status=intent.status,
        provider_status="REVERSED",
        payment_id=payment.id,
        reconciliation_opened=opened,
        reversal_recorded=reversal_recorded,
        refund_id=effective_refund_id,
    )


def verify_pesapal_payment_intent(
    session_factory: sessionmaker[Session],
    *,
    tenant_id: UUID,
    payment_intent_id: UUID,
    settings: Settings,
    adapter: PesapalAdapter,
    allow_post_settlement_check: bool = False,
    expected_worker_id: str | None = None,
    request_id: str | None = None,
) -> PesapalVerificationOutcome:
    """Authoritatively verify a Pesapal PaymentIntent via GetTransactionStatus.

    Strictly separates DB transactions from external HTTP calls:
      TX1 (read + decrypt) -> HTTP GetTransactionStatus -> TX2 (settle/reverse/retry/reconcile).
    """
    tenant_ctx = VerifiedTenantContext(
        tenant_id=tenant_id,
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    now = datetime.now(UTC)
    effective_post_settlement = allow_post_settlement_check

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
        if job is not None and job.last_provider_status == "POST_SETTLEMENT_CHECK":
            effective_post_settlement = True

        # Already confirmed -> idempotent short-circuit unless post-settlement check requested.
        if intent.status == "CONFIRMED" and not effective_post_settlement:
            if job is not None:
                _clear_job_lease(job)
                if job.status != "COMPLETED":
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
                _clear_job_lease(job)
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
        if intent.status == "CONFIRMED" and not effective_post_settlement:
            _clear_job_lease(job)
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

        # Lease fencing: if another worker reclaimed an expired lease while our HTTP call was
        # in flight, do not clobber the active worker's lease on non-terminal outcomes.
        if (
            expected_worker_id is not None
            and job.status == "RUNNING"
            and job.claimed_by not in (None, expected_worker_id)
        ):
            return PesapalVerificationOutcome(
                job_status=job.status,
                intent_status=intent.status,
                provider_status=status_res.provider_status_label,
                error="Verification lease superseded by another worker.",
            )

        job.attempts += 1

        # Transient network/5xx/429 failure -> bounded retry backoff; never confirm.
        if not status_res.reachable:
            _clear_job_lease(job)
            job.last_error = (status_res.result_desc or "Pesapal unreachable")[:500]
            opened_dlq = False
            if job.attempts >= job.max_attempts:
                job.status = "DEAD_LETTER"
                opened_dlq = _open_reconciliation_if_missing(
                    session,
                    tenant_id=tenant_id,
                    payment_intent_id=intent.id,
                    currency_code=intent.currency_code,
                    reconciliation_type="VERIFICATION_FAILURE",
                    dedup_key=f"VERIFICATION_DEAD_LETTER:{intent.id}",
                    reason=(
                        f"PESAPAL_VERIFICATION_DEAD_LETTER: exhausted {job.max_attempts} attempts; "
                        f"last_error={job.last_error}"
                    ),
                    request_id=request_id,
                )
            else:
                backoff_secs = min(300, 15 * (2 ** (job.attempts - 1)))
                job.status = "PENDING"
                job.next_attempt_at = now + timedelta(seconds=backoff_secs)
            return PesapalVerificationOutcome(
                job_status=job.status,
                intent_status=intent.status,
                provider_status=None,
                reconciliation_opened=opened_dlq,
                error=job.last_error,
            )

        provider_label = status_res.provider_status_label or "UNKNOWN"
        job.last_provider_status = provider_label

        # Validate merchant reference match whenever provider returns one.
        if (
            status_res.merchant_request_id
            and status_res.merchant_request_id != intent.internal_reference
        ):
            _clear_job_lease(job)
            if intent.status != "CONFIRMED":
                intent.status = "RECONCILIATION_REQUIRED"
                intent.failure_reason = "Pesapal merchant_reference mismatch during verification."
            job.status = "FAILED"
            job.last_error = "Pesapal merchant_reference mismatch during verification."
            opened = _open_reconciliation_if_missing(
                session,
                tenant_id=tenant_id,
                payment_intent_id=intent.id,
                currency_code=intent.currency_code,
                reconciliation_type="STATUS_QUERY",
                dedup_key=f"MERCHANT_REF_MISMATCH:{intent.id}",
                reason=(
                    f"PESAPAL_MERCHANT_REFERENCE_MISMATCH: expected {intent.internal_reference}, "
                    f"got {status_res.merchant_request_id}"
                ),
                request_id=request_id,
            )
            return PesapalVerificationOutcome(
                job_status="FAILED",
                intent_status=intent.status,
                provider_status=provider_label,
                reconciliation_opened=opened,
                error=job.last_error,
            )

        # Validate currency match whenever provider returns one.
        if (
            status_res.currency_code
            and status_res.currency_code.upper() != intent.currency_code.upper()
        ):
            _clear_job_lease(job)
            err_msg = (
                f"Pesapal currency mismatch: expected {intent.currency_code}, "
                f"got {status_res.currency_code}."
            )
            if intent.status != "CONFIRMED":
                intent.status = "RECONCILIATION_REQUIRED"
                intent.failure_reason = err_msg
            job.status = "FAILED"
            job.last_error = err_msg
            opened = _open_reconciliation_if_missing(
                session,
                tenant_id=tenant_id,
                payment_intent_id=intent.id,
                currency_code=intent.currency_code,
                reconciliation_type="STATUS_QUERY",
                dedup_key=f"CURRENCY_MISMATCH:{intent.id}",
                reason=f"PESAPAL_CURRENCY_MISMATCH: {err_msg}",
                request_id=request_id,
            )
            return PesapalVerificationOutcome(
                job_status="FAILED",
                intent_status=intent.status,
                provider_status=provider_label,
                reconciliation_opened=opened,
                error=err_msg,
            )

        # Status 3: REVERSED -> record append-only PROVIDER_REVERSAL (if settled) + reconciliation.
        if status_res.reversed:
            return _handle_pesapal_reversal_in_tx(
                session,
                tenant_id=tenant_id,
                intent=intent,
                job=job,
                tracking_id=tracking_id,
                provider_transaction_ref=status_res.provider_transaction_ref,
                reported_merchant_reference=status_res.merchant_request_id,
                reported_amount=status_res.amount,
                reported_currency=status_res.currency_code,
                now=now,
                request_id=request_id,
            )

        # Post-settlement check where Pesapal still reports COMPLETED: idempotent no-op.
        if intent.status == "CONFIRMED":
            _clear_job_lease(job)
            job.status = "COMPLETED"
            job.completed_at = now
            job.last_error = None
            if status_res.settled:
                return PesapalVerificationOutcome(
                    job_status="COMPLETED",
                    intent_status="CONFIRMED",
                    provider_status="COMPLETED",
                    settled=True,
                    already_settled=True,
                )
            opened = _open_reconciliation_if_missing(
                session,
                tenant_id=tenant_id,
                payment_intent_id=intent.id,
                currency_code=intent.currency_code,
                reconciliation_type="STATUS_QUERY",
                dedup_key=f"POST_SETTLEMENT_STATUS_DRIFT:{intent.id}:{provider_label}",
                reason=(
                    f"PESAPAL_POST_SETTLEMENT_STATUS_DRIFT: settled intent reported "
                    f"status={provider_label}"
                ),
                request_id=request_id,
            )
            return PesapalVerificationOutcome(
                job_status="COMPLETED",
                intent_status="CONFIRMED",
                provider_status=provider_label,
                settled=True,
                already_settled=True,
                reconciliation_opened=opened,
            )

        # Status 2: FAILED -> mark intent FAILED, never activate subscription.
        if status_res.failed:
            _clear_job_lease(job)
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
                _clear_job_lease(job)
                intent.status = "RECONCILIATION_REQUIRED"
                intent.failure_reason = "Pesapal COMPLETED response missing merchant_reference."
                job.status = "FAILED"
                job.last_error = intent.failure_reason
                opened = _open_reconciliation_if_missing(
                    session,
                    tenant_id=tenant_id,
                    payment_intent_id=intent.id,
                    currency_code=intent.currency_code,
                    reconciliation_type="STATUS_QUERY",
                    dedup_key=f"MISSING_MERCHANT_REF:{intent.id}",
                    reason=f"PESAPAL_MISSING_MERCHANT_REFERENCE: {intent.failure_reason}",
                    request_id=request_id,
                )
                return PesapalVerificationOutcome(
                    job_status="FAILED",
                    intent_status=intent.status,
                    provider_status="COMPLETED",
                    reconciliation_opened=opened,
                    error=intent.failure_reason,
                )

            if not status_res.currency_code:
                _clear_job_lease(job)
                intent.status = "RECONCILIATION_REQUIRED"
                intent.failure_reason = "Pesapal COMPLETED response missing currency."
                job.status = "FAILED"
                job.last_error = intent.failure_reason
                opened = _open_reconciliation_if_missing(
                    session,
                    tenant_id=tenant_id,
                    payment_intent_id=intent.id,
                    currency_code=intent.currency_code,
                    reconciliation_type="STATUS_QUERY",
                    dedup_key=f"MISSING_CURRENCY:{intent.id}",
                    reason=f"PESAPAL_MISSING_CURRENCY: {intent.failure_reason}",
                    request_id=request_id,
                )
                return PesapalVerificationOutcome(
                    job_status="FAILED",
                    intent_status=intent.status,
                    provider_status="COMPLETED",
                    reconciliation_opened=opened,
                    error=intent.failure_reason,
                )

            if status_res.amount is None or status_res.amount <= 0:
                _clear_job_lease(job)
                intent.status = "RECONCILIATION_REQUIRED"
                intent.failure_reason = "Pesapal COMPLETED response missing positive amount."
                job.status = "FAILED"
                job.last_error = intent.failure_reason
                opened = _open_reconciliation_if_missing(
                    session,
                    tenant_id=tenant_id,
                    payment_intent_id=intent.id,
                    currency_code=intent.currency_code,
                    reconciliation_type="STATUS_QUERY",
                    dedup_key=f"INVALID_AMOUNT:{intent.id}",
                    reason=f"PESAPAL_INVALID_AMOUNT: {intent.failure_reason}",
                    request_id=request_id,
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
            _clear_job_lease(job)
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
        _clear_job_lease(job)
        job.last_error = f"Non-terminal Pesapal status: {provider_label}"
        opened_dlq = False
        if job.attempts >= job.max_attempts:
            job.status = "DEAD_LETTER"
            opened_dlq = _open_reconciliation_if_missing(
                session,
                tenant_id=tenant_id,
                payment_intent_id=intent.id,
                currency_code=intent.currency_code,
                reconciliation_type="VERIFICATION_FAILURE",
                dedup_key=f"VERIFICATION_DEAD_LETTER:{intent.id}",
                reason=(
                    f"PESAPAL_VERIFICATION_DEAD_LETTER: exhausted {job.max_attempts} attempts; "
                    f"last_status={provider_label}"
                ),
                request_id=request_id,
            )
        else:
            backoff_secs = min(300, 15 * (2 ** (job.attempts - 1)))
            job.status = "PENDING"
            job.next_attempt_at = now + timedelta(seconds=backoff_secs)
        return PesapalVerificationOutcome(
            job_status=job.status,
            intent_status=intent.status,
            provider_status=provider_label,
            reconciliation_opened=opened_dlq,
        )


def claim_due_pesapal_verification_jobs(
    session_factory: sessionmaker[Session],
    *,
    worker_id: str,
    limit: int = 50,
    lease_seconds: int = DEFAULT_VERIFICATION_LEASE_SECONDS,
) -> list[tuple[UUID, UUID, UUID]]:
    """Atomically claim due PENDING (or lease-expired RUNNING) Pesapal verification jobs.

    Uses `FOR UPDATE SKIP LOCKED` so concurrent sweepers never process the same job.
    Returns a list of `(job_id, tenant_id, payment_intent_id)`.
    """
    now = datetime.now(UTC)
    lease_until = now + timedelta(seconds=max(10, lease_seconds))
    clean_worker = (worker_id or f"worker-{uuid4().hex[:8]}").strip()[:120]

    with _internal_auth_system_tx(session_factory) as session:
        jobs = session.scalars(
            select(PaymentVerificationJob)
            .where(
                PaymentVerificationJob.provider_code == "PESAPAL",
                or_(
                    (PaymentVerificationJob.status == "PENDING")
                    & (PaymentVerificationJob.next_attempt_at <= now),
                    (PaymentVerificationJob.status == "RUNNING")
                    & (PaymentVerificationJob.lease_expires_at.is_not(None))
                    & (PaymentVerificationJob.lease_expires_at <= now),
                ),
            )
            .order_by(PaymentVerificationJob.next_attempt_at.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()

        claimed: list[tuple[UUID, UUID, UUID]] = []
        dead_lettered: list[tuple[UUID, UUID]] = []
        for job in jobs:
            if job.status == "RUNNING":
                # Previous worker's lease expired (e.g. SIGKILL/OOM): count the failed attempt.
                job.attempts += 1
                if job.attempts >= job.max_attempts:
                    _clear_job_lease(job)
                    job.status = "DEAD_LETTER"
                    job.last_error = "Verification job lease expired after max attempts."
                    dead_lettered.append((job.tenant_id, job.payment_intent_id))
                    continue
            job.status = "RUNNING"
            job.claimed_at = now
            job.claimed_by = clean_worker
            job.lease_expires_at = lease_until
            claimed.append((job.id, job.tenant_id, job.payment_intent_id))
        session.flush()

    for tid, intent_id in dead_lettered:
        tctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))
        with tenant_scoped_transaction(session_factory, tctx) as session:
            intent = session.scalar(
                select(PaymentIntent).where(
                    PaymentIntent.tenant_id == tid,
                    PaymentIntent.id == intent_id,
                )
            )
            _open_reconciliation_if_missing(
                session,
                tenant_id=tid,
                payment_intent_id=intent_id,
                currency_code=intent.currency_code if intent is not None else "KES",
                reconciliation_type="VERIFICATION_FAILURE",
                dedup_key=f"VERIFICATION_DEAD_LETTER:{intent_id}",
                reason=(
                    "PESAPAL_VERIFICATION_DEAD_LETTER: stale RUNNING lease expired "
                    "at max attempts."
                ),
            )

    return claimed


def recover_stale_pesapal_verification_jobs(
    session_factory: sessionmaker[Session],
    *,
    limit: int = 100,
) -> dict[str, int]:
    """Reset stale RUNNING Pesapal verification jobs whose lease has expired.

    Never performs any financial mutation. Exhausted jobs transition to DEAD_LETTER and
    open a deduplicated VERIFICATION_FAILURE reconciliation finding under tenant RLS.
    """
    now = datetime.now(UTC)
    recovered = 0
    dead_lettered: list[tuple[UUID, UUID]] = []

    with _internal_auth_system_tx(session_factory) as session:
        stale_jobs = session.scalars(
            select(PaymentVerificationJob)
            .where(
                PaymentVerificationJob.provider_code == "PESAPAL",
                PaymentVerificationJob.status == "RUNNING",
                PaymentVerificationJob.lease_expires_at.is_not(None),
                PaymentVerificationJob.lease_expires_at <= now,
            )
            .order_by(PaymentVerificationJob.lease_expires_at.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()

        for job in stale_jobs:
            _clear_job_lease(job)
            job.attempts += 1
            if job.attempts >= job.max_attempts:
                job.status = "DEAD_LETTER"
                job.last_error = "Verification job lease expired after max attempts."
                dead_lettered.append((job.tenant_id, job.payment_intent_id))
            else:
                job.status = "PENDING"
                job.next_attempt_at = now
                job.last_error = "Recovered stale RUNNING verification job after lease expiry."
                recovered += 1
        session.flush()

    for tid, intent_id in dead_lettered:
        tctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))
        with tenant_scoped_transaction(session_factory, tctx) as session:
            intent = session.scalar(
                select(PaymentIntent).where(
                    PaymentIntent.tenant_id == tid,
                    PaymentIntent.id == intent_id,
                )
            )
            currency = intent.currency_code if intent is not None else "KES"
            _open_reconciliation_if_missing(
                session,
                tenant_id=tid,
                payment_intent_id=intent_id,
                currency_code=currency,
                reconciliation_type="VERIFICATION_FAILURE",
                dedup_key=f"VERIFICATION_DEAD_LETTER:{intent_id}",
                reason=(
                    "PESAPAL_VERIFICATION_DEAD_LETTER: stale RUNNING lease expired "
                    "at max attempts."
                ),
            )

    return {"recovered": recovered, "dead_lettered": len(dead_lettered)}


def _release_crashed_job_lease(
    session_factory: sessionmaker[Session],
    *,
    tenant_id: UUID,
    payment_intent_id: UUID,
    error_message: str,
    expected_worker_id: str | None = None,
) -> None:
    """Release a RUNNING job lease if an unhandled exception interrupts verification."""
    now = datetime.now(UTC)
    tctx = VerifiedTenantContext(
        tenant_id=tenant_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    with tenant_scoped_transaction(session_factory, tctx) as session:
        job = session.scalar(
            select(PaymentVerificationJob)
            .where(
                PaymentVerificationJob.tenant_id == tenant_id,
                PaymentVerificationJob.payment_intent_id == payment_intent_id,
            )
            .with_for_update()
        )
        if job is None or job.status != "RUNNING":
            return
        if expected_worker_id is not None and job.claimed_by not in (None, expected_worker_id):
            return
        _clear_job_lease(job)
        job.attempts += 1
        job.last_error = error_message[:500]
        if job.attempts >= job.max_attempts:
            job.status = "DEAD_LETTER"
            intent = session.scalar(
                select(PaymentIntent).where(
                    PaymentIntent.tenant_id == tenant_id,
                    PaymentIntent.id == payment_intent_id,
                )
            )
            _open_reconciliation_if_missing(
                session,
                tenant_id=tenant_id,
                payment_intent_id=payment_intent_id,
                currency_code=intent.currency_code if intent is not None else "KES",
                reconciliation_type="VERIFICATION_FAILURE",
                dedup_key=f"VERIFICATION_DEAD_LETTER:{payment_intent_id}",
                reason=(
                    f"PESAPAL_VERIFICATION_DEAD_LETTER: worker exception exhausted retries; "
                    f"last_error={job.last_error}"
                ),
            )
        else:
            backoff_secs = min(300, 15 * (2 ** (job.attempts - 1)))
            job.status = "PENDING"
            job.next_attempt_at = now + timedelta(seconds=backoff_secs)


def process_due_pesapal_verification_jobs(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    adapter: PesapalAdapter,
    limit: int = 50,
    worker_id: str | None = None,
    lease_seconds: int = DEFAULT_VERIFICATION_LEASE_SECONDS,
) -> dict[str, int]:
    """Atomically claim and process due Pesapal verification jobs under strict per-tenant RLS."""
    effective_worker_id = (worker_id or f"sweeper-{uuid4().hex[:8]}").strip()[:120]
    claimed = claim_due_pesapal_verification_jobs(
        session_factory,
        worker_id=effective_worker_id,
        limit=limit,
        lease_seconds=lease_seconds,
    )

    summary = {
        "discovered": len(claimed),
        "claimed": len(claimed),
        "completed": 0,
        "retried": 0,
        "failed": 0,
        "dead_lettered": 0,
    }
    for _job_id, tid, intent_id in claimed:
        try:
            outcome = verify_pesapal_payment_intent(
                session_factory,
                tenant_id=tid,
                payment_intent_id=intent_id,
                settings=settings,
                adapter=adapter,
                expected_worker_id=effective_worker_id,
            )
            if outcome.job_status == "COMPLETED":
                summary["completed"] += 1
            elif outcome.job_status == "PENDING":
                summary["retried"] += 1
            elif outcome.job_status == "DEAD_LETTER":
                summary["dead_lettered"] += 1
                summary["failed"] += 1
            else:
                summary["failed"] += 1
        except Exception as exc:
            logger.exception(
                "Unhandled error verifying pesapal intent=%s tenant=%s",
                intent_id,
                tid,
            )
            try:
                _release_crashed_job_lease(
                    session_factory,
                    tenant_id=tid,
                    payment_intent_id=intent_id,
                    error_message=f"Unhandled verification error: {exc}",
                    expected_worker_id=effective_worker_id,
                )
            except Exception:
                logger.exception(
                    "Failed to release lease for pesapal intent=%s tenant=%s",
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


# ---------------------------------------------------------------------------
# Milestone 13.3: Reconciliation workflows, gateway readiness, credential
# rotation, and operational visibility services
# ---------------------------------------------------------------------------


def _compute_pesapal_gateway_readiness(
    account: PaymentGatewayAccount,
    *,
    settings: Settings,
    creds_valid: bool = True,
    creds_error: str | None = None,
) -> PesapalGatewayReadiness:
    """Compute Pesapal gateway readiness from persisted metadata and optional credential probe."""
    meta = account.provider_config_json or {}
    ipn_id = str(meta["ipn_id"]) if meta.get("ipn_id") else None
    ipn_method = (
        str(meta["ipn_notification_type"]) if meta.get("ipn_notification_type") else None
    )
    ipn_last_error = str(meta["ipn_last_error"]) if meta.get("ipn_last_error") else None
    prod_approved = bool(settings.pesapal_production_saas_approval_granted)

    clean_base = (account.callback_base_url or "").strip()
    if not clean_base or (
        account.environment == "PRODUCTION" and not clean_base.startswith("https://")
    ):
        return PesapalGatewayReadiness(
            gateway_account_id=account.id,
            environment=account.environment,
            status="CONFIGURATION_INCOMPLETE",
            checkout_allowed=False,
            is_active=account.is_active,
            has_ipn_id=bool(ipn_id),
            ipn_id=ipn_id,
            ipn_notification_type=ipn_method,
            ipn_last_error=ipn_last_error,
            production_approval_granted=prod_approved,
            key_version=account.key_version,
            reason="Callback base URL is missing or non-HTTPS for production.",
        )

    if not creds_valid:
        return PesapalGatewayReadiness(
            gateway_account_id=account.id,
            environment=account.environment,
            status="CREDENTIALS_INVALID",
            checkout_allowed=False,
            is_active=account.is_active,
            has_ipn_id=bool(ipn_id),
            ipn_id=ipn_id,
            ipn_notification_type=ipn_method,
            ipn_last_error=ipn_last_error,
            production_approval_granted=prod_approved,
            key_version=account.key_version,
            reason=creds_error or "Pesapal merchant credentials failed validation.",
        )

    if account.environment == "PRODUCTION" and not prod_approved:
        return PesapalGatewayReadiness(
            gateway_account_id=account.id,
            environment=account.environment,
            status="PRODUCTION_PENDING_APPROVAL",
            checkout_allowed=False,
            is_active=account.is_active,
            has_ipn_id=bool(ipn_id),
            ipn_id=ipn_id,
            ipn_notification_type=ipn_method,
            ipn_last_error=ipn_last_error,
            production_approval_granted=False,
            key_version=account.key_version,
            reason=(
                "Pesapal production checkout is blocked pending Pesapal SaaS/multi-tenant "
                "production approval."
            ),
        )

    if not ipn_id:
        if ipn_last_error:
            return PesapalGatewayReadiness(
                gateway_account_id=account.id,
                environment=account.environment,
                status="IPN_REGISTRATION_FAILED",
                checkout_allowed=False,
                is_active=account.is_active,
                has_ipn_id=False,
                ipn_id=None,
                ipn_notification_type=ipn_method,
                ipn_last_error=ipn_last_error,
                production_approval_granted=prod_approved,
                key_version=account.key_version,
                reason=f"IPN registration failed: {ipn_last_error}",
            )
        return PesapalGatewayReadiness(
            gateway_account_id=account.id,
            environment=account.environment,
            status="IPN_REGISTRATION_MISSING",
            checkout_allowed=False,
            is_active=account.is_active,
            has_ipn_id=False,
            ipn_id=None,
            ipn_notification_type=ipn_method,
            ipn_last_error=None,
            production_approval_granted=prod_approved,
            key_version=account.key_version,
            reason="Pesapal IPN URL has not been registered yet.",
        )

    if not account.is_active:
        return PesapalGatewayReadiness(
            gateway_account_id=account.id,
            environment=account.environment,
            status="CONFIGURATION_INCOMPLETE",
            checkout_allowed=False,
            is_active=False,
            has_ipn_id=True,
            ipn_id=ipn_id,
            ipn_notification_type=ipn_method,
            ipn_last_error=ipn_last_error,
            production_approval_granted=prod_approved,
            key_version=account.key_version,
            reason="Gateway account is inactive.",
        )

    if account.environment == "PRODUCTION":
        if not prod_approved:
            return PesapalGatewayReadiness(
                gateway_account_id=account.id,
                environment=account.environment,
                status="PRODUCTION_PENDING_APPROVAL",
                checkout_allowed=False,
                is_active=True,
                has_ipn_id=True,
                ipn_id=ipn_id,
                ipn_notification_type=ipn_method,
                ipn_last_error=ipn_last_error,
                production_approval_granted=False,
                key_version=account.key_version,
                reason=(
                    "Production checkout is blocked until Pesapal SaaS/multi-tenant "
                    "production approval is granted."
                ),
            )
        return PesapalGatewayReadiness(
            gateway_account_id=account.id,
            environment=account.environment,
            status="PRODUCTION_READY",
            checkout_allowed=True,
            is_active=True,
            has_ipn_id=True,
            ipn_id=ipn_id,
            ipn_notification_type=ipn_method,
            ipn_last_error=ipn_last_error,
            production_approval_granted=True,
            key_version=account.key_version,
            reason="Production Pesapal gateway is configured, IPN-registered, and approved.",
        )

    return PesapalGatewayReadiness(
        gateway_account_id=account.id,
        environment=account.environment,
        status="SANDBOX_READY",
        checkout_allowed=True,
        is_active=True,
        has_ipn_id=True,
        ipn_id=ipn_id,
        ipn_notification_type=ipn_method,
        ipn_last_error=ipn_last_error,
        production_approval_granted=prod_approved,
        key_version=account.key_version,
        reason="Sandbox Pesapal gateway is configured and IPN-registered.",
    )


def evaluate_pesapal_gateway_readiness(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    settings: Settings,
    gateway_account_id: UUID,
    adapter: PesapalAdapter | None = None,
    probe_credentials: bool = False,
) -> PesapalGatewayReadiness:
    """Evaluate readiness of a tenant's Pesapal gateway without exposing secrets."""
    pesapal_cfg: PesapalCredentialsConfig | None = None
    creds_valid = True
    creds_error: str | None = None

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
        try:
            pesapal_cfg = _decrypt_pesapal_gateway_config(account, settings=settings)
            if adapter is not None and not (
                account.environment == "PRODUCTION"
                and not settings.pesapal_production_saas_approval_granted
            ):
                adapter.validate_credentials(pesapal_cfg)
        except Exception:
            creds_valid = False
            creds_error = "Stored Pesapal credentials could not be decrypted or validated."
        session.expunge(account)

    # Optional provider auth probe strictly outside any DB transaction.
    if probe_credentials and creds_valid and pesapal_cfg is not None and adapter is not None:
        try:
            adapter.get_access_token(pesapal_cfg, force_refresh=True)
        except (PesapalApiError, ValueError) as exc:
            creds_valid = False
            creds_error = f"Pesapal authentication failed: {str(exc)[:200]}"

    return _compute_pesapal_gateway_readiness(
        account,
        settings=settings,
        creds_valid=creds_valid,
        creds_error=creds_error,
    )


def rotate_pesapal_gateway_credentials(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    settings: Settings,
    adapter: PesapalAdapter,
    gateway_account_id: UUID,
    consumer_key: str,
    consumer_secret: str,
    validate_with_provider: bool = False,
    request_id: str | None = None,
) -> PaymentGatewayAccount:
    """Rotate a tenant's Pesapal credentials without exposing existing secrets.

    Preserves the gateway's callback secret so registered IPN URLs remain valid.
    Optionally probes the new credentials against Pesapal outside any DB transaction
    before persisting the new ciphertext and incremented `key_version`.
    """
    clean_key = (consumer_key or "").strip()
    clean_secret = (consumer_secret or "").strip()

    # TX1: Load gateway and preserve existing callback_secret (never returned/logged).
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
        existing_blob = json.loads(
            decrypt_secret(
                ciphertext=account.credentials_ciphertext,
                nonce=account.credentials_nonce,
                encoded_key=settings.credential_encryption_key,
                aad=aad,
            )
        )
        callback_secret = str(existing_blob["callback_secret"])
        meta = account.provider_config_json or {}
        new_cfg = PesapalCredentialsConfig(
            environment=cast(Literal["SANDBOX", "PRODUCTION"], account.environment),
            consumer_key=clean_key,
            consumer_secret=clean_secret,
            ipn_id=str(meta["ipn_id"]) if meta.get("ipn_id") else None,
            ipn_url=_build_pesapal_ipn_url(account.callback_base_url, account.id, callback_secret),
            branch=str(meta["branch"]) if meta.get("branch") else None,
        )

    try:
        adapter.validate_credentials(new_cfg)
    except (TypeError, ValueError) as exc:
        raise AuthError(str(exc), status_code=400) from exc

    # Optional external auth probe strictly outside any DB transaction.
    if validate_with_provider:
        try:
            adapter.get_access_token(new_cfg, force_refresh=True)
        except (PesapalApiError, ValueError) as exc:
            raise AuthError(
                f"New Pesapal credentials failed provider authentication: {exc}",
                status_code=400,
                code="PESAPAL_CREDENTIALS_INVALID",
            ) from exc

    # TX2: Re-encrypt with incremented key_version and write AuditLog.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        persisted = session.scalar(
            select(PaymentGatewayAccount)
            .where(
                PaymentGatewayAccount.tenant_id == tenant_ctx.tenant_id,
                PaymentGatewayAccount.id == gateway_account_id,
            )
            .with_for_update()
        )
        if persisted is None:
            raise AuthError("Pesapal gateway account not found.", status_code=404)

        next_version = persisted.key_version + 1
        new_blob = json.dumps(
            {
                "consumer_key": clean_key,
                "consumer_secret": clean_secret,
                "callback_secret": callback_secret,
            }
        )
        enc = encrypt_secret(
            new_blob,
            encoded_key=settings.credential_encryption_key,
            key_version=next_version,
            aad=_build_pesapal_gateway_aad(
                tenant_id=tenant_ctx.tenant_id,
                gateway_account_id=persisted.id,
                key_version=next_version,
            ),
        )
        persisted.credentials_ciphertext = enc.ciphertext
        persisted.credentials_nonce = enc.nonce
        persisted.key_version = next_version
        updated_meta = dict(persisted.provider_config_json or {})
        updated_meta["credentials_rotated_at"] = datetime.now(UTC).isoformat()
        persisted.provider_config_json = updated_meta
        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id if tenant_ctx.user_id != UUID(int=0) else None,
                action="payment.gateway_credentials_rotated",
                resource_type="payment_gateway_account",
                resource_id=str(persisted.id),
                request_id=request_id,
                metadata_json={
                    "provider_code": "PESAPAL",
                    "environment": persisted.environment,
                    "new_key_version": next_version,
                    "validated_with_provider": validate_with_provider,
                },
            )
        )
        session.flush()
        session.expunge(persisted)
        return persisted


def update_reconciliation_finding(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    reconciliation_id: UUID,
    new_status: Literal["INVESTIGATING", "RESOLVED", "DISMISSED", "DISPUTED"],
    resolution_notes: str | None = None,
    request_id: str | None = None,
) -> PaymentReconciliation:
    """Operator workflow to transition a reconciliation finding with full audit trail.

    Never mutates `public.payments`, never settles mismatched payments, and never
    initiates automated provider refunds.
    """
    clean_notes = (resolution_notes or "").strip() or None
    if new_status in ("RESOLVED", "DISMISSED") and (not clean_notes or len(clean_notes) < 3):
        raise AuthError(
            "resolution_notes (at least 3 characters) are required when resolving or dismissing.",
            status_code=400,
        )

    now = datetime.now(UTC)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        recon = session.scalar(
            select(PaymentReconciliation)
            .where(
                PaymentReconciliation.tenant_id == tenant_ctx.tenant_id,
                PaymentReconciliation.id == reconciliation_id,
            )
            .with_for_update()
        )
        if recon is None:
            raise AuthError("Reconciliation finding not found.", status_code=404)

        prev_status = recon.status
        allowed = _ALLOWED_RECON_TRANSITIONS.get(prev_status, set())
        if new_status not in allowed:
            raise AuthError(
                f"Cannot transition reconciliation from {prev_status} to {new_status}.",
                status_code=409,
                code="INVALID_RECONCILIATION_TRANSITION",
            )

        if new_status == "INVESTIGATING" and recon.dedup_key:
            duplicate_active = session.scalar(
                select(PaymentReconciliation.id).where(
                    PaymentReconciliation.tenant_id == tenant_ctx.tenant_id,
                    PaymentReconciliation.dedup_key == recon.dedup_key,
                    PaymentReconciliation.status.in_(("OPEN", "INVESTIGATING")),
                    PaymentReconciliation.id != recon.id,
                )
            )
            if duplicate_active is not None:
                raise AuthError(
                    "Another active reconciliation finding already exists for this dedup key.",
                    status_code=409,
                    code="RECONCILIATION_DEDUP_CONFLICT",
                )

        recon.status = new_status
        if clean_notes is not None:
            recon.resolution_notes = clean_notes[:2000]
        if new_status in ("RESOLVED", "DISMISSED"):
            recon.resolved_by_user_id = (
                tenant_ctx.user_id if tenant_ctx.user_id != UUID(int=0) else None
            )
            recon.resolved_at = now

        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id if tenant_ctx.user_id != UUID(int=0) else None,
                action="payment.reconciliation_updated",
                resource_type="payment_reconciliation",
                resource_id=str(recon.id),
                request_id=request_id,
                metadata_json={
                    "previous_status": prev_status,
                    "new_status": new_status,
                    "reconciliation_type": recon.reconciliation_type,
                    "payment_id": str(recon.payment_id) if recon.payment_id else None,
                    "payment_intent_id": (
                        str(recon.payment_intent_id) if recon.payment_intent_id else None
                    ),
                    "resolution_notes": recon.resolution_notes,
                },
            )
        )
        session.flush()
        session.expunge(recon)
        return recon


def list_reconciliations_filtered(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    status_filter: str | None = None,
    reconciliation_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[PaymentReconciliation]:
    """List tenant reconciliation findings with optional status/type filtering and pagination."""
    safe_limit = max(1, min(200, limit))
    safe_offset = max(0, offset)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        stmt = select(PaymentReconciliation).where(
            PaymentReconciliation.tenant_id == tenant_ctx.tenant_id
        )
        if status_filter:
            stmt = stmt.where(PaymentReconciliation.status == status_filter.strip().upper())
        if reconciliation_type:
            stmt = stmt.where(
                PaymentReconciliation.reconciliation_type == reconciliation_type.strip().upper()
            )
        rows = session.scalars(
            stmt.order_by(PaymentReconciliation.created_at.desc())
            .limit(safe_limit)
            .offset(safe_offset)
        ).all()
        for row in rows:
            session.expunge(row)
        return list(rows)


def list_pesapal_verification_jobs(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    status_filter: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[PaymentVerificationJob]:
    """List tenant Pesapal verification jobs with pagination (redacted operational view)."""
    safe_limit = max(1, min(200, limit))
    safe_offset = max(0, offset)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        stmt = select(PaymentVerificationJob).where(
            PaymentVerificationJob.tenant_id == tenant_ctx.tenant_id,
            PaymentVerificationJob.provider_code == "PESAPAL",
        )
        if status_filter:
            stmt = stmt.where(PaymentVerificationJob.status == status_filter.strip().upper())
        rows = session.scalars(
            stmt.order_by(PaymentVerificationJob.updated_at.desc())
            .limit(safe_limit)
            .offset(safe_offset)
        ).all()
        for row in rows:
            session.expunge(row)
        return list(rows)


def list_pesapal_provider_reversals(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    limit: int = 50,
    offset: int = 0,
) -> list[PaymentRefund]:
    """List tenant append-only Pesapal PROVIDER_REVERSAL events with pagination."""
    safe_limit = max(1, min(200, limit))
    safe_offset = max(0, offset)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        rows = session.scalars(
            select(PaymentRefund)
            .join(
                Payment,
                (PaymentRefund.tenant_id == Payment.tenant_id)
                & (PaymentRefund.payment_id == Payment.id),
            )
            .where(
                PaymentRefund.tenant_id == tenant_ctx.tenant_id,
                PaymentRefund.refund_type == "PROVIDER_REVERSAL",
                Payment.provider_code == "PESAPAL",
            )
            .order_by(PaymentRefund.created_at.desc())
            .limit(safe_limit)
            .offset(safe_offset)
        ).all()
        for row in rows:
            session.expunge(row)
        return list(rows)


def get_pesapal_operations_summary(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    settings: Settings,
) -> dict[str, Any]:
    """Return a tenant-scoped, redacted operational summary for Pesapal gateways & jobs."""
    now = datetime.now(UTC)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        gateways = session.scalars(
            select(PaymentGatewayAccount)
            .where(
                PaymentGatewayAccount.tenant_id == tenant_ctx.tenant_id,
                PaymentGatewayAccount.provider_code == "PESAPAL",
            )
            .order_by(PaymentGatewayAccount.created_at.desc())
        ).all()
        gateway_readiness = [
            _compute_pesapal_gateway_readiness(gw, settings=settings) for gw in gateways
        ]

        job_counts: dict[str, int] = {
            "PENDING": 0,
            "RUNNING": 0,
            "COMPLETED": 0,
            "FAILED": 0,
            "DEAD_LETTER": 0,
        }
        for job_status, count_val in session.execute(
            select(PaymentVerificationJob.status, func.count(PaymentVerificationJob.id))
            .where(
                PaymentVerificationJob.tenant_id == tenant_ctx.tenant_id,
                PaymentVerificationJob.provider_code == "PESAPAL",
            )
            .group_by(PaymentVerificationJob.status)
        ).all():
            job_counts[str(job_status)] = int(count_val)

        stale_running_count = int(
            session.scalar(
                select(func.count(PaymentVerificationJob.id)).where(
                    PaymentVerificationJob.tenant_id == tenant_ctx.tenant_id,
                    PaymentVerificationJob.provider_code == "PESAPAL",
                    PaymentVerificationJob.status == "RUNNING",
                    PaymentVerificationJob.lease_expires_at.is_not(None),
                    PaymentVerificationJob.lease_expires_at <= now,
                )
            )
            or 0
        )

        last_completed_at = session.scalar(
            select(func.max(PaymentVerificationJob.completed_at)).where(
                PaymentVerificationJob.tenant_id == tenant_ctx.tenant_id,
                PaymentVerificationJob.provider_code == "PESAPAL",
                PaymentVerificationJob.status == "COMPLETED",
            )
        )

        recon_counts: dict[str, int] = {
            "OPEN": 0,
            "INVESTIGATING": 0,
            "RESOLVED": 0,
            "DISMISSED": 0,
            "DISPUTED": 0,
        }
        for r_status, count_val in session.execute(
            select(PaymentReconciliation.status, func.count(PaymentReconciliation.id))
            .where(PaymentReconciliation.tenant_id == tenant_ctx.tenant_id)
            .group_by(PaymentReconciliation.status)
        ).all():
            recon_counts[str(r_status)] = int(count_val)

        provider_reversals_count = int(
            session.scalar(
                select(func.count(PaymentRefund.id))
                .join(
                    Payment,
                    (PaymentRefund.tenant_id == Payment.tenant_id)
                    & (PaymentRefund.payment_id == Payment.id),
                )
                .where(
                    PaymentRefund.tenant_id == tenant_ctx.tenant_id,
                    PaymentRefund.refund_type == "PROVIDER_REVERSAL",
                    Payment.provider_code == "PESAPAL",
                )
            )
            or 0
        )
        last_reversal_at = session.scalar(
            select(func.max(PaymentRefund.created_at))
            .join(
                Payment,
                (PaymentRefund.tenant_id == Payment.tenant_id)
                & (PaymentRefund.payment_id == Payment.id),
            )
            .where(
                PaymentRefund.tenant_id == tenant_ctx.tenant_id,
                PaymentRefund.refund_type == "PROVIDER_REVERSAL",
                Payment.provider_code == "PESAPAL",
            )
        )

        return {
            "gateways": gateway_readiness,
            "verification_jobs": {
                **job_counts,
                "stale_running": stale_running_count,
                "last_completed_at": last_completed_at,
            },
            "reconciliations": recon_counts,
            "provider_reversals_count": provider_reversals_count,
            "last_reversal_at": last_reversal_at,
            "production_approval_granted": bool(
                settings.pesapal_production_saas_approval_granted
            ),
            "verification_schedule_enabled": bool(
                settings.celery_beat_enabled
                and settings.celery_schedule_m13_pesapal_verification_enabled
            ),
        }


# ---------------------------------------------------------------------------
# Milestone 13.4: Public Captive Portal Pesapal Hosted Checkout
# ---------------------------------------------------------------------------

_SIMPLE_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _has_ascii_control_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _validate_trusted_return_url(
    raw_url: str,
    *,
    settings: Settings,
    require_https: bool,
    field_name: str,
    expected_path_prefix: str | None = None,
) -> str:
    """Validate that a Pesapal browser return URL belongs to a server-trusted origin.

    Rejects unsafe schemes, embedded credentials, malformed/encoded traversal paths,
    non-HTTPS in production, and any origin not present in
    `settings.trusted_pesapal_return_origins`.
    """
    clean = (raw_url or "").strip()
    if not clean or _has_ascii_control_chars(clean):
        raise AuthError(
            f"{field_name} must be a valid HTTP(S) URL.",
            status_code=400,
            code="INVALID_RETURN_URL",
        )
    parsed = urlparse(clean)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise AuthError(
            f"{field_name} must be a valid HTTP(S) URL.",
            status_code=400,
            code="INVALID_RETURN_URL",
        )
    if "@" in parsed.netloc or parsed.username or parsed.password:
        raise AuthError(
            f"{field_name} must not contain embedded credentials.",
            status_code=400,
            code="INVALID_RETURN_URL",
        )
    decoded_path = unquote(parsed.path)
    if (
        "\\" in parsed.path
        or "\\" in decoded_path
        or ".." in parsed.path.split("/")
        or ".." in decoded_path.split("/")
    ):
        raise AuthError(
            f"{field_name} contains a malformed path.",
            status_code=400,
            code="INVALID_RETURN_URL",
        )
    if require_https and parsed.scheme != "https":
        raise AuthError(
            f"{field_name} must use HTTPS in production.",
            status_code=400,
            code="INVALID_RETURN_URL",
        )
    origin = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
    if origin not in settings.trusted_pesapal_return_origins:
        raise AuthError(
            f"{field_name} origin is not in the server-approved return origin allowlist.",
            status_code=400,
            code="UNTRUSTED_RETURN_ORIGIN",
        )
    if expected_path_prefix is not None and parsed.path != expected_path_prefix:
        raise AuthError(
            f"{field_name} path does not match the expected portal path.",
            status_code=400,
            code="INVALID_RETURN_PATH",
        )
    return clean


def _validate_hotspot_login_handoff_url(
    raw_url: str | None,
    *,
    settings: Settings,
    allow_loopback: bool,
) -> str | None:
    """Validate optional MikroTik `link-login-only` handoff URL.

    Permits private/CGNAT/link-local router IPs, configured `portal_allowed_hotspot_hosts`
    (parity with frontend `NEXT_PUBLIC_ALLOWED_HOTSPOT_HOSTS`), or loopback in dev/test.
    """
    if not raw_url or not raw_url.strip():
        return None
    clean = raw_url.strip()
    if _has_ascii_control_chars(clean):
        raise AuthError(
            "Invalid hotspot login handoff URL.",
            status_code=400,
            code="INVALID_HOTSPOT_LOGIN_URL",
        )
    parsed = urlparse(clean)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise AuthError(
            "Hotspot login handoff URL must use HTTP or HTTPS.",
            status_code=400,
            code="INVALID_HOTSPOT_LOGIN_URL",
        )
    if "@" in parsed.netloc or parsed.username or parsed.password:
        raise AuthError(
            "Hotspot login handoff URL must not contain embedded credentials.",
            status_code=400,
            code="INVALID_HOTSPOT_LOGIN_URL",
        )
    host = parsed.hostname.lower()
    if host in settings.portal_allowed_hotspot_host_list:
        return clean
    if allow_loopback and host in ("localhost", "127.0.0.1"):
        return clean
    try:
        ip = ipaddress.ip_address(host)
    except ValueError as exc:
        raise AuthError(
            "Hotspot login handoff URL must target a private local router IP or approved host.",
            status_code=400,
            code="INVALID_HOTSPOT_LOGIN_URL",
        ) from exc
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_reserved:
        raise AuthError(
            "Hotspot login handoff URL must target a private local router IP or approved host.",
            status_code=400,
            code="INVALID_HOTSPOT_LOGIN_URL",
        )
    is_cgnat = isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.IPv4Network(
        "100.64.0.0/10"
    )
    if not (ip.is_private or ip.is_link_local or is_cgnat):
        raise AuthError(
            "Hotspot login handoff URL must target a private local router IP or approved host.",
            status_code=400,
            code="INVALID_HOTSPOT_LOGIN_URL",
        )
    return clean


def _validate_hotspot_dst_url(raw_url: str | None) -> str | None:
    """Validate optional post-login redirect (`dst`) URL: HTTP(S), no embedded credentials."""
    if not raw_url or not raw_url.strip():
        return None
    clean = raw_url.strip()
    if _has_ascii_control_chars(clean):
        raise AuthError(
            "Invalid post-login destination URL.",
            status_code=400,
            code="INVALID_DST_URL",
        )
    parsed = urlparse(clean)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise AuthError(
            "Post-login destination URL must use HTTP or HTTPS.",
            status_code=400,
            code="INVALID_DST_URL",
        )
    if "@" in parsed.netloc or parsed.username or parsed.password:
        raise AuthError(
            "Post-login destination URL must not contain embedded credentials.",
            status_code=400,
            code="INVALID_DST_URL",
        )
    return clean


def _build_trusted_portal_return_url(
    *,
    settings: Settings,
    tenant_slug: str,
    require_https: bool,
    cancelled: bool,
    link_login_only: str | None,
    mac_address: str | None,
    dst_url: str | None,
) -> str:
    """Construct Pesapal captive-portal return/cancellation URLs strictly server-side.

    Origin comes exclusively from `settings.portal_public_base_url`. Never includes status
    tokens, claim tokens, gateway credentials, or callback secrets.
    """
    base_raw = (settings.portal_public_base_url or "").strip().rstrip("/")
    parsed_base = urlparse(base_raw)
    if (
        parsed_base.scheme not in ("http", "https")
        or not parsed_base.netloc
        or "@" in parsed_base.netloc
        or parsed_base.username
        or parsed_base.password
        or parsed_base.path not in ("", "/")
        or parsed_base.query
        or parsed_base.fragment
    ):
        raise AuthError(
            "Server portal_public_base_url configuration is invalid.",
            status_code=500,
            code="INVALID_PORTAL_ORIGIN_CONFIG",
        )
    if require_https and parsed_base.scheme != "https":
        raise AuthError(
            "Production Pesapal checkout requires an HTTPS portal_public_base_url.",
            status_code=400,
            code="INVALID_RETURN_URL",
        )

    expected_path = f"/p/{quote(tenant_slug, safe='')}"
    params: list[tuple[str, str]] = [
        ("pesapal_cancelled" if cancelled else "pesapal_return", "1")
    ]
    if link_login_only:
        params.append(("link-login-only", link_login_only))
    if mac_address:
        params.append(("mac", mac_address))
    if dst_url:
        params.append(("dst", dst_url))

    origin = f"{parsed_base.scheme.lower()}://{parsed_base.netloc.lower()}"
    built = f"{origin}{expected_path}?{urlencode(params)}"
    return _validate_trusted_return_url(
        built,
        settings=settings,
        require_https=require_https,
        field_name="cancellation_url" if cancelled else "callback_url",
        expected_path_prefix=expected_path,
    )


@dataclass(frozen=True, slots=True)
class PortalPesapalCheckoutResult:
    intent: PaymentIntent
    package_name: str
    redirect_url: str | None
    accepted: bool
    ambiguous: bool = False
    error_message: str | None = None
    status_token: str | None = None
    claim_token: str | None = None


def initiate_portal_pesapal_checkout(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    adapter: PesapalAdapter,
    tenant_slug: str,
    idempotency_key: str,
    internet_package_id: UUID,
    payer_phone_e164: str | None = None,
    payer_email: str | None = None,
    mac_address: str | None = None,
    link_login_only: str | None = None,
    dst_url: str | None = None,
    request_id: str | None = None,
    client_ip: str | None = None,
) -> PortalPesapalCheckoutResult:
    """Initiate a public captive-portal Pesapal hosted checkout under strict tenant RLS.

    Security invariants:
      - Resolves tenant strictly from `tenant_slug` server-side (never trusts client tenant ID).
      - Resolves package price and currency strictly server-side from ACTIVE `InternetPackage`.
      - Requires gateway readiness (`SANDBOX_READY` or `PRODUCTION_READY`) and enforces the
        `pesapal_production_saas_approval_granted` production gate.
      - Creates two distinct opaque bearer tokens (`status_token`, `claim_token`) in
        `PortalCredentialClaim` (returned ONLY on initial creation; omitted on replays).
      - Never executes external Pesapal HTTP calls while holding an open DB transaction.
      - Never activates subscriptions or issues RADIUS credentials on checkout acceptance.
    """
    from app.modules.vouchers.service import _resolve_active_public_tenant

    clean_idem = (idempotency_key or "").strip()
    if not clean_idem or len(clean_idem) > 128:
        raise AuthError("A valid Idempotency-Key header is required.", status_code=400)

    clean_phone = (
        payer_phone_e164.strip() if payer_phone_e164 and payer_phone_e164.strip() else None
    )
    clean_email = payer_email.strip().lower() if payer_email and payer_email.strip() else None
    if not clean_phone and not clean_email:
        raise AuthError(
            "Pesapal checkout requires a valid phone number or email address.",
            status_code=400,
            code="BILLING_CONTACT_REQUIRED",
        )
    if clean_email and not _SIMPLE_EMAIL_RE.match(clean_email):
        raise AuthError(
            "Enter a valid email address.",
            status_code=400,
            code="INVALID_BILLING_EMAIL",
        )

    clean_mac = mac_address.strip().upper() if mac_address and mac_address.strip() else None

    # Resolve active public tenant strictly from trusted server-side tenant_slug.
    with _internal_auth_system_tx(session_factory) as session:
        tenant = _resolve_active_public_tenant(session, tenant_slug)
        portal_ctx = PublicPortalTenantContext(tenant_id=tenant.id, tenant_slug=tenant.slug)

    now = datetime.now(UTC)

    # TX1: Validate package, gateway readiness, idempotency, and persist INITIATING intent + claim.
    with public_portal_tenant_transaction(session_factory, portal_ctx) as session:
        pkg = session.scalar(
            select(InternetPackage).where(
                InternetPackage.tenant_id == portal_ctx.tenant_id,
                InternetPackage.id == internet_package_id,
                InternetPackage.status == "ACTIVE",
            )
        )
        if pkg is None:
            raise AuthError(
                "Selected internet package is unavailable.",
                status_code=404,
                code="PACKAGE_NOT_AVAILABLE",
            )
        quantized_amount = Decimal(pkg.price).quantize(Decimal("0.01"))
        if quantized_amount <= 0:
            raise AuthError(
                "Selected package does not support paid checkout.",
                status_code=400,
                code="INVALID_PACKAGE_PRICE",
            )
        clean_curr = (pkg.currency_code or "KES").strip().upper()
        if len(clean_curr) != 3:
            raise AuthError(
                "Package currency configuration is invalid.",
                status_code=400,
                code="INVALID_PACKAGE_CURRENCY",
            )
        pkg_name = pkg.name

        # Resolve tenant's Pesapal gateway account (strictly tenant-scoped under RLS).
        gateways = session.scalars(
            select(PaymentGatewayAccount)
            .where(
                PaymentGatewayAccount.tenant_id == portal_ctx.tenant_id,
                PaymentGatewayAccount.provider_code == "PESAPAL",
            )
            .order_by(
                PaymentGatewayAccount.is_active.desc(),
                PaymentGatewayAccount.created_at.desc(),
            )
        ).all()
        if not gateways:
            raise AuthError(
                "Pesapal payment is not enabled for this Wi-Fi hotspot.",
                status_code=400,
                code="PESAPAL_GATEWAY_NOT_READY",
            )

        # Prefer a ready gateway; otherwise report the specific blocking readiness state.
        chosen_gateway: PaymentGatewayAccount | None = None
        chosen_readiness: PesapalGatewayReadiness | None = None
        for gw in gateways:
            readiness = _compute_pesapal_gateway_readiness(gw, settings=settings)
            if readiness.checkout_allowed:
                chosen_gateway = gw
                chosen_readiness = readiness
                break
            if chosen_gateway is None:
                chosen_gateway = gw
                chosen_readiness = readiness

        assert chosen_gateway is not None and chosen_readiness is not None
        if chosen_readiness.status == "PRODUCTION_PENDING_APPROVAL":
            raise AuthError(
                "Pesapal production checkout is blocked pending Pesapal SaaS/multi-tenant "
                "production approval.",
                status_code=403,
                code="PESAPAL_PRODUCTION_APPROVAL_REQUIRED",
            )
        if not chosen_readiness.checkout_allowed:
            raise AuthError(
                f"Pesapal gateway is not ready for checkout ({chosen_readiness.status}).",
                status_code=400,
                code="PESAPAL_GATEWAY_NOT_READY",
            )

        require_https = chosen_gateway.environment == "PRODUCTION"
        allow_loopback = settings.app_env.lower() in ("development", "test")
        safe_login_handoff = _validate_hotspot_login_handoff_url(
            link_login_only, settings=settings, allow_loopback=allow_loopback
        )
        safe_dst_handoff = _validate_hotspot_dst_url(dst_url)
        clean_cb = _build_trusted_portal_return_url(
            settings=settings,
            tenant_slug=portal_ctx.tenant_slug,
            require_https=require_https,
            cancelled=False,
            link_login_only=safe_login_handoff,
            mac_address=clean_mac,
            dst_url=safe_dst_handoff,
        )
        clean_cancel = _build_trusted_portal_return_url(
            settings=settings,
            tenant_slug=portal_ctx.tenant_slug,
            require_https=require_https,
            cancelled=True,
            link_login_only=safe_login_handoff,
            mac_address=clean_mac,
            dst_url=safe_dst_handoff,
        )

        fingerprint = hashlib.sha256(
            (
                f"PORTAL_PESAPAL|{portal_ctx.tenant_id}|{chosen_gateway.id}|{pkg.id}|"
                f"{quantized_amount}|{clean_curr}|{clean_phone or ''}|{clean_email or ''}|"
                f"{clean_mac or ''}"
            ).encode()
        ).hexdigest()

        # Serialize concurrent duplicate submissions for the same (tenant_id, idempotency_key).
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": f"portal_pesapal:{portal_ctx.tenant_id}:{clean_idem}"},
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
                raise AuthError(
                    "Idempotency-Key was already used with different checkout parameters.",
                    status_code=409,
                    code="IDEMPOTENCY_CONFLICT",
                )
            existing_pkg_name = pkg_name
            if existing.package_snapshot_id is not None:
                snap = session.get(PackageSnapshot, existing.package_snapshot_id)
                if snap is not None:
                    existing_pkg_name = snap.package_name
            session.expunge(existing)
            return PortalPesapalCheckoutResult(
                intent=existing,
                package_name=existing_pkg_name,
                redirect_url=None,
                accepted=existing.status in ("PENDING_CONFIRMATION", "CONFIRMED"),
                ambiguous=existing.status == "RECONCILIATION_REQUIRED",
                status_token=None,
                claim_token=None,
            )

        pesapal_cfg = _decrypt_pesapal_gateway_config(chosen_gateway, settings=settings)
        if not pesapal_cfg.ipn_id:
            raise AuthError(
                "Pesapal gateway has no registered ipn_id.",
                status_code=400,
                code="PESAPAL_GATEWAY_NOT_READY",
            )

        # Isolated GUEST customer per captive-portal purchase.
        guest_label = (
            clean_phone[-4:] if clean_phone else (clean_email[:24] if clean_email else "Guest")
        )
        guest = Customer(
            tenant_id=portal_ctx.tenant_id,
            full_name=f"Portal Guest {guest_label}",
            primary_phone_e164=clean_phone,
            email=clean_email,
            customer_type="GUEST",
            status="ACTIVE",
            notes=(
                f"Captive portal Pesapal purchase ({clean_mac})"
                if clean_mac
                else "Captive portal Pesapal guest"
            ),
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

        internal_ref = f"WFPP-{uuid4().hex[:16].upper()}"
        intent_expires_at = now + timedelta(minutes=INTENT_EXPIRY_MINUTES)
        intent = PaymentIntent(
            tenant_id=portal_ctx.tenant_id,
            gateway_account_id=chosen_gateway.id,
            customer_id=guest.id,
            package_snapshot_id=snapshot.id,
            idempotency_key=clean_idem,
            request_fingerprint=fingerprint,
            internal_reference=internal_ref,
            expected_amount=quantized_amount,
            currency_code=clean_curr,
            payer_phone_e164=clean_phone,
            payer_email=clean_email,
            provider_code="PESAPAL",
            status="INITIATING",
            expires_at=intent_expires_at,
        )
        session.add(intent)
        session.flush()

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
        description = f"Wi-Fi {pkg_name}"[:100]

    # Step 2: External Pesapal SubmitOrderRequest strictly OUTSIDE any open DB transaction.
    checkout_req = CheckoutInitiationRequest(
        amount=quantized_amount,
        currency_code=clean_curr,
        internal_reference=internal_ref,
        description=description,
        payer_phone_e164=clean_phone,
        payer_email=clean_email,
        callback_url=clean_cb,
        cancellation_url=clean_cancel,
    )
    try:
        init_res = adapter.initiate_checkout(pesapal_cfg, checkout_req)
    except Exception as exc:
        init_res = CheckoutInitiationResult(
            accepted=False,
            checkout_mode="HOSTED_REDIRECT",
            ambiguous=True,
            error_message=f"Ambiguous Pesapal checkout initiation error: {type(exc).__name__}",
        )

    # Step 3 (TX2): Persist Pesapal tracking ID and status under tenant RLS.
    with public_portal_tenant_transaction(session_factory, portal_ctx) as session:
        locked_intent = session.scalar(
            select(PaymentIntent)
            .where(
                PaymentIntent.tenant_id == portal_ctx.tenant_id,
                PaymentIntent.id == intent_id,
            )
            .with_for_update()
        )
        if locked_intent is None:
            raise AuthError("Payment intent disappeared during initiation.", status_code=500)

        if init_res.accepted and init_res.provider_checkout_id and init_res.redirect_url:
            locked_intent.provider_checkout_request_id = init_res.provider_checkout_id
            locked_intent.provider_merchant_request_id = (
                init_res.provider_merchant_ref or internal_ref
            )
            locked_intent.status = "PENDING_CONFIRMATION"
            locked_intent.failure_reason = None
        elif init_res.ambiguous or (
            init_res.accepted
            and (not init_res.redirect_url or not init_res.provider_checkout_id)
        ):
            locked_intent.status = "RECONCILIATION_REQUIRED"
            locked_intent.failure_reason = (
                init_res.error_message or "Ambiguous Pesapal checkout response"
            )[:500]
            _open_reconciliation_if_missing(
                session,
                tenant_id=portal_ctx.tenant_id,
                payment_intent_id=locked_intent.id,
                currency_code=locked_intent.currency_code,
                reconciliation_type="VERIFICATION_FAILURE",
                dedup_key=f"PORTAL_PESAPAL_AMBIGUOUS_INIT:{locked_intent.id}",
                reason=f"PESAPAL_PORTAL_AMBIGUOUS_INIT: {locked_intent.failure_reason}",
                request_id=request_id,
            )
        else:
            locked_intent.status = "FAILED"
            locked_intent.failure_reason = (
                init_res.error_message or "Pesapal checkout rejected"
            )[:500]

        is_accepted = locked_intent.status == "PENDING_CONFIRMATION"
        session.add(
            AuditLog(
                tenant_id=portal_ctx.tenant_id,
                actor_user_id=None,
                action="portal.pesapal_checkout_initiated",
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
                    "order_tracking_id": locked_intent.provider_checkout_request_id,
                    "ambiguous": locked_intent.status == "RECONCILIATION_REQUIRED",
                },
            )
        )
        session.flush()
        session.expunge(locked_intent)
        return PortalPesapalCheckoutResult(
            intent=locked_intent,
            package_name=pkg_name,
            redirect_url=init_res.redirect_url if is_accepted else None,
            accepted=is_accepted,
            ambiguous=locked_intent.status == "RECONCILIATION_REQUIRED",
            error_message=init_res.error_message,
            status_token=raw_status_token,
            claim_token=raw_claim_token,
        )
