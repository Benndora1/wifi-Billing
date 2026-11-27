from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, func
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WorkerHeartbeat(Base):
    """Platform-scoped durable heartbeat per background worker instance.

    Contains operational telemetry only — never stores credentials, tenant PII,
    or customer data. Multiple instances of the same `worker_name` coexist via
    distinct UUID primary keys.
    """

    __tablename__ = "worker_heartbeats"
    __table_args__ = (
        CheckConstraint(
            "worker_type IN ('OUTBOX', 'SUBSCRIPTION_SWEEP', 'PROVISIONING', "
            "'ACCOUNTING', 'COA', 'GENERAL')",
            name="wh_worker_type_valid",
        ),
        CheckConstraint(
            "status IN ('STARTING', 'IDLE', 'BUSY', 'DEGRADED', 'STOPPED')",
            name="wh_status_valid",
        ),
        CheckConstraint("pid > 0", name="wh_pid_positive"),
        CheckConstraint("last_processed_count >= 0", name="wh_processed_non_neg"),
        CheckConstraint("consecutive_failures >= 0", name="wh_failures_non_neg"),
        CheckConstraint(
            "last_cycle_duration_ms IS NULL OR last_cycle_duration_ms >= 0",
            name="wh_duration_non_neg",
        ),
        Index("ix_worker_heartbeats_name_host_pid", "worker_name", "hostname", "pid"),
        Index("ix_worker_heartbeats_type_last_hb", "worker_type", "last_heartbeat_at"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    worker_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    worker_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    hostname: Mapped[str] = mapped_column(String(255), nullable=False)
    pid: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="STARTING", index=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_heartbeat_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    last_successful_cycle_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    current_task: Mapped[str | None] = mapped_column(String(160), nullable=True)
    current_task_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_cycle_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_processed_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
