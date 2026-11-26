"""Central model registry imported by Alembic so all tables are discovered."""

from app.db.base import Base
from app.modules.audit.models import AuditLog
from app.modules.identity.models import (
    AuthActionToken,
    AuthSession,
    Permission,
    RefreshToken,
    Role,
    RolePermission,
    TenantInvitation,
    TenantMembership,
    User,
    UserRole,
)
from app.modules.tenants.models import Tenant

__all__ = [
    "AuditLog",
    "AuthActionToken",
    "AuthSession",
    "Base",
    "Permission",
    "RefreshToken",
    "Role",
    "RolePermission",
    "Tenant",
    "TenantInvitation",
    "TenantMembership",
    "User",
    "UserRole",
]
