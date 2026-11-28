from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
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


class RecoveryOperation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tenant-scoped durable recovery operation state with DB-level fencing and replay lineage."""

    __tablename__ = "recovery_operations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_recovery_operations_tenant_id_id"),
        UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_recovery_operations_tenant_idem"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "parent_operation_id"],
            ["recovery_operations.tenant_id", "recovery_operations.id"],
            ondelete="RESTRICT",
            name="fk_recovery_operations_tenant_parent",
        ),
        Index(
            "uq_recovery_ops_active_target",
            "tenant_id",
            "target_resource_type",
            "target_resource_id",
            "action_type",
            unique=True,
            postgresql_where=text("status IN ('PENDING', 'RUNNING')"),
        ),
        Index(
            "ix_recovery_operations_tenant_status_retry",
            "tenant_id",
            "status",
            "next_retry_at",
        ),
        Index(
            "ix_recovery_operations_tenant_status_lease",
            "tenant_id",
            "status",
            "lease_expires_at",
        ),
        Index(
            "ix_recovery_operations_tenant_target_created",
            "tenant_id",
            "target_resource_type",
            "target_resource_id",
            "created_at",
        ),
        CheckConstraint(
            "action_type IN ('RETRY_PROVISIONING_JOB', 'DISPATCH_ORPHANED_OUTBOX', "
            "'RECHECK_ROUTER_HEALTH', 'REPLAY_DEAD_LETTER_JOB', 'REPLAY_FAILED_OUTBOX')",
            name="ro_action_type_valid",
        ),
        CheckConstraint(
            "target_resource_type IN ('provisioning_job', 'outbox_event', 'router')",
            name="ro_target_type_valid",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'SUCCEEDED', 'FAILED', "
            "'EXHAUSTED', 'CANCELLED', 'MANUAL_REVIEW')",
            name="ro_status_valid",
        ),
        CheckConstraint(
            "trigger_source IN ('AUTO_SWEEP', 'TENANT_API', 'PLATFORM_API')",
            name="ro_trigger_source_valid",
        ),
        CheckConstraint("execution_epoch >= 0", name="ro_epoch_non_neg"),
        CheckConstraint("attempts >= 0", name="ro_attempts_non_neg"),
        CheckConstraint("max_attempts >= 1", name="ro_max_attempts_pos"),
        CheckConstraint("replay_generation >= 0", name="ro_replay_gen_non_neg"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    action_type: Mapped[str] = mapped_column(String(48), nullable=False)
    target_resource_type: Mapped[str] = mapped_column(String(48), nullable=False)
    target_resource_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING", index=True)
    trigger_source: Mapped[str] = mapped_column(String(24), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    execution_epoch: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    lease_token: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_progress_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default="3"
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    replay_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    parent_operation_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    requested_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    result_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)


class RecoveryEvent(UUIDPrimaryKeyMixin, Base):
    """Strictly append-only tenant-scoped recovery action history.

    Protected by FORCE RLS (SELECT/INSERT only), REVOKE UPDATE/DELETE/TRUNCATE,
    and ROW/STATEMENT immutability triggers. Uses immutable historical `actor_user_id`
    (no cascading FK) so user deletion never mutates historical rows.
    """

    __tablename__ = "recovery_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "recovery_operation_id"],
            ["recovery_operations.tenant_id", "recovery_operations.id"],
            ondelete="RESTRICT",
            name="fk_recovery_events_tenant_operation",
        ),
        Index(
            "ix_recovery_events_tenant_op_created",
            "tenant_id",
            "recovery_operation_id",
            "created_at",
        ),
        Index(
            "ix_recovery_events_tenant_target_created",
            "tenant_id",
            "target_resource_type",
            "target_resource_id",
            "created_at",
        ),
        Index(
            "ix_recovery_events_tenant_event_created",
            "tenant_id",
            "event_type",
            "created_at",
        ),
        CheckConstraint(
            "action_type IN ('RETRY_PROVISIONING_JOB', 'DISPATCH_ORPHANED_OUTBOX', "
            "'RECHECK_ROUTER_HEALTH', 'REPLAY_DEAD_LETTER_JOB', 'REPLAY_FAILED_OUTBOX')",
            name="re_action_type_valid",
        ),
        CheckConstraint(
            "target_resource_type IN ('provisioning_job', 'outbox_event', 'router')",
            name="re_target_type_valid",
        ),
        CheckConstraint(
            "event_type IN ('CREATED', 'CLAIMED', 'REVALIDATED', 'EXECUTION_STARTED', "
            "'EXECUTION_SUCCEEDED', 'EXECUTION_FAILED', 'RETRY_SCHEDULED', 'EXHAUSTED', "
            "'CANCELLED', 'MANUAL_REVIEW_REQUIRED', 'APPROVED', 'REPLAY_CREATED', "
            "'SKIPPED_INELIGIBLE', 'SKIPPED_COOLDOWN', 'SKIPPED_CIRCUIT_OPEN', "
            "'SKIPPED_LOCKED', 'REJECTED_POLICY', 'LEASE_LOST')",
            name="re_event_type_valid",
        ),
        CheckConstraint(
            "actor_type IN ('SYSTEM_WORKER', 'TENANT_USER', 'PLATFORM_ADMIN')",
            name="re_actor_type_valid",
        ),
        CheckConstraint("execution_epoch >= 0", name="re_epoch_non_neg"),
        CheckConstraint("attempt_number >= 0", name="re_attempt_non_neg"),
        CheckConstraint("replay_generation >= 0", name="re_replay_gen_non_neg"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    recovery_operation_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    action_type: Mapped[str] = mapped_column(String(48), nullable=False)
    target_resource_type: Mapped[str] = mapped_column(String(48), nullable=False)
    target_resource_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    status_before: Mapped[str | None] = mapped_column(String(24), nullable=True)
    status_after: Mapped[str | None] = mapped_column(String(24), nullable=True)
    execution_epoch: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    attempt_number: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    replay_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    actor_type: Mapped[str] = mapped_column(String(24), nullable=False)
    actor_user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    details_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


_OWNER_SCOPE_SQL = "COALESCE(tenant_id, '00000000-0000-0000-0000-000000000000'::uuid)"


class OperationalIncident(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Dual-scope (TENANT/PLATFORM) durable operational incident with hysteresis & dual SLAs."""

    __tablename__ = "operational_incidents"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "scope",
            "owner_scope_key",
            name="uq_operational_incidents_id_scope_owner",
        ),
        ForeignKeyConstraint(
            ["parent_incident_id", "scope", "owner_scope_key"],
            [
                "operational_incidents.id",
                "operational_incidents.scope",
                "operational_incidents.owner_scope_key",
            ],
            ondelete="RESTRICT",
            name="fk_operational_incidents_parent_scope_owner",
        ),
        Index(
            "uq_incidents_active_dedup",
            "scope",
            "owner_scope_key",
            "dedup_key",
            unique=True,
            postgresql_where=text(
                "status IN ('OPEN', 'ACKNOWLEDGED', 'INVESTIGATING', 'SUPPRESSED')"
            ),
        ),
        Index(
            "ix_incidents_owner_status_sev_seen",
            "scope",
            "owner_scope_key",
            "status",
            "severity",
            "last_seen_at",
        ),
        Index("ix_incidents_scope_status_ack_sla", "scope", "status", "ack_sla_due_at"),
        Index("ix_incidents_scope_status_resolve_sla", "scope", "status", "resolve_sla_due_at"),
        CheckConstraint("scope IN ('TENANT', 'PLATFORM')", name="oi_scope_valid"),
        CheckConstraint(
            "(scope = 'PLATFORM' AND tenant_id IS NULL) "
            "OR (scope = 'TENANT' AND tenant_id IS NOT NULL)",
            name="oi_scope_tenant_consistent",
        ),
        CheckConstraint(
            "source_subsystem IN ('HEALTH', 'WORKER', 'QUEUE', 'NETWORK', "
            "'RADIUS', 'RECONCILIATION', 'RECOVERY')",
            name="oi_source_subsystem_valid",
        ),
        CheckConstraint(
            "severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')",
            name="oi_severity_valid",
        ),
        CheckConstraint(
            "status IN ('OPEN', 'ACKNOWLEDGED', 'INVESTIGATING', "
            "'RESOLVED', 'CLOSED', 'SUPPRESSED')",
            name="oi_status_valid",
        ),
        CheckConstraint("occurrence_count >= 1", name="oi_occurrence_pos"),
        CheckConstraint("clear_observation_count >= 0", name="oi_clear_obs_non_neg"),
        CheckConstraint("escalation_level >= 0", name="oi_escalation_non_neg"),
    )

    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    tenant_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    owner_scope_key: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        Computed(_OWNER_SCOPE_SQL, persisted=True),
        nullable=False,
    )
    dedup_key: Mapped[str] = mapped_column(String(220), nullable=False)
    source_subsystem: Mapped[str] = mapped_column(String(32), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(120), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="OPEN")
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    summary: Mapped[str] = mapped_column(String(1000), nullable=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    occurrence_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    first_detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    clear_observation_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_clear_observed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ack_sla_due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolve_sla_due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    escalation_level: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    acknowledged_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    assigned_to_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    suppressed_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    parent_incident_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)


class IncidentEvent(UUIDPrimaryKeyMixin, Base):
    """Strictly append-only incident timeline protected by FORCE RLS, REVOKE, and triggers."""

    __tablename__ = "incident_events"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "scope",
            "owner_scope_key",
            name="uq_incident_events_id_scope_owner",
        ),
        ForeignKeyConstraint(
            ["incident_id", "scope", "owner_scope_key"],
            [
                "operational_incidents.id",
                "operational_incidents.scope",
                "operational_incidents.owner_scope_key",
            ],
            ondelete="RESTRICT",
            name="fk_incident_events_incident_scope_owner",
        ),
        Index(
            "ix_incident_events_incident_created",
            "scope",
            "owner_scope_key",
            "incident_id",
            "created_at",
        ),
        CheckConstraint("scope IN ('TENANT', 'PLATFORM')", name="ie_scope_valid"),
        CheckConstraint(
            "(scope = 'PLATFORM' AND tenant_id IS NULL) "
            "OR (scope = 'TENANT' AND tenant_id IS NOT NULL)",
            name="ie_scope_tenant_consistent",
        ),
        CheckConstraint(
            "event_type IN ('DETECTED', 'REOCCURRED', 'SEVERITY_CHANGED', 'ACKNOWLEDGED', "
            "'INVESTIGATING', 'ASSIGNED', 'COMMENTED', 'SUPPRESSED', 'RESOLVED', "
            "'REOPENED', 'CLOSED', 'ESCALATED', 'LINKED_RECOVERY')",
            name="ie_event_type_valid",
        ),
        CheckConstraint(
            "actor_type IN ('SYSTEM_WORKER', 'TENANT_USER', 'PLATFORM_ADMIN')",
            name="ie_actor_type_valid",
        ),
    )

    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    tenant_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    owner_scope_key: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        Computed(_OWNER_SCOPE_SQL, persisted=True),
        nullable=False,
    )
    incident_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    status_before: Mapped[str | None] = mapped_column(String(24), nullable=True)
    status_after: Mapped[str | None] = mapped_column(String(24), nullable=True)
    actor_type: Mapped[str] = mapped_column(String(24), nullable=False)
    actor_user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    details_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AlertChannel(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Dual-scope alert channel configuration with channel-bound AES-256-GCM secrets.

    Protected by FORCE RLS: tenant contexts see only their own TENANT rows; platform workers
    see only PLATFORM rows (`tenant_id IS NULL`); platform admins see both.
    """

    __tablename__ = "alert_channels"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "scope",
            "owner_scope_key",
            name="uq_alert_channels_id_scope_owner",
        ),
        UniqueConstraint(
            "scope",
            "owner_scope_key",
            "name",
            name="uq_alert_channels_owner_name",
        ),
        Index(
            "ix_alert_channels_owner_enabled",
            "scope",
            "owner_scope_key",
            "is_enabled",
        ),
        CheckConstraint("scope IN ('TENANT', 'PLATFORM')", name="ac_scope_valid"),
        CheckConstraint(
            "(scope = 'PLATFORM' AND tenant_id IS NULL) "
            "OR (scope = 'TENANT' AND tenant_id IS NOT NULL)",
            name="ac_scope_tenant_consistent",
        ),
        CheckConstraint(
            "channel_type IN ('IN_APP', 'WEBHOOK', 'EMAIL', 'SMS')",
            name="ac_channel_type_valid",
        ),
        CheckConstraint(
            "min_severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')",
            name="ac_min_severity_valid",
        ),
        CheckConstraint(
            "("
            "secret_ciphertext IS NULL AND secret_nonce IS NULL "
            "AND secret_key_version IS NULL AND secret_purpose IS NULL"
            ") OR ("
            "secret_ciphertext IS NOT NULL AND secret_nonce IS NOT NULL "
            "AND secret_key_version IS NOT NULL AND secret_key_version >= 1 "
            "AND secret_purpose IS NOT NULL AND length(trim(secret_purpose)) > 0"
            ")",
            name="ac_secret_fields_consistent",
        ),
    )

    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    tenant_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    owner_scope_key: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        Computed(_OWNER_SCOPE_SQL, persisted=True),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    channel_type: Mapped[str] = mapped_column(String(24), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    min_severity: Mapped[str] = mapped_column(
        String(16), nullable=False, default="MEDIUM", server_default="MEDIUM"
    )
    subsystems_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    config_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    secret_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    secret_nonce: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    secret_key_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    secret_purpose: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class IncidentNotification(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable dual-scope alert notification delivery queue and audit ledger.

    Uses composite FKs on `(scope, owner_scope_key)` to both `operational_incidents` and
    `alert_channels`, per-channel idempotency on `(scope, owner_scope_key, channel_id,
    idempotency_key)`, and shared operational NOC inbox read-state (`read_at`, `read_by_user_id`)
    for IN_APP notifications. Protected by FORCE RLS with no DELETE policy.
    """

    __tablename__ = "incident_notifications"
    __table_args__ = (
        UniqueConstraint(
            "scope",
            "owner_scope_key",
            "channel_id",
            "idempotency_key",
            name="uq_incident_notifications_owner_channel_idem",
        ),
        ForeignKeyConstraint(
            ["incident_id", "scope", "owner_scope_key"],
            [
                "operational_incidents.id",
                "operational_incidents.scope",
                "operational_incidents.owner_scope_key",
            ],
            ondelete="RESTRICT",
            name="fk_incident_notifications_incident_scope_owner",
        ),
        ForeignKeyConstraint(
            ["channel_id", "scope", "owner_scope_key"],
            [
                "alert_channels.id",
                "alert_channels.scope",
                "alert_channels.owner_scope_key",
            ],
            ondelete="RESTRICT",
            name="fk_incident_notifications_channel_scope_owner",
        ),
        Index(
            "ix_incident_notifications_due",
            "scope",
            "owner_scope_key",
            "status",
            "next_attempt_at",
        ),
        Index(
            "ix_incident_notifications_incident_created",
            "scope",
            "owner_scope_key",
            "incident_id",
            "created_at",
        ),
        Index(
            "ix_incident_notifications_channel_created",
            "scope",
            "owner_scope_key",
            "channel_id",
            "status",
            "created_at",
        ),
        Index(
            "ix_incident_notifications_inapp_unread",
            "scope",
            "owner_scope_key",
            "created_at",
            postgresql_where=text("status = 'SENT' AND read_at IS NULL"),
        ),
        CheckConstraint("scope IN ('TENANT', 'PLATFORM')", name="in_scope_valid"),
        CheckConstraint(
            "(scope = 'PLATFORM' AND tenant_id IS NULL) "
            "OR (scope = 'TENANT' AND tenant_id IS NOT NULL)",
            name="in_scope_tenant_consistent",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'PROCESSING', 'SENT', "
            "'RETRY_SCHEDULED', 'DEAD_LETTER', 'SUPPRESSED')",
            name="in_status_valid",
        ),
        CheckConstraint("attempts >= 0", name="in_attempts_non_neg"),
        CheckConstraint("max_attempts >= 1", name="in_max_attempts_pos"),
        CheckConstraint("delivery_epoch >= 0", name="in_delivery_epoch_non_neg"),
    )

    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    tenant_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    owner_scope_key: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        Computed(_OWNER_SCOPE_SQL, persisted=True),
        nullable=False,
    )
    incident_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    channel_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(220), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PENDING", server_default="PENDING"
    )
    payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, server_default="5"
    )
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    lease_token: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    delivery_epoch: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    last_http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    read_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
