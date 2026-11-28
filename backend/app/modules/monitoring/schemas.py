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


# ---------------------------------------------------------------------------
# Milestone 11.5: Network Infrastructure Monitoring & Bounded Polling Schemas
# ---------------------------------------------------------------------------
NetworkHealthClassification = Literal["HEALTHY", "DEGRADED", "UNAVAILABLE"]


class CoaWindowSummary(BaseModel):
    window_hours: int
    window_start: datetime
    window_end: datetime
    total_attempts: int
    acked: int
    naked: int
    timed_out: int
    network_blocked: int
    error: int
    ack_rate_pct: float | None = None
    avg_latency_ms: float | None = None


class SiteHealthSummaryItem(BaseModel):
    site_id: UUID | None = None
    site_name: str
    site_code: str | None = None
    site_status: str | None = None
    total_routers: int
    online: int
    degraded: int
    offline: int
    registered: int
    maintenance: int
    stale_health_checks: int


class NetworkFleetSummaryResponse(BaseModel):
    tenant_id: UUID
    evaluated_at: datetime
    overall_status: NetworkHealthClassification
    total_routers: int
    online_routers: int
    degraded_routers: int
    offline_routers: int
    registered_routers: int
    maintenance_routers: int
    stale_health_check_routers: int
    resource_pressure_routers: int
    active_sessions: int
    suspected_stale_sessions: int
    suspected_stale_session_threshold_seconds: int
    open_accounting_anomalies: int
    coa_summary: CoaWindowSummary
    sites: list[SiteHealthSummaryItem]


class MonitoredRouterItem(BaseModel):
    router_id: UUID
    name: str
    vendor: str
    site_id: UUID | None = None
    site_name: str | None = None
    nas_identifier: str
    status: str
    is_unhealthy: bool
    health_check_stale: bool
    last_seen_at: datetime | None = None
    last_health_check_at: datetime | None = None
    last_health_error: str | None = None
    latest_latency_ms: int | None = None
    latest_cpu_load_pct: int | None = None
    latest_memory_used_pct: int | None = None
    latest_uptime_seconds: int | None = None
    cpu_pressure: bool = False
    memory_pressure: bool = False
    latency_pressure: bool = False
    active_sessions: int = 0
    suspected_stale_sessions: int = 0
    open_accounting_anomalies: int = 0
    coa_attempts_in_window: int = 0
    coa_failures_in_window: int = 0


class MonitoredRoutersPageResponse(BaseModel):
    tenant_id: UUID
    evaluated_at: datetime
    total: int
    limit: int
    offset: int
    items: list[MonitoredRouterItem]


class RouterMetricPoint(BaseModel):
    id: UUID
    status: str
    latency_ms: int | None = None
    cpu_load_pct: int | None = None
    memory_used_pct: int | None = None
    uptime_seconds: int | None = None
    reported_identity: str | None = None
    reported_version: str | None = None
    error_message: str | None = None
    checked_at: datetime


class RouterCredentialReadiness(BaseModel):
    has_api_credential: bool
    api_key_version: int | None = None
    has_radius_nas_secret: bool
    radius_secret_key_version: int | None = None
    has_radius_coa_secret: bool
    coa_secret_key_version: int | None = None
    nas_synchronized: bool
    nas_sync_issue: str | None = None


class RouterDiagnosticsResponse(BaseModel):
    tenant_id: UUID
    evaluated_at: datetime
    router_id: UUID
    name: str
    vendor: str
    model: str | None = None
    routeros_version: str | None = None
    site_id: UUID | None = None
    site_name: str | None = None
    nas_identifier: str
    nas_ip_address: str | None = None
    status: str
    health_check_stale: bool
    last_seen_at: datetime | None = None
    last_health_check_at: datetime | None = None
    last_health_error: str | None = None
    consecutive_failures: int
    cpu_pressure: bool
    memory_pressure: bool
    latency_pressure: bool
    avg_latency_ms: float | None = None
    max_latency_ms: int | None = None
    reboot_detected: bool
    reboot_detected_at: datetime | None = None
    previous_uptime_seconds: int | None = None
    current_uptime_seconds: int | None = None
    active_sessions: int
    suspected_stale_sessions: int
    suspected_stale_session_threshold_seconds: int
    open_accounting_anomalies: int
    accounting_receipts_in_window: int
    coa_summary: CoaWindowSummary
    credential_readiness: RouterCredentialReadiness
    recent_metrics: list[RouterMetricPoint]


class RadiusOperationalSummaryResponse(BaseModel):
    tenant_id: UUID
    evaluated_at: datetime
    window_hours: int
    total_non_maintenance_routers: int
    nas_synchronized_routers: int
    nas_unsynchronized_router_ids: list[UUID]
    active_sessions: int
    suspected_stale_sessions: int
    suspected_stale_session_threshold_seconds: int
    accounting_receipts_in_window: int
    accounting_receipts_by_tier: dict[str, int]
    last_accounting_event_at: datetime | None = None
    open_accounting_anomalies: int
    open_anomalies_by_type: dict[str, int]
    coa_summary: CoaWindowSummary


class RouterPollRequest(BaseModel):
    batch_size: int = Field(default=20, ge=1, le=20)
    max_routers: int = Field(default=100, ge=1, le=100)
    max_concurrency: int = Field(default=4, ge=1, le=4)


class RouterPollItemResult(BaseModel):
    router_id: UUID
    router_name: str
    outcome: Literal[
        "ONLINE",
        "DEGRADED",
        "OFFLINE",
        "SKIPPED_IN_PROGRESS",
        "SKIPPED_LOCK_UNAVAILABLE",
        "ERROR",
    ]
    latency_ms: int | None = None
    error: str | None = None


class RouterPollSweepResponse(BaseModel):
    tenant_id: UUID
    started_at: datetime
    finished_at: datetime
    batch_size: int
    max_routers: int
    max_concurrency: int
    total_eligible: int
    polled: int
    online: int
    degraded: int
    offline: int
    skipped_in_progress: int
    skipped_lock_unavailable: int = 0
    errors: int
    truncated_by_limit: bool
    results: list[RouterPollItemResult]


# ---------------------------------------------------------------------------
# Milestone 11.6: Bounded Automated Recovery & Manual Replay Schemas
# ---------------------------------------------------------------------------
class RecoveryOperationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    action_type: str
    target_resource_type: str
    target_resource_id: UUID
    status: str
    trigger_source: str
    execution_epoch: int
    attempts: int
    max_attempts: int
    next_retry_at: datetime | None = None
    replay_generation: int
    parent_operation_id: UUID | None = None
    requested_by_user_id: UUID | None = None
    approved_by_user_id: UUID | None = None
    approved_at: datetime | None = None
    reason: str
    last_error: str | None = None
    result_json: dict[str, Any]
    request_id: str | None = None
    created_at: datetime
    updated_at: datetime


class RecoveryEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    recovery_operation_id: UUID | None = None
    action_type: str
    target_resource_type: str
    target_resource_id: UUID
    event_type: str
    status_before: str | None = None
    status_after: str | None = None
    execution_epoch: int
    attempt_number: int
    replay_generation: int
    actor_type: str
    actor_user_id: UUID | None = None
    error_message: str | None = None
    details_json: dict[str, Any]
    request_id: str | None = None
    created_at: datetime


class RecoverySummaryResponse(BaseModel):
    tenant_id: UUID
    total_operations: int
    by_status: dict[str, int]
    by_action_type: dict[str, int]
    circuit_breaker_open: bool


class RecoverySweepRequest(BaseModel):
    max_operations: int = Field(default=25, ge=1, le=25)


class RecoverySweepResponse(BaseModel):
    tenant_id: UUID
    supersession: dict[str, int]
    detection: dict[str, Any]
    execution: dict[str, int]


class RecoveryApprovalRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)
    execute_now: bool = True


class RecoveryCancelRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


# ---------------------------------------------------------------------------
# Milestone 11.7.6: Incident Management, Alerting & NOC Inbox Schemas
# ---------------------------------------------------------------------------
IncidentSeverity = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
IncidentStatus = Literal[
    "OPEN", "ACKNOWLEDGED", "INVESTIGATING", "SUPPRESSED", "RESOLVED", "CLOSED"
]
IncidentSubsystem = Literal[
    "HEALTH", "WORKER", "QUEUE", "NETWORK", "RADIUS", "RECONCILIATION", "RECOVERY"
]
AlertChannelType = Literal["IN_APP", "WEBHOOK", "EMAIL", "SMS"]


class IncidentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    scope: Literal["TENANT", "PLATFORM"]
    tenant_id: UUID | None = None
    dedup_key: str
    source_subsystem: str
    category: str
    resource_type: str
    resource_id: str
    severity: IncidentSeverity
    status: IncidentStatus
    title: str
    summary: str
    evidence_json: dict[str, Any]
    occurrence_count: int
    first_detected_at: datetime
    last_seen_at: datetime
    clear_observation_count: int
    last_clear_observed_at: datetime | None = None
    ack_sla_due_at: datetime | None = None
    resolve_sla_due_at: datetime | None = None
    escalation_level: int
    acknowledged_at: datetime | None = None
    acknowledged_by_user_id: UUID | None = None
    assigned_to_user_id: UUID | None = None
    resolved_at: datetime | None = None
    resolved_by_user_id: UUID | None = None
    resolution_notes: str | None = None
    closed_at: datetime | None = None
    closed_by_user_id: UUID | None = None
    suppressed_until: datetime | None = None
    parent_incident_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class IncidentEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    scope: Literal["TENANT", "PLATFORM"]
    tenant_id: UUID | None = None
    incident_id: UUID
    event_type: str
    status_before: str | None = None
    status_after: str | None = None
    actor_type: str
    actor_user_id: UUID | None = None
    reason: str | None = None
    details_json: dict[str, Any]
    request_id: str | None = None
    created_at: datetime


class IncidentAcknowledgeRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class IncidentInvestigateRequest(BaseModel):
    assigned_to_user_id: UUID | None = None
    reason: str | None = Field(default=None, max_length=500)


class IncidentSuppressRequest(BaseModel):
    suppressed_until: datetime
    reason: str = Field(min_length=3, max_length=500)


class IncidentReasonRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class IncidentCommentRequest(BaseModel):
    comment: str = Field(min_length=1, max_length=500)


class ScopedIncidentSuppressRequest(BaseModel):
    source_subsystem: IncidentSubsystem
    suppressed_until: datetime
    reason: str = Field(min_length=3, max_length=500)
    resource_type: str | None = Field(default=None, max_length=64)
    resource_id: str | None = Field(default=None, max_length=120)
    max_items: int = Field(default=100, ge=1, le=200)


class ScopedIncidentSuppressResponse(BaseModel):
    tenant_id: UUID
    source_subsystem: str
    resource_type: str | None = None
    resource_id: str | None = None
    suppressed_count: int
    incident_ids: list[UUID]
    truncated: bool


class AlertChannelResponse(BaseModel):
    """Alert channel representation; NEVER exposes plaintext or encrypted secret material."""

    id: UUID
    scope: Literal["TENANT", "PLATFORM"]
    tenant_id: UUID | None = None
    name: str
    channel_type: AlertChannelType
    is_enabled: bool
    min_severity: IncidentSeverity
    subsystems_json: list[str]
    config_json: dict[str, Any]
    has_secret: bool
    secret_key_version: int | None = None
    secret_purpose: str | None = None
    created_by_user_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class AlertChannelCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    channel_type: AlertChannelType
    min_severity: IncidentSeverity = "MEDIUM"
    subsystems: list[IncidentSubsystem] | None = None
    config_json: dict[str, Any] | None = None
    secret: str | None = Field(default=None, max_length=512)
    is_enabled: bool = True


class AlertChannelUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    min_severity: IncidentSeverity | None = None
    subsystems: list[IncidentSubsystem] | None = None
    config_json: dict[str, Any] | None = None
    secret: str | None = Field(default=None, max_length=512)
    is_enabled: bool | None = None


class IncidentNotificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    scope: Literal["TENANT", "PLATFORM"]
    tenant_id: UUID | None = None
    incident_id: UUID
    channel_id: UUID
    event_type: str
    idempotency_key: str
    status: str
    payload_json: dict[str, Any]
    attempts: int
    max_attempts: int
    next_attempt_at: datetime
    delivery_epoch: int
    last_http_status: int | None = None
    last_error: str | None = None
    sent_at: datetime | None = None
    read_at: datetime | None = None
    read_by_user_id: UUID | None = None
    created_at: datetime
    updated_at: datetime
