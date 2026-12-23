"""Milestone 11.4: Financial & subscription reconciliation runs/findings with FORCE RLS.

Revision ID: 20261127_0012
Revises: 20261127_0011
Create Date: 2026-11-27 11:12:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261127_0012"
down_revision: str | None = "20261127_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _enable_tenant_rls(table_name: str) -> None:
    op.execute(f"ALTER TABLE public.{table_name} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE public.{table_name} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {table_name}_tenant_select ON public.{table_name}
        FOR SELECT
        USING (
            current_setting('app.platform_admin_mode', true) = 'true'
            OR (
                NULLIF(current_setting('app.current_tenant_id', true), '') IS NOT NULL
                AND tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            )
        )
        """
    )
    op.execute(
        f"""
        CREATE POLICY {table_name}_tenant_insert ON public.{table_name}
        FOR INSERT
        WITH CHECK (
            current_setting('app.platform_admin_mode', true) = 'true'
            OR (
                NULLIF(current_setting('app.current_tenant_id', true), '') IS NOT NULL
                AND tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            )
        )
        """
    )
    op.execute(
        f"""
        CREATE POLICY {table_name}_tenant_update ON public.{table_name}
        FOR UPDATE
        USING (
            current_setting('app.platform_admin_mode', true) = 'true'
            OR (
                NULLIF(current_setting('app.current_tenant_id', true), '') IS NOT NULL
                AND tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            )
        )
        WITH CHECK (
            current_setting('app.platform_admin_mode', true) = 'true'
            OR (
                NULLIF(current_setting('app.current_tenant_id', true), '') IS NOT NULL
                AND tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            )
        )
        """
    )
    op.execute(
        f"""
        CREATE POLICY {table_name}_platform_delete ON public.{table_name}
        FOR DELETE
        USING (current_setting('app.platform_admin_mode', true) = 'true')
        """
    )


def upgrade() -> None:
    op.create_table(
        "reconciliation_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="RUNNING"),
        sa.Column("trigger_source", sa.String(length=24), nullable=False, server_default="API"),
        sa.Column("triggered_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("batch_size", sa.Integer(), nullable=False, server_default="200"),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "rules_evaluated_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "rules_failed_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("records_inspected", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("findings_created", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("findings_updated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("findings_reopened", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_summary", sa.String(length=500), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["triggered_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_reconciliation_runs"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_reconciliation_runs_tenant_id_id"),
        sa.CheckConstraint(
            "status IN ('RUNNING', 'COMPLETED', 'PARTIAL_FAILURE', 'FAILED')",
            name="ck_reconciliation_runs_rr_status_valid",
        ),
        sa.CheckConstraint(
            "trigger_source IN ('API', 'CELERY_SCHEDULED', 'MANUAL')",
            name="ck_reconciliation_runs_rr_trigger_source_valid",
        ),
        sa.CheckConstraint(
            "batch_size >= 1 AND batch_size <= 1000",
            name="ck_reconciliation_runs_rr_batch_size_valid",
        ),
        sa.CheckConstraint("records_inspected >= 0", name="ck_reconciliation_runs_rr_records"),
        sa.CheckConstraint("findings_created >= 0", name="ck_reconciliation_runs_rr_created"),
        sa.CheckConstraint("findings_updated >= 0", name="ck_reconciliation_runs_rr_updated"),
        sa.CheckConstraint("findings_reopened >= 0", name="ck_reconciliation_runs_rr_reopened"),
    )
    op.create_index("ix_reconciliation_runs_tenant_id", "reconciliation_runs", ["tenant_id"])
    op.create_index("ix_reconciliation_runs_status", "reconciliation_runs", ["status"])
    op.create_index(
        "ix_reconciliation_runs_tenant_started",
        "reconciliation_runs",
        ["tenant_id", "started_at"],
    )
    op.create_index(
        "uq_reconciliation_runs_one_running_per_tenant",
        "reconciliation_runs",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("status = 'RUNNING'"),
    )

    op.create_table(
        "reconciliation_findings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dedup_key", sa.String(length=220), nullable=False),
        sa.Column("rule_code", sa.String(length=64), nullable=False),
        sa.Column("classification", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=120), nullable=False),
        sa.Column("summary", sa.String(length=500), nullable=False),
        sa.Column(
            "evidence_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("expected_value", sa.String(length=255), nullable=True),
        sa.Column("actual_value", sa.String(length=255), nullable=True),
        sa.Column("currency_code", sa.String(length=3), nullable=True),
        sa.Column("resolution_status", sa.String(length=24), nullable=False, server_default="OPEN"),
        sa.Column("resolution_notes", sa.Text(), nullable=True),
        sa.Column("resolved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "first_detected_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "last_detected_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("last_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("occurrence_count", sa.Integer(), nullable=False, server_default="1"),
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
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["resolved_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "last_run_id"],
            ["reconciliation_runs.tenant_id", "reconciliation_runs.id"],
            ondelete="SET NULL",
            name="fk_recon_findings_tenant_run",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_reconciliation_findings"),
        sa.UniqueConstraint(
            "tenant_id", "dedup_key", name="uq_reconciliation_findings_tenant_dedup"
        ),
        sa.CheckConstraint(
            "classification IN ('DETERMINISTIC', 'POTENTIAL', 'INFORMATIONAL', "
            "'REQUIRES_MANUAL_REVIEW')",
            name="ck_reconciliation_findings_rf_classification_valid",
        ),
        sa.CheckConstraint(
            "severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')",
            name="ck_reconciliation_findings_rf_severity_valid",
        ),
        sa.CheckConstraint(
            "resolution_status IN ('OPEN', 'ACKNOWLEDGED', 'RESOLVED', 'DISMISSED')",
            name="ck_reconciliation_findings_rf_resolution_status_valid",
        ),
        sa.CheckConstraint(
            "occurrence_count >= 1", name="ck_reconciliation_findings_rf_occurrence_positive"
        ),
    )
    op.create_index(
        "ix_reconciliation_findings_tenant_id", "reconciliation_findings", ["tenant_id"]
    )
    op.create_index(
        "ix_reconciliation_findings_rule_code", "reconciliation_findings", ["rule_code"]
    )
    op.create_index(
        "ix_reconciliation_findings_classification", "reconciliation_findings", ["classification"]
    )
    op.create_index("ix_reconciliation_findings_severity", "reconciliation_findings", ["severity"])
    op.create_index(
        "ix_reconciliation_findings_resource_type", "reconciliation_findings", ["resource_type"]
    )
    op.create_index(
        "ix_reconciliation_findings_resource_id", "reconciliation_findings", ["resource_id"]
    )
    op.create_index(
        "ix_reconciliation_findings_resolution_status",
        "reconciliation_findings",
        ["resolution_status"],
    )
    op.create_index(
        "ix_reconciliation_findings_tenant_status_sev",
        "reconciliation_findings",
        ["tenant_id", "resolution_status", "severity"],
    )
    op.create_index(
        "ix_reconciliation_findings_tenant_rule_class",
        "reconciliation_findings",
        ["tenant_id", "rule_code", "classification"],
    )

    _enable_tenant_rls("reconciliation_runs")
    _enable_tenant_rls("reconciliation_findings")

    # Seed ops.reconcile RBAC permission for running reconciliations & marking findings reviewed
    op.execute("SELECT set_config('app.platform_admin_mode', 'true', true)")
    op.execute(
        """
        INSERT INTO public.permissions (id, code, description)
        VALUES
            ('b1100000-0000-0000-0000-000000000002', 'ops.reconcile',
             'Run tenant-scoped financial/subscription reconciliations and review findings')
        ON CONFLICT (code) DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO public.role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM public.roles r
        JOIN public.permissions p ON p.code = 'ops.reconcile'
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
            SELECT id FROM public.permissions WHERE code = 'ops.reconcile'
        )
        """
    )
    op.execute("DELETE FROM public.permissions WHERE code = 'ops.reconcile'")
    op.execute("SELECT set_config('app.platform_admin_mode', 'false', true)")

    op.drop_table("reconciliation_findings")
    op.drop_table("reconciliation_runs")
