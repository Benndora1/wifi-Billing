"""Milestone 11.3: Platform-scoped worker_heartbeats table and ops.read RBAC permission.

Revision ID: 20261127_0011
Revises: 20261127_0010
Create Date: 2026-11-27 10:22:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261127_0011"
down_revision: str | None = "20261127_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "worker_heartbeats",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("worker_name", sa.String(length=128), nullable=False),
        sa.Column("worker_type", sa.String(length=32), nullable=False),
        sa.Column("hostname", sa.String(length=255), nullable=False),
        sa.Column("pid", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="STARTING"),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "last_heartbeat_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("last_successful_cycle_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_task", sa.String(length=160), nullable=True),
        sa.Column("current_task_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_cycle_duration_ms", sa.Integer(), nullable=True),
        sa.Column("last_processed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "worker_type IN ('OUTBOX', 'SUBSCRIPTION_SWEEP', 'PROVISIONING', "
            "'ACCOUNTING', 'COA', 'GENERAL')",
            name="ck_worker_heartbeats_wh_worker_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('STARTING', 'IDLE', 'BUSY', 'DEGRADED', 'STOPPED')",
            name="ck_worker_heartbeats_wh_status_valid",
        ),
        sa.CheckConstraint("pid > 0", name="ck_worker_heartbeats_wh_pid_positive"),
        sa.CheckConstraint(
            "last_processed_count >= 0", name="ck_worker_heartbeats_wh_processed_non_neg"
        ),
        sa.CheckConstraint(
            "consecutive_failures >= 0", name="ck_worker_heartbeats_wh_failures_non_neg"
        ),
        sa.CheckConstraint(
            "last_cycle_duration_ms IS NULL OR last_cycle_duration_ms >= 0",
            name="ck_worker_heartbeats_wh_duration_non_neg",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_worker_heartbeats"),
    )
    op.create_index("ix_worker_heartbeats_worker_name", "worker_heartbeats", ["worker_name"])
    op.create_index("ix_worker_heartbeats_worker_type", "worker_heartbeats", ["worker_type"])
    op.create_index("ix_worker_heartbeats_status", "worker_heartbeats", ["status"])
    op.create_index(
        "ix_worker_heartbeats_last_heartbeat_at", "worker_heartbeats", ["last_heartbeat_at"]
    )
    op.create_index(
        "ix_worker_heartbeats_name_host_pid",
        "worker_heartbeats",
        ["worker_name", "hostname", "pid"],
    )
    op.create_index(
        "ix_worker_heartbeats_type_last_hb",
        "worker_heartbeats",
        ["worker_type", "last_heartbeat_at"],
    )

    # Seed ops.read RBAC permission for tenant-scoped queue & job monitoring
    op.execute("SELECT set_config('app.platform_admin_mode', 'true', true)")
    op.execute(
        """
        INSERT INTO public.permissions (id, code, description)
        VALUES
            ('b1100000-0000-0000-0000-000000000001', 'ops.read',
             'Read tenant-scoped operational queues, job summaries, and stuck job diagnostics')
        ON CONFLICT (code) DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO public.role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM public.roles r
        JOIN public.permissions p ON p.code = 'ops.read'
        WHERE r.code IN ('isp_owner', 'isp_admin')
        ON CONFLICT DO NOTHING
        """
    )
    op.execute("SELECT set_config('app.platform_admin_mode', 'false', true)")


def downgrade() -> None:
    op.execute("SELECT set_config('app.platform_admin_mode', 'true', true)")
    op.execute(
        """
        DELETE FROM public.role_permissions
        WHERE permission_id IN (
            SELECT id FROM public.permissions WHERE code = 'ops.read'
        )
        """
    )
    op.execute("DELETE FROM public.permissions WHERE code = 'ops.read'")
    op.execute("SELECT set_config('app.platform_admin_mode', 'false', true)")
    op.drop_table("worker_heartbeats")
