"""Milestone 4: SaaS plans, tenant subscriptions, settings, domains, RLS, and RBAC catalog.

Revision ID: 20261126_0004
Revises: 20261126_0003
Create Date: 2026-11-26 23:30:00+00:00
"""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261126_0004"
down_revision: str | Sequence[str] | None = "20261126_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ADMIN_EXPR = "(current_setting('app.platform_admin_mode', true) = 'true')"
CURRENT_TENANT_EXPR = "NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
TENANT_ISOLATION_EXPR = f"{ADMIN_EXPR} OR (tenant_id = {CURRENT_TENANT_EXPR})"

BASELINE_PERMISSIONS: list[tuple[str, str]] = [
    ("tenants.read", "View current tenant profile, settings, and SaaS subscription"),
    ("tenants.manage", "Update tenant branding and business settings"),
    ("members.read", "View tenant staff memberships"),
    ("members.invite", "Invite staff members to the tenant"),
    ("members.manage", "Manage tenant staff memberships and roles"),
    ("roles.read", "View available roles and permissions"),
    ("roles.manage", "Manage custom tenant roles"),
    ("audit.read", "View tenant audit history"),
]

BASELINE_ROLES: dict[str, tuple[str, str, list[str]]] = {
    "isp_owner": (
        "ISP Owner",
        "Full operational control over the ISP tenant",
        [
            "tenants.read",
            "tenants.manage",
            "members.read",
            "members.invite",
            "members.manage",
            "roles.read",
            "roles.manage",
            "audit.read",
        ],
    ),
    "isp_admin": (
        "ISP Administrator",
        "Day-to-day ISP configuration and staff administration",
        [
            "tenants.read",
            "tenants.manage",
            "members.read",
            "members.invite",
            "roles.read",
            "audit.read",
        ],
    ),
    "network_admin": (
        "Network Administrator",
        "Manages network sites, routers, and access policies",
        ["tenants.read", "members.read", "roles.read"],
    ),
    "accountant": (
        "Accountant",
        "Reviews payments, reconciliation, and financial reports",
        ["tenants.read", "audit.read"],
    ),
    "customer_support": (
        "Customer Support",
        "Assists subscribers and reviews account status",
        ["tenants.read"],
    ),
    "agent": (
        "Agent",
        "Sells packages/vouchers and views permitted commissions",
        ["tenants.read"],
    ),
}


def upgrade() -> None:
    # 1. saas_plans (global catalog)
    op.create_table(
        "saas_plans",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("monthly_price", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False, server_default="KES"),
        sa.Column("max_routers", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("max_sites", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("max_active_subscribers", sa.Integer(), nullable=False, server_default="500"),
        sa.Column(
            "features_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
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
        sa.CheckConstraint("monthly_price >= 0", name="ck_saas_plans_saas_plan_price_non_negative"),
        sa.CheckConstraint("max_routers >= 1", name="ck_saas_plans_saas_plan_max_routers_positive"),
        sa.CheckConstraint("max_sites >= 1", name="ck_saas_plans_saas_plan_max_sites_positive"),
        sa.CheckConstraint(
            "max_active_subscribers >= 1",
            name="ck_saas_plans_saas_plan_max_subscribers_positive",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_saas_plans"),
        sa.UniqueConstraint("code", name="uq_saas_plans_code"),
    )
    op.create_index("ix_saas_plans_code", "saas_plans", ["code"], unique=True)

    # 2. tenant_subscriptions (tenant-owned, RLS-enforced)
    op.create_table(
        "tenant_subscriptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("saas_plan_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="TRIAL"),
        sa.Column(
            "starts_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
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
            "status IN ('TRIAL', 'ACTIVE', 'PAST_DUE', 'SUSPENDED', 'CANCELLED')",
            name="ck_tenant_subscriptions_tenant_subscription_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_tenant_subscriptions_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["saas_plan_id"],
            ["saas_plans.id"],
            name="fk_tenant_subscriptions_saas_plan_id_saas_plans",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tenant_subscriptions"),
    )
    op.create_index(
        "ix_tenant_subscriptions_tenant_id", "tenant_subscriptions", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_tenant_subscriptions_saas_plan_id",
        "tenant_subscriptions",
        ["saas_plan_id"],
        unique=False,
    )
    op.create_index(
        "ix_tenant_subscriptions_status", "tenant_subscriptions", ["status"], unique=False
    )

    # 3. tenant_settings (tenant-owned, RLS-enforced)
    op.create_table(
        "tenant_settings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("brand_name", sa.String(length=200), nullable=True),
        sa.Column("support_email", sa.String(length=320), nullable=True),
        sa.Column("support_phone_e164", sa.String(length=20), nullable=True),
        sa.Column("primary_color", sa.String(length=32), nullable=True),
        sa.Column("logo_url", sa.String(length=500), nullable=True),
        sa.Column("portal_welcome_message", sa.String(length=500), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_tenant_settings_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tenant_settings"),
        sa.UniqueConstraint("tenant_id", name="uq_tenant_settings_tenant_id"),
    )
    op.create_index("ix_tenant_settings_tenant_id", "tenant_settings", ["tenant_id"], unique=True)

    # 4. tenant_domains (tenant-owned, RLS-enforced)
    op.create_table(
        "tenant_domains",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("domain", sa.String(length=253), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_tenant_domains_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tenant_domains"),
        sa.UniqueConstraint("domain", name="uq_tenant_domains_domain"),
    )
    op.create_index("ix_tenant_domains_tenant_id", "tenant_domains", ["tenant_id"], unique=False)
    op.create_index("ix_tenant_domains_domain", "tenant_domains", ["domain"], unique=True)

    # 5. Enable and FORCE RLS on tenant-owned tables.
    #    tenant_subscriptions: tenants may SELECT their own subscription; writes require platform
    #    admin mode.
    op.execute("ALTER TABLE public.tenant_subscriptions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.tenant_subscriptions FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_subscriptions_select_policy ON public.tenant_subscriptions "
        f"FOR SELECT USING ({TENANT_ISOLATION_EXPR})"
    )
    op.execute(
        f"CREATE POLICY tenant_subscriptions_admin_write_policy ON public.tenant_subscriptions "
        f"FOR ALL USING ({ADMIN_EXPR}) WITH CHECK ({ADMIN_EXPR})"
    )

    for qualified_table, policy_name in [
        ("public.tenant_settings", "tenant_isolation_tenant_settings"),
        ("public.tenant_domains", "tenant_isolation_tenant_domains"),
    ]:
        op.execute(f"ALTER TABLE {qualified_table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {policy_name} ON {qualified_table} "
            f"FOR ALL USING ({TENANT_ISOLATION_EXPR}) WITH CHECK ({TENANT_ISOLATION_EXPR})"
        )

    # 6. Idempotently seed canonical RBAC permissions & global system roles.
    conn = op.get_bind()
    conn.execute(sa.text("SELECT set_config('app.platform_admin_mode', 'true', true)"))

    perm_ids: dict[str, str] = {}
    for code, desc in BASELINE_PERMISSIONS:
        row = conn.execute(
            sa.text("SELECT id FROM public.permissions WHERE code = :code"),
            {"code": code},
        ).fetchone()
        if row is not None:
            perm_ids[code] = str(row[0])
        else:
            new_id = str(uuid4())
            conn.execute(
                sa.text(
                    "INSERT INTO public.permissions (id, code, description) "
                    "VALUES (:id, :code, :desc)"
                ),
                {"id": new_id, "code": code, "desc": desc},
            )
            perm_ids[code] = new_id

    for role_code, (role_name, role_desc, perm_codes) in BASELINE_ROLES.items():
        row = conn.execute(
            sa.text(
                "SELECT id FROM public.roles WHERE tenant_id IS NULL AND code = :code"
            ),
            {"code": role_code},
        ).fetchone()
        if row is not None:
            role_id = str(row[0])
        else:
            role_id = str(uuid4())
            conn.execute(
                sa.text(
                    "INSERT INTO public.roles (id, tenant_id, code, name, description, is_system) "
                    "VALUES (:id, NULL, :code, :name, :desc, true)"
                ),
                {"id": role_id, "code": role_code, "name": role_name, "desc": role_desc},
            )

        for p_code in perm_codes:
            conn.execute(
                sa.text(
                    "INSERT INTO public.role_permissions (role_id, permission_id) "
                    "VALUES (:rid, :pid) ON CONFLICT DO NOTHING"
                ),
                {"rid": role_id, "pid": perm_ids[p_code]},
            )


def downgrade() -> None:
    for qualified_table, policy_name in [
        ("public.tenant_domains", "tenant_isolation_tenant_domains"),
        ("public.tenant_settings", "tenant_isolation_tenant_settings"),
    ]:
        op.execute(f"DROP POLICY IF EXISTS {policy_name} ON {qualified_table}")
        op.execute(f"ALTER TABLE {qualified_table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} DISABLE ROW LEVEL SECURITY")

    op.execute(
        "DROP POLICY IF EXISTS tenant_subscriptions_admin_write_policy "
        "ON public.tenant_subscriptions"
    )
    op.execute(
        "DROP POLICY IF EXISTS tenant_subscriptions_select_policy ON public.tenant_subscriptions"
    )
    op.execute("ALTER TABLE public.tenant_subscriptions NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.tenant_subscriptions DISABLE ROW LEVEL SECURITY")

    op.drop_table("tenant_domains")
    op.drop_table("tenant_settings")
    op.drop_table("tenant_subscriptions")
    op.drop_table("saas_plans")
