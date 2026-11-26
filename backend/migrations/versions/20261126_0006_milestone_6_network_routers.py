"""Milestone 6: routers, encrypted router credentials, health metrics, RLS, and RBAC.

Revision ID: 20261126_0006
Revises: 20261126_0005
Create Date: 2026-11-27 00:10:00+00:00
"""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261126_0006"
down_revision: str | Sequence[str] | None = "20261126_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ADMIN_EXPR = "(current_setting('app.platform_admin_mode', true) = 'true')"
CURRENT_TENANT_EXPR = "NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
TENANT_ISOLATION_EXPR = f"{ADMIN_EXPR} OR (tenant_id = {CURRENT_TENANT_EXPR})"

M6_PERMISSIONS: list[tuple[str, str]] = [
    ("network.routers.read", "View registered routers and health metrics"),
    ("network.routers.manage", "Register routers and rotate router credentials"),
    ("network.routers.check", "Run router connectivity and identity health checks"),
]

ROLE_PERM_MAP: dict[str, list[str]] = {
    "isp_owner": [p[0] for p in M6_PERMISSIONS],
    "isp_admin": [p[0] for p in M6_PERMISSIONS],
    "network_admin": [p[0] for p in M6_PERMISSIONS],
    "customer_support": ["network.routers.read"],
}


def upgrade() -> None:
    # 1. network.routers
    op.create_table(
        "routers",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("vendor", sa.String(length=32), nullable=False, server_default="MIKROTIK"),
        sa.Column("model", sa.String(length=120), nullable=True),
        sa.Column("routeros_version", sa.String(length=64), nullable=True),
        sa.Column("management_host", sa.String(length=255), nullable=False),
        sa.Column("management_port", sa.Integer(), nullable=False, server_default="8729"),
        sa.Column("use_tls", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("identity_name", sa.String(length=128), nullable=True),
        sa.Column("nas_identifier", sa.String(length=128), nullable=False),
        sa.Column("nas_ip_address", postgresql.INET(), nullable=True),
        sa.Column("coa_port", sa.Integer(), nullable=False, server_default="3799"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="REGISTERED"),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_health_check_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_health_error", sa.String(length=500), nullable=True),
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
        sa.CheckConstraint("vendor IN ('MIKROTIK')", name="ck_routers_router_vendor_valid"),
        sa.CheckConstraint(
            "status IN ('REGISTERED', 'ONLINE', 'DEGRADED', 'OFFLINE', 'MAINTENANCE')",
            name="ck_routers_router_status_valid",
        ),
        sa.CheckConstraint(
            "management_port BETWEEN 1 AND 65535", name="ck_routers_router_mgmt_port_valid"
        ),
        sa.CheckConstraint("coa_port BETWEEN 1 AND 65535", name="ck_routers_router_coa_port_valid"),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_routers_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "site_id"],
            ["network.network_sites.tenant_id", "network.network_sites.id"],
            name="fk_routers_tenant_site",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_routers"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_routers_tenant_id_id"),
        sa.UniqueConstraint("nas_identifier", name="uq_routers_nas_identifier"),
        schema="network",
    )
    op.create_index(
        "ix_network_routers_tenant_id", "routers", ["tenant_id"], unique=False, schema="network"
    )
    op.create_index(
        "ix_network_routers_site_id", "routers", ["site_id"], unique=False, schema="network"
    )
    op.create_index(
        "ix_network_routers_nas_identifier",
        "routers",
        ["nas_identifier"],
        unique=True,
        schema="network",
    )
    op.create_index(
        "ix_network_routers_status", "routers", ["status"], unique=False, schema="network"
    )

    # 2. network.router_credentials (AES-256-GCM encrypted secrets)
    op.create_table(
        "router_credentials",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("router_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("credential_type", sa.String(length=32), nullable=False),
        sa.Column("username", sa.String(length=128), nullable=True),
        sa.Column("secret_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("secret_nonce", sa.LargeBinary(), nullable=False),
        sa.Column("key_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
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
            "credential_type IN ('ROUTER_API', 'RADIUS_NAS_SECRET')",
            name="ck_router_credentials_router_credential_type_valid",
        ),
        sa.CheckConstraint(
            "(credential_type != 'ROUTER_API') OR "
            "(username IS NOT NULL AND length(trim(username)) > 0)",
            name="ck_router_credentials_router_api_requires_username",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_router_credentials_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "router_id"],
            ["network.routers.tenant_id", "network.routers.id"],
            name="fk_router_credentials_tenant_router",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_router_credentials"),
        schema="network",
    )
    op.create_index(
        "ix_network_router_credentials_tenant_id",
        "router_credentials",
        ["tenant_id"],
        unique=False,
        schema="network",
    )
    op.create_index(
        "ix_network_router_credentials_router_id",
        "router_credentials",
        ["router_id"],
        unique=False,
        schema="network",
    )
    op.create_index(
        "uq_router_credentials_active_type",
        "router_credentials",
        ["router_id", "credential_type"],
        unique=True,
        postgresql_where=sa.text("is_active = true"),
        schema="network",
    )

    # 3. network.router_health_metrics
    op.create_table(
        "router_health_metrics",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("router_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("cpu_load_pct", sa.Integer(), nullable=True),
        sa.Column("memory_used_pct", sa.Integer(), nullable=True),
        sa.Column("uptime_seconds", sa.BigInteger(), nullable=True),
        sa.Column("reported_identity", sa.String(length=128), nullable=True),
        sa.Column("reported_version", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column(
            "checked_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('ONLINE', 'DEGRADED', 'OFFLINE')",
            name="ck_router_health_metrics_router_health_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_router_health_metrics_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "router_id"],
            ["network.routers.tenant_id", "network.routers.id"],
            name="fk_router_health_metrics_tenant_router",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_router_health_metrics"),
        schema="network",
    )
    op.create_index(
        "ix_network_router_health_metrics_tenant_id",
        "router_health_metrics",
        ["tenant_id"],
        unique=False,
        schema="network",
    )
    op.create_index(
        "ix_network_router_health_metrics_router_id",
        "router_health_metrics",
        ["router_id"],
        unique=False,
        schema="network",
    )
    op.create_index(
        "ix_network_router_health_metrics_checked_at",
        "router_health_metrics",
        ["checked_at"],
        unique=False,
        schema="network",
    )

    # 4. Enable and FORCE RLS on all 3 tables.
    for qualified_table, policy_name in [
        ("network.routers", "tenant_isolation_routers"),
        ("network.router_credentials", "tenant_isolation_router_credentials"),
        ("network.router_health_metrics", "tenant_isolation_router_health_metrics"),
    ]:
        op.execute(f"ALTER TABLE {qualified_table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {policy_name} ON {qualified_table} "
            f"FOR ALL USING ({TENANT_ISOLATION_EXPR}) WITH CHECK ({TENANT_ISOLATION_EXPR})"
        )

    # 5. Seed Milestone 6 RBAC permissions.
    conn = op.get_bind()
    conn.execute(sa.text("SELECT set_config('app.platform_admin_mode', 'true', true)"))

    perm_ids: dict[str, str] = {}
    for code, desc in M6_PERMISSIONS:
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
    for qualified_table, policy_name in [
        ("network.router_health_metrics", "tenant_isolation_router_health_metrics"),
        ("network.router_credentials", "tenant_isolation_router_credentials"),
        ("network.routers", "tenant_isolation_routers"),
    ]:
        op.execute(f"DROP POLICY IF EXISTS {policy_name} ON {qualified_table}")
        op.execute(f"ALTER TABLE {qualified_table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} DISABLE ROW LEVEL SECURITY")

    op.drop_table("router_health_metrics", schema="network")
    op.drop_table("router_credentials", schema="network")
    op.drop_table("routers", schema="network")
