from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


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


class ReconciliationRun(UUIDPrimaryKeyMixin, Base):
    """Tenant-scoped reconciliation execution audit record.

    Enforces at most one concurrent RUNNING execution per tenant via partial unique index.
    Never mutates underlying financial or subscription source records.
    """

    __tablename__ = "reconciliation_runs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_reconciliation_runs_tenant_id_id"),
        Index(
            "uq_reconciliation_runs_one_running_per_tenant",
            "tenant_id",
            unique=True,
            postgresql_where=text("status = 'RUNNING'"),
        ),
        Index("ix_reconciliation_runs_tenant_started", "tenant_id", "started_at"),
        Index(
            "ix_reconciliation_runs_tenant_status_progress",
            "tenant_id",
            "status",
            "last_progress_at",
        ),
        CheckConstraint(
            "status IN ('RUNNING', 'COMPLETED', 'PARTIAL_FAILURE', 'FAILED')",
            name="rr_status_valid",
        ),
        CheckConstraint(
            "trigger_source IN ('API', 'CELERY_SCHEDULED', 'MANUAL')",
            name="rr_trigger_source_valid",
        ),
        CheckConstraint("batch_size >= 1 AND batch_size <= 1000", name="rr_batch_size_valid"),
        CheckConstraint("records_inspected >= 0", name="rr_records_non_neg"),
        CheckConstraint("findings_created >= 0", name="rr_created_non_neg"),
        CheckConstraint("findings_updated >= 0", name="rr_updated_non_neg"),
        CheckConstraint("findings_reopened >= 0", name="rr_reopened_non_neg"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="RUNNING", index=True)
    trigger_source: Mapped[str] = mapped_column(String(24), nullable=False, default="API")
    triggered_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    batch_size: Mapped[int] = mapped_column(Integer, nullable=False, default=200)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_progress_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    lease_token: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rules_evaluated_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    rules_failed_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    records_inspected: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    findings_created: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    findings_updated: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    findings_reopened: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    error_summary: Mapped[str | None] = mapped_column(String(500), nullable=True)


class ReconciliationFinding(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tenant-scoped, idempotent financial/subscription reconciliation finding.

    Stored strictly separate from source financial records. Evidence JSON contains only
    identifiers, amounts, statuses, and timestamps — never customer PII or credentials.
    """

    __tablename__ = "reconciliation_findings"
    __table_args__ = (
        UniqueConstraint("tenant_id", "dedup_key", name="uq_reconciliation_findings_tenant_dedup"),
        ForeignKeyConstraint(
            ["tenant_id", "last_run_id"],
            ["reconciliation_runs.tenant_id", "reconciliation_runs.id"],
            ondelete="SET NULL",
            name="fk_recon_findings_tenant_run",
        ),
        Index(
            "ix_reconciliation_findings_tenant_status_sev",
            "tenant_id",
            "resolution_status",
            "severity",
        ),
        Index(
            "ix_reconciliation_findings_tenant_rule_class",
            "tenant_id",
            "rule_code",
            "classification",
        ),
        CheckConstraint(
            "classification IN ('DETERMINISTIC', 'POTENTIAL', 'INFORMATIONAL', "
            "'REQUIRES_MANUAL_REVIEW')",
            name="rf_classification_valid",
        ),
        CheckConstraint(
            "severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')",
            name="rf_severity_valid",
        ),
        CheckConstraint(
            "resolution_status IN ('OPEN', 'ACKNOWLEDGED', 'RESOLVED', 'DISMISSED')",
            name="rf_resolution_status_valid",
        ),
        CheckConstraint("occurrence_count >= 1", name="rf_occurrence_positive"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    dedup_key: Mapped[str] = mapped_column(String(220), nullable=False)
    rule_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    resource_id: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    summary: Mapped[str] = mapped_column(String(500), nullable=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    expected_value: Mapped[str | None] = mapped_column(String(255), nullable=True)
    actual_value: Mapped[str | None] = mapped_column(String(255), nullable=True)
    currency_code: Mapped[str | None] = mapped_column(String(3), nullable=True)
    resolution_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="OPEN", index=True
    )
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_run_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    occurrence_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
