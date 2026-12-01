"""Milestone 13.2: Durable tenant-scoped payment verification jobs with FORCE RLS.

Revision ID: 20261201_0020
Revises: 20261201_0019
Create Date: 2026-12-01 23:28:00.000000

Adds `public.payment_verification_jobs` to durably track asynchronous authoritative
provider status verification (e.g. Pesapal IPN -> background GetTransactionStatus)
with bounded retries, deduplication per `(tenant_id, payment_intent_id)`, composite
tenant foreign keys, and PostgreSQL FORCE RLS.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261201_0020"
down_revision: str | None = "20261201_0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TENANT_RLS_PREDICATE = (
    "current_setting('app.platform_admin_mode', true) = 'true' "
    "OR ("
    "NULLIF(current_setting('app.current_tenant_id', true), '') IS NOT NULL "
    "AND tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
    ")"
)


def upgrade() -> None:
    op.create_table(
        "payment_verification_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("gateway_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_intent_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider_code", sa.String(length=32), nullable=False),
        sa.Column("provider_checkout_id", sa.String(length=128), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default="PENDING",
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column("last_provider_status", sa.String(length=32), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_payment_verification_jobs"),
        sa.UniqueConstraint(
            "tenant_id",
            "payment_intent_id",
            name="uq_payment_verification_jobs_tenant_intent",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="RESTRICT",
            name="fk_payment_verification_jobs_tenant_id_tenants",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "gateway_account_id"],
            ["payment_gateway_accounts.tenant_id", "payment_gateway_accounts.id"],
            ondelete="RESTRICT",
            name="fk_payment_verification_jobs_tenant_gateway",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_intent_id"],
            ["payment_intents.tenant_id", "payment_intents.id"],
            ondelete="CASCADE",
            name="fk_payment_verification_jobs_tenant_intent",
        ),
        sa.CheckConstraint(
            "provider_code IN ('MPESA_DARAJA', 'PESAPAL')",
            name="ck_payment_verification_jobs_provider_valid",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'COMPLETED', 'FAILED', 'DEAD_LETTER')",
            name="ck_payment_verification_jobs_status_valid",
        ),
        sa.CheckConstraint(
            "attempts >= 0",
            name="ck_payment_verification_jobs_attempts_non_negative",
        ),
        sa.CheckConstraint(
            "max_attempts >= 1 AND max_attempts <= 20",
            name="ck_payment_verification_jobs_max_attempts_bounded",
        ),
    )

    op.create_index(
        "ix_payment_verification_jobs_tenant_id",
        "payment_verification_jobs",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "ix_payment_verification_jobs_checkout_id",
        "payment_verification_jobs",
        ["provider_checkout_id"],
        unique=False,
    )
    op.create_index(
        "ix_payment_verification_jobs_due",
        "payment_verification_jobs",
        ["status", "next_attempt_at"],
        unique=False,
    )

    op.execute("ALTER TABLE public.payment_verification_jobs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.payment_verification_jobs FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY payment_verification_jobs_tenant_isolation "
        f"ON public.payment_verification_jobs "
        f"USING ({_TENANT_RLS_PREDICATE}) "
        f"WITH CHECK ({_TENANT_RLS_PREDICATE})"
    )


def downgrade() -> None:
    op.execute(
        "DROP POLICY IF EXISTS payment_verification_jobs_tenant_isolation "
        "ON public.payment_verification_jobs"
    )
    op.drop_index("ix_payment_verification_jobs_due", table_name="payment_verification_jobs")
    op.drop_index(
        "ix_payment_verification_jobs_checkout_id",
        table_name="payment_verification_jobs",
    )
    op.drop_index("ix_payment_verification_jobs_tenant_id", table_name="payment_verification_jobs")
    op.drop_table("payment_verification_jobs")
