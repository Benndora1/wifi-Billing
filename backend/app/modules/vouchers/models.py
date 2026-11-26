from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

BATCH_STATUSES = ("ACTIVE", "REVOKED", "EXHAUSTED")
VOUCHER_STATUSES = ("AVAILABLE", "REDEEMED", "REVOKED", "EXPIRED")


class VoucherBatch(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tenant-owned voucher batch bound to an immutable PackageSnapshot (RLS-enforced)."""

    __tablename__ = "voucher_batches"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_voucher_batches_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "internet_package_id"],
            ["internet_packages.tenant_id", "internet_packages.id"],
            ondelete="RESTRICT",
            name="fk_voucher_batches_tenant_package",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "package_snapshot_id"],
            ["package_snapshots.tenant_id", "package_snapshots.id"],
            ondelete="RESTRICT",
            name="fk_voucher_batches_tenant_snapshot",
        ),
        CheckConstraint("quantity >= 1 AND quantity <= 5000", name="voucher_batch_quantity_valid"),
        CheckConstraint(
            "code_length >= 8 AND code_length <= 24", name="voucher_batch_code_len_valid"
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'REVOKED', 'EXHAUSTED')", name="voucher_batch_status_valid"
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    internet_package_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    package_snapshot_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code_prefix: Mapped[str] = mapped_column(String(12), nullable=False, default="")
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    code_length: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", index=True)


class Voucher(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Single-use hotspot voucher stored as SHA-256 `code_hash` only (RLS-enforced)."""

    __tablename__ = "vouchers"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "batch_id"],
            ["voucher_batches.tenant_id", "voucher_batches.id"],
            ondelete="CASCADE",
            name="fk_vouchers_tenant_batch",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "package_snapshot_id"],
            ["package_snapshots.tenant_id", "package_snapshots.id"],
            ondelete="RESTRICT",
            name="fk_vouchers_tenant_snapshot",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "redeemed_by_customer_id"],
            ["customers.tenant_id", "customers.id"],
            ondelete="SET NULL",
            name="fk_vouchers_tenant_customer",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "redeemed_network_account_id"],
            ["network_accounts.tenant_id", "network_accounts.id"],
            ondelete="SET NULL",
            name="fk_vouchers_tenant_account",
        ),
        CheckConstraint(
            "status IN ('AVAILABLE', 'REDEEMED', 'REVOKED', 'EXPIRED')",
            name="voucher_status_valid",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    batch_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    package_snapshot_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    # SHA-256 hex digest of normalized voucher code (never stored plaintext at rest).
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    code_hint: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="AVAILABLE", index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    redeemed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    redeemed_by_customer_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    redeemed_network_account_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    redeemed_mac_address: Mapped[str | None] = mapped_column(String(32), nullable=True)
