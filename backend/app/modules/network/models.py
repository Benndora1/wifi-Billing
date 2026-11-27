from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

SITE_STATUSES = ("ACTIVE", "INACTIVE", "MAINTENANCE")
ROUTER_VENDORS = ("MIKROTIK",)
ROUTER_STATUSES = ("REGISTERED", "ONLINE", "DEGRADED", "OFFLINE", "MAINTENANCE")
CREDENTIAL_TYPES = ("ROUTER_API", "RADIUS_NAS_SECRET")
HEALTH_STATUSES = ("ONLINE", "DEGRADED", "OFFLINE")


class NetworkSite(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Physical location or POP operated by a tenant (network schema, RLS-enforced)."""

    __tablename__ = "network_sites"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_network_sites_tenant_code"),
        UniqueConstraint("tenant_id", "id", name="uq_network_sites_tenant_id_id"),
        CheckConstraint(
            "status IN ('ACTIVE', 'INACTIVE', 'MAINTENANCE')",
            name="network_site_status_valid",
        ),
        {"schema": "network"},
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    location_description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", index=True)


class Router(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tenant-owned router/NAS inventory record (network schema, RLS-enforced).

    Status starts at `REGISTERED` and transitions to `ONLINE` only after a
    verified health check succeeds.
    """

    __tablename__ = "routers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_routers_tenant_id_id"),
        UniqueConstraint("nas_identifier", name="uq_routers_nas_identifier"),
        ForeignKeyConstraint(
            ["tenant_id", "site_id"],
            ["network.network_sites.tenant_id", "network.network_sites.id"],
            ondelete="SET NULL",
            name="fk_routers_tenant_site",
        ),
        CheckConstraint("vendor IN ('MIKROTIK')", name="router_vendor_valid"),
        CheckConstraint(
            "status IN ('REGISTERED', 'ONLINE', 'DEGRADED', 'OFFLINE', 'MAINTENANCE')",
            name="router_status_valid",
        ),
        CheckConstraint("management_port BETWEEN 1 AND 65535", name="router_mgmt_port_valid"),
        CheckConstraint("coa_port BETWEEN 1 AND 65535", name="router_coa_port_valid"),
        {"schema": "network"},
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    site_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    vendor: Mapped[str] = mapped_column(String(32), nullable=False, default="MIKROTIK")
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    routeros_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    management_host: Mapped[str] = mapped_column(String(255), nullable=False)
    management_port: Mapped[int] = mapped_column(Integer, nullable=False, default=8729)
    use_tls: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    identity_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Globally unique NAS-Identifier maps each NAS unambiguously to exactly one tenant.
    nas_identifier: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    nas_ip_address: Mapped[str | None] = mapped_column(INET, nullable=True)
    coa_port: Mapped[int] = mapped_column(Integer, nullable=False, default=3799)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="REGISTERED", index=True
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_health_check_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_health_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Monotonic database-level fencing token incremented in TX1 and verified in TX2.
    health_poll_epoch: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )


class RouterCredential(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """AES-256-GCM encrypted router API credentials & RADIUS NAS shared secrets.

    Never returned in plaintext through API responses or logs.
    """

    __tablename__ = "router_credentials"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "router_id"],
            ["network.routers.tenant_id", "network.routers.id"],
            ondelete="CASCADE",
            name="fk_router_credentials_tenant_router",
        ),
        CheckConstraint(
            "credential_type IN ('ROUTER_API', 'RADIUS_NAS_SECRET', 'RADIUS_COA_SECRET')",
            name="router_credential_type_valid",
        ),
        CheckConstraint(
            "(credential_type != 'ROUTER_API') OR "
            "(username IS NOT NULL AND length(trim(username)) > 0)",
            name="router_api_requires_username",
        ),
        Index(
            "uq_router_credentials_active_type",
            "router_id",
            "credential_type",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
        {"schema": "network"},
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    router_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    credential_type: Mapped[str] = mapped_column(String(32), nullable=False)
    username: Mapped[str | None] = mapped_column(String(128), nullable=True)
    secret_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    secret_nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    key_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RouterHealthMetric(UUIDPrimaryKeyMixin, Base):
    """Recorded outcome of each router connectivity and identity health check."""

    __tablename__ = "router_health_metrics"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "router_id"],
            ["network.routers.tenant_id", "network.routers.id"],
            ondelete="CASCADE",
            name="fk_router_health_metrics_tenant_router",
        ),
        CheckConstraint(
            "status IN ('ONLINE', 'DEGRADED', 'OFFLINE')",
            name="router_health_status_valid",
        ),
        {"schema": "network"},
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    router_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cpu_load_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    memory_used_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uptime_seconds: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reported_identity: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reported_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )


class NetworkSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Normalized tenant-scoped network session derived from RADIUS accounting (RLS-enforced)."""

    __tablename__ = "network_sessions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_network_sessions_tenant_id_id"),
        UniqueConstraint("tenant_id", "acct_unique_id", name="uq_network_sessions_tenant_acct"),
        ForeignKeyConstraint(
            ["tenant_id", "router_id"],
            ["network.routers.tenant_id", "network.routers.id"],
            ondelete="RESTRICT",
            name="fk_network_sessions_tenant_router",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "network_account_id"],
            ["network_accounts.tenant_id", "network_accounts.id"],
            ondelete="SET NULL",
            name="fk_network_sessions_tenant_account",
        ),
        CheckConstraint("status IN ('ACTIVE', 'CLOSED')", name="network_session_status_valid"),
        CheckConstraint("input_octets >= 0", name="network_session_in_non_negative"),
        CheckConstraint("output_octets >= 0", name="network_session_out_non_negative"),
        CheckConstraint("session_duration_seconds >= 0", name="network_session_dur_non_negative"),
        {"schema": "network"},
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    router_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    network_account_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=True,
        index=True,
    )
    acct_unique_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    acct_session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    username: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    nas_ip_address: Mapped[str] = mapped_column(INET, nullable=False)
    framed_ip_address: Mapped[str | None] = mapped_column(INET, nullable=True)
    mac_address: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_interim_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    session_duration_seconds: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    input_octets: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    output_octets: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    termination_cause: Mapped[str | None] = mapped_column(String(64), nullable=True)


class UsageAggregate(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Idempotent daily usage rollup per tenant & network account (RLS-enforced)."""

    __tablename__ = "usage_aggregates"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "network_account_id",
            "period_date",
            name="uq_usage_aggregates_tenant_acct_day",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "network_account_id"],
            ["network_accounts.tenant_id", "network_accounts.id"],
            ondelete="CASCADE",
            name="fk_usage_aggregates_tenant_account",
        ),
        CheckConstraint("total_input_octets >= 0", name="usage_agg_in_non_negative"),
        CheckConstraint("total_output_octets >= 0", name="usage_agg_out_non_negative"),
        CheckConstraint("total_session_seconds >= 0", name="usage_agg_dur_non_negative"),
        {"schema": "network"},
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    network_account_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    period_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    total_input_octets: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    total_output_octets: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    total_session_seconds: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    session_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
