import ipaddress
from functools import lru_cache
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.payments import get_payment_adapter, get_pesapal_adapter
from app.core.config import Settings, get_settings
from app.db.tenant_context import VerifiedTenantContext
from app.integrations.payments.base import PaymentProviderAdapter
from app.integrations.payments.pesapal.adapter import PesapalAdapter
from app.modules.identity.dependencies import (
    get_db_session_factory,
    require_tenant_permission,
)
from app.modules.identity.service import AuthError
from app.modules.payments.pesapal_service import initiate_portal_pesapal_checkout
from app.modules.payments.service import (
    claim_portal_credentials,
    get_portal_payment_status,
    initiate_portal_stk_push_payment,
)
from app.modules.vouchers.models import Voucher, VoucherBatch
from app.modules.vouchers.schemas import (
    PortalCredentialClaimResponse,
    PortalPaymentStatusResponse,
    PortalPesapalCheckoutRequest,
    PortalPesapalCheckoutResponse,
    PortalStkPushRequest,
    PortalStkPushResponse,
    PublicPortalConfigResponse,
    PublicPortalPackageResponse,
    VoucherBatchCreateRequest,
    VoucherBatchCreateResponse,
    VoucherBatchResponse,
    VoucherRedeemRequest,
    VoucherRedeemResponse,
    VoucherSummaryResponse,
)
from app.modules.vouchers.service import (
    create_voucher_batch,
    get_public_portal_config,
    list_batch_vouchers,
    list_voucher_batches,
    redeem_voucher_public,
    revoke_voucher,
)
from app.modules.vouchers.throttling import (
    PortalPaymentThrottler,
    PortalRateLimiterUnavailableError,
    PortalRedeemThrottler,
)

vouchers_router = APIRouter(prefix="/vouchers", tags=["vouchers"])
portal_router = APIRouter(prefix="/portal", tags=["captive-portal"])


@lru_cache
def _default_portal_throttler() -> PortalRedeemThrottler:
    return PortalRedeemThrottler(get_settings())


def get_portal_throttler() -> PortalRedeemThrottler:
    return _default_portal_throttler()


@lru_cache
def _default_portal_payment_throttler() -> PortalPaymentThrottler:
    return PortalPaymentThrottler(get_settings())


def get_portal_payment_throttler() -> PortalPaymentThrottler:
    return _default_portal_payment_throttler()


def _raise_http(exc: AuthError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    ) from exc


def _client_ip(request: Request) -> str | None:
    raw = request.client.host if request.client else None
    if not raw:
        return None
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return None


def _to_batch(b: VoucherBatch) -> VoucherBatchResponse:
    return VoucherBatchResponse(
        id=b.id,
        tenant_id=b.tenant_id,
        internet_package_id=b.internet_package_id,
        package_snapshot_id=b.package_snapshot_id,
        name=b.name,
        code_prefix=b.code_prefix,
        quantity=b.quantity,
        code_length=b.code_length,
        expires_at=b.expires_at,
        status=b.status,
        created_at=b.created_at,
    )


def _to_voucher(v: Voucher) -> VoucherSummaryResponse:
    return VoucherSummaryResponse(
        id=v.id,
        batch_id=v.batch_id,
        code_hint=v.code_hint,
        status=v.status,
        expires_at=v.expires_at,
        redeemed_at=v.redeemed_at,
        redeemed_network_account_id=v.redeemed_network_account_id,
        created_at=v.created_at,
    )


# --- Authenticated ISP Voucher Management Endpoints ---
@vouchers_router.post(
    "/batches",
    response_model=VoucherBatchCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_batch_endpoint(
    payload: VoucherBatchCreateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("vouchers.manage")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> VoucherBatchCreateResponse:
    try:
        batch, codes = create_voucher_batch(
            session_factory,
            tenant_ctx=tenant_ctx,
            internet_package_id=payload.internet_package_id,
            name=payload.name,
            code_prefix=payload.code_prefix,
            quantity=payload.quantity,
            code_length=payload.code_length,
            expires_at=payload.expires_at,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    return VoucherBatchCreateResponse(batch=_to_batch(batch), printable_codes=codes)


@vouchers_router.get("/batches", response_model=list[VoucherBatchResponse])
def list_batches_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("vouchers.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[VoucherBatchResponse]:
    return [_to_batch(b) for b in list_voucher_batches(session_factory, tenant_ctx=tenant_ctx)]


@vouchers_router.get("/batches/{batch_id}/vouchers", response_model=list[VoucherSummaryResponse])
def list_vouchers_endpoint(
    batch_id: UUID,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("vouchers.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[VoucherSummaryResponse]:
    try:
        rows = list_batch_vouchers(session_factory, tenant_ctx=tenant_ctx, batch_id=batch_id)
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return [_to_voucher(v) for v in rows]


@vouchers_router.post("/{voucher_id}/revoke", response_model=VoucherSummaryResponse)
def revoke_voucher_endpoint(
    voucher_id: UUID,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("vouchers.manage")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> VoucherSummaryResponse:
    try:
        voucher = revoke_voucher(
            session_factory,
            tenant_ctx=tenant_ctx,
            voucher_id=voucher_id,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_voucher(voucher)


# --- Public Unauthenticated Captive Portal Endpoints ---
@portal_router.get("/{tenant_slug}/config", response_model=PublicPortalConfigResponse)
def portal_config_endpoint(
    tenant_slug: str,
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    app_settings: Annotated[Settings, Depends(get_settings)],
) -> PublicPortalConfigResponse:
    try:
        tenant, settings, pkg_rows, mpesa_enabled, pesapal_enabled = get_public_portal_config(
            session_factory,
            tenant_slug=tenant_slug,
            app_settings=app_settings,
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    return PublicPortalConfigResponse(
        tenant_slug=tenant.slug,
        brand_name=(settings.brand_name if settings and settings.brand_name else tenant.name),
        primary_color=(
            settings.primary_color if settings and settings.primary_color else "#0284C7"
        ),
        logo_url=settings.logo_url if settings else None,
        portal_welcome_message=settings.portal_welcome_message if settings else None,
        support_email=settings.support_email if settings else None,
        support_phone_e164=settings.support_phone_e164 if settings else None,
        currency_code=tenant.currency_code,
        mpesa_enabled=mpesa_enabled,
        pesapal_enabled=pesapal_enabled,
        packages=[
            PublicPortalPackageResponse(
                id=pkg.id,
                code=pkg.code,
                name=pkg.name,
                description=pkg.description,
                package_type=pkg.package_type,
                price=pkg.price,
                currency_code=pkg.currency_code,
                validity_minutes=pkg.validity_minutes,
                data_allowance_mb=pkg.data_allowance_mb,
                is_unlimited=pkg.is_unlimited,
                fair_usage_policy=pkg.fair_usage_policy,
                concurrent_session_limit=pkg.concurrent_session_limit,
                download_kbps=bw.download_kbps,
                upload_kbps=bw.upload_kbps,
            )
            for pkg, bw in pkg_rows
        ],
    )


@portal_router.post("/{tenant_slug}/vouchers/redeem", response_model=VoucherRedeemResponse)
def portal_redeem_voucher_endpoint(
    tenant_slug: str,
    payload: VoucherRedeemRequest,
    request: Request,
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    throttler: Annotated[PortalRedeemThrottler, Depends(get_portal_throttler)],
) -> VoucherRedeemResponse:
    throttle_ip = _client_ip(request) or (request.client.host if request.client else "unknown")
    if throttler.is_throttled(client_ip=throttle_ip, tenant_slug=tenant_slug):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "PORTAL_RATE_LIMITED",
                "message": "Too many voucher redemption attempts. Please wait and try again.",
            },
        )

    try:
        username, password, snapshot, rate_limit, timeout_sec, expires_at = redeem_voucher_public(
            session_factory,
            tenant_slug=tenant_slug,
            raw_code=payload.code,
            phone_e164=payload.phone_e164,
            mac_address=payload.mac_address,
            request_id=request.headers.get("X-Request-ID"),
            ip_address=_client_ip(request),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    return VoucherRedeemResponse(
        hotspot_username=username,
        hotspot_password=password,
        package_name=snapshot.package_name,
        rate_limit=rate_limit,
        session_timeout_seconds=timeout_sec,
        expires_at=expires_at,
        message="Voucher redeemed. Completing Wi-Fi hotspot login...",
    )


@portal_router.post(
    "/{tenant_slug}/payments/stk-push",
    response_model=PortalStkPushResponse,
    status_code=status.HTTP_201_CREATED,
)
def portal_initiate_stk_push_endpoint(
    tenant_slug: str,
    payload: PortalStkPushRequest,
    request: Request,
    response: Response,
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    adapter: Annotated[PaymentProviderAdapter, Depends(get_payment_adapter)],
    throttler: Annotated[PortalPaymentThrottler, Depends(get_portal_payment_throttler)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> PortalStkPushResponse:
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "MISSING_IDEMPOTENCY_KEY",
                "message": "Idempotency-Key header is required.",
            },
        )

    throttle_ip = _client_ip(request) or (request.client.host if request.client else "unknown")
    try:
        throttled = throttler.is_throttled(
            client_ip=throttle_ip,
            tenant_slug=tenant_slug,
            normalized_phone_e164=payload.payer_phone_e164.strip(),
        )
    except PortalRateLimiterUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "PORTAL_RATE_LIMITER_UNAVAILABLE",
                "message": str(exc),
            },
        ) from exc

    if throttled:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "PORTAL_RATE_LIMITED",
                "message": "Too many payment initiation attempts. Please wait and try again.",
            },
        )

    try:
        result = initiate_portal_stk_push_payment(
            session_factory,
            settings=settings,
            adapter=adapter,
            tenant_slug=tenant_slug,
            idempotency_key=idempotency_key,
            internet_package_id=payload.internet_package_id,
            payer_phone_e164=payload.payer_phone_e164,
            mac_address=payload.mac_address,
            request_id=request.headers.get("X-Request-ID"),
            client_ip=_client_ip(request),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    intent = result.intent
    if intent.status == "PENDING_CONFIRMATION":
        msg = "M-Pesa payment prompt sent. Please enter your M-Pesa PIN to complete payment."
    elif intent.status == "RECONCILIATION_REQUIRED":
        msg = (
            "We could not confirm whether the M-Pesa prompt was sent. Check your phone before "
            "starting a new purchase."
        )
    elif intent.status == "INITIATING":
        msg = "Payment initiation is in progress. Please wait before retrying."
    else:
        msg = intent.failure_reason or "Unable to initiate M-Pesa payment."

    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    return PortalStkPushResponse(
        payment_intent_id=intent.id,
        internal_reference=intent.internal_reference,
        status=intent.status,
        package_name=result.package_name,
        expected_amount=intent.expected_amount,
        currency_code=intent.currency_code,
        expires_at=intent.expires_at,
        message=msg,
        status_token=result.status_token,
        claim_token=result.claim_token,
    )


@portal_router.post(
    "/{tenant_slug}/payments/pesapal/checkout",
    response_model=PortalPesapalCheckoutResponse,
    status_code=status.HTTP_201_CREATED,
)
def portal_initiate_pesapal_checkout_endpoint(
    tenant_slug: str,
    payload: PortalPesapalCheckoutRequest,
    request: Request,
    response: Response,
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    settings: Annotated[Settings, Depends(get_settings)],
    adapter: Annotated[PesapalAdapter, Depends(get_pesapal_adapter)],
    throttler: Annotated[PortalPaymentThrottler, Depends(get_portal_payment_throttler)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> PortalPesapalCheckoutResponse:
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "MISSING_IDEMPOTENCY_KEY",
                "message": "Idempotency-Key header is required.",
            },
        )

    contact_key = (
        payload.payer_phone_e164.strip()
        if payload.payer_phone_e164
        else (payload.payer_email.strip().lower() if payload.payer_email else "unknown")
    )
    throttle_ip = _client_ip(request) or (request.client.host if request.client else "unknown")
    try:
        throttled = throttler.is_throttled(
            client_ip=throttle_ip,
            tenant_slug=tenant_slug,
            normalized_phone_e164=contact_key,
        )
    except PortalRateLimiterUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "PORTAL_RATE_LIMITER_UNAVAILABLE",
                "message": str(exc),
            },
        ) from exc

    if throttled:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "PORTAL_RATE_LIMITED",
                "message": "Too many payment initiation attempts. Please wait and try again.",
            },
        )

    try:
        result = initiate_portal_pesapal_checkout(
            session_factory,
            settings=settings,
            adapter=adapter,
            tenant_slug=tenant_slug,
            idempotency_key=idempotency_key,
            internet_package_id=payload.internet_package_id,
            callback_url=payload.callback_url,
            cancellation_url=payload.cancellation_url,
            payer_phone_e164=payload.payer_phone_e164,
            payer_email=payload.payer_email,
            mac_address=payload.mac_address,
            request_id=request.headers.get("X-Request-ID"),
            client_ip=_client_ip(request),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    intent = result.intent
    if intent.status == "PENDING_CONFIRMATION" and result.redirect_url:
        msg = "Redirecting you to Pesapal hosted checkout..."
    elif intent.status in ("PENDING_CONFIRMATION", "CONFIRMED") and not result.redirect_url:
        msg = (
            "This Pesapal checkout request was already submitted. "
            "Complete payment in your open checkout tab or contact support with your reference."
        )
    elif intent.status == "RECONCILIATION_REQUIRED":
        msg = (
            "We could not confirm whether Pesapal accepted the checkout request. "
            "Please wait or contact support with your reference before retrying."
        )
    else:
        msg = intent.failure_reason or "Unable to initiate Pesapal checkout."

    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    return PortalPesapalCheckoutResponse(
        payment_intent_id=intent.id,
        internal_reference=intent.internal_reference,
        status=intent.status,
        package_name=result.package_name,
        expected_amount=intent.expected_amount,
        currency_code=intent.currency_code,
        redirect_url=result.redirect_url,
        accepted=result.accepted,
        ambiguous=result.ambiguous,
        expires_at=intent.expires_at,
        message=msg,
        status_token=result.status_token,
        claim_token=result.claim_token,
    )


@portal_router.get(
    "/{tenant_slug}/payments/intents/{intent_id}/status",
    response_model=PortalPaymentStatusResponse,
)
def portal_payment_status_endpoint(
    tenant_slug: str,
    intent_id: UUID,
    response: Response,
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    status_token: Annotated[str | None, Header(alias="X-Portal-Status-Token")] = None,
) -> PortalPaymentStatusResponse:
    """Return authoritative payment & provisioning status (never exposes RADIUS credentials)."""
    if not status_token or not status_token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "PORTAL_STATUS_TOKEN_INVALID",
                "message": "X-Portal-Status-Token header is required.",
            },
        )
    try:
        res = get_portal_payment_status(
            session_factory,
            tenant_slug=tenant_slug,
            payment_intent_id=intent_id,
            status_token=status_token,
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    return PortalPaymentStatusResponse(
        payment_intent_id=res.payment_intent_id,
        portal_status=res.portal_status,
        package_name=res.package_name,
        expected_amount=res.expected_amount,
        currency_code=res.currency_code,
        rate_limit=res.rate_limit,
        session_timeout_seconds=res.session_timeout_seconds,
        expires_at=res.expires_at,
        credentials_ready=res.credentials_ready,
        credentials_claimed=res.credentials_claimed,
        status_token_expires_at=res.status_token_expires_at,
        message=res.message,
    )


@portal_router.post(
    "/{tenant_slug}/payments/intents/{intent_id}/claim-credentials",
    response_model=PortalCredentialClaimResponse,
)
def portal_claim_credentials_endpoint(
    tenant_slug: str,
    intent_id: UUID,
    request: Request,
    response: Response,
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
    claim_token: Annotated[str | None, Header(alias="X-Portal-Claim-Token")] = None,
    claim_idempotency_key: Annotated[str | None, Header(alias="X-Claim-Idempotency-Key")] = None,
) -> PortalCredentialClaimResponse:
    """Atomically claim provisioned hotspot credentials (strictly Cache-Control: no-store)."""
    if not claim_token or not claim_token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "PORTAL_CLAIM_TOKEN_INVALID",
                "message": "X-Portal-Claim-Token header is required.",
            },
        )
    if not claim_idempotency_key or not claim_idempotency_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "MISSING_CLAIM_IDEMPOTENCY_KEY",
                "message": "X-Claim-Idempotency-Key header is required.",
            },
        )
    try:
        res = claim_portal_credentials(
            session_factory,
            tenant_slug=tenant_slug,
            payment_intent_id=intent_id,
            claim_token=claim_token,
            claim_idempotency_key=claim_idempotency_key,
            request_id=request.headers.get("X-Request-ID"),
            client_ip=_client_ip(request),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    return PortalCredentialClaimResponse(
        hotspot_username=res.hotspot_username,
        hotspot_password=res.hotspot_password,
        package_name=res.package_name,
        rate_limit=res.rate_limit,
        session_timeout_seconds=res.session_timeout_seconds,
        expires_at=res.expires_at,
        message=res.message,
    )
