"""Milestone 5: customers, contacts, sites, accounts, bandwidth profiles, packages, snapshots.

Revision ID: 20261126_0005
Revises: 20261126_0004
Create Date: 2026-11-26 23:58:00+00:00
"""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261126_0005"
down_revision: str | Sequence[str] | None = "20261126_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ADMIN_EXPR = "(current_setting('app.platform_admin_mode', true) = 'true')"
CURRENT_TENANT_EXPR = "NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
TENANT_ISOLATION_EXPR = f"{ADMIN_EXPR} OR (tenant_id = {CURRENT_TENANT_EXPR})"

M5_PERMISSIONS: list[tuple[str, str]] = [
    ("customers.read", "View customers, contacts, and network accounts"),
    ("customers.manage", "Create and update customers, contacts, and network accounts"),
    ("network.sites.read", "View tenant network sites"),
    ("network.sites.manage", "Create and manage tenant network sites"),
    ("packages.read", "View bandwidth profiles, internet packages, and snapshots"),
    ("packages.manage", "Create and manage bandwidth profiles, internet packages, and snapshots"),
]

ROLE_PERM_MAP: dict[str, list[str]] = {
    "isp_owner": [p[0] for p in M5_PERMISSIONS],
    "isp_admin": [p[0] for p in M5_PERMISSIONS],
    "network_admin": ["network.sites.read", "network.sites.manage", "packages.read"],
    "customer_support": ["customers.read", "customers.manage", "packages.read"],
    "accountant": ["customers.read", "packages.read"],
    "agent": ["packages.read"],
}


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS network")

    # 1. network.network_sites
    op.create_table(
        "network_sites",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("location_description", sa.String(length=500), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="ACTIVE"),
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
            "status IN ('ACTIVE', 'INACTIVE', 'MAINTENANCE')",
            name="ck_network_sites_network_site_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_network_sites_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_network_sites"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_network_sites_tenant_code"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_network_sites_tenant_id_id"),
        schema="network",
    )
    op.create_index(
        "ix_network_network_sites_tenant_id",
        "network_sites",
        ["tenant_id"],
        unique=False,
        schema="network",
    )
    op.create_index(
        "ix_network_network_sites_code",
        "network_sites",
        ["code"],
        unique=False,
        schema="network",
    )

    # 2. public.customers
    op.create_table(
        "customers",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("customer_code", sa.String(length=64), nullable=True),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        sa.Column("primary_phone_e164", sa.String(length=20), nullable=True),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column(
            "customer_type", sa.String(length=20), nullable=False, server_default="REGISTERED"
        ),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="ACTIVE"),
        sa.Column("notes", sa.Text(), nullable=True),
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
            "customer_type IN ('REGISTERED', 'GUEST')",
            name="ck_customers_customer_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'SUSPENDED', 'CLOSED')",
            name="ck_customers_customer_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_customers_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_customers"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_customers_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "customer_code", name="uq_customers_tenant_code"),
    )
    op.create_index("ix_customers_tenant_id", "customers", ["tenant_id"], unique=False)
    op.create_index(
        "ix_customers_primary_phone_e164", "customers", ["primary_phone_e164"], unique=False
    )
    op.create_index("ix_customers_email", "customers", ["email"], unique=False)
    op.create_index("ix_customers_status", "customers", ["status"], unique=False)

    # 3. public.customer_contacts
    op.create_table(
        "customer_contacts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("contact_type", sa.String(length=20), nullable=False),
        sa.Column("value", sa.String(length=320), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.text("false")),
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
            "contact_type IN ('PHONE', 'EMAIL', 'WHATSAPP', 'OTHER')",
            name="ck_customer_contacts_customer_contact_type_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_customer_contacts_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name="fk_customer_contacts_tenant_customer",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_customer_contacts"),
    )
    op.create_index(
        "ix_customer_contacts_tenant_id", "customer_contacts", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_customer_contacts_customer_id", "customer_contacts", ["customer_id"], unique=False
    )

    # 4. public.network_accounts
    op.create_table(
        "network_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("account_type", sa.String(length=20), nullable=False, server_default="HOTSPOT"),
        sa.Column("username", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="ACTIVE"),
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
            "account_type IN ('HOTSPOT', 'PPPOE')",
            name="ck_network_accounts_network_account_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'SUSPENDED', 'DISABLED')",
            name="ck_network_accounts_network_account_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_network_accounts_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name="fk_network_accounts_tenant_customer",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "site_id"],
            ["network.network_sites.tenant_id", "network.network_sites.id"],
            name="fk_network_accounts_tenant_site",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_network_accounts"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_network_accounts_tenant_id_id"),
        sa.UniqueConstraint("username", name="uq_network_accounts_username"),
    )
    op.create_index(
        "ix_network_accounts_tenant_id", "network_accounts", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_network_accounts_customer_id", "network_accounts", ["customer_id"], unique=False
    )
    op.create_index("ix_network_accounts_site_id", "network_accounts", ["site_id"], unique=False)
    op.create_index("ix_network_accounts_username", "network_accounts", ["username"], unique=True)

    # 5. public.bandwidth_profiles
    op.create_table(
        "bandwidth_profiles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("download_kbps", sa.Integer(), nullable=False),
        sa.Column("upload_kbps", sa.Integer(), nullable=False),
        sa.Column("burst_download_kbps", sa.Integer(), nullable=True),
        sa.Column("burst_upload_kbps", sa.Integer(), nullable=True),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="8"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="ACTIVE"),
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
        sa.CheckConstraint("download_kbps > 0", name="ck_bandwidth_profiles_bw_download_positive"),
        sa.CheckConstraint("upload_kbps > 0", name="ck_bandwidth_profiles_bw_upload_positive"),
        sa.CheckConstraint(
            "burst_download_kbps IS NULL OR burst_download_kbps >= download_kbps",
            name="ck_bandwidth_profiles_bw_burst_download_valid",
        ),
        sa.CheckConstraint(
            "burst_upload_kbps IS NULL OR burst_upload_kbps >= upload_kbps",
            name="ck_bandwidth_profiles_bw_burst_upload_valid",
        ),
        sa.CheckConstraint(
            "priority BETWEEN 1 AND 8", name="ck_bandwidth_profiles_bw_priority_range"
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'ARCHIVED')", name="ck_bandwidth_profiles_bw_status_valid"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_bandwidth_profiles_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_bandwidth_profiles"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_bandwidth_profiles_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_bandwidth_profiles_tenant_code"),
    )
    op.create_index(
        "ix_bandwidth_profiles_tenant_id", "bandwidth_profiles", ["tenant_id"], unique=False
    )
    op.create_index("ix_bandwidth_profiles_code", "bandwidth_profiles", ["code"], unique=False)

    # 6. public.internet_packages
    op.create_table(
        "internet_packages",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bandwidth_profile_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("package_type", sa.String(length=20), nullable=False),
        sa.Column("price", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False, server_default="KES"),
        sa.Column("validity_minutes", sa.Integer(), nullable=True),
        sa.Column(
            "validity_start_policy",
            sa.String(length=32),
            nullable=False,
            server_default="PAYMENT_CONFIRMATION",
        ),
        sa.Column("data_allowance_mb", sa.BigInteger(), nullable=True),
        sa.Column("is_unlimited", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("fair_usage_policy", sa.Text(), nullable=True),
        sa.Column("concurrent_session_limit", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("renewal_policy", sa.String(length=20), nullable=False, server_default="MANUAL"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="ACTIVE"),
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
        sa.CheckConstraint("price >= 0", name="ck_internet_packages_pkg_price_non_negative"),
        sa.CheckConstraint(
            "package_type IN ('TIME_BASED', 'DATA_BASED', 'RECURRING', 'UNLIMITED')",
            name="ck_internet_packages_pkg_type_valid",
        ),
        sa.CheckConstraint(
            "validity_start_policy IN "
            "('PAYMENT_CONFIRMATION', 'FIRST_AUTHENTICATION', 'SCHEDULED_START')",
            name="ck_internet_packages_pkg_validity_start_policy_valid",
        ),
        sa.CheckConstraint(
            "renewal_policy IN ('MANUAL', 'AUTO_RENEW', 'NON_RENEWABLE')",
            name="ck_internet_packages_pkg_renewal_policy_valid",
        ),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'ACTIVE', 'ARCHIVED')",
            name="ck_internet_packages_pkg_status_valid",
        ),
        sa.CheckConstraint(
            "concurrent_session_limit >= 1",
            name="ck_internet_packages_pkg_session_limit_positive",
        ),
        sa.CheckConstraint("version >= 1", name="ck_internet_packages_pkg_version_positive"),
        sa.CheckConstraint(
            "validity_minutes IS NULL OR validity_minutes > 0",
            name="ck_internet_packages_pkg_validity_minutes_positive",
        ),
        sa.CheckConstraint(
            "data_allowance_mb IS NULL OR data_allowance_mb > 0",
            name="ck_internet_packages_pkg_data_allowance_positive",
        ),
        sa.CheckConstraint(
            "(package_type NOT IN ('TIME_BASED', 'RECURRING')) OR (validity_minutes IS NOT NULL)",
            name="ck_internet_packages_pkg_time_requires_validity",
        ),
        sa.CheckConstraint(
            "(package_type != 'DATA_BASED') OR "
            "(data_allowance_mb IS NOT NULL AND is_unlimited = false)",
            name="ck_internet_packages_pkg_data_requires_allowance",
        ),
        sa.CheckConstraint(
            "(is_unlimited = false) OR "
            "(data_allowance_mb IS NULL AND fair_usage_policy IS NOT NULL "
            "AND length(trim(fair_usage_policy)) > 0)",
            name="ck_internet_packages_pkg_unlimited_requires_fup",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_internet_packages_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "bandwidth_profile_id"],
            ["bandwidth_profiles.tenant_id", "bandwidth_profiles.id"],
            name="fk_internet_packages_tenant_bw_profile",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_internet_packages"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_internet_packages_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_internet_packages_tenant_code"),
    )
    op.create_index(
        "ix_internet_packages_tenant_id", "internet_packages", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_internet_packages_bandwidth_profile_id",
        "internet_packages",
        ["bandwidth_profile_id"],
        unique=False,
    )
    op.create_index("ix_internet_packages_code", "internet_packages", ["code"], unique=False)
    op.create_index("ix_internet_packages_status", "internet_packages", ["status"], unique=False)

    # 7. public.package_snapshots (append-only immutable snapshots!)
    op.create_table(
        "package_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("internet_package_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("package_version", sa.Integer(), nullable=False),
        sa.Column("package_name", sa.String(length=200), nullable=False),
        sa.Column("package_code", sa.String(length=64), nullable=False),
        sa.Column("package_type", sa.String(length=20), nullable=False),
        sa.Column("price", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("validity_minutes", sa.Integer(), nullable=True),
        sa.Column("validity_start_policy", sa.String(length=32), nullable=False),
        sa.Column("data_allowance_mb", sa.BigInteger(), nullable=True),
        sa.Column("is_unlimited", sa.Boolean(), nullable=False),
        sa.Column("fair_usage_policy", sa.Text(), nullable=True),
        sa.Column("concurrent_session_limit", sa.Integer(), nullable=False),
        sa.Column("renewal_policy", sa.String(length=20), nullable=False),
        sa.Column("bandwidth_profile_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bandwidth_profile_code", sa.String(length=64), nullable=False),
        sa.Column("download_kbps", sa.Integer(), nullable=False),
        sa.Column("upload_kbps", sa.Integer(), nullable=False),
        sa.Column("burst_download_kbps", sa.Integer(), nullable=True),
        sa.Column("burst_upload_kbps", sa.Integer(), nullable=True),
        sa.Column(
            "snapshot_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_package_snapshots_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "internet_package_id"],
            ["internet_packages.tenant_id", "internet_packages.id"],
            name="fk_package_snapshots_tenant_package",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_package_snapshots"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_package_snapshots_tenant_id_id"),
    )
    op.create_index(
        "ix_package_snapshots_tenant_id", "package_snapshots", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_package_snapshots_internet_package_id",
        "package_snapshots",
        ["internet_package_id"],
        unique=False,
    )

    # 8. Enable and FORCE RLS on all 7 tenant-owned tables.
    for qualified_table, policy_name in [
        ("network.network_sites", "tenant_isolation_network_sites"),
        ("public.customers", "tenant_isolation_customers"),
        ("public.customer_contacts", "tenant_isolation_customer_contacts"),
        ("public.network_accounts", "tenant_isolation_network_accounts"),
        ("public.bandwidth_profiles", "tenant_isolation_bandwidth_profiles"),
        ("public.internet_packages", "tenant_isolation_internet_packages"),
    ]:
        op.execute(f"ALTER TABLE {qualified_table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {policy_name} ON {qualified_table} "
            f"FOR ALL USING ({TENANT_ISOLATION_EXPR}) WITH CHECK ({TENANT_ISOLATION_EXPR})"
        )

    # package_snapshots: append-only immutability (NO UPDATE for anyone; DELETE admin-only).
    op.execute("ALTER TABLE public.package_snapshots ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.package_snapshots FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY package_snapshots_select_policy ON public.package_snapshots "
        f"FOR SELECT USING ({TENANT_ISOLATION_EXPR})"
    )
    op.execute(
        f"CREATE POLICY package_snapshots_insert_policy ON public.package_snapshots "
        f"FOR INSERT WITH CHECK ({TENANT_ISOLATION_EXPR})"
    )
    op.execute(
        f"CREATE POLICY package_snapshots_admin_delete_policy ON public.package_snapshots "
        f"FOR DELETE USING ({ADMIN_EXPR})"
    )

    # 9. Seed Milestone 5 RBAC permissions & attach to baseline system roles.
    conn = op.get_bind()
    conn.execute(sa.text("SELECT set_config('app.platform_admin_mode', 'true', true)"))

    perm_ids: dict[str, str] = {}
    for code, desc in M5_PERMISSIONS:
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

    for role_code, perm_codes in ROLE_PERM_MAP.items():
        role_row = conn.execute(
            sa.text("SELECT id FROM public.roles WHERE tenant_id IS NULL AND code = :code"),
            {"code": role_code},
        ).fetchone()
        if role_row is None:
            continue
        role_id = str(role_row[0])
        for p_code in perm_codes:
            conn.execute(
                sa.text(
                    "INSERT INTO public.role_permissions (role_id, permission_id) "
                    "VALUES (:rid, :pid) ON CONFLICT DO NOTHING"
                ),
                {"rid": role_id, "pid": perm_ids[p_code]},
            )


def downgrade() -> None:
    for policy in [
        "package_snapshots_admin_delete_policy",
        "package_snapshots_insert_policy",
        "package_snapshots_select_policy",
    ]:
        op.execute(f"DROP POLICY IF EXISTS {policy} ON public.package_snapshots")
    op.execute("ALTER TABLE public.package_snapshots NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.package_snapshots DISABLE ROW LEVEL SECURITY")

    for qualified_table, policy_name in [
        ("public.internet_packages", "tenant_isolation_internet_packages"),
        ("public.bandwidth_profiles", "tenant_isolation_bandwidth_profiles"),
        ("public.network_accounts", "tenant_isolation_network_accounts"),
        ("public.customer_contacts", "tenant_isolation_customer_contacts"),
        ("public.customers", "tenant_isolation_customers"),
        ("network.network_sites", "tenant_isolation_network_sites"),
    ]:
        op.execute(f"DROP POLICY IF EXISTS {policy_name} ON {qualified_table}")
        op.execute(f"ALTER TABLE {qualified_table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} DISABLE ROW LEVEL SECURITY")

    op.drop_table("package_snapshots")
    op.drop_table("internet_packages")
    op.drop_table("bandwidth_profiles")
    op.drop_table("network_accounts")
    op.drop_table("customer_contacts")
    op.drop_table("customers")
    op.drop_table("network_sites", schema="network")
    op.execute("DROP SCHEMA IF EXISTS network")
