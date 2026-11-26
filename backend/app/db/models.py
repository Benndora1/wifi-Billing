"""Central model registry imported by Alembic so all tables are discovered."""

from app.db.base import Base
from app.modules.audit.models import AuditLog
from app.modules.customers.models import Customer, CustomerContact, NetworkAccount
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
from app.modules.network.models import (
    NetworkSite,
    Router,
    RouterCredential,
    RouterHealthMetric,
)
from app.modules.packages.models import BandwidthProfile, InternetPackage, PackageSnapshot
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
    "BandwidthProfile",
    "Base",
    "Customer",
    "CustomerContact",
    "InternetPackage",
    "NetworkAccount",
    "NetworkSite",
    "PackageSnapshot",
    "Permission",
    "RefreshToken",
    "Role",
    "RolePermission",
    "Router",
    "RouterCredential",
    "RouterHealthMetric",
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
