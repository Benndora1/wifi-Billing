"""Milestone 11.7.2: Operational incidents, append-only incident events, dual-scope RLS & RBAC.

Revision ID: 20261128_0016
Revises: 20261127_0015
Create Date: 2026-11-28 01:12:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261128_0016"
down_revision: str | None = "20261127_0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OWNER_SCOPE_EXPR = "COALESCE(tenant_id, '00000000-0000-0000-0000-000000000000'::uuid)"

# Dual-scope RLS predicate:
# - Platform admin mode: full visibility across TENANT and PLATFORM rows
# - Platform worker mode: strictly PLATFORM rows (tenant_id IS NULL) only — zero tenant access
# - Tenant mode: strictly TENANT rows matching app.current_tenant_id
_DUAL_SCOPE_RLS_PREDICATE = (
    "current_setting('app.platform_admin_mode', true) = 'true' "
    "OR ("
    "scope = 'PLATFORM' "
    "AND tenant_id IS NULL "
    "AND current_setting('app.platform_worker_mode', true) = 'true'"
    ") "
    "OR ("
    "scope = 'TENANT' "
    "AND NULLIF(current_setting('app.current_tenant_id', true), '') IS NOT NULL "
    "AND tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
    ")"
)


def upgrade() -> None:
    # ------------------------------------------------------------------
    # 1. public.operational_incidents (dual-scope mutable incident state)
    # ------------------------------------------------------------------
    op.create_table(
        "operational_incidents",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "owner_scope_key",
            postgresql.UUID(as_uuid=True),
            sa.Computed(_OWNER_SCOPE_EXPR, persisted=True),
            nullable=False,
        ),
        sa.Column("dedup_key", sa.String(length=220), nullable=False),
        sa.Column("source_subsystem", sa.String(length=32), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=120), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="OPEN"),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("summary", sa.String(length=1000), nullable=False),
        sa.Column(
            "evidence_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("occurrence_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "first_detected_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("clear_observation_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_clear_observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ack_sla_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolve_sla_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalation_level", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("assigned_to_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("resolution_notes", sa.Text(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("suppressed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("parent_incident_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_operational_incidents"),
        sa.UniqueConstraint(
            "id",
            "scope",
            "owner_scope_key",
            name="uq_operational_incidents_id_scope_owner",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="RESTRICT",
            name="fk_operational_incidents_tenant_id_tenants",
        ),
        sa.ForeignKeyConstraint(
            ["parent_incident_id", "scope", "owner_scope_key"],
            [
                "operational_incidents.id",
                "operational_incidents.scope",
                "operational_incidents.owner_scope_key",
            ],
            ondelete="RESTRICT",
            name="fk_operational_incidents_parent_scope_owner",
        ),
        sa.ForeignKeyConstraint(
            ["acknowledged_by_user_id"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_operational_incidents_ack_by_user",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_to_user_id"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_operational_incidents_assigned_user",
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by_user_id"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_operational_incidents_resolved_by_user",
        ),
        sa.ForeignKeyConstraint(
            ["closed_by_user_id"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_operational_incidents_closed_by_user",
        ),
        sa.CheckConstraint(
            "scope IN ('TENANT', 'PLATFORM')",
            name="oi_scope_valid",
        ),
        sa.CheckConstraint(
            "(scope = 'PLATFORM' AND tenant_id IS NULL) "
            "OR (scope = 'TENANT' AND tenant_id IS NOT NULL)",
            name="oi_scope_tenant_consistent",
        ),
        sa.CheckConstraint(
            "source_subsystem IN ('HEALTH', 'WORKER', 'QUEUE', 'NETWORK', "
            "'RADIUS', 'RECONCILIATION', 'RECOVERY')",
            name="oi_source_subsystem_valid",
        ),
        sa.CheckConstraint(
            "severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')",
            name="oi_severity_valid",
        ),
        sa.CheckConstraint(
            "status IN ('OPEN', 'ACKNOWLEDGED', 'INVESTIGATING', "
            "'RESOLVED', 'CLOSED', 'SUPPRESSED')",
            name="oi_status_valid",
        ),
        sa.CheckConstraint("occurrence_count >= 1", name="oi_occurrence_pos"),
        sa.CheckConstraint("clear_observation_count >= 0", name="oi_clear_obs_non_neg"),
        sa.CheckConstraint("escalation_level >= 0", name="oi_escalation_non_neg"),
    )
    op.create_index(
        "ix_operational_incidents_tenant_id",
        "operational_incidents",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "uq_incidents_active_dedup",
        "operational_incidents",
        ["scope", "owner_scope_key", "dedup_key"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('OPEN', 'ACKNOWLEDGED', 'INVESTIGATING', 'SUPPRESSED')"
        ),
    )
    op.create_index(
        "ix_incidents_owner_status_sev_seen",
        "operational_incidents",
        ["scope", "owner_scope_key", "status", "severity", "last_seen_at"],
        unique=False,
    )
    op.create_index(
        "ix_incidents_scope_status_ack_sla",
        "operational_incidents",
        ["scope", "status", "ack_sla_due_at"],
        unique=False,
    )
    op.create_index(
        "ix_incidents_scope_status_resolve_sla",
        "operational_incidents",
        ["scope", "status", "resolve_sla_due_at"],
        unique=False,
    )

    op.execute("ALTER TABLE public.operational_incidents ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.operational_incidents FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY operational_incidents_select ON public.operational_incidents "
        f"FOR SELECT USING ({_DUAL_SCOPE_RLS_PREDICATE})"
    )
    op.execute(
        f"CREATE POLICY operational_incidents_insert ON public.operational_incidents "
        f"FOR INSERT WITH CHECK ({_DUAL_SCOPE_RLS_PREDICATE})"
    )
    op.execute(
        f"CREATE POLICY operational_incidents_update ON public.operational_incidents "
        f"FOR UPDATE USING ({_DUAL_SCOPE_RLS_PREDICATE}) "
        f"WITH CHECK ({_DUAL_SCOPE_RLS_PREDICATE})"
    )

    # ------------------------------------------------------------------
    # 2. public.incident_events (strictly append-only incident timeline)
    # ------------------------------------------------------------------
    op.create_table(
        "incident_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "owner_scope_key",
            postgresql.UUID(as_uuid=True),
            sa.Computed(_OWNER_SCOPE_EXPR, persisted=True),
            nullable=False,
        ),
        sa.Column("incident_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("status_before", sa.String(length=24), nullable=True),
        sa.Column("status_after", sa.String(length=24), nullable=True),
        sa.Column("actor_type", sa.String(length=24), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_incident_events"),
        sa.UniqueConstraint(
            "id",
            "scope",
            "owner_scope_key",
            name="uq_incident_events_id_scope_owner",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="RESTRICT",
            name="fk_incident_events_tenant_id_tenants",
        ),
        sa.ForeignKeyConstraint(
            ["incident_id", "scope", "owner_scope_key"],
            [
                "operational_incidents.id",
                "operational_incidents.scope",
                "operational_incidents.owner_scope_key",
            ],
            ondelete="RESTRICT",
            name="fk_incident_events_incident_scope_owner",
        ),
        sa.CheckConstraint(
            "scope IN ('TENANT', 'PLATFORM')",
            name="ie_scope_valid",
        ),
        sa.CheckConstraint(
            "(scope = 'PLATFORM' AND tenant_id IS NULL) "
            "OR (scope = 'TENANT' AND tenant_id IS NOT NULL)",
            name="ie_scope_tenant_consistent",
        ),
        sa.CheckConstraint(
            "event_type IN ('DETECTED', 'REOCCURRED', 'SEVERITY_CHANGED', 'ACKNOWLEDGED', "
            "'INVESTIGATING', 'ASSIGNED', 'COMMENTED', 'SUPPRESSED', 'RESOLVED', "
            "'REOPENED', 'CLOSED', 'ESCALATED', 'LINKED_RECOVERY')",
            name="ie_event_type_valid",
        ),
        sa.CheckConstraint(
            "actor_type IN ('SYSTEM_WORKER', 'TENANT_USER', 'PLATFORM_ADMIN')",
            name="ie_actor_type_valid",
        ),
    )
    op.create_index(
        "ix_incident_events_tenant_id",
        "incident_events",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "ix_incident_events_incident_created",
        "incident_events",
        ["scope", "owner_scope_key", "incident_id", "created_at"],
        unique=False,
    )

    op.execute("ALTER TABLE public.incident_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.incident_events FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY incident_events_select ON public.incident_events "
        f"FOR SELECT USING ({_DUAL_SCOPE_RLS_PREDICATE})"
    )
    op.execute(
        f"CREATE POLICY incident_events_insert ON public.incident_events "
        f"FOR INSERT WITH CHECK ({_DUAL_SCOPE_RLS_PREDICATE})"
    )
    op.execute("REVOKE ALL ON public.incident_events FROM PUBLIC")
    op.execute("REVOKE DELETE, TRUNCATE ON public.incident_events FROM wiflow")
    op.execute("GRANT SELECT, INSERT ON public.incident_events TO wiflow")

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.prevent_incident_events_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'public.incident_events is append-only; % is not permitted', TG_OP
                USING ERRCODE = '55000';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_incident_events_no_update_delete
        BEFORE UPDATE OR DELETE ON public.incident_events
        FOR EACH ROW
        EXECUTE FUNCTION public.prevent_incident_events_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_incident_events_no_update_delete_stmt
        BEFORE UPDATE OR DELETE ON public.incident_events
        FOR EACH STATEMENT
        EXECUTE FUNCTION public.prevent_incident_events_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_incident_events_no_truncate
        BEFORE TRUNCATE ON public.incident_events
        FOR EACH STATEMENT
        EXECUTE FUNCTION public.prevent_incident_events_mutation()
        """
    )

    # ------------------------------------------------------------------
    # 3. Seed ops.incidents.manage RBAC permission (isp_owner, isp_admin)
    # ------------------------------------------------------------------
    op.execute("SELECT set_config('app.platform_admin_mode', 'true', true)")
    op.execute(
        """
        INSERT INTO public.permissions (id, code, description)
        VALUES
            ('b1100000-0000-0000-0000-000000000005', 'ops.incidents.manage',
             'Run tenant incident detection and manage incident lifecycle transitions')
        ON CONFLICT (code) DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO public.role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM public.roles r
        JOIN public.permissions p ON p.code = 'ops.incidents.manage'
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
            SELECT id FROM public.permissions WHERE code = 'ops.incidents.manage'
        )
        """
    )
    op.execute("DELETE FROM public.permissions WHERE code = 'ops.incidents.manage'")
    op.execute("SELECT set_config('app.platform_admin_mode', 'false', true)")

    op.execute("DROP TRIGGER IF EXISTS trg_incident_events_no_truncate ON public.incident_events")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_incident_events_no_update_delete_stmt ON public.incident_events"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_incident_events_no_update_delete ON public.incident_events"
    )
    op.drop_table("incident_events")
    op.execute("DROP FUNCTION IF EXISTS public.prevent_incident_events_mutation()")
    op.drop_table("operational_incidents")
