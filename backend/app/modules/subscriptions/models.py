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
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Subscription(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tenant-scoped subscriber entitlement derived from an immutable package snapshot."""

    __tablename__ = "subscriptions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_subscriptions_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            ondelete="RESTRICT",
            name="fk_subscriptions_tenant_customer",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "network_account_id"],
            ["network_accounts.tenant_id", "network_accounts.id"],
            ondelete="RESTRICT",
            name="fk_subscriptions_tenant_account",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "package_snapshot_id"],
            ["package_snapshots.tenant_id", "package_snapshots.id"],
            ondelete="RESTRICT",
            name="fk_subscriptions_tenant_snapshot",
        ),
        CheckConstraint(
            "status IN ('PENDING_ACTIVATION', 'READY_FOR_FIRST_USE', 'SCHEDULED', "
            "'ACTIVE', 'SUSPENDED', 'EXPIRED', 'REVOKED', 'CANCELLED')",
            name="sub_status_valid",
        ),
        CheckConstraint(
            "validity_start_policy IN "
            "('PAYMENT_CONFIRMATION', 'FIRST_AUTHENTICATION', 'SCHEDULED_START')",
            name="sub_validity_policy_valid",
        ),
        CheckConstraint("data_used_bytes >= 0", name="sub_data_used_non_negative"),
        CheckConstraint(
            "data_allowance_bytes IS NULL OR data_allowance_bytes > 0",
            name="sub_data_allowance_positive",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    customer_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    network_account_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, index=True
    )
    package_snapshot_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="PENDING_ACTIVATION", index=True
    )
    validity_start_policy: Mapped[str] = mapped_column(
        String(32), nullable=False, default="PAYMENT_CONFIRMATION"
    )
    scheduled_start_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    activation_deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    data_allowance_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    data_used_bytes: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)


class SubscriptionAllocation(UUIDPrimaryKeyMixin, Base):
    """Explicit immutable mapping from a PACKAGE_PURCHASE payment_allocation to a subscription."""

    __tablename__ = "subscription_allocations"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "payment_allocation_id",
            name="uq_subscription_allocations_tenant_pay_alloc",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "subscription_id"],
            ["subscriptions.tenant_id", "subscriptions.id"],
            ondelete="RESTRICT",
            name="fk_sub_alloc_tenant_subscription",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "payment_allocation_id"],
            ["payment_allocations.tenant_id", "payment_allocations.id"],
            ondelete="RESTRICT",
            name="fk_sub_alloc_tenant_pay_alloc",
        ),
        CheckConstraint("allocated_amount > 0", name="sub_alloc_amount_positive"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    subscription_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    payment_allocation_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, index=True
    )
    allocated_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="KES")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PaymentRefundAllocation(UUIDPrimaryKeyMixin, Base):
    """Immutable mapping of a refund/reversal to the exact payment_allocation it offsets."""

    __tablename__ = "payment_refund_allocations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "payment_refund_id"],
            ["payment_refunds.tenant_id", "payment_refunds.id"],
            ondelete="RESTRICT",
            name="fk_refund_alloc_tenant_refund",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "payment_allocation_id"],
            ["payment_allocations.tenant_id", "payment_allocations.id"],
            ondelete="RESTRICT",
            name="fk_refund_alloc_tenant_pay_alloc",
        ),
        CheckConstraint("amount > 0", name="refund_alloc_amount_positive"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    payment_refund_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, index=True
    )
    payment_allocation_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, index=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="KES")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AccountingEventReceipt(UUIDPrimaryKeyMixin, Base):
    """Recorded RADIUS accounting event identity and confidence tier for deduplication."""

    __tablename__ = "accounting_event_receipts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "event_key", name="uq_acct_event_receipts_tenant_key"),
        ForeignKeyConstraint(
            ["tenant_id", "router_id"],
            ["network.routers.tenant_id", "network.routers.id"],
            ondelete="RESTRICT",
            name="fk_acct_receipts_tenant_router",
        ),
        CheckConstraint(
            "confidence_level IN ('DETERMINISTIC', 'BEST_EFFORT_HEURISTIC')",
            name="acct_receipt_confidence_valid",
        ),
        CheckConstraint(
            "processing_status IN ('APPLIED', 'DUPLICATE_DROPPED', 'STALE_AFTER_STOP', "
            "'STALE_OUT_OF_ORDER', 'STALE_START_BEFORE_STOP', 'QUARANTINED_AMBIGUOUS', "
            "'ZERO_DELTA_REPLAY')",
            name="acct_receipt_status_valid",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    router_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    event_key: Mapped[str] = mapped_column(String(128), nullable=False)
    tier: Mapped[str] = mapped_column(String(8), nullable=False)  # T1, T2, T3
    confidence_level: Mapped[str] = mapped_column(String(32), nullable=False)
    acct_status_type: Mapped[str] = mapped_column(String(32), nullable=False)
    acct_session_id: Mapped[str] = mapped_column(String(128), nullable=False)
    acct_unique_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    processing_status: Mapped[str] = mapped_column(String(32), nullable=False, default="APPLIED")
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SubscriptionUsageWatermark(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-session monotonic 64-bit usage watermark tied to a subscription."""

    __tablename__ = "subscription_usage_watermarks"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "subscription_id",
            "network_session_id",
            name="uq_sub_usage_wm_tenant_sub_sess",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "subscription_id"],
            ["subscriptions.tenant_id", "subscriptions.id"],
            ondelete="RESTRICT",
            name="fk_sub_wm_tenant_subscription",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "network_session_id"],
            ["network.network_sessions.tenant_id", "network.network_sessions.id"],
            ondelete="RESTRICT",
            name="fk_sub_wm_tenant_session",
        ),
        CheckConstraint("last_raw_in_bytes >= 0", name="wm_raw_in_non_neg"),
        CheckConstraint("last_raw_out_bytes >= 0", name="wm_raw_out_non_neg"),
        CheckConstraint("cumulative_in_bytes >= 0", name="wm_cum_in_non_neg"),
        CheckConstraint("cumulative_out_bytes >= 0", name="wm_cum_out_non_neg"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    subscription_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    network_session_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, index=True
    )
    session_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    session_ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_event_timestamp: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_acct_session_time: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    last_raw_in_bytes: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    last_raw_out_bytes: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    cumulative_in_bytes: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    cumulative_out_bytes: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    counter_reset_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    is_closed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )


class AccountingAnomaly(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Quarantined/ambiguous accounting events requiring operator visibility or reconciliation."""

    __tablename__ = "accounting_anomalies"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "router_id"],
            ["network.routers.tenant_id", "network.routers.id"],
            ondelete="RESTRICT",
            name="fk_acct_anomalies_tenant_router",
        ),
        CheckConstraint(
            "anomaly_type IN ('UNRESOLVABLE_SESSION_IDENTITY', 'AMBIGUOUS_START_AFTER_STOP', "
            "'AMBIGUOUS_START_ON_OPEN_SESSION', 'AMBIGUOUS_COUNTER_REGRESSION', "
            "'GIGAWORDS_MISSING_SUSPECTED', 'LOW_FIDELITY_EVENT_IDENTITY', "
            "'TIER3_CROSS_BOUNDARY_ZERO_DELTA_REPLAY')",
            name="acct_anomaly_type_valid",
        ),
        CheckConstraint(
            "resolution_status IN ('OPEN', 'RESOLVED', 'DISMISSED')",
            name="acct_anomaly_status_valid",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    router_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    subscription_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    network_session_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    anomaly_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    resolution_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="OPEN", index=True
    )
    details_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProvisioningJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Retryable, observable provisioning & disconnect job queue with dead-letter visibility."""

    __tablename__ = "provisioning_jobs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_provisioning_jobs_tenant_id_id"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_prov_jobs_tenant_idem"),
        ForeignKeyConstraint(
            ["tenant_id", "subscription_id"],
            ["subscriptions.tenant_id", "subscriptions.id"],
            ondelete="RESTRICT",
            name="fk_prov_jobs_tenant_subscription",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "network_session_id"],
            ["network.network_sessions.tenant_id", "network.network_sessions.id"],
            ondelete="SET NULL",
            name="fk_prov_jobs_tenant_session",
        ),
        CheckConstraint(
            "job_type IN ('ACTIVATE_RADIUS', 'REVOKE_RADIUS', 'DISCONNECT_SESSION', 'COA_UPDATE')",
            name="prov_job_type_valid",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'PARTIAL_RETRY', 'SUCCEEDED', "
            "'FAILED', 'DEAD_LETTER')",
            name="prov_job_status_valid",
        ),
        CheckConstraint("attempts >= 0", name="prov_job_attempts_non_neg"),
        CheckConstraint("max_attempts >= 1", name="prov_job_max_attempts_pos"),
        CheckConstraint("execution_epoch >= 0", name="prov_job_epoch_non_neg"),
        CheckConstraint("replay_generation >= 0", name="prov_job_replay_gen_non_neg"),
        CheckConstraint("replay_attempts_used >= 0", name="prov_job_replay_used_non_neg"),
        CheckConstraint("replay_budget_max >= 0", name="prov_job_replay_max_non_neg"),
        CheckConstraint(
            "replay_attempts_used <= replay_budget_max",
            name="prov_job_replay_within_budget",
        ),
        Index(
            "ix_provisioning_jobs_tenant_status_lease",
            "tenant_id",
            "status",
            "lease_expires_at",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    subscription_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    network_session_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    job_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING", index=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    step_state_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, server_default="5"
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    result_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    execution_epoch: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    lease_token: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    replay_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    replay_attempts_used: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    replay_budget_max: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )


class DisconnectAttempt(UUIDPrimaryKeyMixin, Base):
    """Append-only audit of CoA/Disconnect (UDP 3799) attempts; never stores secrets."""

    __tablename__ = "disconnect_attempts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "provisioning_job_id"],
            ["provisioning_jobs.tenant_id", "provisioning_jobs.id"],
            ondelete="SET NULL",
            name="fk_disc_att_tenant_job",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "subscription_id"],
            ["subscriptions.tenant_id", "subscriptions.id"],
            ondelete="RESTRICT",
            name="fk_disc_att_tenant_subscription",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "router_id"],
            ["network.routers.tenant_id", "network.routers.id"],
            ondelete="RESTRICT",
            name="fk_disc_att_tenant_router",
        ),
        CheckConstraint(
            "outcome IN ('ACKED', 'NAKED', 'TIMED_OUT', 'NETWORK_BLOCKED', 'ERROR')",
            name="disc_att_outcome_valid",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    provisioning_job_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    subscription_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    router_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    acct_session_id: Mapped[str] = mapped_column(String(128), nullable=False)
    framed_ip_address: Mapped[str | None] = mapped_column(INET, nullable=True)
    outcome: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SchedulerTenantQueue(Base):
    """Minimal PII-free tenant-discovery queue read only by SECURITY DEFINER helper functions."""

    __tablename__ = "scheduler_tenant_queue"
    __table_args__ = (
        CheckConstraint(
            "queue_kind IN ('OUTBOX_PENDING', 'SUBSCRIPTION_DUE')",
            name="sched_queue_kind_valid",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        primary_key=True,
    )
    queue_kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    due_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
