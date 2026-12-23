from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


def _default_shortcode_type(context: Any) -> str | None:
    provider = context.get_current_parameters().get("provider_code", "MPESA_DARAJA")
    return "PAYBILL" if provider == "MPESA_DARAJA" else None


class PaymentGatewayAccount(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tenant-owned payment provider configuration with AES-256-GCM encrypted credentials."""

    __tablename__ = "payment_gateway_accounts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_payment_gateway_accounts_tenant_id_id"),
        CheckConstraint(
            "provider_code IN ('MPESA_DARAJA', 'PESAPAL')",
            name="pgw_provider_valid",
        ),
        CheckConstraint("environment IN ('SANDBOX', 'PRODUCTION')", name="pgw_env_valid"),
        CheckConstraint(
            "shortcode_type IS NULL OR shortcode_type IN ('PAYBILL', 'TILL')",
            name="pgw_shortcode_type_valid",
        ),
        CheckConstraint(
            "provider_code != 'MPESA_DARAJA' OR "
            "(shortcode IS NOT NULL AND length(trim(shortcode)) > 0 "
            "AND shortcode_type IS NOT NULL)",
            name="pgw_daraja_shortcode_required",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    provider_code: Mapped[str] = mapped_column(String(32), nullable=False, default="MPESA_DARAJA")
    environment: Mapped[str] = mapped_column(String(20), nullable=False, default="SANDBOX")
    shortcode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    shortcode_type: Mapped[str | None] = mapped_column(
        String(16), nullable=True, default=_default_shortcode_type
    )
    callback_base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    # Non-secret provider metadata (e.g. Pesapal registered ipn_id, ipn_url, branch).
    provider_config_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # SHA-256 hash of callback authentication secret (never stored plaintext).
    callback_secret_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # AES-256-GCM encrypted JSON blob containing provider-specific secrets.
    credentials_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    credentials_nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    key_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class PaymentIntent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Pre-initiation payment intent; STK acceptance transitions to PENDING_CONFIRMATION only."""

    __tablename__ = "payment_intents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_payment_intents_tenant_id_id"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_payment_intents_tenant_idem"),
        UniqueConstraint("internal_reference", name="uq_payment_intents_internal_ref"),
        Index(
            "uq_payment_intents_checkout_req",
            "provider_checkout_request_id",
            unique=True,
            postgresql_where=text("provider_checkout_request_id IS NOT NULL"),
        ),
        ForeignKeyConstraint(
            ["tenant_id", "gateway_account_id"],
            ["payment_gateway_accounts.tenant_id", "payment_gateway_accounts.id"],
            ondelete="RESTRICT",
            name="fk_payment_intents_tenant_gateway",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            ondelete="SET NULL",
            name="fk_payment_intents_tenant_customer",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "package_snapshot_id"],
            ["package_snapshots.tenant_id", "package_snapshots.id"],
            ondelete="RESTRICT",
            name="fk_payment_intents_tenant_snapshot",
        ),
        CheckConstraint("expected_amount > 0", name="pi_expected_amount_positive"),
        CheckConstraint(
            "provider_code IN ('MPESA_DARAJA', 'PESAPAL')",
            name="pi_provider_valid",
        ),
        CheckConstraint(
            "(provider_code = 'MPESA_DARAJA' "
            "AND payer_phone_e164 IS NOT NULL AND length(trim(payer_phone_e164)) > 0) "
            "OR "
            "(provider_code = 'PESAPAL' AND ("
            "(payer_phone_e164 IS NOT NULL AND length(trim(payer_phone_e164)) > 0) "
            "OR (payer_email IS NOT NULL AND length(trim(payer_email)) > 0)"
            "))",
            name="pi_payer_contact_valid",
        ),
        CheckConstraint(
            "status IN ('CREATED', 'INITIATING', 'PENDING_CONFIRMATION', 'CONFIRMED', "
            "'FAILED', 'EXPIRED', 'RECONCILIATION_REQUIRED')",
            name="pi_status_valid",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    gateway_account_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    customer_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    package_snapshot_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    internal_reference: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    expected_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="KES")
    payer_phone_e164: Mapped[str | None] = mapped_column(String(20), nullable=True)
    payer_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    provider_code: Mapped[str] = mapped_column(String(32), nullable=False, default="MPESA_DARAJA")
    provider_checkout_request_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )
    provider_merchant_request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="CREATED", index=True)
    failure_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PaymentCallback(UUIDPrimaryKeyMixin, Base):
    """Persisted, sanitized provider callback evidence with idempotency key."""

    __tablename__ = "payment_callbacks"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "provider_code",
            "provider_event_key",
            name="uq_payment_callbacks_event_key",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "gateway_account_id"],
            ["payment_gateway_accounts.tenant_id", "payment_gateway_accounts.id"],
            ondelete="RESTRICT",
            name="fk_payment_callbacks_tenant_gateway",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "payment_intent_id"],
            ["payment_intents.tenant_id", "payment_intents.id"],
            ondelete="SET NULL",
            name="fk_payment_callbacks_tenant_intent",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    gateway_account_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    payment_intent_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    provider_code: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_event_key: Mapped[str] = mapped_column(String(200), nullable=False)
    checkout_request_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    provider_transaction_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    result_code: Mapped[int] = mapped_column(Integer, nullable=False)
    result_desc: Mapped[str | None] = mapped_column(String(500), nullable=True)
    sanitized_payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Payment(UUIDPrimaryKeyMixin, Base):
    """Immutable financial payment ledger (append-only RLS: NO UPDATE policy for anyone)."""

    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_payments_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "provider_code",
            "provider_transaction_ref",
            name="uq_payments_tenant_provider_ref",
        ),
        Index(
            "uq_payments_tenant_intent_id",
            "tenant_id",
            "payment_intent_id",
            unique=True,
            postgresql_where=text("payment_intent_id IS NOT NULL"),
        ),
        ForeignKeyConstraint(
            ["tenant_id", "payment_intent_id"],
            ["payment_intents.tenant_id", "payment_intents.id"],
            ondelete="RESTRICT",
            name="fk_payments_tenant_intent",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "gateway_account_id"],
            ["payment_gateway_accounts.tenant_id", "payment_gateway_accounts.id"],
            ondelete="RESTRICT",
            name="fk_payments_tenant_gateway",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            ondelete="SET NULL",
            name="fk_payments_tenant_customer",
        ),
        CheckConstraint("amount > 0", name="payment_amount_positive"),
        CheckConstraint(
            "settlement_status IN ('CONFIRMED', 'UNDERPAID', 'OVERPAID')",
            name="payment_settlement_status_valid",
        ),
        CheckConstraint(
            "receipt_verification_status IN "
            "('UNVERIFIED_CALLBACK_METADATA', 'PROVIDER_VERIFIED', 'NOT_PROVIDED')",
            name="payment_receipt_verif_status_valid",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    payment_intent_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    gateway_account_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    customer_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    provider_code: Mapped[str] = mapped_column(String(32), nullable=False)
    # Primary independently verified external transaction identity (e.g., CheckoutRequestID).
    provider_transaction_ref: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    # Callback-supplied MpesaReceiptNumber preserved separately until independently verified.
    callback_receipt_number: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )
    receipt_verification_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="UNVERIFIED_CALLBACK_METADATA"
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="KES")
    payer_phone_e164: Mapped[str | None] = mapped_column(String(20), nullable=True)
    settlement_status: Mapped[str] = mapped_column(String(20), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class PaymentAllocation(UUIDPrimaryKeyMixin, Base):
    """Immutable allocation linking a confirmed payment to purchase or customer credit."""

    __tablename__ = "payment_allocations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_payment_allocations_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["payments.tenant_id", "payments.id"],
            ondelete="RESTRICT",
            name="fk_payment_allocations_tenant_payment",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            ondelete="SET NULL",
            name="fk_payment_allocations_tenant_customer",
        ),
        CheckConstraint("amount > 0", name="alloc_amount_positive"),
        CheckConstraint(
            "allocation_type IN ('PACKAGE_PURCHASE', 'OVERPAYMENT_CREDIT', 'REFUND_OFFSET')",
            name="alloc_type_valid",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    payment_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    customer_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True, index=True
    )
    allocation_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="KES")
    target_resource_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_resource_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Receipt(UUIDPrimaryKeyMixin, Base):
    """Immutable payment receipt (append-only RLS: NO UPDATE policy for anyone)."""

    __tablename__ = "receipts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "receipt_number", name="uq_receipts_tenant_number"),
        UniqueConstraint("payment_id", name="uq_receipts_payment_id"),
        ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["payments.tenant_id", "payments.id"],
            ondelete="RESTRICT",
            name="fk_receipts_tenant_payment",
        ),
        CheckConstraint("amount > 0", name="receipt_amount_positive"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    payment_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    receipt_number: Mapped[str] = mapped_column(String(64), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="KES")
    issued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )


class PaymentReconciliation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tracks excess-credit, shortfall, late-callback, status-query, and manual reconciliations."""

    __tablename__ = "payment_reconciliations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "payment_intent_id"],
            ["payment_intents.tenant_id", "payment_intents.id"],
            ondelete="SET NULL",
            name="fk_payment_reconciliations_tenant_intent",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["payments.tenant_id", "payments.id"],
            ondelete="SET NULL",
            name="fk_payment_reconciliations_tenant_payment",
        ),
        CheckConstraint(
            "reconciliation_type IN ('STATUS_QUERY', 'MANUAL_MATCH', 'OVERPAYMENT_EXCESS', "
            "'UNDERPAYMENT_SHORTFALL', 'LATE_CALLBACK', 'PROVIDER_REVERSAL', "
            "'VERIFICATION_FAILURE')",
            name="recon_type_valid",
        ),
        CheckConstraint(
            "status IN ('OPEN', 'INVESTIGATING', 'RESOLVED', 'DISMISSED', 'DISPUTED')",
            name="recon_status_valid",
        ),
        Index(
            "uq_payment_reconciliations_open_dedup",
            "tenant_id",
            "dedup_key",
            unique=True,
            postgresql_where=text(
                "status IN ('OPEN', 'INVESTIGATING') AND dedup_key IS NOT NULL"
            ),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    payment_intent_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    payment_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    reconciliation_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="OPEN", index=True)
    discrepancy_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="KES")
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    dedup_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PaymentRefund(UUIDPrimaryKeyMixin, Base):
    """Immutable refund/reversal record (append-only; never mutates `public.payments`)."""

    __tablename__ = "payment_refunds"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_payment_refunds_tenant_id_id"),
        Index(
            "uq_payment_refunds_provider_reversal_idempotency",
            "tenant_id",
            "payment_id",
            "provider_reference",
            unique=True,
            postgresql_where=text(
                "refund_type = 'PROVIDER_REVERSAL' AND provider_reference IS NOT NULL"
            ),
        ),
        ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["payments.tenant_id", "payments.id"],
            ondelete="RESTRICT",
            name="fk_payment_refunds_tenant_payment",
        ),
        CheckConstraint("amount > 0", name="refund_amount_positive"),
        CheckConstraint(
            "refund_type IN ('FULL_REFUND', 'PARTIAL_REFUND', 'PROVIDER_REVERSAL')",
            name="refund_type_valid",
        ),
        CheckConstraint(
            "status IN ('RECORDED', 'COMPLETED', 'FAILED')", name="refund_status_valid"
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    payment_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    refund_type: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="KES")
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="RECORDED")
    provider_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class OutboxEvent(UUIDPrimaryKeyMixin, Base):
    """Transactional outbox for durable downstream event publishing (Milestone 10 consumer)."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint("status IN ('PENDING', 'PUBLISHED', 'FAILED')", name="outbox_status_valid"),
        CheckConstraint("attempts >= 0", name="outbox_attempts_non_negative"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    aggregate_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING", index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class PaymentVerificationJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable tenant-scoped async provider verification job with bounded retries."""

    __tablename__ = "payment_verification_jobs"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "payment_intent_id",
            name="uq_payment_verification_jobs_tenant_intent",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "gateway_account_id"],
            ["payment_gateway_accounts.tenant_id", "payment_gateway_accounts.id"],
            ondelete="RESTRICT",
            name="fk_payment_verification_jobs_tenant_gateway",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "payment_intent_id"],
            ["payment_intents.tenant_id", "payment_intents.id"],
            ondelete="CASCADE",
            name="fk_payment_verification_jobs_tenant_intent",
        ),
        CheckConstraint(
            "provider_code IN ('MPESA_DARAJA', 'PESAPAL')",
            name="provider_valid",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED', 'DEAD_LETTER')",
            name="status_valid",
        ),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint(
            "max_attempts >= 1 AND max_attempts <= 20",
            name="max_attempts_bounded",
        ),
        Index(
            "ix_payment_verification_jobs_running_lease",
            "status",
            "lease_expires_at",
            postgresql_where=text("status = 'RUNNING'"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    gateway_account_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    payment_intent_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    provider_code: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_checkout_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, server_default="5"
    )
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claimed_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_provider_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PortalCredentialClaim(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable tenant-scoped status & credential-claim record for captive-portal purchases.

    Stores SHA-256 hashes of two conceptually and cryptographically separate opaque bearer
    tokens (`status_token_hash` for status polling; `claim_token_hash` for credential claim).
    Protected by FORCE RLS with no DELETE policy.
    """

    __tablename__ = "portal_credential_claims"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "payment_intent_id",
            name="uq_portal_credential_claims_tenant_intent",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "payment_intent_id"],
            ["payment_intents.tenant_id", "payment_intents.id"],
            ondelete="RESTRICT",
            name="fk_portal_credential_claims_tenant_intent",
        ),
        CheckConstraint(
            "status IN ('UNCLAIMED', 'CLAIMED', 'REVOKED')",
            name="pcc_status_valid",
        ),
        CheckConstraint("claim_attempts >= 0", name="pcc_claim_attempts_non_neg"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    payment_intent_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="UNCLAIMED")
    status_token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    claim_token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status_token_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    claim_token_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    claim_nonce: Mapped[str | None] = mapped_column(String(128), nullable=True)
    claim_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    first_claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
