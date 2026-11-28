"""Milestone 12.9.3: Durable tenant-scoped portal credential claims with FORCE RLS.

Revision ID: 20261128_0018
Revises: 20261128_0017
Create Date: 2026-11-28 17:14:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261128_0018"
down_revision: str | None = "20261128_0017"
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
        "portal_credential_claims",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_intent_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default="UNCLAIMED",
        ),
        sa.Column("status_token_hash", sa.String(length=64), nullable=False),
        sa.Column("claim_token_hash", sa.String(length=64), nullable=False),
        sa.Column("status_token_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claim_token_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claim_nonce", sa.String(length=128), nullable=True),
        sa.Column(
            "claim_attempts",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("first_claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_claimed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_portal_credential_claims"),
        sa.UniqueConstraint(
            "tenant_id",
            "payment_intent_id",
            name="uq_portal_credential_claims_tenant_intent",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="RESTRICT",
            name="fk_portal_credential_claims_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_intent_id"],
            ["payment_intents.tenant_id", "payment_intents.id"],
            ondelete="RESTRICT",
            name="fk_portal_credential_claims_tenant_intent",
        ),
        sa.CheckConstraint(
            "status IN ('UNCLAIMED', 'CLAIMED', 'REVOKED')",
            name="pcc_status_valid",
        ),
        sa.CheckConstraint("claim_attempts >= 0", name="pcc_claim_attempts_non_neg"),
    )
    op.create_index(
        "ix_portal_credential_claims_tenant_id",
        "portal_credential_claims",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "ix_portal_credential_claims_status_exp",
        "portal_credential_claims",
        ["tenant_id", "status", "status_token_expires_at"],
        unique=False,
    )

    op.execute("ALTER TABLE public.portal_credential_claims ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.portal_credential_claims FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY portal_credential_claims_select ON public.portal_credential_claims "
        f"FOR SELECT USING ({_TENANT_RLS_PREDICATE})"
    )
    op.execute(
        f"CREATE POLICY portal_credential_claims_insert ON public.portal_credential_claims "
        f"FOR INSERT WITH CHECK ({_TENANT_RLS_PREDICATE})"
    )
    op.execute(
        f"CREATE POLICY portal_credential_claims_update ON public.portal_credential_claims "
        f"FOR UPDATE USING ({_TENANT_RLS_PREDICATE}) "
        f"WITH CHECK ({_TENANT_RLS_PREDICATE})"
    )
    # No DELETE policy so credential disclosure audit state is preserved.


def downgrade() -> None:
    op.execute(
        "DROP POLICY IF EXISTS portal_credential_claims_update ON public.portal_credential_claims"
    )
    op.execute(
        "DROP POLICY IF EXISTS portal_credential_claims_insert ON public.portal_credential_claims"
    )
    op.execute(
        "DROP POLICY IF EXISTS portal_credential_claims_select ON public.portal_credential_claims"
    )
    op.drop_index(
        "ix_portal_credential_claims_status_exp",
        table_name="portal_credential_claims",
    )
    op.drop_index(
        "ix_portal_credential_claims_tenant_id",
        table_name="portal_credential_claims",
    )
    op.drop_table("portal_credential_claims")
