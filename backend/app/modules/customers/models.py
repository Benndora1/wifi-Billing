from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

CUSTOMER_TYPES = ("REGISTERED", "GUEST")
CUSTOMER_STATUSES = ("ACTIVE", "SUSPENDED", "CLOSED")
CONTACT_TYPES = ("PHONE", "EMAIL", "WHATSAPP", "OTHER")
NETWORK_ACCOUNT_TYPES = ("HOTSPOT", "PPPOE")
NETWORK_ACCOUNT_STATUSES = ("ACTIVE", "SUSPENDED", "DISABLED")


class Customer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Subscriber or guest purchaser owned by a tenant (RLS-enforced)."""

    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_customers_tenant_id_id"),
        UniqueConstraint("tenant_id", "customer_code", name="uq_customers_tenant_code"),
        CheckConstraint(
            "customer_type IN ('REGISTERED', 'GUEST')",
            name="customer_type_valid",
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'SUSPENDED', 'CLOSED')",
            name="customer_status_valid",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    customer_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    primary_phone_e164: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True, index=True)
    customer_type: Mapped[str] = mapped_column(String(20), nullable=False, default="REGISTERED")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class CustomerContact(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Additional contact channels for a customer (tenant-owned, composite FK, RLS-enforced)."""

    __tablename__ = "customer_contacts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            ondelete="CASCADE",
            name="fk_customer_contacts_tenant_customer",
        ),
        CheckConstraint(
            "contact_type IN ('PHONE', 'EMAIL', 'WHATSAPP', 'OTHER')",
            name="customer_contact_type_valid",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    customer_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    contact_type: Mapped[str] = mapped_column(String(20), nullable=False)
    value: Mapped[str] = mapped_column(String(320), nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class NetworkAccount(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Authentication identity used by RADIUS/hotspot/PPPoE, separate from customer profile."""

    __tablename__ = "network_accounts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_network_accounts_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            ondelete="RESTRICT",
            name="fk_network_accounts_tenant_customer",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "site_id"],
            ["network.network_sites.tenant_id", "network.network_sites.id"],
            ondelete="SET NULL",
            name="fk_network_accounts_tenant_site",
        ),
        CheckConstraint(
            "account_type IN ('HOTSPOT', 'PPPOE')",
            name="network_account_type_valid",
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'SUSPENDED', 'DISABLED')",
            name="network_account_status_valid",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    customer_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    site_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=True,
        index=True,
    )
    account_type: Mapped[str] = mapped_column(String(20), nullable=False, default="HOTSPOT")
    # Globally unique username guarantees an unambiguous RADIUS namespace across tenants.
    username: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", index=True)
