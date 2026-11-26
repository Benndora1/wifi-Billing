from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session, sessionmaker

from app.db.tenant_context import VerifiedTenantContext
from app.modules.customers.models import Customer, CustomerContact, NetworkAccount
from app.modules.customers.schemas import (
    CustomerContactCreateRequest,
    CustomerContactResponse,
    CustomerCreateRequest,
    CustomerResponse,
    NetworkAccountCreateRequest,
    NetworkAccountResponse,
)
from app.modules.customers.service import (
    add_customer_contact,
    create_customer,
    create_network_account,
    list_customer_contacts,
    list_customer_network_accounts,
    list_customers,
)
from app.modules.identity.dependencies import (
    get_db_session_factory,
    require_tenant_permission,
)
from app.modules.identity.service import AuthError
from app.modules.network.models import NetworkSite
from app.modules.network.schemas import NetworkSiteCreateRequest, NetworkSiteResponse
from app.modules.network.service import create_network_site, list_network_sites
from app.modules.packages.models import BandwidthProfile, InternetPackage, PackageSnapshot
from app.modules.packages.schemas import (
    BandwidthProfileCreateRequest,
    BandwidthProfileResponse,
    BandwidthProfileUpdateRequest,
    InternetPackageCreateRequest,
    InternetPackageResponse,
    InternetPackageUpdateRequest,
    PackageSnapshotResponse,
)
from app.modules.packages.service import (
    create_bandwidth_profile,
    create_internet_package,
    create_package_snapshot,
    get_package_snapshot,
    list_bandwidth_profiles,
    list_internet_packages,
    update_bandwidth_profile,
    update_internet_package,
)

network_sites_router = APIRouter(prefix="/network-sites", tags=["network-sites"])
customers_router = APIRouter(prefix="/customers", tags=["customers"])
bandwidth_profiles_router = APIRouter(prefix="/bandwidth-profiles", tags=["bandwidth-profiles"])
internet_packages_router = APIRouter(prefix="/internet-packages", tags=["internet-packages"])


def _raise_http(exc: AuthError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    ) from exc


def _to_site(s: NetworkSite) -> NetworkSiteResponse:
    return NetworkSiteResponse(
        id=s.id,
        tenant_id=s.tenant_id,
        name=s.name,
        code=s.code,
        location_description=s.location_description,
        timezone=s.timezone,
        status=cast(Literal["ACTIVE", "INACTIVE", "MAINTENANCE"], s.status),
        created_at=s.created_at,
    )


def _to_customer(c: Customer) -> CustomerResponse:
    return CustomerResponse(
        id=c.id,
        tenant_id=c.tenant_id,
        customer_code=c.customer_code,
        full_name=c.full_name,
        primary_phone_e164=c.primary_phone_e164,
        email=c.email,
        customer_type=c.customer_type,
        status=c.status,
        notes=c.notes,
        created_at=c.created_at,
    )


def _to_contact(c: CustomerContact) -> CustomerContactResponse:
    return CustomerContactResponse(
        id=c.id,
        tenant_id=c.tenant_id,
        customer_id=c.customer_id,
        contact_type=c.contact_type,
        value=c.value,
        is_primary=c.is_primary,
        created_at=c.created_at,
    )


def _to_account(a: NetworkAccount) -> NetworkAccountResponse:
    return NetworkAccountResponse(
        id=a.id,
        tenant_id=a.tenant_id,
        customer_id=a.customer_id,
        site_id=a.site_id,
        account_type=a.account_type,
        username=a.username,
        status=a.status,
        created_at=a.created_at,
    )


def _to_bw(p: BandwidthProfile) -> BandwidthProfileResponse:
    return BandwidthProfileResponse(
        id=p.id,
        tenant_id=p.tenant_id,
        name=p.name,
        code=p.code,
        download_kbps=p.download_kbps,
        upload_kbps=p.upload_kbps,
        burst_download_kbps=p.burst_download_kbps,
        burst_upload_kbps=p.burst_upload_kbps,
        priority=p.priority,
        status=p.status,
        created_at=p.created_at,
    )


def _to_pkg(p: InternetPackage) -> InternetPackageResponse:
    return InternetPackageResponse(
        id=p.id,
        tenant_id=p.tenant_id,
        bandwidth_profile_id=p.bandwidth_profile_id,
        name=p.name,
        code=p.code,
        description=p.description,
        package_type=p.package_type,
        price=p.price,
        currency_code=p.currency_code,
        validity_minutes=p.validity_minutes,
        validity_start_policy=p.validity_start_policy,
        data_allowance_mb=p.data_allowance_mb,
        is_unlimited=p.is_unlimited,
        fair_usage_policy=p.fair_usage_policy,
        concurrent_session_limit=p.concurrent_session_limit,
        renewal_policy=p.renewal_policy,
        version=p.version,
        status=p.status,
        created_at=p.created_at,
        updated_at=p.updated_at,
    )


def _to_snapshot(s: PackageSnapshot) -> PackageSnapshotResponse:
    return PackageSnapshotResponse(
        id=s.id,
        tenant_id=s.tenant_id,
        internet_package_id=s.internet_package_id,
        package_version=s.package_version,
        package_name=s.package_name,
        package_code=s.package_code,
        package_type=s.package_type,
        price=s.price,
        currency_code=s.currency_code,
        validity_minutes=s.validity_minutes,
        validity_start_policy=s.validity_start_policy,
        data_allowance_mb=s.data_allowance_mb,
        is_unlimited=s.is_unlimited,
        fair_usage_policy=s.fair_usage_policy,
        concurrent_session_limit=s.concurrent_session_limit,
        renewal_policy=s.renewal_policy,
        bandwidth_profile_id=s.bandwidth_profile_id,
        bandwidth_profile_code=s.bandwidth_profile_code,
        download_kbps=s.download_kbps,
        upload_kbps=s.upload_kbps,
        burst_download_kbps=s.burst_download_kbps,
        burst_upload_kbps=s.burst_upload_kbps,
        snapshot_json=s.snapshot_json,
        created_at=s.created_at,
    )


# --- Network Sites ---
@network_sites_router.post(
    "",
    response_model=NetworkSiteResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_site_endpoint(
    payload: NetworkSiteCreateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("network.sites.manage")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> NetworkSiteResponse:
    try:
        site = create_network_site(
            session_factory,
            tenant_ctx=tenant_ctx,
            name=payload.name,
            code=payload.code,
            location_description=payload.location_description,
            timezone=payload.timezone,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_site(site)


@network_sites_router.get("", response_model=list[NetworkSiteResponse])
def list_sites_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("network.sites.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[NetworkSiteResponse]:
    return [_to_site(s) for s in list_network_sites(session_factory, tenant_ctx=tenant_ctx)]


# --- Customers, Contacts, Network Accounts ---
@customers_router.post("", response_model=CustomerResponse, status_code=status.HTTP_201_CREATED)
def create_customer_endpoint(
    payload: CustomerCreateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("customers.manage")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> CustomerResponse:
    try:
        customer = create_customer(
            session_factory,
            tenant_ctx=tenant_ctx,
            full_name=payload.full_name,
            customer_code=payload.customer_code,
            primary_phone_e164=payload.primary_phone_e164,
            email=str(payload.email) if payload.email else None,
            customer_type=payload.customer_type,
            notes=payload.notes,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_customer(customer)


@customers_router.get("", response_model=list[CustomerResponse])
def list_customers_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("customers.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[CustomerResponse]:
    return [_to_customer(c) for c in list_customers(session_factory, tenant_ctx=tenant_ctx)]


@customers_router.post(
    "/{customer_id}/contacts",
    response_model=CustomerContactResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_contact_endpoint(
    customer_id: UUID,
    payload: CustomerContactCreateRequest,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("customers.manage")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> CustomerContactResponse:
    try:
        contact = add_customer_contact(
            session_factory,
            tenant_ctx=tenant_ctx,
            customer_id=customer_id,
            contact_type=payload.contact_type,
            value=payload.value,
            is_primary=payload.is_primary,
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_contact(contact)


@customers_router.get("/{customer_id}/contacts", response_model=list[CustomerContactResponse])
def list_contacts_endpoint(
    customer_id: UUID,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("customers.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[CustomerContactResponse]:
    return [
        _to_contact(c)
        for c in list_customer_contacts(
            session_factory, tenant_ctx=tenant_ctx, customer_id=customer_id
        )
    ]


@customers_router.post(
    "/{customer_id}/network-accounts",
    response_model=NetworkAccountResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_network_account_endpoint(
    customer_id: UUID,
    payload: NetworkAccountCreateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("customers.manage")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> NetworkAccountResponse:
    try:
        account = create_network_account(
            session_factory,
            tenant_ctx=tenant_ctx,
            customer_id=customer_id,
            account_type=payload.account_type,
            username=payload.username,
            site_id=payload.site_id,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_account(account)


@customers_router.get(
    "/{customer_id}/network-accounts",
    response_model=list[NetworkAccountResponse],
)
def list_network_accounts_endpoint(
    customer_id: UUID,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("customers.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[NetworkAccountResponse]:
    return [
        _to_account(a)
        for a in list_customer_network_accounts(
            session_factory, tenant_ctx=tenant_ctx, customer_id=customer_id
        )
    ]


# --- Bandwidth Profiles ---
@bandwidth_profiles_router.post(
    "",
    response_model=BandwidthProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_bw_endpoint(
    payload: BandwidthProfileCreateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("packages.manage")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> BandwidthProfileResponse:
    try:
        profile = create_bandwidth_profile(
            session_factory,
            tenant_ctx=tenant_ctx,
            name=payload.name,
            code=payload.code,
            download_kbps=payload.download_kbps,
            upload_kbps=payload.upload_kbps,
            burst_download_kbps=payload.burst_download_kbps,
            burst_upload_kbps=payload.burst_upload_kbps,
            priority=payload.priority,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_bw(profile)


@bandwidth_profiles_router.get("", response_model=list[BandwidthProfileResponse])
def list_bw_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("packages.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[BandwidthProfileResponse]:
    return [_to_bw(p) for p in list_bandwidth_profiles(session_factory, tenant_ctx=tenant_ctx)]


@bandwidth_profiles_router.patch("/{profile_id}", response_model=BandwidthProfileResponse)
def update_bw_endpoint(
    profile_id: UUID,
    payload: BandwidthProfileUpdateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("packages.manage")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> BandwidthProfileResponse:
    try:
        profile = update_bandwidth_profile(
            session_factory,
            tenant_ctx=tenant_ctx,
            profile_id=profile_id,
            updates=payload.model_dump(exclude_unset=True),
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_bw(profile)


# --- Internet Packages & Immutable Snapshots ---
@internet_packages_router.post(
    "",
    response_model=InternetPackageResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_package_endpoint(
    payload: InternetPackageCreateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("packages.manage")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> InternetPackageResponse:
    try:
        pkg = create_internet_package(
            session_factory,
            tenant_ctx=tenant_ctx,
            bandwidth_profile_id=payload.bandwidth_profile_id,
            name=payload.name,
            code=payload.code,
            description=payload.description,
            package_type=payload.package_type,
            price=payload.price,
            currency_code=payload.currency_code,
            validity_minutes=payload.validity_minutes,
            validity_start_policy=payload.validity_start_policy,
            data_allowance_mb=payload.data_allowance_mb,
            is_unlimited=payload.is_unlimited,
            fair_usage_policy=payload.fair_usage_policy,
            concurrent_session_limit=payload.concurrent_session_limit,
            renewal_policy=payload.renewal_policy,
            status=payload.status,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_pkg(pkg)


@internet_packages_router.get("", response_model=list[InternetPackageResponse])
def list_packages_endpoint(
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("packages.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> list[InternetPackageResponse]:
    return [_to_pkg(p) for p in list_internet_packages(session_factory, tenant_ctx=tenant_ctx)]


@internet_packages_router.patch("/{package_id}", response_model=InternetPackageResponse)
def update_package_endpoint(
    package_id: UUID,
    payload: InternetPackageUpdateRequest,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("packages.manage")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> InternetPackageResponse:
    try:
        pkg = update_internet_package(
            session_factory,
            tenant_ctx=tenant_ctx,
            package_id=package_id,
            updates=payload.model_dump(exclude_unset=True),
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_pkg(pkg)


@internet_packages_router.post(
    "/{package_id}/snapshots",
    response_model=PackageSnapshotResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_snapshot_endpoint(
    package_id: UUID,
    request: Request,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("packages.manage")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> PackageSnapshotResponse:
    try:
        snap = create_package_snapshot(
            session_factory,
            tenant_ctx=tenant_ctx,
            package_id=package_id,
            request_id=request.headers.get("X-Request-ID"),
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_snapshot(snap)


@internet_packages_router.get("/snapshots/{snapshot_id}", response_model=PackageSnapshotResponse)
def get_snapshot_endpoint(
    snapshot_id: UUID,
    tenant_ctx: Annotated[
        VerifiedTenantContext,
        Depends(require_tenant_permission("packages.read")),
    ],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> PackageSnapshotResponse:
    try:
        snap = get_package_snapshot(
            session_factory,
            tenant_ctx=tenant_ctx,
            snapshot_id=snapshot_id,
        )
    except AuthError as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    return _to_snapshot(snap)
