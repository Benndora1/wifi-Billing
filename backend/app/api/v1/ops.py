from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.routers import get_router_adapter
from app.api.v1.subscriptions import get_coa_adapter
from app.core.config import Settings, get_settings
from app.db.tenant_context import VerifiedTenantContext
from app.integrations.radius.coa import SessionControlAdapter
from app.integrations.routers.base import RouterAdapter
from app.modules.identity.dependencies import (
    AuthenticatedPrincipal,
    get_db_session_factory,
    require_platform_admin,
    require_tenant_permission,
)
from app.modules.identity.service import AuthError, ConflictError
from app.modules.monitoring.network_monitoring_service import (
    get_tenant_network_summary,
    get_tenant_radius_operational_summary,
    get_tenant_router_diagnostics,
    list_tenant_monitored_routers,
    poll_tenant_routers_health,
)
from app.modules.monitoring.reconciliation_service import (
    get_reconciliation_finding,
    get_reconciliation_run,
    get_reconciliation_summary,
    list_reconciliation_findings,
    list_reconciliation_runs,
    run_tenant_reconciliation,
    update_reconciliation_finding_resolution,
)
from app.modules.monitoring.recovery_service import (
    RecoveryConflictError,
    RecoveryPolicyRejectedError,
    approve_dead_letter_job_replay,
    approve_failed_outbox_replay,
    cancel_recovery_operation,
    get_recovery_operation,
    get_recovery_summary,
    list_recovery_events,
    list_recovery_operations,
    run_tenant_recovery_sweep,
)
from app.modules.monitoring.schemas import (
    JobsSummaryResponse,
    MonitoredRoutersPageResponse,
    NetworkFleetSummaryResponse,
    QueueChannelMetrics,
    RadiusOperationalSummaryResponse,
    ReconciliationFindingResponse,
    ReconciliationFindingReviewRequest,
    ReconciliationRunRequest,
    ReconciliationRunResponse,
    ReconciliationSummaryResponse,
    RecoveryApprovalRequest,
    RecoveryCancelRequest,
    RecoveryEventResponse,
    RecoveryOperationResponse,
    RecoverySummaryResponse,
    RecoverySweepRequest,
    RecoverySweepResponse,
    RouterDiagnosticsResponse,
    RouterPollRequest,
    RouterPollSweepResponse,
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


# ---------------------------------------------------------------------------
# Milestone 11.5: Network Infrastructure Monitoring & Bounded Polling Endpoints
# ---------------------------------------------------------------------------
@ops_router.get("/network/summary", response_model=NetworkFleetSummaryResponse)
def get_network_summary_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    coa_window_hours: Annotated[int | None, Query(ge=1, le=168)] = None,
) -> NetworkFleetSummaryResponse:
    """Tenant-scoped read-only network fleet and site health summary."""
    summary = get_tenant_network_summary(
        session_factory,
        tenant_ctx=tenant_ctx,
        settings=settings,
        coa_window_hours=coa_window_hours,
    )
    return NetworkFleetSummaryResponse.model_validate(summary)


@ops_router.get("/network/routers", response_model=MonitoredRoutersPageResponse)
def list_monitored_routers_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    status: str | None = None,
    site_id: UUID | None = None,
    only_unhealthy: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MonitoredRoutersPageResponse:
    """Tenant-scoped paginated read-only router monitoring list."""
    page = list_tenant_monitored_routers(
        session_factory,
        tenant_ctx=tenant_ctx,
        settings=settings,
        status_filter=status,
        site_id=site_id,
        only_unhealthy=only_unhealthy,
        limit=limit,
        offset=offset,
    )
    return MonitoredRoutersPageResponse.model_validate(page)


@ops_router.get("/network/routers/{router_id}", response_model=RouterDiagnosticsResponse)
def get_router_diagnostics_endpoint(
    router_id: UUID,
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    history_limit: Annotated[int, Query(ge=1, le=100)] = 20,
    coa_window_hours: Annotated[int | None, Query(ge=1, le=168)] = None,
) -> RouterDiagnosticsResponse:
    """Tenant-scoped read-only detailed operational diagnostics for one router."""
    try:
        diag = get_tenant_router_diagnostics(
            session_factory,
            tenant_ctx=tenant_ctx,
            settings=settings,
            router_id=router_id,
            history_limit=history_limit,
            coa_window_hours=coa_window_hours,
        )
    except AuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return RouterDiagnosticsResponse.model_validate(diag)


@ops_router.get("/network/radius", response_model=RadiusOperationalSummaryResponse)
def get_radius_operational_summary_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    window_hours: Annotated[int | None, Query(ge=1, le=168)] = None,
) -> RadiusOperationalSummaryResponse:
    """Tenant-scoped read-only FreeRADIUS, accounting, NAS sync & CoA operational summary."""
    summary = get_tenant_radius_operational_summary(
        session_factory,
        tenant_ctx=tenant_ctx,
        settings=settings,
        window_hours=window_hours,
    )
    return RadiusOperationalSummaryResponse.model_validate(summary)


@ops_router.post("/network/routers/poll", response_model=RouterPollSweepResponse)
def poll_tenant_routers_endpoint(
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("network.routers.check"))
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    adapter: Annotated[RouterAdapter, Depends(get_router_adapter)],
    payload: RouterPollRequest | None = None,
) -> RouterPollSweepResponse:
    """Bounded on-demand router health poll (requires separate network.routers.check permission)."""
    req = payload or RouterPollRequest()
    request_id = getattr(request.state, "request_id", None) or request.headers.get("X-Request-ID")
    sweep = poll_tenant_routers_health(
        session_factory,
        settings=settings,
        adapter=adapter,
        tenant_ctx=tenant_ctx,
        batch_size=req.batch_size,
        max_routers=req.max_routers,
        max_concurrency=req.max_concurrency,
        request_id=request_id,
    )
    return RouterPollSweepResponse.model_validate(sweep)


# ---------------------------------------------------------------------------
# Milestone 11.6.5: Tenant & Platform Recovery Endpoints (Separated Permissions)
# ---------------------------------------------------------------------------
def _raise_recovery_http(exc: Exception) -> None:
    if isinstance(exc, AuthError):
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    if isinstance(exc, RecoveryPolicyRejectedError):
        raise HTTPException(
            status_code=409,
            detail={"code": "recovery_policy_rejected", "message": str(exc)},
        ) from exc
    if isinstance(exc, RecoveryConflictError):
        raise HTTPException(
            status_code=409,
            detail={"code": "recovery_conflict", "message": str(exc)},
        ) from exc
    raise exc


@ops_router.get("/recovery/summary", response_model=RecoverySummaryResponse)
def get_recovery_summary_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> RecoverySummaryResponse:
    """Tenant-scoped read-only recovery summary (requires ops.read)."""
    summary = get_recovery_summary(session_factory, tenant_ctx=tenant_ctx, settings=settings)
    return RecoverySummaryResponse.model_validate(summary)


@ops_router.get("/recovery/operations", response_model=list[RecoveryOperationResponse])
def list_recovery_operations_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    status: str | None = None,
    action_type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RecoveryOperationResponse]:
    """List tenant-scoped durable recovery operations (requires ops.read)."""
    rows = list_recovery_operations(
        session_factory,
        tenant_ctx=tenant_ctx,
        status=status,
        action_type=action_type,
        limit=limit,
        offset=offset,
    )
    return [RecoveryOperationResponse.model_validate(r) for r in rows]


@ops_router.get("/recovery/operations/{operation_id}", response_model=RecoveryOperationResponse)
def get_recovery_operation_endpoint(
    operation_id: UUID,
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> RecoveryOperationResponse:
    """Fetch a single tenant-scoped recovery operation (requires ops.read)."""
    try:
        row = get_recovery_operation(
            session_factory, tenant_ctx=tenant_ctx, operation_id=operation_id
        )
    except AuthError as exc:
        _raise_recovery_http(exc)
    return RecoveryOperationResponse.model_validate(row)


@ops_router.get("/recovery/events", response_model=list[RecoveryEventResponse])
def list_recovery_events_endpoint(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    operation_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RecoveryEventResponse]:
    """List tenant-scoped append-only recovery events (requires ops.read)."""
    rows = list_recovery_events(
        session_factory,
        tenant_ctx=tenant_ctx,
        operation_id=operation_id,
        limit=limit,
        offset=offset,
    )
    return [RecoveryEventResponse.model_validate(r) for r in rows]


@ops_router.post("/recovery/sweep", response_model=RecoverySweepResponse)
def run_tenant_recovery_sweep_endpoint(
    request: Request,
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.recover"))],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    coa_adapter: Annotated[SessionControlAdapter, Depends(get_coa_adapter)],
    router_adapter: Annotated[RouterAdapter, Depends(get_router_adapter)],
    payload: RecoverySweepRequest | None = None,
) -> RecoverySweepResponse:
    """Trigger bounded tenant-scoped automatic recovery sweep (requires ops.recover)."""
    req = payload or RecoverySweepRequest()
    request_id = getattr(request.state, "request_id", None) or request.headers.get("X-Request-ID")
    report = run_tenant_recovery_sweep(
        session_factory,
        settings=settings,
        coa_adapter=coa_adapter,
        router_adapter=router_adapter,
        tenant_ctx=tenant_ctx,
        trigger_source="TENANT_API",
        max_operations=req.max_operations,
        actor_type="TENANT_USER",
        request_id=request_id,
    )
    return RecoverySweepResponse.model_validate(report)


@ops_router.post(
    "/recovery/operations/{operation_id}/cancel", response_model=RecoveryOperationResponse
)
def cancel_recovery_operation_endpoint(
    operation_id: UUID,
    payload: RecoveryCancelRequest,
    request: Request,
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("ops.recover"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> RecoveryOperationResponse:
    """Cancel a PENDING or FAILED tenant recovery operation (requires ops.recover)."""
    request_id = getattr(request.state, "request_id", None) or request.headers.get("X-Request-ID")
    try:
        op = cancel_recovery_operation(
            session_factory,
            tenant_ctx=tenant_ctx,
            operation_id=operation_id,
            reason=payload.reason,
            actor_type="TENANT_USER",
            request_id=request_id,
        )
    except (AuthError, RecoveryConflictError) as exc:
        _raise_recovery_http(exc)
    return RecoveryOperationResponse.model_validate(op)


@ops_router.post(
    "/recovery/provisioning-jobs/{job_id}/replay", response_model=RecoveryOperationResponse
)
def approve_dead_letter_job_replay_endpoint(
    job_id: UUID,
    payload: RecoveryApprovalRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.recover.approve"))
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    coa_adapter: Annotated[SessionControlAdapter, Depends(get_coa_adapter)],
    router_adapter: Annotated[RouterAdapter, Depends(get_router_adapter)],
) -> RecoveryOperationResponse:
    """Explicitly approve & replay eligible DEAD_LETTER job (requires ops.recover.approve)."""
    request_id = getattr(request.state, "request_id", None) or request.headers.get("X-Request-ID")
    try:
        op = approve_dead_letter_job_replay(
            session_factory,
            settings=settings,
            coa_adapter=coa_adapter,
            router_adapter=router_adapter,
            tenant_ctx=tenant_ctx,
            job_id=job_id,
            reason=payload.reason,
            trigger_source="TENANT_API",
            actor_type="TENANT_USER",
            execute_now=payload.execute_now,
            request_id=request_id,
        )
    except (AuthError, RecoveryPolicyRejectedError, RecoveryConflictError) as exc:
        _raise_recovery_http(exc)
    return RecoveryOperationResponse.model_validate(op)


@ops_router.post(
    "/recovery/outbox-events/{event_id}/replay", response_model=RecoveryOperationResponse
)
def approve_failed_outbox_replay_endpoint(
    event_id: UUID,
    payload: RecoveryApprovalRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("ops.recover.approve"))
    ],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    coa_adapter: Annotated[SessionControlAdapter, Depends(get_coa_adapter)],
    router_adapter: Annotated[RouterAdapter, Depends(get_router_adapter)],
) -> RecoveryOperationResponse:
    """Explicitly approve & replay eligible FAILED outbox event (requires ops.recover.approve)."""
    request_id = getattr(request.state, "request_id", None) or request.headers.get("X-Request-ID")
    try:
        op = approve_failed_outbox_replay(
            session_factory,
            settings=settings,
            coa_adapter=coa_adapter,
            router_adapter=router_adapter,
            tenant_ctx=tenant_ctx,
            event_id=event_id,
            reason=payload.reason,
            trigger_source="TENANT_API",
            actor_type="TENANT_USER",
            execute_now=payload.execute_now,
            request_id=request_id,
        )
    except (AuthError, RecoveryPolicyRejectedError, RecoveryConflictError) as exc:
        _raise_recovery_http(exc)
    return RecoveryOperationResponse.model_validate(op)


@ops_router.get(
    "/platform/recovery/tenants/{tenant_id}/operations",
    response_model=list[RecoveryOperationResponse],
)
def platform_list_tenant_recovery_operations_endpoint(
    tenant_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    status: str | None = None,
    action_type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RecoveryOperationResponse]:
    """Platform-admin inspection of a tenant's recovery operations."""
    ctx = VerifiedTenantContext(
        tenant_id=tenant_id, user_id=principal.user_id, membership_id=UUID(int=0)
    )
    rows = list_recovery_operations(
        session_factory,
        tenant_ctx=ctx,
        status=status,
        action_type=action_type,
        limit=limit,
        offset=offset,
    )
    return [RecoveryOperationResponse.model_validate(r) for r in rows]


@ops_router.get(
    "/platform/recovery/tenants/{tenant_id}/events",
    response_model=list[RecoveryEventResponse],
)
def platform_list_tenant_recovery_events_endpoint(
    tenant_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    operation_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RecoveryEventResponse]:
    """Platform-admin read-only inspection of a tenant's append-only recovery events."""
    ctx = VerifiedTenantContext(
        tenant_id=tenant_id, user_id=principal.user_id, membership_id=UUID(int=0)
    )
    rows = list_recovery_events(
        session_factory,
        tenant_ctx=ctx,
        operation_id=operation_id,
        limit=limit,
        offset=offset,
    )
    return [RecoveryEventResponse.model_validate(r) for r in rows]


@ops_router.post(
    "/platform/recovery/tenants/{tenant_id}/sweep",
    response_model=RecoverySweepResponse,
)
def platform_trigger_tenant_recovery_sweep_endpoint(
    tenant_id: UUID,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    coa_adapter: Annotated[SessionControlAdapter, Depends(get_coa_adapter)],
    router_adapter: Annotated[RouterAdapter, Depends(get_router_adapter)],
    payload: RecoverySweepRequest | None = None,
) -> RecoverySweepResponse:
    """Platform-admin bounded on-demand recovery sweep for a single tenant."""
    req = payload or RecoverySweepRequest()
    request_id = getattr(request.state, "request_id", None) or request.headers.get("X-Request-ID")
    ctx = VerifiedTenantContext(
        tenant_id=tenant_id, user_id=principal.user_id, membership_id=UUID(int=0)
    )
    report = run_tenant_recovery_sweep(
        session_factory,
        settings=settings,
        coa_adapter=coa_adapter,
        router_adapter=router_adapter,
        tenant_ctx=ctx,
        trigger_source="PLATFORM_API",
        max_operations=req.max_operations,
        actor_type="PLATFORM_ADMIN",
        request_id=request_id,
    )
    return RecoverySweepResponse.model_validate(report)


@ops_router.post(
    "/platform/recovery/tenants/{tenant_id}/provisioning-jobs/{job_id}/replay",
    response_model=RecoveryOperationResponse,
)
def platform_approve_dead_letter_job_replay_endpoint(
    tenant_id: UUID,
    job_id: UUID,
    payload: RecoveryApprovalRequest,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_platform_admin)],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    coa_adapter: Annotated[SessionControlAdapter, Depends(get_coa_adapter)],
    router_adapter: Annotated[RouterAdapter, Depends(get_router_adapter)],
) -> RecoveryOperationResponse:
    """Platform-admin explicit approval & replay of a tenant's DEAD_LETTER provisioning job."""
    request_id = getattr(request.state, "request_id", None) or request.headers.get("X-Request-ID")
    ctx = VerifiedTenantContext(
        tenant_id=tenant_id, user_id=principal.user_id, membership_id=UUID(int=0)
    )
    try:
        op = approve_dead_letter_job_replay(
            session_factory,
            settings=settings,
            coa_adapter=coa_adapter,
            router_adapter=router_adapter,
            tenant_ctx=ctx,
            job_id=job_id,
            reason=payload.reason,
            trigger_source="PLATFORM_API",
            actor_type="PLATFORM_ADMIN",
            execute_now=payload.execute_now,
            request_id=request_id,
        )
    except (AuthError, RecoveryPolicyRejectedError, RecoveryConflictError) as exc:
        _raise_recovery_http(exc)
    return RecoveryOperationResponse.model_validate(op)
