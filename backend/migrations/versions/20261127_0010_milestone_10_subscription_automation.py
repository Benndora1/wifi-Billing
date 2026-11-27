"""Milestone 10: Subscription automation, allocation/refund mapping, accounting, CoA, RLS.

Revision ID: 20261127_0010
Revises: 20261127_0009
Create Date: 2026-11-27 08:36:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261127_0010"
down_revision: str | None = "20261127_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STANDARD_RLS_TABLES = (
    "subscriptions",
    "subscription_allocations",
    "accounting_event_receipts",
    "subscription_usage_watermarks",
    "accounting_anomalies",
    "provisioning_jobs",
)

APPEND_ONLY_RLS_TABLES = (
    "payment_refund_allocations",
    "disconnect_attempts",
)


def upgrade() -> None:
    # 0. Support composite tenant FKs on existing M7/M9 tables and allow RADIUS_COA_SECRET.
    op.create_unique_constraint(
        "uq_payment_allocations_tenant_id_id",
        "payment_allocations",
        ["tenant_id", "id"],
    )
    op.create_unique_constraint(
        "uq_payment_refunds_tenant_id_id",
        "payment_refunds",
        ["tenant_id", "id"],
    )
    op.create_unique_constraint(
        "uq_network_sessions_tenant_id_id",
        "network_sessions",
        ["tenant_id", "id"],
        schema="network",
    )
    op.drop_constraint(
        "ck_router_credentials_router_credential_type_valid",
        "router_credentials",
        schema="network",
        type_="check",
    )
    op.create_check_constraint(
        "ck_router_credentials_router_credential_type_valid",
        "router_credentials",
        "credential_type IN ('ROUTER_API', 'RADIUS_NAS_SECRET', 'RADIUS_COA_SECRET')",
        schema="network",
    )

    # 1. subscriptions
    op.create_table(
        "subscriptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("network_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("package_snapshot_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="PENDING_ACTIVATION",
        ),
        sa.Column(
            "validity_start_policy",
            sa.String(length=32),
            nullable=False,
            server_default="PAYMENT_CONFIRMATION",
        ),
        sa.Column("scheduled_start_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("activation_deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("data_allowance_bytes", sa.BigInteger(), nullable=True),
        sa.Column("data_used_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status_reason", sa.String(length=500), nullable=True),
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
            "status IN ('PENDING_ACTIVATION', 'READY_FOR_FIRST_USE', 'SCHEDULED', "
            "'ACTIVE', 'SUSPENDED', 'EXPIRED', 'REVOKED', 'CANCELLED')",
            name="ck_subscriptions_sub_status_valid",
        ),
        sa.CheckConstraint(
            "validity_start_policy IN "
            "('PAYMENT_CONFIRMATION', 'FIRST_AUTHENTICATION', 'SCHEDULED_START')",
            name="ck_subscriptions_sub_validity_policy_valid",
        ),
        sa.CheckConstraint("data_used_bytes >= 0", name="ck_subscriptions_sub_data_used_non_neg"),
        sa.CheckConstraint(
            "data_allowance_bytes IS NULL OR data_allowance_bytes > 0",
            name="ck_subscriptions_sub_data_allowance_pos",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_subscriptions_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name="fk_subscriptions_tenant_customer",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "network_account_id"],
            ["network_accounts.tenant_id", "network_accounts.id"],
            name="fk_subscriptions_tenant_account",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "package_snapshot_id"],
            ["package_snapshots.tenant_id", "package_snapshots.id"],
            name="fk_subscriptions_tenant_snapshot",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_subscriptions"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_subscriptions_tenant_id_id"),
    )
    op.create_index("ix_subscriptions_tenant_id", "subscriptions", ["tenant_id"])
    op.create_index("ix_subscriptions_customer_id", "subscriptions", ["customer_id"])
    op.create_index("ix_subscriptions_network_account_id", "subscriptions", ["network_account_id"])
    op.create_index("ix_subscriptions_status", "subscriptions", ["status"])
    op.create_index("ix_subscriptions_expires_at", "subscriptions", ["expires_at"])

    # 2. subscription_allocations
    op.create_table(
        "subscription_allocations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("subscription_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_allocation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("allocated_amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False, server_default="KES"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("allocated_amount > 0", name="ck_sub_alloc_amount_positive"),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_subscription_allocations_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "subscription_id"],
            ["subscriptions.tenant_id", "subscriptions.id"],
            name="fk_sub_alloc_tenant_subscription",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_allocation_id"],
            ["payment_allocations.tenant_id", "payment_allocations.id"],
            name="fk_sub_alloc_tenant_pay_alloc",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_subscription_allocations"),
        sa.UniqueConstraint(
            "tenant_id",
            "payment_allocation_id",
            name="uq_subscription_allocations_tenant_pay_alloc",
        ),
    )
    op.create_index(
        "ix_subscription_allocations_tenant_id", "subscription_allocations", ["tenant_id"]
    )
    op.create_index(
        "ix_subscription_allocations_subscription_id",
        "subscription_allocations",
        ["subscription_id"],
    )

    # 3. payment_refund_allocations (append-only immutable)
    op.create_table(
        "payment_refund_allocations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_refund_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_allocation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False, server_default="KES"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("amount > 0", name="ck_refund_alloc_amount_positive"),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_payment_refund_allocations_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_refund_id"],
            ["payment_refunds.tenant_id", "payment_refunds.id"],
            name="fk_refund_alloc_tenant_refund",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_allocation_id"],
            ["payment_allocations.tenant_id", "payment_allocations.id"],
            name="fk_refund_alloc_tenant_pay_alloc",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_payment_refund_allocations"),
    )
    op.create_index(
        "ix_payment_refund_allocations_tenant_id", "payment_refund_allocations", ["tenant_id"]
    )
    op.create_index(
        "ix_payment_refund_allocations_pay_alloc_id",
        "payment_refund_allocations",
        ["payment_allocation_id"],
    )

    # 4. accounting_event_receipts
    op.create_table(
        "accounting_event_receipts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("router_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_key", sa.String(length=128), nullable=False),
        sa.Column("tier", sa.String(length=8), nullable=False),
        sa.Column("confidence_level", sa.String(length=32), nullable=False),
        sa.Column("acct_status_type", sa.String(length=32), nullable=False),
        sa.Column("acct_session_id", sa.String(length=128), nullable=False),
        sa.Column("acct_unique_id", sa.String(length=128), nullable=True),
        sa.Column(
            "processing_status",
            sa.String(length=32),
            nullable=False,
            server_default="APPLIED",
        ),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "confidence_level IN ('DETERMINISTIC', 'BEST_EFFORT_HEURISTIC')",
            name="ck_acct_receipt_confidence_valid",
        ),
        sa.CheckConstraint(
            "processing_status IN ('APPLIED', 'DUPLICATE_DROPPED', 'STALE_AFTER_STOP', "
            "'STALE_OUT_OF_ORDER', 'STALE_START_BEFORE_STOP', 'QUARANTINED_AMBIGUOUS', "
            "'ZERO_DELTA_REPLAY')",
            name="ck_acct_receipt_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_accounting_event_receipts_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "router_id"],
            ["network.routers.tenant_id", "network.routers.id"],
            name="fk_acct_receipts_tenant_router",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_accounting_event_receipts"),
        sa.UniqueConstraint("tenant_id", "event_key", name="uq_acct_event_receipts_tenant_key"),
    )
    op.create_index(
        "ix_accounting_event_receipts_tenant_id", "accounting_event_receipts", ["tenant_id"]
    )

    # 5. subscription_usage_watermarks
    op.create_table(
        "subscription_usage_watermarks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("subscription_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("network_session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("session_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("session_ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_event_timestamp", sa.BigInteger(), nullable=True),
        sa.Column("last_acct_session_time", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("last_raw_in_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("last_raw_out_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("cumulative_in_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("cumulative_out_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("counter_reset_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_closed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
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
        sa.CheckConstraint("last_raw_in_bytes >= 0", name="ck_wm_raw_in_non_neg"),
        sa.CheckConstraint("last_raw_out_bytes >= 0", name="ck_wm_raw_out_non_neg"),
        sa.CheckConstraint("cumulative_in_bytes >= 0", name="ck_wm_cum_in_non_neg"),
        sa.CheckConstraint("cumulative_out_bytes >= 0", name="ck_wm_cum_out_non_neg"),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_sub_usage_wm_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "subscription_id"],
            ["subscriptions.tenant_id", "subscriptions.id"],
            name="fk_sub_wm_tenant_subscription",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "network_session_id"],
            ["network.network_sessions.tenant_id", "network.network_sessions.id"],
            name="fk_sub_wm_tenant_session",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_subscription_usage_watermarks"),
        sa.UniqueConstraint(
            "tenant_id",
            "subscription_id",
            "network_session_id",
            name="uq_sub_usage_wm_tenant_sub_sess",
        ),
    )
    op.create_index(
        "ix_subscription_usage_watermarks_tenant_id",
        "subscription_usage_watermarks",
        ["tenant_id"],
    )

    # 6. accounting_anomalies
    op.create_table(
        "accounting_anomalies",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("router_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("subscription_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("network_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("anomaly_type", sa.String(length=64), nullable=False),
        sa.Column("resolution_status", sa.String(length=20), nullable=False, server_default="OPEN"),
        sa.Column(
            "details_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("resolution_notes", sa.Text(), nullable=True),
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
            "anomaly_type IN ('UNRESOLVABLE_SESSION_IDENTITY', 'AMBIGUOUS_START_AFTER_STOP', "
            "'AMBIGUOUS_START_ON_OPEN_SESSION', 'AMBIGUOUS_COUNTER_REGRESSION', "
            "'GIGAWORDS_MISSING_SUSPECTED', 'LOW_FIDELITY_EVENT_IDENTITY', "
            "'TIER3_CROSS_BOUNDARY_ZERO_DELTA_REPLAY')",
            name="ck_acct_anomaly_type_valid",
        ),
        sa.CheckConstraint(
            "resolution_status IN ('OPEN', 'RESOLVED', 'DISMISSED')",
            name="ck_acct_anomaly_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_accounting_anomalies_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "router_id"],
            ["network.routers.tenant_id", "network.routers.id"],
            name="fk_acct_anomalies_tenant_router",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by_user_id"],
            ["users.id"],
            name="fk_accounting_anomalies_resolved_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_accounting_anomalies"),
    )
    op.create_index("ix_accounting_anomalies_tenant_id", "accounting_anomalies", ["tenant_id"])

    # 7. provisioning_jobs
    op.create_table(
        "provisioning_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("subscription_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("network_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("job_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING"),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column(
            "step_state_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column(
            "result_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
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
            "job_type IN ('ACTIVATE_RADIUS', 'REVOKE_RADIUS', 'DISCONNECT_SESSION', 'COA_UPDATE')",
            name="ck_prov_job_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'PARTIAL_RETRY', 'SUCCEEDED', "
            "'FAILED', 'DEAD_LETTER')",
            name="ck_prov_job_status_valid",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_prov_job_attempts_non_neg"),
        sa.CheckConstraint("max_attempts >= 1", name="ck_prov_job_max_attempts_pos"),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_provisioning_jobs_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "subscription_id"],
            ["subscriptions.tenant_id", "subscriptions.id"],
            name="fk_prov_jobs_tenant_subscription",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "network_session_id"],
            ["network.network_sessions.tenant_id", "network.network_sessions.id"],
            name="fk_prov_jobs_tenant_session",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_provisioning_jobs"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_provisioning_jobs_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_prov_jobs_tenant_idem"),
    )
    op.create_index("ix_provisioning_jobs_tenant_id", "provisioning_jobs", ["tenant_id"])
    op.create_index("ix_provisioning_jobs_status", "provisioning_jobs", ["status"])

    # 8. disconnect_attempts (append-only immutable)
    op.create_table(
        "disconnect_attempts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provisioning_job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("subscription_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("router_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("acct_session_id", sa.String(length=128), nullable=False),
        sa.Column("framed_ip_address", postgresql.INET(), nullable=True),
        sa.Column("outcome", sa.String(length=24), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "outcome IN ('ACKED', 'NAKED', 'TIMED_OUT', 'NETWORK_BLOCKED', 'ERROR')",
            name="ck_disc_att_outcome_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_disconnect_attempts_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "provisioning_job_id"],
            ["provisioning_jobs.tenant_id", "provisioning_jobs.id"],
            name="fk_disc_att_tenant_job",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "subscription_id"],
            ["subscriptions.tenant_id", "subscriptions.id"],
            name="fk_disc_att_tenant_subscription",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "router_id"],
            ["network.routers.tenant_id", "network.routers.id"],
            name="fk_disc_att_tenant_router",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_disconnect_attempts"),
    )
    op.create_index("ix_disconnect_attempts_tenant_id", "disconnect_attempts", ["tenant_id"])

    # 9. scheduler_tenant_queue (PII-free tenant-discovery index for SECURITY DEFINER helpers)
    op.create_table(
        "scheduler_tenant_queue",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("queue_kind", sa.String(length=32), nullable=False),
        sa.Column(
            "due_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "queue_kind IN ('OUTBOX_PENDING', 'SUBSCRIPTION_DUE')",
            name="ck_sched_queue_kind_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_scheduler_tenant_queue_tenant_id_tenants",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("tenant_id", "queue_kind", name="pk_scheduler_tenant_queue"),
    )
    op.create_index("ix_scheduler_tenant_queue_due_at", "scheduler_tenant_queue", ["due_at"])

    # 10. FORCE ROW LEVEL SECURITY on all M10 tenant tables
    for tbl in STANDARD_RLS_TABLES:
        op.execute(f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{tbl} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {tbl}_tenant_isolation ON public.{tbl}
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

    for tbl in APPEND_ONLY_RLS_TABLES:
        op.execute(f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{tbl} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {tbl}_select_isolation ON public.{tbl}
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
            CREATE POLICY {tbl}_insert_isolation ON public.{tbl}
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
            CREATE POLICY {tbl}_admin_delete ON public.{tbl}
            FOR DELETE
            USING (current_setting('app.platform_admin_mode', true) = 'true')
            """
        )

    # 11. Narrow SECURITY DEFINER tenant-discovery functions (fixed search_path, PUBLIC revoked).
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.app_list_tenants_with_pending_outbox(
            p_limit integer DEFAULT 100
        )
        RETURNS TABLE (tenant_id uuid)
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            SELECT q.tenant_id
            FROM public.scheduler_tenant_queue q
            WHERE q.queue_kind = 'OUTBOX_PENDING'
              AND q.due_at <= now()
            ORDER BY q.due_at ASC
            LIMIT LEAST(GREATEST(p_limit, 1), 1000);
        $$;
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.app_list_tenants_with_pending_outbox(integer) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION "
        "public.app_list_tenants_with_pending_outbox(integer) TO CURRENT_USER"
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.app_list_tenants_with_due_subscriptions(
            p_limit integer DEFAULT 100
        )
        RETURNS TABLE (tenant_id uuid)
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            SELECT q.tenant_id
            FROM public.scheduler_tenant_queue q
            WHERE q.queue_kind = 'SUBSCRIPTION_DUE'
              AND q.due_at <= now()
            ORDER BY q.due_at ASC
            LIMIT LEAST(GREATEST(p_limit, 1), 1000);
        $$;
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.app_list_tenants_with_due_subscriptions(integer) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION "
        "public.app_list_tenants_with_due_subscriptions(integer) TO CURRENT_USER"
    )

    # 12. Seed RBAC permissions for subscriptions
    op.execute("SELECT set_config('app.platform_admin_mode', 'true', true)")
    op.execute(
        """
        INSERT INTO public.permissions (id, code, description)
        VALUES
            ('a1000000-0000-0000-0000-000000000001', 'subscriptions.read',
             'Read subscriptions, usage, jobs, and accounting anomalies'),
            ('a1000000-0000-0000-0000-000000000002', 'subscriptions.manage',
             'Manage subscriptions, retries, and anomaly resolution'),
            ('a1000000-0000-0000-0000-000000000003', 'subscriptions.disconnect',
             'Trigger CoA/Disconnect for active subscriber sessions')
        ON CONFLICT (code) DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO public.role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM public.roles r
        JOIN public.permissions p
          ON p.code IN ('subscriptions.read', 'subscriptions.manage', 'subscriptions.disconnect')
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
            SELECT id FROM public.permissions
            WHERE code IN ('subscriptions.read', 'subscriptions.manage', 'subscriptions.disconnect')
        )
        """
    )
    op.execute(
        """
        DELETE FROM public.permissions
        WHERE code IN ('subscriptions.read', 'subscriptions.manage', 'subscriptions.disconnect')
        """
    )
    op.execute("SELECT set_config('app.platform_admin_mode', 'false', true)")
    op.execute("DROP FUNCTION IF EXISTS public.app_list_tenants_with_due_subscriptions(integer)")
    op.execute("DROP FUNCTION IF EXISTS public.app_list_tenants_with_pending_outbox(integer)")

    op.drop_table("scheduler_tenant_queue")
    op.drop_table("disconnect_attempts")
    op.drop_table("provisioning_jobs")
    op.drop_table("accounting_anomalies")
    op.drop_table("subscription_usage_watermarks")
    op.drop_table("accounting_event_receipts")
    op.drop_table("payment_refund_allocations")
    op.drop_table("subscription_allocations")
    op.drop_table("subscriptions")

    op.drop_constraint(
        "ck_router_credentials_router_credential_type_valid",
        "router_credentials",
        schema="network",
        type_="check",
    )
    op.create_check_constraint(
        "ck_router_credentials_router_credential_type_valid",
        "router_credentials",
        "credential_type IN ('ROUTER_API', 'RADIUS_NAS_SECRET')",
        schema="network",
    )
    op.drop_constraint(
        "uq_network_sessions_tenant_id_id",
        "network_sessions",
        schema="network",
        type_="unique",
    )
    op.drop_constraint("uq_payment_refunds_tenant_id_id", "payment_refunds", type_="unique")
    op.drop_constraint("uq_payment_allocations_tenant_id_id", "payment_allocations", type_="unique")
