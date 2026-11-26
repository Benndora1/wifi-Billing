from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

SITE_STATUSES = ("ACTIVE", "INACTIVE", "MAINTENANCE")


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
