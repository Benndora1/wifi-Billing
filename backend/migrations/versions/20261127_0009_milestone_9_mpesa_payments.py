"""Milestone 9: M-Pesa payment gateway, intents, immutable ledger, allocations, outbox, RLS.

Revision ID: 20261127_0009
Revises: 20261127_0008
Create Date: 2026-11-27 01:12:00+00:00
"""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261127_0009"
down_revision: str | Sequence[str] | None = "20261127_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ADMIN_EXPR = "(current_setting('app.platform_admin_mode', true) = 'true')"
CURRENT_TENANT_EXPR = "NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
TENANT_ISOLATION_EXPR = f"{ADMIN_EXPR} OR (tenant_id = {CURRENT_TENANT_EXPR})"

M9_PERMISSIONS: list[tuple[str, str]] = [
    ("payments.read", "View payment intents, payments, allocations, receipts, and outbox"),
    ("payments.manage", "Configure payment gateways and initiate STK Push payments"),
    ("payments.reconcile", "Reconcile pending, underpaid, overpaid, and unmatched payments"),
    ("payments.refund", "Record audited payment refunds and provider reversals"),
]

ROLE_PERM_MAP: dict[str, list[str]] = {
    "isp_owner": [p[0] for p in M9_PERMISSIONS],
    "isp_admin": ["payments.read", "payments.manage", "payments.reconcile"],
    "accountant": ["payments.read", "payments.reconcile"],
    "customer_support": ["payments.read"],
}


def upgrade() -> None:
    # 1. payment_gateway_accounts
    op.create_table(
        "payment_gateway_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "provider_code", sa.String(length=32), nullable=False, server_default="MPESA_DARAJA"
        ),
        sa.Column("environment", sa.String(length=20), nullable=False, server_default="SANDBOX"),
        sa.Column("shortcode", sa.String(length=32), nullable=False),
        sa.Column("shortcode_type", sa.String(length=16), nullable=False, server_default="PAYBILL"),
        sa.Column("callback_base_url", sa.String(length=500), nullable=False),
        sa.Column("callback_secret_hash", sa.String(length=64), nullable=False),
        sa.Column("credentials_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("credentials_nonce", sa.LargeBinary(), nullable=False),
        sa.Column("key_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "provider_code IN ('MPESA_DARAJA')",
            name="ck_payment_gateway_accounts_pgw_provider_valid",
        ),
        sa.CheckConstraint(
            "environment IN ('SANDBOX', 'PRODUCTION')",
            name="ck_payment_gateway_accounts_pgw_env_valid",
        ),
        sa.CheckConstraint(
            "shortcode_type IN ('PAYBILL', 'TILL')",
            name="ck_payment_gateway_accounts_pgw_shortcode_type_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_payment_gateway_accounts_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_payment_gateway_accounts"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_payment_gateway_accounts_tenant_id_id"),
    )
    op.create_index(
        "ix_payment_gateway_accounts_tenant_id",
        "payment_gateway_accounts",
        ["tenant_id"],
        unique=False,
    )

    # 2. payment_intents
    op.create_table(
        "payment_intents",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("gateway_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("package_snapshot_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("internal_reference", sa.String(length=64), nullable=False),
        sa.Column("expected_amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False, server_default="KES"),
        sa.Column("payer_phone_e164", sa.String(length=20), nullable=False),
        sa.Column(
            "provider_code", sa.String(length=32), nullable=False, server_default="MPESA_DARAJA"
        ),
        sa.Column("provider_checkout_request_id", sa.String(length=128), nullable=True),
        sa.Column("provider_merchant_request_id", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="CREATED"),
        sa.Column("failure_reason", sa.String(length=500), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "expected_amount > 0", name="ck_payment_intents_pi_expected_amount_positive"
        ),
        sa.CheckConstraint(
            "status IN ('CREATED', 'INITIATING', 'PENDING_CONFIRMATION', 'CONFIRMED', "
            "'FAILED', 'EXPIRED', 'RECONCILIATION_REQUIRED')",
            name="ck_payment_intents_pi_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_payment_intents_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "gateway_account_id"],
            ["payment_gateway_accounts.tenant_id", "payment_gateway_accounts.id"],
            name="fk_payment_intents_tenant_gateway",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name="fk_payment_intents_tenant_customer",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "package_snapshot_id"],
            ["package_snapshots.tenant_id", "package_snapshots.id"],
            name="fk_payment_intents_tenant_snapshot",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_payment_intents"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_payment_intents_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_payment_intents_tenant_idem"),
        sa.UniqueConstraint("internal_reference", name="uq_payment_intents_internal_ref"),
    )
    op.create_index("ix_payment_intents_tenant_id", "payment_intents", ["tenant_id"], unique=False)
    op.create_index(
        "uq_payment_intents_checkout_req",
        "payment_intents",
        ["provider_checkout_request_id"],
        unique=True,
        postgresql_where=sa.text("provider_checkout_request_id IS NOT NULL"),
    )

    # 3. payment_callbacks
    op.create_table(
        "payment_callbacks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("gateway_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_intent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("provider_code", sa.String(length=32), nullable=False),
        sa.Column("provider_event_key", sa.String(length=200), nullable=False),
        sa.Column("checkout_request_id", sa.String(length=128), nullable=True),
        sa.Column("provider_transaction_ref", sa.String(length=128), nullable=True),
        sa.Column("result_code", sa.Integer(), nullable=False),
        sa.Column("result_desc", sa.String(length=500), nullable=True),
        sa.Column(
            "sanitized_payload_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_payment_callbacks_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "gateway_account_id"],
            ["payment_gateway_accounts.tenant_id", "payment_gateway_accounts.id"],
            name="fk_payment_callbacks_tenant_gateway",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_intent_id"],
            ["payment_intents.tenant_id", "payment_intents.id"],
            name="fk_payment_callbacks_tenant_intent",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_payment_callbacks"),
        sa.UniqueConstraint(
            "tenant_id",
            "provider_code",
            "provider_event_key",
            name="uq_payment_callbacks_event_key",
        ),
    )
    op.create_index(
        "ix_payment_callbacks_tenant_id", "payment_callbacks", ["tenant_id"], unique=False
    )

    # 4. payments (append-only immutable financial ledger)
    op.create_table(
        "payments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_intent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("gateway_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("provider_code", sa.String(length=32), nullable=False),
        sa.Column("provider_transaction_ref", sa.String(length=128), nullable=False),
        sa.Column("callback_receipt_number", sa.String(length=128), nullable=True),
        sa.Column(
            "receipt_verification_status",
            sa.String(length=32),
            nullable=False,
            server_default="UNVERIFIED_CALLBACK_METADATA",
        ),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False, server_default="KES"),
        sa.Column("payer_phone_e164", sa.String(length=20), nullable=True),
        sa.Column("settlement_status", sa.String(length=20), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("amount > 0", name="ck_payments_payment_amount_positive"),
        sa.CheckConstraint(
            "settlement_status IN ('CONFIRMED', 'UNDERPAID', 'OVERPAID')",
            name="ck_payments_payment_settlement_status_valid",
        ),
        sa.CheckConstraint(
            "receipt_verification_status IN "
            "('UNVERIFIED_CALLBACK_METADATA', 'PROVIDER_VERIFIED', 'NOT_PROVIDED')",
            name="ck_payments_payment_receipt_verif_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_payments_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_intent_id"],
            ["payment_intents.tenant_id", "payment_intents.id"],
            name="fk_payments_tenant_intent",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "gateway_account_id"],
            ["payment_gateway_accounts.tenant_id", "payment_gateway_accounts.id"],
            name="fk_payments_tenant_gateway",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name="fk_payments_tenant_customer",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_payments"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_payments_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "provider_code",
            "provider_transaction_ref",
            name="uq_payments_tenant_provider_ref",
        ),
    )
    op.create_index("ix_payments_tenant_id", "payments", ["tenant_id"], unique=False)
    op.create_index(
        "ix_payments_provider_transaction_ref",
        "payments",
        ["provider_transaction_ref"],
        unique=False,
    )
    op.create_index(
        "ix_payments_callback_receipt_number",
        "payments",
        ["callback_receipt_number"],
        unique=False,
    )
    op.create_index(
        "uq_payments_tenant_intent_id",
        "payments",
        ["tenant_id", "payment_intent_id"],
        unique=True,
        postgresql_where=sa.text("payment_intent_id IS NOT NULL"),
    )

    # 5. payment_allocations (append-only immutable)
    op.create_table(
        "payment_allocations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("allocation_type", sa.String(length=32), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False, server_default="KES"),
        sa.Column("target_resource_type", sa.String(length=64), nullable=True),
        sa.Column("target_resource_id", sa.String(length=120), nullable=True),
        sa.Column("notes", sa.String(length=500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("amount > 0", name="ck_payment_allocations_alloc_amount_positive"),
        sa.CheckConstraint(
            "allocation_type IN ('PACKAGE_PURCHASE', 'OVERPAYMENT_CREDIT', 'REFUND_OFFSET')",
            name="ck_payment_allocations_alloc_type_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_payment_allocations_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["payments.tenant_id", "payments.id"],
            name="fk_payment_allocations_tenant_payment",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name="fk_payment_allocations_tenant_customer",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_payment_allocations"),
    )
    op.create_index(
        "ix_payment_allocations_tenant_id", "payment_allocations", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_payment_allocations_payment_id", "payment_allocations", ["payment_id"], unique=False
    )

    # 6. receipts (append-only immutable)
    op.create_table(
        "receipts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("receipt_number", sa.String(length=64), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False, server_default="KES"),
        sa.Column(
            "issued_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.CheckConstraint("amount > 0", name="ck_receipts_receipt_amount_positive"),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_receipts_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["payments.tenant_id", "payments.id"],
            name="fk_receipts_tenant_payment",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_receipts"),
        sa.UniqueConstraint("tenant_id", "receipt_number", name="uq_receipts_tenant_number"),
        sa.UniqueConstraint("payment_id", name="uq_receipts_payment_id"),
    )
    op.create_index("ix_receipts_tenant_id", "receipts", ["tenant_id"], unique=False)

    # 7. payment_reconciliations
    op.create_table(
        "payment_reconciliations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_intent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("payment_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reconciliation_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="OPEN"),
        sa.Column("discrepancy_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("currency_code", sa.String(length=3), nullable=False, server_default="KES"),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("resolved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "reconciliation_type IN ('STATUS_QUERY', 'MANUAL_MATCH', 'OVERPAYMENT_EXCESS', "
            "'UNDERPAYMENT_SHORTFALL', 'LATE_CALLBACK')",
            name="ck_payment_reconciliations_recon_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('OPEN', 'RESOLVED', 'DISPUTED')",
            name="ck_payment_reconciliations_recon_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_payment_reconciliations_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_intent_id"],
            ["payment_intents.tenant_id", "payment_intents.id"],
            name="fk_payment_reconciliations_tenant_intent",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["payments.tenant_id", "payments.id"],
            name="fk_payment_reconciliations_tenant_payment",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by_user_id"],
            ["users.id"],
            name="fk_payment_reconciliations_resolved_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_payment_reconciliations"),
    )
    op.create_index(
        "ix_payment_reconciliations_tenant_id",
        "payment_reconciliations",
        ["tenant_id"],
        unique=False,
    )

    # 8. payment_refunds (append-only immutable)
    op.create_table(
        "payment_refunds",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("refund_type", sa.String(length=32), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False, server_default="KES"),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="RECORDED"),
        sa.Column("provider_reference", sa.String(length=128), nullable=True),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("amount > 0", name="ck_payment_refunds_refund_amount_positive"),
        sa.CheckConstraint(
            "refund_type IN ('FULL_REFUND', 'PARTIAL_REFUND', 'PROVIDER_REVERSAL')",
            name="ck_payment_refunds_refund_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('RECORDED', 'COMPLETED', 'FAILED')",
            name="ck_payment_refunds_refund_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_payment_refunds_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["payments.tenant_id", "payments.id"],
            name="fk_payment_refunds_tenant_payment",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["approved_by_user_id"],
            ["users.id"],
            name="fk_payment_refunds_approved_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_payment_refunds"),
    )
    op.create_index("ix_payment_refunds_tenant_id", "payment_refunds", ["tenant_id"], unique=False)

    # 9. outbox_events
    op.create_table(
        "outbox_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("aggregate_type", sa.String(length=64), nullable=False),
        sa.Column("aggregate_id", sa.String(length=120), nullable=False),
        sa.Column(
            "payload_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="PENDING"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'PUBLISHED', 'FAILED')",
            name="ck_outbox_events_outbox_status_valid",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_outbox_events_outbox_attempts_non_negative"),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_outbox_events_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_outbox_events"),
    )
    op.create_index("ix_outbox_events_tenant_id", "outbox_events", ["tenant_id"], unique=False)
    op.create_index("ix_outbox_events_status", "outbox_events", ["status"], unique=False)

    # 10. Enable & FORCE RLS:
    #     Mutable operational tables get FOR ALL tenant isolation.
    for qualified_table, policy_name in [
        ("public.payment_gateway_accounts", "tenant_isolation_payment_gateway_accounts"),
        ("public.payment_intents", "tenant_isolation_payment_intents"),
        ("public.payment_callbacks", "tenant_isolation_payment_callbacks"),
        ("public.payment_reconciliations", "tenant_isolation_payment_reconciliations"),
        ("public.outbox_events", "tenant_isolation_outbox_events"),
    ]:
        op.execute(f"ALTER TABLE {qualified_table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {policy_name} ON {qualified_table} "
            f"FOR ALL USING ({TENANT_ISOLATION_EXPR}) WITH CHECK ({TENANT_ISOLATION_EXPR})"
        )

    #     Immutable financial ledger tables: SELECT + INSERT only (NO UPDATE for anyone!).
    for qualified_table, prefix in [
        ("public.payments", "payments"),
        ("public.payment_allocations", "payment_allocations"),
        ("public.receipts", "receipts"),
        ("public.payment_refunds", "payment_refunds"),
    ]:
        op.execute(f"ALTER TABLE {qualified_table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {prefix}_select_policy ON {qualified_table} "
            f"FOR SELECT USING ({TENANT_ISOLATION_EXPR})"
        )
        op.execute(
            f"CREATE POLICY {prefix}_insert_policy ON {qualified_table} "
            f"FOR INSERT WITH CHECK ({TENANT_ISOLATION_EXPR})"
        )
        op.execute(
            f"CREATE POLICY {prefix}_admin_delete_policy ON {qualified_table} "
            f"FOR DELETE USING ({ADMIN_EXPR})"
        )

    # 11. Seed Milestone 9 RBAC permissions
    conn = op.get_bind()
    conn.execute(sa.text("SELECT set_config('app.platform_admin_mode', 'true', true)"))

    perm_ids: dict[str, str] = {}
    for code, desc in M9_PERMISSIONS:
        row = conn.execute(
            sa.text("SELECT id FROM public.permissions WHERE code = :code"),
            {"code": code},
        ).fetchone()
        if row is not None:
            perm_ids[code] = str(row[0])
        else:
            new_id = str(uuid4())
            conn.execute(
                sa.text(
                    "INSERT INTO public.permissions (id, code, description) "
                    "VALUES (:id, :code, :desc)"
                ),
                {"id": new_id, "code": code, "desc": desc},
            )
            perm_ids[code] = new_id

    for role_code, perm_codes in ROLE_PERM_MAP.items():
        role_row = conn.execute(
            sa.text("SELECT id FROM public.roles WHERE tenant_id IS NULL AND code = :code"),
            {"code": role_code},
        ).fetchone()
        if role_row is None:
            continue
        role_id = str(role_row[0])
        for p_code in perm_codes:
            conn.execute(
                sa.text(
                    "INSERT INTO public.role_permissions (role_id, permission_id) "
                    "VALUES (:rid, :pid) ON CONFLICT DO NOTHING"
                ),
                {"rid": role_id, "pid": perm_ids[p_code]},
            )


def downgrade() -> None:
    for qualified_table, prefix in [
        ("public.payment_refunds", "payment_refunds"),
        ("public.receipts", "receipts"),
        ("public.payment_allocations", "payment_allocations"),
        ("public.payments", "payments"),
    ]:
        for suffix in ("admin_delete_policy", "insert_policy", "select_policy"):
            op.execute(f"DROP POLICY IF EXISTS {prefix}_{suffix} ON {qualified_table}")
        op.execute(f"ALTER TABLE {qualified_table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} DISABLE ROW LEVEL SECURITY")

    for qualified_table, policy_name in [
        ("public.outbox_events", "tenant_isolation_outbox_events"),
        ("public.payment_reconciliations", "tenant_isolation_payment_reconciliations"),
        ("public.payment_callbacks", "tenant_isolation_payment_callbacks"),
        ("public.payment_intents", "tenant_isolation_payment_intents"),
        ("public.payment_gateway_accounts", "tenant_isolation_payment_gateway_accounts"),
    ]:
        op.execute(f"DROP POLICY IF EXISTS {policy_name} ON {qualified_table}")
        op.execute(f"ALTER TABLE {qualified_table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} DISABLE ROW LEVEL SECURITY")

    op.drop_table("outbox_events")
    op.drop_table("payment_refunds")
    op.drop_table("payment_reconciliations")
    op.drop_table("receipts")
    op.drop_table("payment_allocations")
    op.drop_table("payments")
    op.drop_table("payment_callbacks")
    op.drop_table("payment_intents")
    op.drop_table("payment_gateway_accounts")
