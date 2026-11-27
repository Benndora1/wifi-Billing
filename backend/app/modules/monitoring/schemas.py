from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

WorkerLiveness = Literal["ALIVE", "LONG_RUNNING", "STALE", "STOPPED"]
WorkerExecutionHealth = Literal["HEALTHY", "DEGRADED", "UNHEALTHY"]


class WorkerHeartbeatResponse(BaseModel):
    id: UUID
    worker_name: str
    worker_type: str
    hostname: str
    pid: int
    status: str
    liveness_status: WorkerLiveness
    execution_health: WorkerExecutionHealth
    heartbeat_age_seconds: float
    started_at: datetime
    last_heartbeat_at: datetime
    last_successful_cycle_at: datetime | None
    current_task: str | None
    current_task_started_at: datetime | None
    last_cycle_duration_ms: int | None
    last_processed_count: int
    consecutive_failures: int
    last_error: str | None


class QueueChannelMetrics(BaseModel):
    queue_name: str
    pending: int
    processing: int
    failed: int
    dead_letter: int
    oldest_pending_age_seconds: float | None = None
    total_retries: int = 0
    avg_latency_ms: float | None = None
    extra: dict[str, int] = {}


class TenantQueuesResponse(BaseModel):
    tenant_id: UUID
    evaluated_at: datetime
    queues: list[QueueChannelMetrics]


class JobsSummaryResponse(BaseModel):
    tenant_id: UUID
    evaluated_at: datetime
    total_jobs: int
    pending: int
    running: int
    partial_retry: int
    succeeded: int
    failed: int
    dead_letter: int
    stuck_running: int
    total_attempts: int
    by_job_type: dict[str, int]


class StuckJobItem(BaseModel):
    resource_type: Literal["provisioning_job", "outbox_event"]
    resource_id: UUID
    job_type: str
    status: str
    reason: str
    attempts: int
    age_seconds: float
    last_error: str | None = None
    updated_at: datetime


class StuckJobsResponse(BaseModel):
    tenant_id: UUID
    evaluated_at: datetime
    stuck_threshold_seconds: int
    outbox_delay_threshold_seconds: int
    items: list[StuckJobItem]


ReconciliationRunStatus = Literal["RUNNING", "COMPLETED", "PARTIAL_FAILURE", "FAILED"]
ReconciliationClassification = Literal[
    "DETERMINISTIC", "POTENTIAL", "INFORMATIONAL", "REQUIRES_MANUAL_REVIEW"
]
ReconciliationSeverity = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
ReconciliationResolutionStatus = Literal["OPEN", "ACKNOWLEDGED", "RESOLVED", "DISMISSED"]


class ReconciliationRunRequest(BaseModel):
    batch_size: int = Field(default=200, ge=1, le=1000)
    rule_groups: list[Literal["payments", "refunds", "subscriptions", "provisioning"]] | None = None


class ReconciliationRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    status: ReconciliationRunStatus
    trigger_source: str
    triggered_by_user_id: UUID | None
    batch_size: int
    started_at: datetime
    last_progress_at: datetime
    finished_at: datetime | None
    rules_evaluated_json: list[str]
    rules_failed_json: list[str]
    records_inspected: int
    findings_created: int
    findings_updated: int
    findings_reopened: int
    error_summary: str | None


class ReconciliationFindingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    dedup_key: str
    rule_code: str
    classification: ReconciliationClassification
    severity: ReconciliationSeverity
    resource_type: str
    resource_id: str
    summary: str
    evidence_json: dict[str, Any]
    expected_value: str | None
    actual_value: str | None
    currency_code: str | None
    resolution_status: ReconciliationResolutionStatus
    resolution_notes: str | None
    resolved_by_user_id: UUID | None
    resolved_at: datetime | None
    first_detected_at: datetime
    last_detected_at: datetime
    last_run_id: UUID | None
    occurrence_count: int


class ReconciliationFindingReviewRequest(BaseModel):
    resolution_status: ReconciliationResolutionStatus
    resolution_notes: str | None = Field(default=None, max_length=2000)


class ReconciliationSummaryResponse(BaseModel):
    tenant_id: UUID
    evaluated_at: datetime
    total_findings: int
    open_findings: int
    acknowledged_findings: int
    resolved_findings: int
    dismissed_findings: int
    open_by_classification: dict[str, int]
    open_by_severity: dict[str, int]
    open_by_rule_code: dict[str, int]
    latest_run: ReconciliationRunResponse | None = None
