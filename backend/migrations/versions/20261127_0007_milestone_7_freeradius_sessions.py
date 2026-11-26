"""Milestone 7: FreeRADIUS SQL schema, network sessions, usage aggregates, and RLS.

Revision ID: 20261127_0007
Revises: 20261126_0006
Create Date: 2026-11-27 00:36:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261127_0007"
down_revision: str | Sequence[str] | None = "20261126_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ADMIN_EXPR = "(current_setting('app.platform_admin_mode', true) = 'true')"
CURRENT_TENANT_EXPR = "NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
TENANT_ISOLATION_EXPR = f"{ADMIN_EXPR} OR (tenant_id = {CURRENT_TENANT_EXPR})"
RADIUS_ISOLATION_EXPR = f"(current_user = 'wiflow_radius') OR {TENANT_ISOLATION_EXPR}"


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS radius")

    # 1. radius.nas
    op.create_table(
        "nas",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("nasname", sa.String(length=128), nullable=False),
        sa.Column("shortname", sa.String(length=32), nullable=False),
        sa.Column("type", sa.String(length=30), nullable=False, server_default="other"),
        sa.Column("ports", sa.Integer(), nullable=True),
        sa.Column("secret", sa.String(length=255), nullable=False),
        sa.Column("server", sa.String(length=64), nullable=True),
        sa.Column("community", sa.String(length=50), nullable=True),
        sa.Column("description", sa.String(length=200), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("router_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_nas_tenant_id_tenants", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["router_id"],
            ["network.routers.id"],
            name="fk_nas_router_id_routers",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_nas"),
        sa.UniqueConstraint("nasname", name="uq_nas_nasname"),
        sa.UniqueConstraint("router_id", name="uq_nas_router_id"),
        schema="radius",
    )
    op.create_index("ix_radius_nas_nasname", "nas", ["nasname"], unique=True, schema="radius")
    op.create_index("ix_radius_nas_tenant_id", "nas", ["tenant_id"], unique=False, schema="radius")

    # 2. radius.radcheck & radius.radreply
    for tbl, default_op in [("radcheck", ":="), ("radreply", "=")]:
        op.create_table(
            tbl,
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("username", sa.String(length=128), nullable=False),
            sa.Column("attribute", sa.String(length=64), nullable=False),
            sa.Column("op", sa.String(length=2), nullable=False, server_default=default_op),
            sa.Column("value", sa.String(length=253), nullable=False),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("network_account_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.ForeignKeyConstraint(
                ["tenant_id"],
                ["tenants.id"],
                name=f"fk_{tbl}_tenant_id_tenants",
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["network_account_id"],
                ["network_accounts.id"],
                name=f"fk_{tbl}_network_account_id_network_accounts",
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("id", name=f"pk_{tbl}"),
            schema="radius",
        )
        op.create_index(
            f"ix_radius_{tbl}_username", tbl, ["username"], unique=False, schema="radius"
        )
        op.create_index(
            f"ix_radius_{tbl}_tenant_id", tbl, ["tenant_id"], unique=False, schema="radius"
        )

    # 3. radius.radgroupcheck, radgroupreply, radusergroup
    for tbl, default_op in [("radgroupcheck", ":="), ("radgroupreply", "=")]:
        op.create_table(
            tbl,
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("groupname", sa.String(length=64), nullable=False),
            sa.Column("attribute", sa.String(length=64), nullable=False),
            sa.Column("op", sa.String(length=2), nullable=False, server_default=default_op),
            sa.Column("value", sa.String(length=253), nullable=False),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["tenant_id"],
                ["tenants.id"],
                name=f"fk_{tbl}_tenant_id_tenants",
                ondelete="RESTRICT",
            ),
            sa.PrimaryKeyConstraint("id", name=f"pk_{tbl}"),
            schema="radius",
        )
        op.create_index(
            f"ix_radius_{tbl}_groupname", tbl, ["groupname"], unique=False, schema="radius"
        )

    op.create_table(
        "radusergroup",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("username", sa.String(length=128), nullable=False),
        sa.Column("groupname", sa.String(length=64), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_radusergroup_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_radusergroup"),
        schema="radius",
    )
    op.create_index(
        "ix_radius_radusergroup_username",
        "radusergroup",
        ["username"],
        unique=False,
        schema="radius",
    )

    # 4. radius.radacct
    op.create_table(
        "radacct",
        sa.Column("radacctid", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("acctsessionid", sa.String(length=64), nullable=False),
        sa.Column("acctuniqueid", sa.String(length=64), nullable=False),
        sa.Column("username", sa.String(length=128), nullable=False),
        sa.Column("realm", sa.String(length=64), nullable=True),
        sa.Column("nasipaddress", postgresql.INET(), nullable=False),
        sa.Column("nasportid", sa.String(length=32), nullable=True),
        sa.Column("nasporttype", sa.String(length=32), nullable=True),
        sa.Column("acctstarttime", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acctupdatetime", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acctstoptime", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acctsessiontime", sa.BigInteger(), nullable=True),
        sa.Column("acctinputoctets", sa.BigInteger(), nullable=True),
        sa.Column("acctoutputoctets", sa.BigInteger(), nullable=True),
        sa.Column("calledstationid", sa.String(length=50), nullable=True),
        sa.Column("callingstationid", sa.String(length=50), nullable=True),
        sa.Column("acctterminatecause", sa.String(length=32), nullable=True),
        sa.Column("framedipaddress", postgresql.INET(), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_radacct_tenant_id_tenants", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("radacctid", name="pk_radacct"),
        sa.UniqueConstraint("acctuniqueid", name="uq_radacct_acctuniqueid"),
        schema="radius",
    )
    op.create_index(
        "ix_radius_radacct_username", "radacct", ["username"], unique=False, schema="radius"
    )
    op.create_index(
        "ix_radius_radacct_tenant_id", "radacct", ["tenant_id"], unique=False, schema="radius"
    )

    # 5. radius.radpostauth
    op.create_table(
        "radpostauth",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("username", sa.String(length=128), nullable=False),
        sa.Column("reply", sa.String(length=32), nullable=False),
        sa.Column(
            "authdate",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("nas_identifier", sa.String(length=128), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_radpostauth_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_radpostauth"),
        schema="radius",
    )
    op.create_index(
        "ix_radius_radpostauth_username", "radpostauth", ["username"], unique=False, schema="radius"
    )

    # 6. network.network_sessions
    op.create_table(
        "network_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("router_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("network_account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("acct_unique_id", sa.String(length=64), nullable=False),
        sa.Column("acct_session_id", sa.String(length=64), nullable=False),
        sa.Column("username", sa.String(length=128), nullable=False),
        sa.Column("nas_ip_address", postgresql.INET(), nullable=False),
        sa.Column("framed_ip_address", postgresql.INET(), nullable=True),
        sa.Column("mac_address", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="ACTIVE"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_interim_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("session_duration_seconds", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("input_octets", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("output_octets", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("termination_cause", sa.String(length=64), nullable=True),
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
            "status IN ('ACTIVE', 'CLOSED')",
            name="ck_network_sessions_network_session_status_valid",
        ),
        sa.CheckConstraint(
            "input_octets >= 0",
            name="ck_network_sessions_network_session_in_non_negative",
        ),
        sa.CheckConstraint(
            "output_octets >= 0",
            name="ck_network_sessions_network_session_out_non_negative",
        ),
        sa.CheckConstraint(
            "session_duration_seconds >= 0",
            name="ck_network_sessions_network_session_dur_non_negative",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_network_sessions_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "router_id"],
            ["network.routers.tenant_id", "network.routers.id"],
            name="fk_network_sessions_tenant_router",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "network_account_id"],
            ["network_accounts.tenant_id", "network_accounts.id"],
            name="fk_network_sessions_tenant_account",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_network_sessions"),
        sa.UniqueConstraint(
            "tenant_id", "acct_unique_id", name="uq_network_sessions_tenant_acct"
        ),
        schema="network",
    )
    op.create_index(
        "ix_network_network_sessions_tenant_id",
        "network_sessions",
        ["tenant_id"],
        unique=False,
        schema="network",
    )
    op.create_index(
        "ix_network_network_sessions_username",
        "network_sessions",
        ["username"],
        unique=False,
        schema="network",
    )

    # 7. network.usage_aggregates
    op.create_table(
        "usage_aggregates",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("network_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_date", sa.Date(), nullable=False),
        sa.Column("total_input_octets", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("total_output_octets", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("total_session_seconds", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("session_count", sa.Integer(), nullable=False, server_default="0"),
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
            "total_input_octets >= 0", name="ck_usage_aggregates_usage_agg_in_non_negative"
        ),
        sa.CheckConstraint(
            "total_output_octets >= 0", name="ck_usage_aggregates_usage_agg_out_non_negative"
        ),
        sa.CheckConstraint(
            "total_session_seconds >= 0", name="ck_usage_aggregates_usage_agg_dur_non_negative"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_usage_aggregates_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "network_account_id"],
            ["network_accounts.tenant_id", "network_accounts.id"],
            name="fk_usage_aggregates_tenant_account",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_usage_aggregates"),
        sa.UniqueConstraint(
            "tenant_id",
            "network_account_id",
            "period_date",
            name="uq_usage_aggregates_tenant_acct_day",
        ),
        schema="network",
    )
    op.create_index(
        "ix_network_usage_aggregates_tenant_id",
        "usage_aggregates",
        ["tenant_id"],
        unique=False,
        schema="network",
    )

    # 8. Enable and FORCE RLS on network_sessions, usage_aggregates, and all radius.* tables.
    for qualified_table, policy_name in [
        ("network.network_sessions", "tenant_isolation_network_sessions"),
        ("network.usage_aggregates", "tenant_isolation_usage_aggregates"),
    ]:
        op.execute(f"ALTER TABLE {qualified_table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {policy_name} ON {qualified_table} "
            f"FOR ALL USING ({TENANT_ISOLATION_EXPR}) WITH CHECK ({TENANT_ISOLATION_EXPR})"
        )

    for qualified_table, policy_name in [
        ("radius.nas", "radius_isolation_nas"),
        ("radius.radcheck", "radius_isolation_radcheck"),
        ("radius.radreply", "radius_isolation_radreply"),
        ("radius.radgroupcheck", "radius_isolation_radgroupcheck"),
        ("radius.radgroupreply", "radius_isolation_radgroupreply"),
        ("radius.radusergroup", "radius_isolation_radusergroup"),
        ("radius.radacct", "radius_isolation_radacct"),
        ("radius.radpostauth", "radius_isolation_radpostauth"),
    ]:
        op.execute(f"ALTER TABLE {qualified_table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {policy_name} ON {qualified_table} "
            f"FOR ALL USING ({RADIUS_ISOLATION_EXPR}) WITH CHECK ({RADIUS_ISOLATION_EXPR})"
        )


def downgrade() -> None:
    for qualified_table, policy_name in [
        ("radius.radpostauth", "radius_isolation_radpostauth"),
        ("radius.radacct", "radius_isolation_radacct"),
        ("radius.radusergroup", "radius_isolation_radusergroup"),
        ("radius.radgroupreply", "radius_isolation_radgroupreply"),
        ("radius.radgroupcheck", "radius_isolation_radgroupcheck"),
        ("radius.radreply", "radius_isolation_radreply"),
        ("radius.radcheck", "radius_isolation_radcheck"),
        ("radius.nas", "radius_isolation_nas"),
        ("network.usage_aggregates", "tenant_isolation_usage_aggregates"),
        ("network.network_sessions", "tenant_isolation_network_sessions"),
    ]:
        op.execute(f"DROP POLICY IF EXISTS {policy_name} ON {qualified_table}")
        op.execute(f"ALTER TABLE {qualified_table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} DISABLE ROW LEVEL SECURITY")

    op.drop_table("usage_aggregates", schema="network")
    op.drop_table("network_sessions", schema="network")
    op.drop_table("radpostauth", schema="radius")
    op.drop_table("radacct", schema="radius")
    op.drop_table("radusergroup", schema="radius")
    op.drop_table("radgroupreply", schema="radius")
    op.drop_table("radgroupcheck", schema="radius")
    op.drop_table("radreply", schema="radius")
    op.drop_table("radcheck", schema="radius")
    op.drop_table("nas", schema="radius")
    op.execute("DROP SCHEMA IF EXISTS radius")
