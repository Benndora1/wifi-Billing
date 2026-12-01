from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

BANDWIDTH_PROFILE_STATUSES = ("ACTIVE", "ARCHIVED")
PACKAGE_TYPES = ("TIME_BASED", "DATA_BASED", "RECURRING", "UNLIMITED")
VALIDITY_START_POLICIES = ("PAYMENT_CONFIRMATION", "FIRST_AUTHENTICATION", "SCHEDULED_START")
RENEWAL_POLICIES = ("MANUAL", "AUTO_RENEW", "NON_RENEWABLE")
PACKAGE_STATUSES = ("DRAFT", "ACTIVE", "ARCHIVED")


class BandwidthProfile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Reusable technical bandwidth policy, decoupled from commercial packages."""

    __tablename__ = "bandwidth_profiles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_bandwidth_profiles_tenant_id_id"),
        UniqueConstraint("tenant_id", "code", name="uq_bandwidth_profiles_tenant_code"),
        CheckConstraint("download_kbps > 0", name="bw_download_positive"),
        CheckConstraint("upload_kbps > 0", name="bw_upload_positive"),
        CheckConstraint(
            "burst_download_kbps IS NULL OR burst_download_kbps >= download_kbps",
            name="bw_burst_download_valid",
        ),
        CheckConstraint(
            "burst_upload_kbps IS NULL OR burst_upload_kbps >= upload_kbps",
            name="bw_burst_upload_valid",
        ),
        CheckConstraint("priority BETWEEN 1 AND 8", name="bw_priority_range"),
        CheckConstraint("status IN ('ACTIVE', 'ARCHIVED')", name="bw_status_valid"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    download_kbps: Mapped[int] = mapped_column(Integer, nullable=False)
    upload_kbps: Mapped[int] = mapped_column(Integer, nullable=False)
    burst_download_kbps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    burst_upload_kbps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=8, server_default="8")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", index=True)


class InternetPackage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Commercial internet package linked to a tenant-owned BandwidthProfile."""

    __tablename__ = "internet_packages"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_internet_packages_tenant_id_id"),
        UniqueConstraint("tenant_id", "code", name="uq_internet_packages_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "bandwidth_profile_id"],
            ["bandwidth_profiles.tenant_id", "bandwidth_profiles.id"],
            ondelete="RESTRICT",
            name="fk_internet_packages_tenant_bw_profile",
        ),
        CheckConstraint("price >= 0", name="pkg_price_non_negative"),
        CheckConstraint(
            "package_type IN ('TIME_BASED', 'DATA_BASED', 'RECURRING', 'UNLIMITED')",
            name="pkg_type_valid",
        ),
        CheckConstraint(
            "validity_start_policy IN "
            "('PAYMENT_CONFIRMATION', 'FIRST_AUTHENTICATION', 'SCHEDULED_START')",
            name="pkg_validity_start_policy_valid",
        ),
        CheckConstraint(
            "renewal_policy IN ('MANUAL', 'AUTO_RENEW', 'NON_RENEWABLE')",
            name="pkg_renewal_policy_valid",
        ),
        CheckConstraint("status IN ('DRAFT', 'ACTIVE', 'ARCHIVED')", name="pkg_status_valid"),
        CheckConstraint("concurrent_session_limit >= 1", name="pkg_session_limit_positive"),
        CheckConstraint("version >= 1", name="pkg_version_positive"),
        CheckConstraint(
            "validity_minutes IS NULL OR validity_minutes > 0",
            name="pkg_validity_minutes_positive",
        ),
        CheckConstraint(
            "data_allowance_mb IS NULL OR data_allowance_mb > 0",
            name="pkg_data_allowance_positive",
        ),
        # Explicit business invariants:
        # 1. TIME_BASED / RECURRING packages must define validity_minutes.
        CheckConstraint(
            "(package_type NOT IN ('TIME_BASED', 'RECURRING')) OR (validity_minutes IS NOT NULL)",
            name="pkg_time_requires_validity",
        ),
        # 2. DATA_BASED packages must define data_allowance_mb and cannot be unlimited.
        CheckConstraint(
            "(package_type != 'DATA_BASED') OR "
            "(data_allowance_mb IS NOT NULL AND is_unlimited = false)",
            name="pkg_data_requires_allowance",
        ),
        # 3. Unlimited packages must have NULL data_allowance_mb and an explicit fair_usage_policy.
        CheckConstraint(
            "(is_unlimited = false) OR "
            "(data_allowance_mb IS NULL AND fair_usage_policy IS NOT NULL "
            "AND length(trim(fair_usage_policy)) > 0)",
            name="pkg_unlimited_requires_fup",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    bandwidth_profile_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    package_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    price: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="KES")
    validity_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    validity_start_policy: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="PAYMENT_CONFIRMATION",
    )
    data_allowance_mb: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    is_unlimited: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fair_usage_policy: Mapped[str | None] = mapped_column(Text, nullable=True)
    concurrent_session_limit: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default="1",
    )
    renewal_policy: Mapped[str] = mapped_column(String(20), nullable=False, default="MANUAL")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", index=True)


class PackageSnapshot(UUIDPrimaryKeyMixin, Base):
    """Immutable snapshot of commercial & technical terms granted at purchase/subscription time.

    Protected by append-only PostgreSQL RLS (SELECT + INSERT for tenants; NO UPDATE policy for
    anyone). Later edits to InternetPackage or BandwidthProfile never alter existing snapshots.
    """

    __tablename__ = "package_snapshots"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_package_snapshots_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "internet_package_id"],
            ["internet_packages.tenant_id", "internet_packages.id"],
            ondelete="RESTRICT",
            name="fk_package_snapshots_tenant_package",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    internet_package_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    package_version: Mapped[int] = mapped_column(Integer, nullable=False)
    package_name: Mapped[str] = mapped_column(String(200), nullable=False)
    package_code: Mapped[str] = mapped_column(String(64), nullable=False)
    package_type: Mapped[str] = mapped_column(String(20), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    validity_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    validity_start_policy: Mapped[str] = mapped_column(String(32), nullable=False)
    data_allowance_mb: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    is_unlimited: Mapped[bool] = mapped_column(Boolean, nullable=False)
    fair_usage_policy: Mapped[str | None] = mapped_column(Text, nullable=True)
    concurrent_session_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    renewal_policy: Mapped[str] = mapped_column(String(20), nullable=False)
    bandwidth_profile_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    bandwidth_profile_code: Mapped[str] = mapped_column(String(64), nullable=False)
    download_kbps: Mapped[int] = mapped_column(Integer, nullable=False)
    upload_kbps: Mapped[int] = mapped_column(Integer, nullable=False)
    burst_download_kbps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    burst_upload_kbps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default="{}",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )
