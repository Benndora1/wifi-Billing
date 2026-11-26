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
from app.modules.tenants.models import (
    SaasPlan,
    Tenant,
    TenantDomain,
    TenantSettings,
    TenantSubscription,
)

__all__ = [
    "AuditLog",
    "AuthActionToken",
    "AuthSession",
    "Base",
    "Permission",
    "RefreshToken",
    "Role",
    "RolePermission",
    "SaasPlan",
    "Tenant",
    "TenantDomain",
    "TenantInvitation",
    "TenantMembership",
    "TenantSettings",
    "TenantSubscription",
    "User",
    "UserRole",
]
