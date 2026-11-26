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
    NetworkSession,
    NetworkSite,
    Router,
    RouterCredential,
    RouterHealthMetric,
    UsageAggregate,
)
from app.modules.packages.models import BandwidthProfile, InternetPackage, PackageSnapshot
from app.modules.radius.models import (
    RadAcct,
    RadCheck,
    RadGroupCheck,
    RadGroupReply,
    RadiusNas,
    RadPostAuth,
    RadReply,
    RadUserGroup,
)
from app.modules.tenants.models import (
    SaasPlan,
    Tenant,
    TenantDomain,
    TenantSettings,
    TenantSubscription,
)
from app.modules.vouchers.models import Voucher, VoucherBatch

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
    "NetworkSession",
    "NetworkSite",
    "PackageSnapshot",
    "Permission",
    "RadAcct",
    "RadCheck",
    "RadGroupCheck",
    "RadGroupReply",
    "RadPostAuth",
    "RadReply",
    "RadUserGroup",
    "RadiusNas",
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
    "UsageAggregate",
    "User",
    "UserRole",
    "Voucher",
    "VoucherBatch",
]
