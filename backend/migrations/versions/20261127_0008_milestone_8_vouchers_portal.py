"""Milestone 8: voucher batches, hashed vouchers, RLS, and RBAC permissions.

Revision ID: 20261127_0008
Revises: 20261127_0007
Create Date: 2026-11-27 00:55:00+00:00
"""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261127_0008"
down_revision: str | Sequence[str] | None = "20261127_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ADMIN_EXPR = "(current_setting('app.platform_admin_mode', true) = 'true')"
CURRENT_TENANT_EXPR = "NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
TENANT_ISOLATION_EXPR = f"{ADMIN_EXPR} OR (tenant_id = {CURRENT_TENANT_EXPR})"

M8_PERMISSIONS: list[tuple[str, str]] = [
    ("vouchers.read", "View voucher batches and masked voucher statuses"),
    ("vouchers.manage", "Generate voucher batches and revoke vouchers"),
]

ROLE_PERM_MAP: dict[str, list[str]] = {
    "isp_owner": ["vouchers.read", "vouchers.manage"],
    "isp_admin": ["vouchers.read", "vouchers.manage"],
    "agent": ["vouchers.read"],
    "customer_support": ["vouchers.read"],
}


def upgrade() -> None:
    op.create_table(
        "voucher_batches",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("internet_package_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("package_snapshot_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("code_prefix", sa.String(length=12), nullable=False, server_default=""),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("code_length", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
            "quantity >= 1 AND quantity <= 5000",
            name="ck_voucher_batches_voucher_batch_quantity_valid",
        ),
        sa.CheckConstraint(
            "code_length >= 8 AND code_length <= 24",
            name="ck_voucher_batches_voucher_batch_code_len_valid",
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'REVOKED', 'EXHAUSTED')",
            name="ck_voucher_batches_voucher_batch_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_voucher_batches_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "internet_package_id"],
            ["internet_packages.tenant_id", "internet_packages.id"],
            name="fk_voucher_batches_tenant_package",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "package_snapshot_id"],
            ["package_snapshots.tenant_id", "package_snapshots.id"],
            name="fk_voucher_batches_tenant_snapshot",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_voucher_batches_created_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_voucher_batches"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_voucher_batches_tenant_id_id"),
    )
    op.create_index(
        "ix_voucher_batches_tenant_id", "voucher_batches", ["tenant_id"], unique=False
    )

    op.create_table(
        "vouchers",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("package_snapshot_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("code_hint", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="AVAILABLE"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("redeemed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("redeemed_by_customer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("redeemed_network_account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("redeemed_mac_address", sa.String(length=32), nullable=True),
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
            "status IN ('AVAILABLE', 'REDEEMED', 'REVOKED', 'EXPIRED')",
            name="ck_vouchers_voucher_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_vouchers_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "batch_id"],
            ["voucher_batches.tenant_id", "voucher_batches.id"],
            name="fk_vouchers_tenant_batch",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "package_snapshot_id"],
            ["package_snapshots.tenant_id", "package_snapshots.id"],
            name="fk_vouchers_tenant_snapshot",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "redeemed_by_customer_id"],
            ["customers.tenant_id", "customers.id"],
            name="fk_vouchers_tenant_customer",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "redeemed_network_account_id"],
            ["network_accounts.tenant_id", "network_accounts.id"],
            name="fk_vouchers_tenant_account",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_vouchers"),
        sa.UniqueConstraint("code_hash", name="uq_vouchers_code_hash"),
    )
    op.create_index("ix_vouchers_tenant_id", "vouchers", ["tenant_id"], unique=False)
    op.create_index("ix_vouchers_batch_id", "vouchers", ["batch_id"], unique=False)
    op.create_index("ix_vouchers_code_hash", "vouchers", ["code_hash"], unique=True)
    op.create_index("ix_vouchers_status", "vouchers", ["status"], unique=False)

    # Enable and FORCE RLS
    for qualified_table, policy_name in [
        ("public.voucher_batches", "tenant_isolation_voucher_batches"),
        ("public.vouchers", "tenant_isolation_vouchers"),
    ]:
        op.execute(f"ALTER TABLE {qualified_table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {policy_name} ON {qualified_table} "
            f"FOR ALL USING ({TENANT_ISOLATION_EXPR}) WITH CHECK ({TENANT_ISOLATION_EXPR})"
        )

    # Seed Milestone 8 RBAC permissions
    conn = op.get_bind()
    conn.execute(sa.text("SELECT set_config('app.platform_admin_mode', 'true', true)"))

    perm_ids: dict[str, str] = {}
    for code, desc in M8_PERMISSIONS:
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
        ("public.vouchers", "tenant_isolation_vouchers"),
        ("public.voucher_batches", "tenant_isolation_voucher_batches"),
    ]:
        op.execute(f"DROP POLICY IF EXISTS {policy_name} ON {qualified_table}")
        op.execute(f"ALTER TABLE {qualified_table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified_table} DISABLE ROW LEVEL SECURITY")

    op.drop_table("vouchers")
    op.drop_table("voucher_batches")
