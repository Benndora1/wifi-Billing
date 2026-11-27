"""Milestone 11.6.2: Recovery operations, append-only events, provisioning fencing, and RBAC.

Revision ID: 20261127_0015
Revises: 20261127_0014
Create Date: 2026-11-27 18:50:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261127_0015"
down_revision: str | None = "20261127_0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TENANT_PREDICATE = (
    "current_setting('app.platform_admin_mode', true) = 'true' "
    "OR ("
    "NULLIF(current_setting('app.current_tenant_id', true), '') IS NOT NULL "
    "AND tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
    ")"
)


def upgrade() -> None:
    # ------------------------------------------------------------------
    # 1. public.recovery_operations (mutable durable recovery state)
    # ------------------------------------------------------------------
    op.create_table(
        "recovery_operations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("action_type", sa.String(length=48), nullable=False),
        sa.Column("target_resource_type", sa.String(length=48), nullable=False),
        sa.Column("target_resource_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING"),
        sa.Column("trigger_source", sa.String(length=24), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("execution_epoch", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_progress_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replay_generation", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("parent_operation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("requested_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column(
            "result_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("request_id", sa.String(length=128), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_recovery_operations"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_recovery_operations_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_recovery_operations_tenant_idem"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="RESTRICT",
            name="fk_recovery_operations_tenant_id_tenants",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "parent_operation_id"],
            ["recovery_operations.tenant_id", "recovery_operations.id"],
            ondelete="RESTRICT",
            name="fk_recovery_operations_tenant_parent",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_user_id"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_recovery_operations_requested_by_user",
        ),
        sa.ForeignKeyConstraint(
            ["approved_by_user_id"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_recovery_operations_approved_by_user",
        ),
        sa.CheckConstraint(
            "action_type IN ('RETRY_PROVISIONING_JOB', 'DISPATCH_ORPHANED_OUTBOX', "
            "'RECHECK_ROUTER_HEALTH', 'REPLAY_DEAD_LETTER_JOB', 'REPLAY_FAILED_OUTBOX')",
            name="ck_recovery_operations_ro_action_type_valid",
        ),
        sa.CheckConstraint(
            "target_resource_type IN ('provisioning_job', 'outbox_event', 'router')",
            name="ck_recovery_operations_ro_target_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'SUCCEEDED', 'FAILED', "
            "'EXHAUSTED', 'CANCELLED', 'MANUAL_REVIEW')",
            name="ck_recovery_operations_ro_status_valid",
        ),
        sa.CheckConstraint(
            "trigger_source IN ('AUTO_SWEEP', 'TENANT_API', 'PLATFORM_API')",
            name="ck_recovery_operations_ro_trigger_source_valid",
        ),
        sa.CheckConstraint(
            "execution_epoch >= 0",
            name="ck_recovery_operations_ro_epoch_non_neg",
        ),
        sa.CheckConstraint(
            "attempts >= 0",
            name="ck_recovery_operations_ro_attempts_non_neg",
        ),
        sa.CheckConstraint(
            "max_attempts >= 1",
            name="ck_recovery_operations_ro_max_attempts_pos",
        ),
        sa.CheckConstraint(
            "replay_generation >= 0",
            name="ck_recovery_operations_ro_replay_gen_non_neg",
        ),
    )
    op.create_index(
        "ix_recovery_operations_tenant_id", "recovery_operations", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_recovery_operations_status", "recovery_operations", ["status"], unique=False
    )
    op.create_index(
        "uq_recovery_ops_active_target",
        "recovery_operations",
        ["tenant_id", "target_resource_type", "target_resource_id", "action_type"],
        unique=True,
        postgresql_where=sa.text("status IN ('PENDING', 'RUNNING')"),
    )
    op.create_index(
        "ix_recovery_operations_tenant_status_retry",
        "recovery_operations",
        ["tenant_id", "status", "next_retry_at"],
        unique=False,
    )
    op.create_index(
        "ix_recovery_operations_tenant_status_lease",
        "recovery_operations",
        ["tenant_id", "status", "lease_expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_recovery_operations_tenant_target_created",
        "recovery_operations",
        ["tenant_id", "target_resource_type", "target_resource_id", "created_at"],
        unique=False,
    )

    op.execute("ALTER TABLE public.recovery_operations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.recovery_operations FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY recovery_operations_tenant_select ON public.recovery_operations "
        f"FOR SELECT USING ({_TENANT_PREDICATE})"
    )
    op.execute(
        f"CREATE POLICY recovery_operations_tenant_insert ON public.recovery_operations "
        f"FOR INSERT WITH CHECK ({_TENANT_PREDICATE})"
    )
    op.execute(
        f"CREATE POLICY recovery_operations_tenant_update ON public.recovery_operations "
        f"FOR UPDATE USING ({_TENANT_PREDICATE}) WITH CHECK ({_TENANT_PREDICATE})"
    )

    # ------------------------------------------------------------------
    # 2. public.recovery_events (strictly append-only history)
    # ------------------------------------------------------------------
    op.create_table(
        "recovery_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("recovery_operation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action_type", sa.String(length=48), nullable=False),
        sa.Column("target_resource_type", sa.String(length=48), nullable=False),
        sa.Column("target_resource_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("status_before", sa.String(length=24), nullable=True),
        sa.Column("status_after", sa.String(length=24), nullable=True),
        sa.Column("execution_epoch", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("attempt_number", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("replay_generation", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("actor_type", sa.String(length=24), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column(
            "details_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_recovery_events"),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="RESTRICT",
            name="fk_recovery_events_tenant_id_tenants",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "recovery_operation_id"],
            ["recovery_operations.tenant_id", "recovery_operations.id"],
            ondelete="RESTRICT",
            name="fk_recovery_events_tenant_operation",
        ),
        sa.CheckConstraint(
            "action_type IN ('RETRY_PROVISIONING_JOB', 'DISPATCH_ORPHANED_OUTBOX', "
            "'RECHECK_ROUTER_HEALTH', 'REPLAY_DEAD_LETTER_JOB', 'REPLAY_FAILED_OUTBOX')",
            name="ck_recovery_events_re_action_type_valid",
        ),
        sa.CheckConstraint(
            "target_resource_type IN ('provisioning_job', 'outbox_event', 'router')",
            name="ck_recovery_events_re_target_type_valid",
        ),
        sa.CheckConstraint(
            "event_type IN ('CREATED', 'CLAIMED', 'REVALIDATED', 'EXECUTION_STARTED', "
            "'EXECUTION_SUCCEEDED', 'EXECUTION_FAILED', 'RETRY_SCHEDULED', 'EXHAUSTED', "
            "'CANCELLED', 'MANUAL_REVIEW_REQUIRED', 'APPROVED', 'REPLAY_CREATED', "
            "'SKIPPED_INELIGIBLE', 'SKIPPED_COOLDOWN', 'SKIPPED_CIRCUIT_OPEN', "
            "'SKIPPED_LOCKED', 'REJECTED_POLICY', 'LEASE_LOST')",
            name="ck_recovery_events_re_event_type_valid",
        ),
        sa.CheckConstraint(
            "actor_type IN ('SYSTEM_WORKER', 'TENANT_USER', 'PLATFORM_ADMIN')",
            name="ck_recovery_events_re_actor_type_valid",
        ),
        sa.CheckConstraint(
            "execution_epoch >= 0",
            name="ck_recovery_events_re_epoch_non_neg",
        ),
        sa.CheckConstraint(
            "attempt_number >= 0",
            name="ck_recovery_events_re_attempt_non_neg",
        ),
        sa.CheckConstraint(
            "replay_generation >= 0",
            name="ck_recovery_events_re_replay_gen_non_neg",
        ),
    )
    op.create_index("ix_recovery_events_tenant_id", "recovery_events", ["tenant_id"], unique=False)
    op.create_index(
        "ix_recovery_events_tenant_op_created",
        "recovery_events",
        ["tenant_id", "recovery_operation_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_recovery_events_tenant_target_created",
        "recovery_events",
        ["tenant_id", "target_resource_type", "target_resource_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_recovery_events_tenant_event_created",
        "recovery_events",
        ["tenant_id", "event_type", "created_at"],
        unique=False,
    )

    op.execute("ALTER TABLE public.recovery_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.recovery_events FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY recovery_events_tenant_select ON public.recovery_events "
        f"FOR SELECT USING ({_TENANT_PREDICATE})"
    )
    op.execute(
        f"CREATE POLICY recovery_events_tenant_insert ON public.recovery_events "
        f"FOR INSERT WITH CHECK ({_TENANT_PREDICATE})"
    )
    # Explicitly revoke mutation privileges on recovery_events.
    # Note: In single-role deployments where `wiflow` owns the table, PostgreSQL's internal
    # FK check (RI_FKey_restrict_del -> SELECT ... FOR KEY SHARE) runs as the table owner
    # and requires owner UPDATE privilege on referencing tables when deleting from `tenants`.
    # Therefore revoke ALL from PUBLIC and revoke DELETE/TRUNCATE from `wiflow`; in production
    # with a separate `wiflow_migrator` table owner, also revoke UPDATE from runtime `wiflow`.
    op.execute("REVOKE ALL ON public.recovery_events FROM PUBLIC")
    op.execute("REVOKE DELETE, TRUNCATE ON public.recovery_events FROM wiflow")
    op.execute("GRANT SELECT, INSERT ON public.recovery_events TO wiflow")

    # Immutability triggers: ROW-level (UPDATE/DELETE) and STATEMENT-level (UPDATE/DELETE/TRUNCATE)
    # so mutations fail with an explicit error even when FORCE RLS filters 0 rows.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.prevent_recovery_events_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'public.recovery_events is append-only; % is not permitted', TG_OP
                USING ERRCODE = '55000';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_recovery_events_no_update_delete
        BEFORE UPDATE OR DELETE ON public.recovery_events
        FOR EACH ROW
        EXECUTE FUNCTION public.prevent_recovery_events_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_recovery_events_no_update_delete_stmt
        BEFORE UPDATE OR DELETE ON public.recovery_events
        FOR EACH STATEMENT
        EXECUTE FUNCTION public.prevent_recovery_events_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_recovery_events_no_truncate
        BEFORE TRUNCATE ON public.recovery_events
        FOR EACH STATEMENT
        EXECUTE FUNCTION public.prevent_recovery_events_mutation()
        """
    )

    # ------------------------------------------------------------------
    # 3. public.provisioning_jobs: common DB execution fencing & replay budget
    # ------------------------------------------------------------------
    op.add_column(
        "provisioning_jobs",
        sa.Column("execution_epoch", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        "provisioning_jobs",
        sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "provisioning_jobs",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "provisioning_jobs",
        sa.Column("replay_generation", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "provisioning_jobs",
        sa.Column("replay_attempts_used", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "provisioning_jobs",
        sa.Column("replay_budget_max", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        "ck_provisioning_jobs_prov_job_epoch_non_neg",
        "provisioning_jobs",
        "execution_epoch >= 0",
    )
    op.create_check_constraint(
        "ck_provisioning_jobs_prov_job_replay_gen_non_neg",
        "provisioning_jobs",
        "replay_generation >= 0",
    )
    op.create_check_constraint(
        "ck_provisioning_jobs_prov_job_replay_used_non_neg",
        "provisioning_jobs",
        "replay_attempts_used >= 0",
    )
    op.create_check_constraint(
        "ck_provisioning_jobs_prov_job_replay_max_non_neg",
        "provisioning_jobs",
        "replay_budget_max >= 0",
    )
    op.create_check_constraint(
        "ck_provisioning_jobs_prov_job_replay_within_budget",
        "provisioning_jobs",
        "replay_attempts_used <= replay_budget_max",
    )
    op.create_index(
        "ix_provisioning_jobs_tenant_status_lease",
        "provisioning_jobs",
        ["tenant_id", "status", "lease_expires_at"],
        unique=False,
    )

    # ------------------------------------------------------------------
    # 4. Seed ops.recover and ops.recover.approve RBAC permissions
    # ------------------------------------------------------------------
    op.execute("SELECT set_config('app.platform_admin_mode', 'true', true)")
    op.execute(
        """
        INSERT INTO public.permissions (id, code, description)
        VALUES
            ('b1100000-0000-0000-0000-000000000003', 'ops.recover',
             'Trigger bounded tenant recovery sweeps and cancel pending operations'),
            ('b1100000-0000-0000-0000-000000000004', 'ops.recover.approve',
             'Approve and replay eligible DEAD_LETTER jobs and FAILED outbox events')
        ON CONFLICT (code) DO NOTHING
        """
    )
    # Least-privilege assignment:
    # - ops.recover -> isp_owner, isp_admin
    # - ops.recover.approve -> isp_owner only
    op.execute(
        """
        INSERT INTO public.role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM public.roles r
        JOIN public.permissions p ON p.code = 'ops.recover'
        WHERE r.code IN ('isp_owner', 'isp_admin')
        ON CONFLICT DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO public.role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM public.roles r
        JOIN public.permissions p ON p.code = 'ops.recover.approve'
        WHERE r.code = 'isp_owner'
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
            SELECT id FROM public.permissions WHERE code IN ('ops.recover', 'ops.recover.approve')
        )
        """
    )
    op.execute(
        "DELETE FROM public.permissions WHERE code IN ('ops.recover', 'ops.recover.approve')"
    )
    op.execute("SELECT set_config('app.platform_admin_mode', 'false', true)")

    op.drop_index("ix_provisioning_jobs_tenant_status_lease", table_name="provisioning_jobs")
    op.drop_constraint(
        "ck_provisioning_jobs_prov_job_replay_within_budget",
        "provisioning_jobs",
        type_="check",
    )
    op.drop_constraint(
        "ck_provisioning_jobs_prov_job_replay_max_non_neg",
        "provisioning_jobs",
        type_="check",
    )
    op.drop_constraint(
        "ck_provisioning_jobs_prov_job_replay_used_non_neg",
        "provisioning_jobs",
        type_="check",
    )
    op.drop_constraint(
        "ck_provisioning_jobs_prov_job_replay_gen_non_neg",
        "provisioning_jobs",
        type_="check",
    )
    op.drop_constraint(
        "ck_provisioning_jobs_prov_job_epoch_non_neg",
        "provisioning_jobs",
        type_="check",
    )
    op.drop_column("provisioning_jobs", "replay_budget_max")
    op.drop_column("provisioning_jobs", "replay_attempts_used")
    op.drop_column("provisioning_jobs", "replay_generation")
    op.drop_column("provisioning_jobs", "lease_expires_at")
    op.drop_column("provisioning_jobs", "lease_token")
    op.drop_column("provisioning_jobs", "execution_epoch")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_recovery_events_no_truncate ON public.recovery_events"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_recovery_events_no_update_delete_stmt ON public.recovery_events"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_recovery_events_no_update_delete ON public.recovery_events"
    )
    op.drop_table("recovery_events")
    op.execute("DROP FUNCTION IF EXISTS public.prevent_recovery_events_mutation()")
    op.drop_table("recovery_operations")
