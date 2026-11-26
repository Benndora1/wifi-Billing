from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

TENANT_STATUSES = ("PENDING", "ACTIVE", "SUSPENDED", "CLOSED")
TENANT_SUBSCRIPTION_STATUSES = ("TRIAL", "ACTIVE", "PAST_DUE", "SUSPENDED", "CANCELLED")


class Tenant(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "tenants"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'ACTIVE', 'SUSPENDED', 'CLOSED')",
            name="tenant_status_valid",
        ),
    )

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, default="KE")
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="KES")
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Africa/Nairobi")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", index=True)


class SaasPlan(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Global WiFiFlow SaaS commercial plan catalog."""

    __tablename__ = "saas_plans"
    __table_args__ = (
        CheckConstraint("monthly_price >= 0", name="saas_plan_price_non_negative"),
        CheckConstraint("max_routers >= 1", name="saas_plan_max_routers_positive"),
        CheckConstraint("max_sites >= 1", name="saas_plan_max_sites_positive"),
        CheckConstraint("max_active_subscribers >= 1", name="saas_plan_max_subscribers_positive"),
    )

    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    monthly_price: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="KES")
    max_routers: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    max_sites: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    max_active_subscribers: Mapped[int] = mapped_column(Integer, nullable=False, default=500)
    features_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default="{}",
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class TenantSubscription(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tenant SaaS subscription record (tenant-owned, RLS-enforced)."""

    __tablename__ = "tenant_subscriptions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('TRIAL', 'ACTIVE', 'PAST_DUE', 'SUSPENDED', 'CANCELLED')",
            name="tenant_subscription_status_valid",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    saas_plan_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("saas_plans.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="TRIAL", index=True)
    starts_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TenantSettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Non-secret tenant branding and support configuration (tenant-owned, RLS-enforced)."""

    __tablename__ = "tenant_settings"

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
        index=True,
    )
    brand_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    support_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    support_phone_e164: Mapped[str | None] = mapped_column(String(20), nullable=True)
    primary_color: Mapped[str | None] = mapped_column(String(32), nullable=True)
    logo_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    portal_welcome_message: Mapped[str | None] = mapped_column(String(500), nullable=True)


class TenantDomain(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Custom or assigned domain for a tenant (tenant-owned, RLS-enforced)."""

    __tablename__ = "tenant_domains"

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    domain: Mapped[str] = mapped_column(String(253), nullable=False, unique=True, index=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
