from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.tenant_context import VerifiedTenantContext
from app.modules.identity.dependencies import (
    AuthenticatedPrincipal,
    get_db_session_factory,
    require_platform_admin,
    require_tenant_permission,
)
from app.modules.identity.service import AuthError, ConflictError
from app.modules.monitoring.reconciliation_service import (
    get_reconciliation_finding,
    get_reconciliation_run,
    get_reconciliation_summary,
    list_reconciliation_findings,
    list_reconciliation_runs,
    run_tenant_reconciliation,
    update_reconciliation_finding_resolution,
)
from app.modules.monitoring.schemas import (
    JobsSummaryResponse,
    QueueChannelMetrics,
    ReconciliationFindingResponse,
    ReconciliationFindingReviewRequest,
    ReconciliationRunRequest,
    ReconciliationRunResponse,
    ReconciliationSummaryResponse,
    StuckJobItem,
    StuckJobsResponse,
    TenantQueuesResponse,
    WorkerHeartbeatResponse,
)
from app.modules.monitoring.worker_service import (
    EvaluatedWorker,
    get_tenant_jobs_summary,
    get_tenant_queue_metrics,
    get_worker,
    list_tenant_stuck_jobs,
    list_workers,
)

ops_router = APIRouter(prefix="/ops", tags=["ops-monitoring"])


def _to_worker_response(ev: EvaluatedWorker) -> WorkerHeartbeatResponse:
    hb = ev.heartbeat
    return WorkerHeartbeatResponse(
        id=hb.id,
        worker_name=hb.worker_name,
        worker_type=hb.worker_type,
        hostname=hb.hostname,
        pid=hb.pid,
        status=hb.status,
        liveness_status=ev.liveness_status,
        execution_health=ev.execution_health,
        heartbeat_age_seconds=ev.heartbeat_age_seconds,
        started_at=hb.started_at,
        last_heartbeat_at=hb.last_heartbeat_at,
        last_successful_cycle_at=hb.last_successful_cycle_at,
        current_task=hb.current_task,
        current_task_started_at=hb.current_task_started_at,
        last_cycle_duration_ms=hb.last_cycle_duration_ms,
        last_processed_count=hb.last_processed_count,
        consecutive_failures=hb.consecutive_failures,
        last_error=hb.last_error,
    )


@ops_router.get("/workers", response_model=list[WorkerHeartbeatResponse])
def list_workers_endpoint(
    _admin: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[WorkerHeartbeatResponse]:
    """Platform-admin-only listing of all background worker instances and health."""
    rows = list_workers(session_factory, settings=settings)
    return [_to_worker_response(r) for r in rows]


@ops_router.get("/workers/{worker_id}", response_model=WorkerHeartbeatResponse)
def get_worker_endpoint(
    worker_id: UUID,
    _admin: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> WorkerHeartbeatResponse:
    """Platform-admin-only worker instance heartbeat detail."""
    try:
        ev = get_worker(session_factory, settings=settings, worker_id=worker_id)
    except AuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return _to_worker_response(ev)


@ops_router.get("/queues", response_model=TenantQueuesResponse)
def get_queues_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> TenantQueuesResponse:
    """Tenant-scoped read-only queue observability across all 5 processing channels."""
    now = datetime.now(UTC)
    metrics = get_tenant_queue_metrics(session_factory, tenant_ctx=tenant_ctx, now=now)
    return TenantQueuesResponse(
        tenant_id=tenant_ctx.tenant_id,
        evaluated_at=now,
        queues=[QueueChannelMetrics.model_validate(m) for m in metrics],
    )


@ops_router.get("/jobs/summary", response_model=JobsSummaryResponse)
def get_jobs_summary_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> JobsSummaryResponse:
    """Tenant-scoped read-only provisioning job summary."""
    summary = get_tenant_jobs_summary(session_factory, tenant_ctx=tenant_ctx, settings=settings)
    return JobsSummaryResponse.model_validate(summary)


@ops_router.get("/jobs/stuck", response_model=StuckJobsResponse)
def get_stuck_jobs_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> StuckJobsResponse:
    """Tenant-scoped read-only detection of stuck RUNNING jobs, dead-letters & delayed outbox."""
    now = datetime.now(UTC)
    items = list_tenant_stuck_jobs(
        session_factory, tenant_ctx=tenant_ctx, settings=settings, now=now
    )
    return StuckJobsResponse(
        tenant_id=tenant_ctx.tenant_id,
        evaluated_at=now,
        stuck_threshold_seconds=settings.stuck_job_threshold_seconds,
        outbox_delay_threshold_seconds=settings.outbox_delay_threshold_seconds,
        items=[StuckJobItem.model_validate(i) for i in items],
    )


@ops_router.post(
    "/reconciliation/run",
    response_model=ReconciliationRunResponse,
    status_code=201,
)
def run_reconciliation_endpoint(
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.reconcile"))
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    payload: ReconciliationRunRequest | None = None,
) -> ReconciliationRunResponse:
    """Trigger a tenant-scoped, read-only financial & subscription reconciliation run."""
    req = payload or ReconciliationRunRequest()
    request_id = getattr(request.state, "request_id", None)
    try:
        run = run_tenant_reconciliation(
            session_factory,
            tenant_ctx=tenant_ctx,
            settings=settings,
            batch_size=req.batch_size,
            trigger_source="API",
            rule_groups=tuple(req.rule_groups) if req.rule_groups else None,
            request_id=request_id,
        )
    except ConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "reconciliation_already_running", "message": exc.message},
        ) from exc
    except AuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return ReconciliationRunResponse.model_validate(run)


@ops_router.get("/reconciliation/runs", response_model=list[ReconciliationRunResponse])
def list_reconciliation_runs_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ReconciliationRunResponse]:
    """List tenant-scoped reconciliation execution runs."""
    runs = list_reconciliation_runs(
        session_factory, tenant_ctx=tenant_ctx, limit=limit, offset=offset
    )
    return [ReconciliationRunResponse.model_validate(r) for r in runs]


@ops_router.get("/reconciliation/runs/{run_id}", response_model=ReconciliationRunResponse)
def get_reconciliation_run_endpoint(
    run_id: UUID,
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> ReconciliationRunResponse:
    """Get detail for a single tenant-scoped reconciliation run."""
    try:
        run = get_reconciliation_run(session_factory, tenant_ctx=tenant_ctx, run_id=run_id)
    except AuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return ReconciliationRunResponse.model_validate(run)


@ops_router.get("/reconciliation/findings", response_model=list[ReconciliationFindingResponse])
def list_reconciliation_findings_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    classification: str | None = None,
    severity: str | None = None,
    resolution_status: str | None = None,
    rule_code: str | None = None,
    resource_type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ReconciliationFindingResponse]:
    """List tenant-scoped reconciliation findings with optional filters."""
    rows = list_reconciliation_findings(
        session_factory,
        tenant_ctx=tenant_ctx,
        classification=classification,
        severity=severity,
        resolution_status=resolution_status,
        rule_code=rule_code,
        resource_type=resource_type,
        limit=limit,
        offset=offset,
    )
    return [ReconciliationFindingResponse.model_validate(r) for r in rows]


@ops_router.get(
    "/reconciliation/findings/{finding_id}",
    response_model=ReconciliationFindingResponse,
)
def get_reconciliation_finding_endpoint(
    finding_id: UUID,
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> ReconciliationFindingResponse:
    """Get detail for a single tenant-scoped reconciliation finding."""
    try:
        finding = get_reconciliation_finding(
            session_factory, tenant_ctx=tenant_ctx, finding_id=finding_id
        )
    except AuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return ReconciliationFindingResponse.model_validate(finding)


@ops_router.patch(
    "/reconciliation/findings/{finding_id}",
    response_model=ReconciliationFindingResponse,
)
def review_reconciliation_finding_endpoint(
    finding_id: UUID,
    payload: ReconciliationFindingReviewRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.reconcile"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> ReconciliationFindingResponse:
    """Mark a finding reviewed/resolved/dismissed without mutating any financial record."""
    request_id = getattr(request.state, "request_id", None)
    try:
        finding = update_reconciliation_finding_resolution(
            session_factory,
            tenant_ctx=tenant_ctx,
            finding_id=finding_id,
            resolution_status=payload.resolution_status,
            resolution_notes=payload.resolution_notes,
            request_id=request_id,
        )
    except AuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return ReconciliationFindingResponse.model_validate(finding)


@ops_router.get("/reconciliation/summary", response_model=ReconciliationSummaryResponse)
def get_reconciliation_summary_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> ReconciliationSummaryResponse:
    """Return tenant-scoped reconciliation summary across classifications, severities, and rules."""
    summary = get_reconciliation_summary(session_factory, tenant_ctx=tenant_ctx)
    return ReconciliationSummaryResponse.model_validate(summary)
