from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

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
