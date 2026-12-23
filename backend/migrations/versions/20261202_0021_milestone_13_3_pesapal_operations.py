"""Milestone 13.3: Pesapal reversals, reconciliation workflows, and atomic verification leases.

Revision ID: 20261202_0021
Revises: 20261201_0020
Create Date: 2026-12-02 00:10:00.000000

Non-destructive extensions preserving all existing Daraja records, FORCE RLS, and immutability:
- `payment_refunds`: partial unique index for idempotent `PROVIDER_REVERSAL` recording.
- `payment_reconciliations`: add `PROVIDER_REVERSAL` and `VERIFICATION_FAILURE` types,
  add `INVESTIGATING` and `DISMISSED` statuses, add `dedup_key` (with open-finding unique index)
  and `resolution_notes` for auditable operator resolution without mutating original `reason`.
- `payment_verification_jobs`: add `RUNNING` status + `claimed_at`, `claimed_by`,
  `lease_expires_at` columns for atomic claiming (`FOR UPDATE SKIP LOCKED`) and stale recovery.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261202_0021"
down_revision: str | None = "20261201_0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. payment_refunds: idempotent provider reversal constraint
    op.create_index(
        "uq_payment_refunds_provider_reversal_idempotency",
        "payment_refunds",
        ["tenant_id", "payment_id", "provider_reference"],
        unique=True,
        postgresql_where=sa.text(
            "refund_type = 'PROVIDER_REVERSAL' AND provider_reference IS NOT NULL"
        ),
    )

    # 2. payment_reconciliations: workflow statuses, Pesapal types, dedup_key, resolution_notes
    op.drop_constraint(
        "ck_payment_reconciliations_recon_type_valid",
        "payment_reconciliations",
        type_="check",
    )
    op.create_check_constraint(
        "ck_payment_reconciliations_recon_type_valid",
        "payment_reconciliations",
        "reconciliation_type IN ('STATUS_QUERY', 'MANUAL_MATCH', 'OVERPAYMENT_EXCESS', "
        "'UNDERPAYMENT_SHORTFALL', 'LATE_CALLBACK', 'PROVIDER_REVERSAL', 'VERIFICATION_FAILURE')",
    )

    op.drop_constraint(
        "ck_payment_reconciliations_recon_status_valid",
        "payment_reconciliations",
        type_="check",
    )
    op.create_check_constraint(
        "ck_payment_reconciliations_recon_status_valid",
        "payment_reconciliations",
        "status IN ('OPEN', 'INVESTIGATING', 'RESOLVED', 'DISMISSED', 'DISPUTED')",
    )

    op.add_column(
        "payment_reconciliations",
        sa.Column("dedup_key", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "payment_reconciliations",
        sa.Column("resolution_notes", sa.Text(), nullable=True),
    )
    op.create_index(
        "uq_payment_reconciliations_open_dedup",
        "payment_reconciliations",
        ["tenant_id", "dedup_key"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('OPEN', 'INVESTIGATING') AND dedup_key IS NOT NULL"
        ),
    )

    # 3. payment_verification_jobs: RUNNING status + lease columns for atomic claiming/recovery
    op.drop_constraint(
        "ck_payment_verification_jobs_status_valid",
        "payment_verification_jobs",
        type_="check",
    )
    op.create_check_constraint(
        "ck_payment_verification_jobs_status_valid",
        "payment_verification_jobs",
        "status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED', 'DEAD_LETTER')",
    )
    op.add_column(
        "payment_verification_jobs",
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "payment_verification_jobs",
        sa.Column("claimed_by", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "payment_verification_jobs",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_payment_verification_jobs_running_lease",
        "payment_verification_jobs",
        ["status", "lease_expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_payment_verification_jobs_running_lease",
        table_name="payment_verification_jobs",
    )
    op.drop_column("payment_verification_jobs", "lease_expires_at")
    op.drop_column("payment_verification_jobs", "claimed_by")
    op.drop_column("payment_verification_jobs", "claimed_at")
    op.drop_constraint(
        "ck_payment_verification_jobs_status_valid",
        "payment_verification_jobs",
        type_="check",
    )
    op.create_check_constraint(
        "ck_payment_verification_jobs_status_valid",
        "payment_verification_jobs",
        "status IN ('PENDING', 'COMPLETED', 'FAILED', 'DEAD_LETTER')",
    )

    op.drop_index("uq_payment_reconciliations_open_dedup", table_name="payment_reconciliations")
    op.drop_column("payment_reconciliations", "resolution_notes")
    op.drop_column("payment_reconciliations", "dedup_key")
    op.drop_constraint(
        "ck_payment_reconciliations_recon_status_valid",
        "payment_reconciliations",
        type_="check",
    )
    op.create_check_constraint(
        "ck_payment_reconciliations_recon_status_valid",
        "payment_reconciliations",
        "status IN ('OPEN', 'RESOLVED', 'DISPUTED')",
    )
    op.drop_constraint(
        "ck_payment_reconciliations_recon_type_valid",
        "payment_reconciliations",
        type_="check",
    )
    op.create_check_constraint(
        "ck_payment_reconciliations_recon_type_valid",
        "payment_reconciliations",
        "reconciliation_type IN ('STATUS_QUERY', 'MANUAL_MATCH', 'OVERPAYMENT_EXCESS', "
        "'UNDERPAYMENT_SHORTFALL', 'LATE_CALLBACK')",
    )

    op.drop_index(
        "uq_payment_refunds_provider_reversal_idempotency",
        table_name="payment_refunds",
    )
