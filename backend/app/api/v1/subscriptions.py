from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.tenant_context import VerifiedTenantContext
from app.integrations.radius.coa import RadclientCoaAdapter, SessionControlAdapter
from app.modules.identity.dependencies import (
    get_db_session_factory,
    require_tenant_permission,
)
from app.modules.identity.service import AuthError
from app.modules.subscriptions.accounting_service import process_subscription_accounting_event
from app.modules.subscriptions.refund_service import record_allocated_refund
from app.modules.subscriptions.schemas import (
    AccountingAnomalyResponse,
    AccountingProcessResponse,
    AllocatedRefundCreateRequest,
    AllocatedRefundResponse,
    AnomalyResolveRequest,
    DisconnectAttemptResponse,
    ProvisioningJobResponse,
    SubscriptionAccountingEventRequest,
    SubscriptionResponse,
    SuspendSubscriptionRequest,
)
from app.modules.subscriptions.service import (
    execute_provisioning_job,
    list_accounting_anomalies,
    list_disconnect_attempts,
    list_provisioning_jobs,
    list_subscriptions,
    process_tenant_outbox_events,
    resolve_accounting_anomaly,
    suspend_subscription,
    sweep_due_subscriptions_for_tenant,
)

subscriptions_router = APIRouter(prefix="/subscriptions", tags=["subscriptions"])


def get_coa_adapter() -> SessionControlAdapter:
    return RadclientCoaAdapter()


def _raise_http(exc: AuthError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    ) from exc


@subscriptions_router.get("", response_model=list[SubscriptionResponse])
def list_subscriptions_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("subscriptions.read"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[SubscriptionResponse]:
    rows = list_subscriptions(session_factory, tenant_ctx=tenant_ctx)
    return [SubscriptionResponse.model_validate(r) for r in rows]


@subscriptions_router.post("/process-outbox")
def process_outbox_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("subscriptions.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    coa_adapter: Annotated[SessionControlAdapter, Depends(get_coa_adapter)],
) -> dict[str, int]:
    return process_tenant_outbox_events(
        session_factory,
        settings=settings,
        coa_adapter=coa_adapter,
        tenant_id=tenant_ctx.tenant_id,
    )


@subscriptions_router.post("/sweep-due")
def sweep_due_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("subscriptions.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    coa_adapter: Annotated[SessionControlAdapter, Depends(get_coa_adapter)],
) -> dict[str, int]:
    return sweep_due_subscriptions_for_tenant(
        session_factory,
        settings=settings,
        coa_adapter=coa_adapter,
        tenant_id=tenant_ctx.tenant_id,
    )


@subscriptions_router.post("/{subscription_id}/suspend", response_model=SubscriptionResponse)
def suspend_subscription_endpoint(
    subscription_id: UUID,
    payload: SuspendSubscriptionRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("subscriptions.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    coa_adapter: Annotated[SessionControlAdapter, Depends(get_coa_adapter)],
) -> SubscriptionResponse:
    try:
        sub = suspend_subscription(
            session_factory,
            settings=settings,
            coa_adapter=coa_adapter,
            tenant_ctx=tenant_ctx,
            subscription_id=subscription_id,
            reason=payload.reason,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
    return SubscriptionResponse.model_validate(sub)


@subscriptions_router.get("/provisioning-jobs", response_model=list[ProvisioningJobResponse])
def list_provisioning_jobs_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("subscriptions.read"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[ProvisioningJobResponse]:
    rows = list_provisioning_jobs(session_factory, tenant_ctx=tenant_ctx)
    return [ProvisioningJobResponse.model_validate(r) for r in rows]


@subscriptions_router.post(
    "/provisioning-jobs/{job_id}/retry", response_model=ProvisioningJobResponse
)
def retry_provisioning_job_endpoint(
    job_id: UUID,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("subscriptions.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    coa_adapter: Annotated[SessionControlAdapter, Depends(get_coa_adapter)],
) -> ProvisioningJobResponse:
    try:
        job = execute_provisioning_job(
            session_factory,
            settings=settings,
            coa_adapter=coa_adapter,
            tenant_ctx=tenant_ctx,
            job_id=job_id,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
    return ProvisioningJobResponse.model_validate(job)


@subscriptions_router.get("/disconnect-attempts", response_model=list[DisconnectAttemptResponse])
def list_disconnect_attempts_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("subscriptions.read"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[DisconnectAttemptResponse]:
    rows = list_disconnect_attempts(session_factory, tenant_ctx=tenant_ctx)
    return [
        DisconnectAttemptResponse(
            id=r.id,
            tenant_id=r.tenant_id,
            provisioning_job_id=r.provisioning_job_id,
            subscription_id=r.subscription_id,
            router_id=r.router_id,
            acct_session_id=r.acct_session_id,
            framed_ip_address=str(r.framed_ip_address) if r.framed_ip_address else None,
            outcome=r.outcome,
            latency_ms=r.latency_ms,
            error_code=r.error_code,
            created_at=r.created_at,
        )
        for r in rows
    ]


@subscriptions_router.get("/accounting/anomalies", response_model=list[AccountingAnomalyResponse])
def list_accounting_anomalies_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("subscriptions.read"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    resolution_status: str | None = None,
) -> list[AccountingAnomalyResponse]:
    rows = list_accounting_anomalies(
        session_factory, tenant_ctx=tenant_ctx, status=resolution_status
    )
    return [AccountingAnomalyResponse.model_validate(r) for r in rows]


@subscriptions_router.post(
    "/accounting/anomalies/{anomaly_id}/resolve",
    response_model=AccountingAnomalyResponse,
)
def resolve_anomaly_endpoint(
    anomaly_id: UUID,
    payload: AnomalyResolveRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("subscriptions.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> AccountingAnomalyResponse:
    try:
        row = resolve_accounting_anomaly(
            session_factory,
            tenant_ctx=tenant_ctx,
            anomaly_id=anomaly_id,
            resolution_status=payload.resolution_status,
            resolution_notes=payload.resolution_notes,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
    return AccountingAnomalyResponse.model_validate(row)


@subscriptions_router.post("/accounting/events", response_model=AccountingProcessResponse)
def ingest_subscription_accounting_endpoint(
    payload: SubscriptionAccountingEventRequest,
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    coa_adapter: Annotated[SessionControlAdapter, Depends(get_coa_adapter)],
) -> AccountingProcessResponse:
    try:
        res = process_subscription_accounting_event(
            session_factory,
            settings=settings,
            coa_adapter=coa_adapter,
            nas_ip_address=payload.nas_ip_address,
            nas_secret=payload.nas_secret,
            acct_status_type=payload.acct_status_type,
            username=payload.username,
            acct_session_id=payload.acct_session_id,
            acct_unique_id=payload.acct_unique_id,
            calling_station_id=payload.calling_station_id,
            framed_ip_address=payload.framed_ip_address,
            event_timestamp=payload.event_timestamp,
            acct_delay_time=payload.acct_delay_time,
            acct_session_time=payload.acct_session_time,
            input_octets=payload.input_octets,
            output_octets=payload.output_octets,
            input_gigawords=payload.input_gigawords,
            output_gigawords=payload.output_gigawords,
        )
    except AuthError as exc:
        _raise_http(exc)
    return AccountingProcessResponse(
        processing_status=res.processing_status,
        tier=res.tier,
        confidence_level=res.confidence_level,
        session_id=res.session_id,
        subscription_id=res.subscription_id,
        delta_bytes_applied=res.delta_bytes_applied,
        anomaly_type=res.anomaly_type,
    )


@subscriptions_router.post(
    "/payments/{payment_id}/allocated-refunds",
    response_model=AllocatedRefundResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_allocated_refund_endpoint(
    payment_id: UUID,
    payload: AllocatedRefundCreateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.refund"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    coa_adapter: Annotated[SessionControlAdapter, Depends(get_coa_adapter)],
) -> AllocatedRefundResponse:
    try:
        res = record_allocated_refund(
            session_factory,
            settings=settings,
            coa_adapter=coa_adapter,
            tenant_ctx=tenant_ctx,
            payment_id=payment_id,
            refund_type=payload.refund_type,
            reason=payload.reason,
            provider_reference=payload.provider_reference,
            allocations=[(item.payment_allocation_id, item.amount) for item in payload.allocations],
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
    return AllocatedRefundResponse(
        refund_id=res.refund.id,
        payment_id=res.refund.payment_id,
        refund_type=res.refund.refund_type,
        total_amount=res.refund.amount,
        currency_code=res.refund.currency_code,
        status=res.refund.status,
        affected_subscription_ids=res.affected_subscription_ids,
    )
