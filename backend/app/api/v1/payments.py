from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.tenant_context import VerifiedTenantContext
from app.integrations.payments.base import PaymentProviderAdapter
from app.integrations.payments.mpesa.daraja import DarajaMpesaAdapter
from app.integrations.payments.pesapal.adapter import PesapalAdapter
from app.modules.identity.dependencies import (
    get_db_session_factory,
    require_tenant_permission,
)
from app.modules.identity.service import AuthError
from app.modules.payments.pesapal_service import (
    evaluate_pesapal_gateway_readiness,
    get_pesapal_intent_return_status,
    get_pesapal_operations_summary,
    ingest_pesapal_ipn,
    initiate_pesapal_checkout,
    list_pesapal_provider_reversals,
    list_pesapal_verification_jobs,
    list_reconciliations_filtered,
    register_pesapal_gateway_account,
    rotate_pesapal_gateway_credentials,
    sync_pesapal_gateway_ipn,
    update_reconciliation_finding,
)
from app.modules.payments.schemas import (
    CallbackAckResponse,
    GatewayAccountCreatedResponse,
    GatewayAccountCreateRequest,
    GatewayAccountResponse,
    ManualReconciliationRequest,
    OutboxEventResponse,
    PaymentAllocationResponse,
    PaymentIntentResponse,
    PaymentReconciliationResponse,
    PaymentRefundCreateRequest,
    PaymentRefundResponse,
    PaymentResponse,
    PesapalCheckoutRequest,
    PesapalCheckoutResponse,
    PesapalCredentialRotateRequest,
    PesapalGatewayCreateRequest,
    PesapalGatewayReadinessResponse,
    PesapalIntentReturnStatusResponse,
    PesapalIpnAckResponse,
    PesapalOperationsSummaryResponse,
    PesapalVerificationJobResponse,
    ReconciliationUpdateRequest,
    StkPushInitiateRequest,
)
from app.modules.payments.service import (
    initiate_stk_push_payment,
    list_gateway_accounts,
    list_outbox_events,
    list_payment_allocations,
    list_payments,
    list_reconciliations,
    process_mpesa_callback,
    reconcile_intent_via_status_query,
    record_manual_reconciliation,
    record_payment_refund,
    register_gateway_account,
)

payments_router = APIRouter(prefix="/payments", tags=["payments"])


_DEFAULT_DARAJA_ADAPTER = DarajaMpesaAdapter()


def get_payment_adapter() -> PaymentProviderAdapter:
    return _DEFAULT_DARAJA_ADAPTER


_DEFAULT_PESAPAL_ADAPTER = PesapalAdapter()


def get_pesapal_adapter() -> PesapalAdapter:
    return _DEFAULT_PESAPAL_ADAPTER


def _raise_http(exc: AuthError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    ) from exc


@payments_router.post(
    "/gateways",
    response_model=GatewayAccountCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_gateway_endpoint(
    payload: GatewayAccountCreateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> GatewayAccountCreatedResponse:
    try:
        account, callback_url = register_gateway_account(
            session_factory,
            settings=settings,
            tenant_ctx=tenant_ctx,
            provider_code=payload.provider_code,
            environment=payload.environment,
            shortcode=payload.shortcode,
            shortcode_type=payload.shortcode_type,
            callback_base_url=payload.callback_base_url,
            consumer_key=payload.consumer_key,
            consumer_secret=payload.consumer_secret,
            passkey=payload.passkey,
            party_b=payload.party_b,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)

    base = GatewayAccountResponse.model_validate(account)
    return GatewayAccountCreatedResponse(**base.model_dump(), callback_url=callback_url)


@payments_router.get("/gateways", response_model=list[GatewayAccountResponse])
def list_gateways_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.read"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[GatewayAccountResponse]:
    rows = list_gateway_accounts(session_factory, tenant_ctx=tenant_ctx)
    return [GatewayAccountResponse.model_validate(row) for row in rows]


@payments_router.post(
    "/stk-push",
    response_model=PaymentIntentResponse,
    status_code=status.HTTP_201_CREATED,
)
def initiate_stk_push_endpoint(
    payload: StkPushInitiateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    adapter: Annotated[PaymentProviderAdapter, Depends(get_payment_adapter)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> PaymentIntentResponse:
    if not idempotency_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "missing_idempotency_key",
                "message": "Idempotency-Key header required.",
            },
        )
    try:
        intent = initiate_stk_push_payment(
            session_factory,
            settings=settings,
            adapter=adapter,
            tenant_ctx=tenant_ctx,
            idempotency_key=idempotency_key,
            gateway_account_id=payload.gateway_account_id,
            customer_id=payload.customer_id,
            internet_package_id=payload.internet_package_id,
            expected_amount=payload.expected_amount,
            currency_code=payload.currency_code,
            payer_phone_e164=payload.payer_phone_e164,
            description=payload.description,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
    return PaymentIntentResponse.model_validate(intent)


@payments_router.post(
    "/callbacks/mpesa/{gateway_account_id}/{callback_secret}",
    response_model=CallbackAckResponse,
)
def mpesa_callback_endpoint(
    gateway_account_id: UUID,
    callback_secret: str,
    raw_payload: dict[str, Any],
    request: Request,
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    adapter: Annotated[PaymentProviderAdapter, Depends(get_payment_adapter)],
) -> CallbackAckResponse:
    try:
        result = process_mpesa_callback(
            session_factory,
            settings=settings,
            adapter=adapter,
            gateway_account_id=gateway_account_id,
            callback_secret=callback_secret,
            raw_payload=raw_payload,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
    return CallbackAckResponse(
        ResultCode=0,
        ResultDesc="Accepted",
        already_processed=result.already_processed,
        intent_status=result.intent_status,
        payment_id=result.payment_id,
        settlement_status=result.settlement_status,
        verification_status=result.verification_status,
    )


@payments_router.get("", response_model=list[PaymentResponse])
def list_payments_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.read"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[PaymentResponse]:
    rows = list_payments(session_factory, tenant_ctx=tenant_ctx)
    return [PaymentResponse.model_validate(r) for r in rows]


@payments_router.get("/{payment_id}/allocations", response_model=list[PaymentAllocationResponse])
def list_payment_allocations_endpoint(
    payment_id: UUID,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.read"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[PaymentAllocationResponse]:
    try:
        rows = list_payment_allocations(
            session_factory, tenant_ctx=tenant_ctx, payment_id=payment_id
        )
    except AuthError as exc:
        _raise_http(exc)
    return [PaymentAllocationResponse.model_validate(r) for r in rows]


@payments_router.get("/reconciliations", response_model=list[PaymentReconciliationResponse])
def list_reconciliations_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.read"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    reconciliation_type: Annotated[str | None, Query()] = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[PaymentReconciliationResponse]:
    if status_filter is None and reconciliation_type is None and limit is None and offset == 0:
        rows = list_reconciliations(session_factory, tenant_ctx=tenant_ctx)
    else:
        rows = list_reconciliations_filtered(
            session_factory,
            tenant_ctx=tenant_ctx,
            status_filter=status_filter,
            reconciliation_type=reconciliation_type,
            limit=limit or 50,
            offset=offset,
        )
    return [PaymentReconciliationResponse.model_validate(r) for r in rows]


@payments_router.patch(
    "/reconciliations/{reconciliation_id}",
    response_model=PaymentReconciliationResponse,
)
def update_reconciliation_endpoint(
    reconciliation_id: UUID,
    payload: ReconciliationUpdateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.reconcile"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> PaymentReconciliationResponse:
    try:
        recon = update_reconciliation_finding(
            session_factory,
            tenant_ctx=tenant_ctx,
            reconciliation_id=reconciliation_id,
            new_status=payload.status,
            resolution_notes=payload.resolution_notes,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
    return PaymentReconciliationResponse.model_validate(recon)


@payments_router.post(
    "/intents/{intent_id}/reconcile",
    response_model=PaymentReconciliationResponse,
)
def reconcile_intent_endpoint(
    intent_id: UUID,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.reconcile"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    adapter: Annotated[PaymentProviderAdapter, Depends(get_payment_adapter)],
) -> PaymentReconciliationResponse:
    try:
        recon = reconcile_intent_via_status_query(
            session_factory,
            settings=settings,
            adapter=adapter,
            tenant_ctx=tenant_ctx,
            intent_id=intent_id,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
    return PaymentReconciliationResponse.model_validate(recon)


@payments_router.post(
    "/reconciliations/manual",
    response_model=PaymentReconciliationResponse,
)
def manual_reconciliation_endpoint(
    payload: ManualReconciliationRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.reconcile"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> PaymentReconciliationResponse:
    try:
        recon = record_manual_reconciliation(
            session_factory,
            tenant_ctx=tenant_ctx,
            reconciliation_id=payload.reconciliation_id,
            payment_intent_id=payload.payment_intent_id,
            payment_id=payload.payment_id,
            status=payload.status,
            discrepancy_amount=payload.discrepancy_amount,
            currency_code=payload.currency_code,
            reason=payload.reason,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
    return PaymentReconciliationResponse.model_validate(recon)


@payments_router.post(
    "/{payment_id}/refunds",
    response_model=PaymentRefundResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_refund_endpoint(
    payment_id: UUID,
    payload: PaymentRefundCreateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.refund"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> PaymentRefundResponse:
    try:
        refund = record_payment_refund(
            session_factory,
            tenant_ctx=tenant_ctx,
            payment_id=payment_id,
            refund_type=payload.refund_type,
            amount=payload.amount,
            reason=payload.reason,
            provider_reference=payload.provider_reference,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
    return PaymentRefundResponse.model_validate(refund)


@payments_router.get("/outbox", response_model=list[OutboxEventResponse])
def list_outbox_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.read"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[OutboxEventResponse]:
    rows = list_outbox_events(session_factory, tenant_ctx=tenant_ctx)
    return [OutboxEventResponse.model_validate(r) for r in rows]


# ---------------------------------------------------------------------------
# Pesapal API 3.0 endpoints (M13.2)
# ---------------------------------------------------------------------------


@payments_router.post(
    "/pesapal/gateways",
    response_model=GatewayAccountCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_pesapal_gateway_endpoint(
    payload: PesapalGatewayCreateRequest,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    adapter: Annotated[PesapalAdapter, Depends(get_pesapal_adapter)],
) -> GatewayAccountCreatedResponse:
    try:
        account, ipn_url = register_pesapal_gateway_account(
            session_factory,
            tenant_ctx=tenant_ctx,
            settings=settings,
            adapter=adapter,
            environment=payload.environment,
            consumer_key=payload.consumer_key,
            consumer_secret=payload.consumer_secret,
            callback_base_url=payload.callback_base_url,
            ipn_notification_type=payload.ipn_notification_type,
            branch=payload.branch,
            register_ipn_immediately=payload.register_ipn_immediately,
        )
    except AuthError as exc:
        _raise_http(exc)
    return GatewayAccountCreatedResponse(
        **GatewayAccountResponse.model_validate(account).model_dump(),
        callback_url=ipn_url,
    )


@payments_router.post(
    "/pesapal/gateways/{gateway_account_id}/register-ipn",
    response_model=GatewayAccountResponse,
)
def register_pesapal_gateway_ipn_endpoint(
    gateway_account_id: UUID,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    adapter: Annotated[PesapalAdapter, Depends(get_pesapal_adapter)],
) -> GatewayAccountResponse:
    try:
        account = sync_pesapal_gateway_ipn(
            session_factory,
            tenant_ctx=tenant_ctx,
            settings=settings,
            adapter=adapter,
            gateway_account_id=gateway_account_id,
        )
    except AuthError as exc:
        _raise_http(exc)
    return GatewayAccountResponse.model_validate(account)


@payments_router.post(
    "/pesapal/checkout",
    response_model=PesapalCheckoutResponse,
    status_code=status.HTTP_201_CREATED,
)
def initiate_pesapal_checkout_endpoint(
    payload: PesapalCheckoutRequest,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    adapter: Annotated[PesapalAdapter, Depends(get_pesapal_adapter)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> PesapalCheckoutResponse:
    if not idempotency_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header is required.",
        )
    try:
        res = initiate_pesapal_checkout(
            session_factory,
            tenant_ctx=tenant_ctx,
            settings=settings,
            adapter=adapter,
            gateway_account_id=payload.gateway_account_id,
            idempotency_key=idempotency_key,
            expected_amount=payload.expected_amount,
            currency_code=payload.currency_code,
            description=payload.description,
            callback_url=payload.callback_url,
            cancellation_url=payload.cancellation_url,
            payer_phone_e164=payload.payer_phone_e164,
            payer_email=payload.payer_email,
            customer_id=payload.customer_id,
            package_snapshot_id=payload.package_snapshot_id,
        )
    except AuthError as exc:
        _raise_http(exc)
    return PesapalCheckoutResponse(
        intent=PaymentIntentResponse.model_validate(res.intent),
        redirect_url=res.redirect_url,
        accepted=res.accepted,
        ambiguous=res.ambiguous,
        error_message=res.error_message,
    )


@payments_router.get(
    "/callbacks/pesapal/{gateway_account_id}/{callback_secret}",
    response_model=PesapalIpnAckResponse,
)
def pesapal_ipn_get_endpoint(
    gateway_account_id: UUID,
    callback_secret: str,
    request: Request,
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    OrderTrackingId: str | None = None,
    OrderMerchantReference: str | None = None,
    OrderNotificationType: str | None = None,
) -> PesapalIpnAckResponse:
    """Public Pesapal IPN GET endpoint: persists & queues async verification only."""
    try:
        res = ingest_pesapal_ipn(
            session_factory,
            gateway_account_id=gateway_account_id,
            callback_secret=callback_secret,
            order_tracking_id=OrderTrackingId,
            order_merchant_reference=OrderMerchantReference,
            order_notification_type=OrderNotificationType,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
    return PesapalIpnAckResponse(
        orderNotificationType=res.order_notification_type,
        orderTrackingId=res.order_tracking_id,
        orderMerchantReference=res.order_merchant_reference,
        status=200 if res.accepted else 500,
        accepted=res.accepted,
        already_processed=res.already_processed,
        reason=res.reason,
    )


@payments_router.post(
    "/callbacks/pesapal/{gateway_account_id}/{callback_secret}",
    response_model=PesapalIpnAckResponse,
)
def pesapal_ipn_post_endpoint(
    gateway_account_id: UUID,
    callback_secret: str,
    raw_payload: dict[str, Any],
    request: Request,
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> PesapalIpnAckResponse:
    """Public Pesapal IPN POST endpoint: persists & queues async verification only."""
    try:
        res = ingest_pesapal_ipn(
            session_factory,
            gateway_account_id=gateway_account_id,
            callback_secret=callback_secret,
            order_tracking_id=str(raw_payload.get("OrderTrackingId") or ""),
            order_merchant_reference=str(raw_payload.get("OrderMerchantReference") or ""),
            order_notification_type=str(raw_payload.get("OrderNotificationType") or "IPNCHANGE"),
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
    return PesapalIpnAckResponse(
        orderNotificationType=res.order_notification_type,
        orderTrackingId=res.order_tracking_id,
        orderMerchantReference=res.order_merchant_reference,
        status=200 if res.accepted else 500,
        accepted=res.accepted,
        already_processed=res.already_processed,
        reason=res.reason,
    )


@payments_router.get(
    "/pesapal/intents/{intent_id}/status",
    response_model=PesapalIntentReturnStatusResponse,
)
def pesapal_intent_return_status_endpoint(
    intent_id: UUID,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.read"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    cancelled: bool = False,
) -> PesapalIntentReturnStatusResponse:
    """Informational browser return/cancellation status endpoint (server-authoritative)."""
    try:
        data = get_pesapal_intent_return_status(
            session_factory,
            tenant_ctx=tenant_ctx,
            payment_intent_id=intent_id,
            cancelled_by_browser=cancelled,
        )
    except AuthError as exc:
        _raise_http(exc)
    return PesapalIntentReturnStatusResponse(**data)


# ---------------------------------------------------------------------------
# Pesapal operational visibility, readiness & credential rotation (M13.3)
# ---------------------------------------------------------------------------


@payments_router.get(
    "/pesapal/operations/summary",
    response_model=PesapalOperationsSummaryResponse,
)
def pesapal_operations_summary_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.read"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> PesapalOperationsSummaryResponse:
    summary = get_pesapal_operations_summary(
        session_factory,
        tenant_ctx=tenant_ctx,
        settings=settings,
    )
    return PesapalOperationsSummaryResponse(
        gateways=[
            PesapalGatewayReadinessResponse.model_validate(g) for g in summary["gateways"]
        ],
        verification_jobs=summary["verification_jobs"],
        reconciliations=summary["reconciliations"],
        provider_reversals_count=summary["provider_reversals_count"],
        last_reversal_at=summary["last_reversal_at"],
        production_approval_granted=summary["production_approval_granted"],
        verification_schedule_enabled=summary["verification_schedule_enabled"],
    )


@payments_router.get(
    "/pesapal/gateways/{gateway_account_id}/readiness",
    response_model=PesapalGatewayReadinessResponse,
)
def pesapal_gateway_readiness_endpoint(
    gateway_account_id: UUID,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.read"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    adapter: Annotated[PesapalAdapter, Depends(get_pesapal_adapter)],
    probe_credentials: bool = False,
) -> PesapalGatewayReadinessResponse:
    try:
        readiness = evaluate_pesapal_gateway_readiness(
            session_factory,
            tenant_ctx=tenant_ctx,
            settings=settings,
            gateway_account_id=gateway_account_id,
            adapter=adapter,
            probe_credentials=probe_credentials,
        )
    except AuthError as exc:
        _raise_http(exc)
    return PesapalGatewayReadinessResponse.model_validate(readiness)


@payments_router.post(
    "/pesapal/gateways/{gateway_account_id}/rotate-credentials",
    response_model=GatewayAccountResponse,
)
def rotate_pesapal_gateway_credentials_endpoint(
    gateway_account_id: UUID,
    payload: PesapalCredentialRotateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.manage"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    adapter: Annotated[PesapalAdapter, Depends(get_pesapal_adapter)],
) -> GatewayAccountResponse:
    try:
        account = rotate_pesapal_gateway_credentials(
            session_factory,
            tenant_ctx=tenant_ctx,
            settings=settings,
            adapter=adapter,
            gateway_account_id=gateway_account_id,
            consumer_key=payload.consumer_key,
            consumer_secret=payload.consumer_secret,
            validate_with_provider=payload.validate_with_provider,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
    return GatewayAccountResponse.model_validate(account)


@payments_router.get(
    "/pesapal/verification-jobs",
    response_model=list[PesapalVerificationJobResponse],
)
def list_pesapal_verification_jobs_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.read"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[PesapalVerificationJobResponse]:
    rows = list_pesapal_verification_jobs(
        session_factory,
        tenant_ctx=tenant_ctx,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return [PesapalVerificationJobResponse.model_validate(r) for r in rows]


@payments_router.get(
    "/pesapal/reversals",
    response_model=list[PaymentRefundResponse],
)
def list_pesapal_reversals_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext, Depends(require_tenant_permission("payments.read"))
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[PaymentRefundResponse]:
    rows = list_pesapal_provider_reversals(
        session_factory,
        tenant_ctx=tenant_ctx,
        limit=limit,
        offset=offset,
    )
    return [PaymentRefundResponse.model_validate(r) for r in rows]
