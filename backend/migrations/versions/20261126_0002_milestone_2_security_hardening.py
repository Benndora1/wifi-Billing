"""Milestone 2 security hardening: tenants/roles/role_permissions RLS and audit immutability.

Revision ID: 20261126_0002
Revises: 20261126_0001
Create Date: 2026-11-26 22:15:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261126_0002"
down_revision: str | Sequence[str] | None = "20261126_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ADMIN_EXPR = "(current_setting('app.platform_admin_mode', true) = 'true')"
CURRENT_TENANT_EXPR = "NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
TENANT_ISOLATION_EXPR = f"{ADMIN_EXPR} OR (tenant_id = {CURRENT_TENANT_EXPR})"


def upgrade() -> None:
    # 1. Harden audit.audit_logs: enforce append-only immutability (no UPDATE for anyone;
    #    no DELETE for tenant sessions; DELETE only under explicit platform_admin_mode for
    #    documented retention/archival).
    op.execute("DROP POLICY IF EXISTS tenant_isolation_audit_logs ON audit.audit_logs")
    op.execute(
        f"CREATE POLICY audit_logs_select_policy ON audit.audit_logs "
        f"FOR SELECT USING ({TENANT_ISOLATION_EXPR})"
    )
    op.execute(
        f"CREATE POLICY audit_logs_insert_policy ON audit.audit_logs "
        f"FOR INSERT WITH CHECK ({TENANT_ISOLATION_EXPR})"
    )
    op.execute(
        f"CREATE POLICY audit_logs_admin_delete_policy ON audit.audit_logs "
        f"FOR DELETE USING ({ADMIN_EXPR})"
    )

    # 2. Enable and FORCE RLS on public.tenants so tenant sessions can only see/update
    #    their own tenant row, while tenant creation/deletion requires platform_admin_mode.
    op.execute("ALTER TABLE public.tenants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.tenants FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenants_select_policy ON public.tenants "
        f"FOR SELECT USING ({ADMIN_EXPR} OR (id = {CURRENT_TENANT_EXPR}))"
    )
    op.execute(
        f"CREATE POLICY tenants_insert_policy ON public.tenants "
        f"FOR INSERT WITH CHECK ({ADMIN_EXPR})"
    )
    op.execute(
        f"CREATE POLICY tenants_update_policy ON public.tenants "
        f"FOR UPDATE USING ({ADMIN_EXPR} OR (id = {CURRENT_TENANT_EXPR})) "
        f"WITH CHECK ({ADMIN_EXPR} OR (id = {CURRENT_TENANT_EXPR}))"
    )
    op.execute(
        f"CREATE POLICY tenants_delete_policy ON public.tenants "
        f"FOR DELETE USING ({ADMIN_EXPR})"
    )

    # 3. Harden public.roles: enforce system-vs-tenant scope check, prevent duplicate global
    #    role codes where tenant_id IS NULL, and enable + FORCE RLS.
    op.create_check_constraint(
        "ck_roles_system_tenant_scope",
        "roles",
        "(is_system = true AND tenant_id IS NULL) OR (is_system = false AND tenant_id IS NOT NULL)",
    )
    op.create_index(
        "uq_roles_global_code",
        "roles",
        ["code"],
        unique=True,
        postgresql_where=sa.text("tenant_id IS NULL"),
    )

    op.execute("ALTER TABLE public.roles ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.roles FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY roles_select_policy ON public.roles "
        f"FOR SELECT USING ({ADMIN_EXPR} OR (tenant_id IS NULL) OR "
        f"(tenant_id = {CURRENT_TENANT_EXPR}))"
    )
    op.execute(
        f"CREATE POLICY roles_insert_policy ON public.roles "
        f"FOR INSERT WITH CHECK ({ADMIN_EXPR} OR "
        f"(is_system = false AND tenant_id IS NOT NULL AND tenant_id = {CURRENT_TENANT_EXPR}))"
    )
    op.execute(
        f"CREATE POLICY roles_update_policy ON public.roles "
        f"FOR UPDATE USING ({ADMIN_EXPR} OR "
        f"(is_system = false AND tenant_id = {CURRENT_TENANT_EXPR})) "
        f"WITH CHECK ({ADMIN_EXPR} OR "
        f"(is_system = false AND tenant_id IS NOT NULL AND tenant_id = {CURRENT_TENANT_EXPR}))"
    )
    op.execute(
        f"CREATE POLICY roles_delete_policy ON public.roles "
        f"FOR DELETE USING ({ADMIN_EXPR} OR "
        f"(is_system = false AND tenant_id = {CURRENT_TENANT_EXPR}))"
    )

    # 4. Enable and FORCE RLS on public.role_permissions based on parent role ownership.
    rp_select_expr = (
        f"{ADMIN_EXPR} OR EXISTS ("
        f"SELECT 1 FROM public.roles r "
        f"WHERE r.id = role_permissions.role_id "
        f"AND (r.tenant_id IS NULL OR r.tenant_id = {CURRENT_TENANT_EXPR}))"
    )
    rp_write_expr = (
        f"{ADMIN_EXPR} OR EXISTS ("
        f"SELECT 1 FROM public.roles r "
        f"WHERE r.id = role_permissions.role_id "
        f"AND r.is_system = false AND r.tenant_id = {CURRENT_TENANT_EXPR})"
    )

    op.execute("ALTER TABLE public.role_permissions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.role_permissions FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY role_permissions_select_policy ON public.role_permissions "
        f"FOR SELECT USING ({rp_select_expr})"
    )
    op.execute(
        f"CREATE POLICY role_permissions_insert_policy ON public.role_permissions "
        f"FOR INSERT WITH CHECK ({rp_write_expr})"
    )
    op.execute(
        f"CREATE POLICY role_permissions_update_policy ON public.role_permissions "
        f"FOR UPDATE USING ({rp_write_expr}) WITH CHECK ({rp_write_expr})"
    )
    op.execute(
        f"CREATE POLICY role_permissions_delete_policy ON public.role_permissions "
        f"FOR DELETE USING ({rp_write_expr})"
    )


def downgrade() -> None:
    # 4. Revert role_permissions RLS
    for policy in [
        "role_permissions_delete_policy",
        "role_permissions_update_policy",
        "role_permissions_insert_policy",
        "role_permissions_select_policy",
    ]:
        op.execute(f"DROP POLICY IF EXISTS {policy} ON public.role_permissions")
    op.execute("ALTER TABLE public.role_permissions NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.role_permissions DISABLE ROW LEVEL SECURITY")

    # 3. Revert roles RLS and constraints
    for policy in [
        "roles_delete_policy",
        "roles_update_policy",
        "roles_insert_policy",
        "roles_select_policy",
    ]:
        op.execute(f"DROP POLICY IF EXISTS {policy} ON public.roles")
    op.execute("ALTER TABLE public.roles NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.roles DISABLE ROW LEVEL SECURITY")
    op.drop_index("uq_roles_global_code", table_name="roles")
    op.drop_constraint("ck_roles_system_tenant_scope", "roles", type_="check")

    # 2. Revert tenants RLS
    for policy in [
        "tenants_delete_policy",
        "tenants_update_policy",
        "tenants_insert_policy",
        "tenants_select_policy",
    ]:
        op.execute(f"DROP POLICY IF EXISTS {policy} ON public.tenants")
    op.execute("ALTER TABLE public.tenants NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.tenants DISABLE ROW LEVEL SECURITY")

    # 1. Restore original audit_logs policy
    for policy in [
        "audit_logs_admin_delete_policy",
        "audit_logs_insert_policy",
        "audit_logs_select_policy",
    ]:
        op.execute(f"DROP POLICY IF EXISTS {policy} ON audit.audit_logs")
    op.execute(
        f"CREATE POLICY tenant_isolation_audit_logs ON audit.audit_logs "
        f"FOR ALL USING ({TENANT_ISOLATION_EXPR}) WITH CHECK ({TENANT_ISOLATION_EXPR})"
    )
