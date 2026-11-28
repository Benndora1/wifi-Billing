from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.modules.audit.models import AuditLog
from app.modules.identity.service import AuthError, ConflictError
from app.modules.packages.models import BandwidthProfile, InternetPackage, PackageSnapshot


def create_bandwidth_profile(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    name: str,
    code: str,
    download_kbps: int,
    upload_kbps: int,
    burst_download_kbps: int | None = None,
    burst_upload_kbps: int | None = None,
    priority: int = 8,
    request_id: str | None = None,
) -> BandwidthProfile:
    normalized_code = code.strip().lower()
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        existing = session.scalar(
            select(BandwidthProfile).where(
                BandwidthProfile.tenant_id == tenant_ctx.tenant_id,
                BandwidthProfile.code == normalized_code,
            )
        )
        if existing is not None:
            raise ConflictError(f"Bandwidth profile code '{normalized_code}' already exists.")

        profile = BandwidthProfile(
            tenant_id=tenant_ctx.tenant_id,
            name=name.strip(),
            code=normalized_code,
            download_kbps=download_kbps,
            upload_kbps=upload_kbps,
            burst_download_kbps=burst_download_kbps,
            burst_upload_kbps=burst_upload_kbps,
            priority=priority,
            status="ACTIVE",
        )
        session.add(profile)
        session.flush()

        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="bandwidth_profile.created",
                resource_type="bandwidth_profile",
                resource_id=str(profile.id),
                request_id=request_id,
                metadata_json={
                    "code": profile.code,
                    "download_kbps": profile.download_kbps,
                    "upload_kbps": profile.upload_kbps,
                },
            )
        )
        return profile


def list_bandwidth_profiles(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> list[BandwidthProfile]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(
                select(BandwidthProfile).order_by(BandwidthProfile.download_kbps.asc())
            ).all()
        )


def update_bandwidth_profile(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    profile_id: UUID,
    updates: dict[str, Any],
    request_id: str | None = None,
) -> BandwidthProfile:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        profile = session.scalar(
            select(BandwidthProfile).where(BandwidthProfile.id == profile_id).with_for_update()
        )
        if profile is None:
            raise AuthError("Bandwidth profile not found.", status_code=404)

        for key, value in updates.items():
            setattr(profile, key, value)

        if (
            profile.burst_download_kbps is not None
            and profile.burst_download_kbps < profile.download_kbps
        ):
            raise AuthError("burst_download_kbps must be >= download_kbps.", status_code=422)
        if (
            profile.burst_upload_kbps is not None
            and profile.burst_upload_kbps < profile.upload_kbps
        ):
            raise AuthError("burst_upload_kbps must be >= upload_kbps.", status_code=422)

        session.flush()
        session.refresh(profile)
        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="bandwidth_profile.updated",
                resource_type="bandwidth_profile",
                resource_id=str(profile.id),
                request_id=request_id,
                metadata_json={"changed_fields": sorted(updates.keys())},
            )
        )
        return profile


def create_internet_package(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    bandwidth_profile_id: UUID,
    name: str,
    code: str,
    description: str | None,
    package_type: str,
    price: Decimal,
    currency_code: str,
    validity_minutes: int | None,
    validity_start_policy: str,
    data_allowance_mb: int | None,
    is_unlimited: bool,
    fair_usage_policy: str | None,
    concurrent_session_limit: int,
    renewal_policy: str,
    status: str,
    request_id: str | None = None,
) -> InternetPackage:
    normalized_code = code.strip().lower()
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        bw = session.scalar(
            select(BandwidthProfile).where(
                BandwidthProfile.id == bandwidth_profile_id,
                BandwidthProfile.status == "ACTIVE",
            )
        )
        if bw is None:
            raise AuthError("Active bandwidth profile not found in this tenant.", status_code=404)

        existing = session.scalar(
            select(InternetPackage).where(
                InternetPackage.tenant_id == tenant_ctx.tenant_id,
                InternetPackage.code == normalized_code,
            )
        )
        if existing is not None:
            raise ConflictError(f"Internet package code '{normalized_code}' already exists.")

        pkg = InternetPackage(
            tenant_id=tenant_ctx.tenant_id,
            bandwidth_profile_id=bw.id,
            name=name.strip(),
            code=normalized_code,
            description=description,
            package_type=package_type,
            price=price,
            currency_code=currency_code,
            validity_minutes=validity_minutes,
            validity_start_policy=validity_start_policy,
            data_allowance_mb=data_allowance_mb,
            is_unlimited=is_unlimited,
            fair_usage_policy=fair_usage_policy,
            concurrent_session_limit=concurrent_session_limit,
            renewal_policy=renewal_policy,
            version=1,
            status=status,
        )
        session.add(pkg)
        session.flush()

        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="internet_package.created",
                resource_type="internet_package",
                resource_id=str(pkg.id),
                request_id=request_id,
                metadata_json={
                    "code": pkg.code,
                    "price": str(pkg.price),
                    "version": pkg.version,
                },
            )
        )
        return pkg


def list_internet_packages(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> list[InternetPackage]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(
                select(InternetPackage).order_by(InternetPackage.price.asc())
            ).all()
        )


def update_internet_package(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    package_id: UUID,
    updates: dict[str, Any],
    request_id: str | None = None,
) -> InternetPackage:
    """Update package terms and increment package version without mutating past snapshots."""
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        pkg = session.scalar(
            select(InternetPackage).where(InternetPackage.id == package_id).with_for_update()
        )
        if pkg is None:
            raise AuthError("Internet package not found.", status_code=404)

        if "bandwidth_profile_id" in updates and updates["bandwidth_profile_id"] is not None:
            bw = session.scalar(
                select(BandwidthProfile).where(
                    BandwidthProfile.id == updates["bandwidth_profile_id"],
                    BandwidthProfile.status == "ACTIVE",
                )
            )
            if bw is None:
                raise AuthError(
                    "Active bandwidth profile not found in this tenant.", status_code=404
                )

        for key, value in updates.items():
            setattr(pkg, key, value)

        pkg.version += 1
        session.flush()
        session.refresh(pkg)

        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="internet_package.updated",
                resource_type="internet_package",
                resource_id=str(pkg.id),
                request_id=request_id,
                metadata_json={
                    "new_version": pkg.version,
                    "changed_fields": sorted(updates.keys()),
                },
            )
        )
        return pkg


def create_package_snapshot_in_tx(
    session: Session,
    *,
    tenant_id: UUID,
    package_id: UUID,
    actor_user_id: UUID | None = None,
    request_id: str | None = None,
) -> PackageSnapshot:
    """Capture an immutable snapshot of an active InternetPackage inside an active tenant TX."""
    pkg = session.scalar(select(InternetPackage).where(InternetPackage.id == package_id))
    if pkg is None:
        raise AuthError("Internet package not found.", status_code=404)
    if pkg.status != "ACTIVE":
        raise AuthError("Only ACTIVE packages can be snapshotted.", status_code=409)

    bw = session.scalar(
        select(BandwidthProfile).where(BandwidthProfile.id == pkg.bandwidth_profile_id)
    )
    if bw is None:
        raise AuthError("Associated bandwidth profile not found.", status_code=404)

    canonical_payload: dict[str, Any] = {
        "package_id": str(pkg.id),
        "package_version": pkg.version,
        "package_code": pkg.code,
        "package_name": pkg.name,
        "package_type": pkg.package_type,
        "price": str(pkg.price),
        "currency_code": pkg.currency_code,
        "validity_minutes": pkg.validity_minutes,
        "validity_start_policy": pkg.validity_start_policy,
        "data_allowance_mb": pkg.data_allowance_mb,
        "is_unlimited": pkg.is_unlimited,
        "fair_usage_policy": pkg.fair_usage_policy,
        "concurrent_session_limit": pkg.concurrent_session_limit,
        "renewal_policy": pkg.renewal_policy,
        "bandwidth_profile": {
            "id": str(bw.id),
            "code": bw.code,
            "name": bw.name,
            "download_kbps": bw.download_kbps,
            "upload_kbps": bw.upload_kbps,
            "burst_download_kbps": bw.burst_download_kbps,
            "burst_upload_kbps": bw.burst_upload_kbps,
            "priority": bw.priority,
        },
    }

    snapshot = PackageSnapshot(
        tenant_id=tenant_id,
        internet_package_id=pkg.id,
        package_version=pkg.version,
        package_name=pkg.name,
        package_code=pkg.code,
        package_type=pkg.package_type,
        price=pkg.price,
        currency_code=pkg.currency_code,
        validity_minutes=pkg.validity_minutes,
        validity_start_policy=pkg.validity_start_policy,
        data_allowance_mb=pkg.data_allowance_mb,
        is_unlimited=pkg.is_unlimited,
        fair_usage_policy=pkg.fair_usage_policy,
        concurrent_session_limit=pkg.concurrent_session_limit,
        renewal_policy=pkg.renewal_policy,
        bandwidth_profile_id=bw.id,
        bandwidth_profile_code=bw.code,
        download_kbps=bw.download_kbps,
        upload_kbps=bw.upload_kbps,
        burst_download_kbps=bw.burst_download_kbps,
        burst_upload_kbps=bw.burst_upload_kbps,
        snapshot_json=canonical_payload,
    )
    session.add(snapshot)
    session.flush()

    session.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            action="package_snapshot.created",
            resource_type="package_snapshot",
            resource_id=str(snapshot.id),
            request_id=request_id,
            metadata_json={
                "internet_package_id": str(pkg.id),
                "package_version": pkg.version,
                "price": str(pkg.price),
            },
        )
    )
    return snapshot


def create_package_snapshot(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    package_id: UUID,
    request_id: str | None = None,
) -> PackageSnapshot:
    """Capture an immutable snapshot of an active InternetPackage and its BandwidthProfile."""
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return create_package_snapshot_in_tx(
            session,
            tenant_id=tenant_ctx.tenant_id,
            package_id=package_id,
            actor_user_id=tenant_ctx.user_id,
            request_id=request_id,
        )


def get_package_snapshot(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    snapshot_id: UUID,
) -> PackageSnapshot:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        snapshot = session.scalar(
            select(PackageSnapshot).where(PackageSnapshot.id == snapshot_id)
        )
        if snapshot is None:
            raise AuthError("Package snapshot not found.", status_code=404)
        return snapshot
