"""Central model registry imported by Alembic so all tables are discovered."""

from app.db.base import Base
from app.modules.audit.models import AuditLog
from app.modules.identity.models import (
    Permission,
    Role,
    RolePermission,
    TenantMembership,
    User,
    UserRole,
)
from app.modules.tenants.models import Tenant

__all__ = [
    "AuditLog",
    "Base",
    "Permission",
    "Role",
    "RolePermission",
    "Tenant",
    "TenantMembership",
    "User",
    "UserRole",
]
