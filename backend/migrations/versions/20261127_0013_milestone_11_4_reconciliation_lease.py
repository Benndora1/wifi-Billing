"""Milestone 11.4 hardening: reconciliation run progress heartbeat & lease fencing token.

Revision ID: 20261127_0013
Revises: 20261127_0012
Create Date: 2026-11-27 11:54:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261127_0013"
down_revision: str | None = "20261127_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "reconciliation_runs",
        sa.Column(
            "last_progress_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.add_column(
        "reconciliation_runs",
        sa.Column(
            "lease_token",
            postgresql.UUID(as_uuid=True),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
    )
    # Backfill existing rows so last_progress_at matches their latest known activity timestamp.
    op.execute("SELECT set_config('app.platform_admin_mode', 'true', true)")
    op.execute(
        """
        UPDATE public.reconciliation_runs
        SET last_progress_at = COALESCE(finished_at, started_at)
        """
    )
    op.execute("SELECT set_config('app.platform_admin_mode', 'false', true)")

    op.create_index(
        "ix_reconciliation_runs_tenant_status_progress",
        "reconciliation_runs",
        ["tenant_id", "status", "last_progress_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_reconciliation_runs_tenant_status_progress", table_name="reconciliation_runs")
    op.drop_column("reconciliation_runs", "lease_token")
    op.drop_column("reconciliation_runs", "last_progress_at")
