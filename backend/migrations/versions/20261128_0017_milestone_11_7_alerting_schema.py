"""Milestone 11.7.4.1: Alert channels, durable incident notifications, dual-scope RLS & RBAC.

Revision ID: 20261128_0017
Revises: 20261128_0016
Create Date: 2026-11-28 08:26:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261128_0017"
down_revision: str | None = "20261128_0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OWNER_SCOPE_EXPR = "COALESCE(tenant_id, '00000000-0000-0000-0000-000000000000'::uuid)"

# Dual-scope RLS predicate matching migration 20261128_0016:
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
    # 1. public.alert_channels (dual-scope alert routing & encrypted secrets)
    # ------------------------------------------------------------------
    op.create_table(
        "alert_channels",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "owner_scope_key",
            postgresql.UUID(as_uuid=True),
            sa.Computed(_OWNER_SCOPE_EXPR, persisted=True),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("channel_type", sa.String(length=24), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("min_severity", sa.String(length=16), nullable=False, server_default="MEDIUM"),
        sa.Column(
            "subsystems_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "config_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("secret_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("secret_nonce", sa.LargeBinary(), nullable=True),
        sa.Column("secret_key_version", sa.Integer(), nullable=True),
        sa.Column("secret_purpose", sa.String(length=40), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_alert_channels"),
        sa.UniqueConstraint(
            "id",
            "scope",
            "owner_scope_key",
            name="uq_alert_channels_id_scope_owner",
        ),
        sa.UniqueConstraint(
            "scope",
            "owner_scope_key",
            "name",
            name="uq_alert_channels_owner_name",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="RESTRICT",
            name="fk_alert_channels_tenant_id_tenants",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_alert_channels_created_by_user",
        ),
        sa.CheckConstraint("scope IN ('TENANT', 'PLATFORM')", name="ac_scope_valid"),
        sa.CheckConstraint(
            "(scope = 'PLATFORM' AND tenant_id IS NULL) "
            "OR (scope = 'TENANT' AND tenant_id IS NOT NULL)",
            name="ac_scope_tenant_consistent",
        ),
        sa.CheckConstraint(
            "channel_type IN ('IN_APP', 'WEBHOOK', 'EMAIL', 'SMS')",
            name="ac_channel_type_valid",
        ),
        sa.CheckConstraint(
            "min_severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')",
            name="ac_min_severity_valid",
        ),
        sa.CheckConstraint(
            "("
            "secret_ciphertext IS NULL AND secret_nonce IS NULL "
            "AND secret_key_version IS NULL AND secret_purpose IS NULL"
            ") OR ("
            "secret_ciphertext IS NOT NULL AND secret_nonce IS NOT NULL "
            "AND secret_key_version IS NOT NULL AND secret_key_version >= 1 "
            "AND secret_purpose IS NOT NULL AND length(trim(secret_purpose)) > 0"
            ")",
            name="ac_secret_fields_consistent",
        ),
    )
    op.create_index("ix_alert_channels_tenant_id", "alert_channels", ["tenant_id"], unique=False)
    op.create_index(
        "ix_alert_channels_owner_enabled",
        "alert_channels",
        ["scope", "owner_scope_key", "is_enabled"],
        unique=False,
    )

    op.execute("ALTER TABLE public.alert_channels ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.alert_channels FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY alert_channels_select ON public.alert_channels "
        f"FOR SELECT USING ({_DUAL_SCOPE_RLS_PREDICATE})"
    )
    op.execute(
        f"CREATE POLICY alert_channels_insert ON public.alert_channels "
        f"FOR INSERT WITH CHECK ({_DUAL_SCOPE_RLS_PREDICATE})"
    )
    op.execute(
        f"CREATE POLICY alert_channels_update ON public.alert_channels "
        f"FOR UPDATE USING ({_DUAL_SCOPE_RLS_PREDICATE}) "
        f"WITH CHECK ({_DUAL_SCOPE_RLS_PREDICATE})"
    )
    op.execute(
        f"CREATE POLICY alert_channels_delete ON public.alert_channels "
        f"FOR DELETE USING ({_DUAL_SCOPE_RLS_PREDICATE})"
    )

    # ------------------------------------------------------------------
    # 2. public.incident_notifications (durable delivery queue & ledger)
    # ------------------------------------------------------------------
    op.create_table(
        "incident_notifications",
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
        sa.Column("channel_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("idempotency_key", sa.String(length=220), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING"),
        sa.Column(
            "payload_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivery_epoch", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("last_http_status", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        # Shared team NOC inbox acknowledgement for IN_APP notifications.
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_incident_notifications"),
        sa.UniqueConstraint(
            "scope",
            "owner_scope_key",
            "channel_id",
            "idempotency_key",
            name="uq_incident_notifications_owner_channel_idem",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="RESTRICT",
            name="fk_incident_notifications_tenant_id_tenants",
        ),
        sa.ForeignKeyConstraint(
            ["incident_id", "scope", "owner_scope_key"],
            [
                "operational_incidents.id",
                "operational_incidents.scope",
                "operational_incidents.owner_scope_key",
            ],
            ondelete="RESTRICT",
            name="fk_incident_notifications_incident_scope_owner",
        ),
        sa.ForeignKeyConstraint(
            ["channel_id", "scope", "owner_scope_key"],
            [
                "alert_channels.id",
                "alert_channels.scope",
                "alert_channels.owner_scope_key",
            ],
            ondelete="RESTRICT",
            name="fk_incident_notifications_channel_scope_owner",
        ),
        sa.ForeignKeyConstraint(
            ["read_by_user_id"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_incident_notifications_read_by_user",
        ),
        sa.CheckConstraint("scope IN ('TENANT', 'PLATFORM')", name="in_scope_valid"),
        sa.CheckConstraint(
            "(scope = 'PLATFORM' AND tenant_id IS NULL) "
            "OR (scope = 'TENANT' AND tenant_id IS NOT NULL)",
            name="in_scope_tenant_consistent",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'PROCESSING', 'SENT', "
            "'RETRY_SCHEDULED', 'DEAD_LETTER', 'SUPPRESSED')",
            name="in_status_valid",
        ),
        sa.CheckConstraint("attempts >= 0", name="in_attempts_non_neg"),
        sa.CheckConstraint("max_attempts >= 1", name="in_max_attempts_pos"),
        sa.CheckConstraint("delivery_epoch >= 0", name="in_delivery_epoch_non_neg"),
    )
    op.create_index(
        "ix_incident_notifications_tenant_id",
        "incident_notifications",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "ix_incident_notifications_due",
        "incident_notifications",
        ["scope", "owner_scope_key", "status", "next_attempt_at"],
        unique=False,
    )
    op.create_index(
        "ix_incident_notifications_incident_created",
        "incident_notifications",
        ["scope", "owner_scope_key", "incident_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_incident_notifications_channel_created",
        "incident_notifications",
        ["scope", "owner_scope_key", "channel_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_incident_notifications_inapp_unread",
        "incident_notifications",
        ["scope", "owner_scope_key", "created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'SENT' AND read_at IS NULL"),
    )

    op.execute("ALTER TABLE public.incident_notifications ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.incident_notifications FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY incident_notifications_select ON public.incident_notifications "
        f"FOR SELECT USING ({_DUAL_SCOPE_RLS_PREDICATE})"
    )
    op.execute(
        f"CREATE POLICY incident_notifications_insert ON public.incident_notifications "
        f"FOR INSERT WITH CHECK ({_DUAL_SCOPE_RLS_PREDICATE})"
    )
    op.execute(
        f"CREATE POLICY incident_notifications_update ON public.incident_notifications "
        f"FOR UPDATE USING ({_DUAL_SCOPE_RLS_PREDICATE}) "
        f"WITH CHECK ({_DUAL_SCOPE_RLS_PREDICATE})"
    )
    # No DELETE policy on incident_notifications so delivery audit history is preserved.

    # ------------------------------------------------------------------
    # 3. Seed ops.alerts.manage RBAC permission (isp_owner ONLY)
    # ------------------------------------------------------------------
    op.execute("SELECT set_config('app.platform_admin_mode', 'true', true)")
    op.execute(
        """
        INSERT INTO public.permissions (id, code, description)
        VALUES
            ('b1100000-0000-0000-0000-000000000006', 'ops.alerts.manage',
             'Configure tenant alert channels and manage alert notification settings')
        ON CONFLICT (code) DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO public.role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM public.roles r
        JOIN public.permissions p ON p.code = 'ops.alerts.manage'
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
            SELECT id FROM public.permissions WHERE code = 'ops.alerts.manage'
        )
        """
    )
    op.execute("DELETE FROM public.permissions WHERE code = 'ops.alerts.manage'")
    op.execute("SELECT set_config('app.platform_admin_mode', 'false', true)")

    op.drop_table("incident_notifications")
    op.drop_table("alert_channels")
