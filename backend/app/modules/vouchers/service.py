import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.modules.audit.models import AuditLog
from app.modules.customers.models import Customer, NetworkAccount
from app.modules.identity.service import AuthError, ConflictError, _internal_auth_system_tx
from app.modules.packages.models import BandwidthProfile, InternetPackage, PackageSnapshot
from app.modules.packages.service import create_package_snapshot
from app.modules.radius.models import RadCheck, RadReply
from app.modules.radius.service import format_mikrotik_rate_limit
from app.modules.tenants.models import Tenant, TenantSettings, TenantSubscription
from app.modules.vouchers.models import Voucher, VoucherBatch

# Crockford-inspired unambiguous uppercase alphabet (32 symbols = 5 bits/char)
VOUCHER_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def normalize_voucher_code(raw_code: str) -> str:
    return raw_code.replace("-", "").replace(" ", "").strip().upper()


def hash_voucher_code(raw_code: str) -> str:
    normalized = normalize_voucher_code(raw_code)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _generate_voucher_code(prefix: str, length: int) -> str:
    clean_prefix = prefix.strip().upper()
    random_part = "".join(secrets.choice(VOUCHER_ALPHABET) for _ in range(length))
    return f"{clean_prefix}{random_part}"


def create_voucher_batch(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    internet_package_id: UUID,
    name: str,
    code_prefix: str,
    quantity: int,
    code_length: int,
    expires_at: datetime | None,
    request_id: str | None = None,
) -> tuple[VoucherBatch, list[str]]:
    """Create an immutable package snapshot, generate hashed vouchers, and return codes once."""
    snapshot = create_package_snapshot(
        session_factory,
        tenant_ctx=tenant_ctx,
        package_id=internet_package_id,
        request_id=request_id,
    )

    printable_codes: list[str] = []
    seen_hashes: set[str] = set()
    while len(printable_codes) < quantity:
        raw_code = _generate_voucher_code(code_prefix, code_length)
        digest = hash_voucher_code(raw_code)
        if digest not in seen_hashes:
            seen_hashes.add(digest)
            printable_codes.append(raw_code)

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        batch = VoucherBatch(
            tenant_id=tenant_ctx.tenant_id,
            internet_package_id=internet_package_id,
            package_snapshot_id=snapshot.id,
            name=name.strip(),
            code_prefix=code_prefix.strip().upper(),
            quantity=quantity,
            code_length=code_length,
            expires_at=expires_at,
            created_by_user_id=tenant_ctx.user_id,
            status="ACTIVE",
        )
        session.add(batch)
        session.flush()

        vouchers = [
            Voucher(
                tenant_id=tenant_ctx.tenant_id,
                batch_id=batch.id,
                package_snapshot_id=snapshot.id,
                code_hash=hash_voucher_code(code),
                code_hint=f"****{code[-4:]}",
                status="AVAILABLE",
                expires_at=expires_at,
            )
            for code in printable_codes
        ]
        session.add_all(vouchers)
        session.flush()

        # Audit log NEVER stores raw voucher codes.
        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="voucher.batch_created",
                resource_type="voucher_batch",
                resource_id=str(batch.id),
                request_id=request_id,
                metadata_json={
                    "name": batch.name,
                    "quantity": batch.quantity,
                    "package_snapshot_id": str(snapshot.id),
                },
            )
        )
        return batch, printable_codes


def list_voucher_batches(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> list[VoucherBatch]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(
                select(VoucherBatch).order_by(VoucherBatch.created_at.desc())
            ).all()
        )


def list_batch_vouchers(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    batch_id: UUID,
) -> list[Voucher]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        batch = session.scalar(select(VoucherBatch).where(VoucherBatch.id == batch_id))
        if batch is None:
            raise AuthError("Voucher batch not found.", status_code=404)
        return list(
            session.scalars(
                select(Voucher)
                .where(Voucher.batch_id == batch_id)
                .order_by(Voucher.created_at.asc())
            ).all()
        )


def revoke_voucher(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    voucher_id: UUID,
    request_id: str | None = None,
) -> Voucher:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        voucher = session.scalar(
            select(Voucher).where(Voucher.id == voucher_id).with_for_update()
        )
        if voucher is None:
            raise AuthError("Voucher not found.", status_code=404)
        if voucher.status != "AVAILABLE":
            raise ConflictError(f"Cannot revoke voucher in status '{voucher.status}'.")

        voucher.status = "REVOKED"
        session.flush()
        session.refresh(voucher)

        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="voucher.revoked",
                resource_type="voucher",
                resource_id=str(voucher.id),
                request_id=request_id,
                metadata_json={"code_hint": voucher.code_hint},
            )
        )
        return voucher


def _resolve_active_public_tenant(session: Session, tenant_slug: str) -> Tenant:
    tenant = session.scalar(
        select(Tenant).where(
            Tenant.slug == tenant_slug.strip().lower(),
            Tenant.status == "ACTIVE",
        )
    )
    if tenant is None:
        raise AuthError("Captive portal is not available.", status_code=404)

    latest_sub = session.scalar(
        select(TenantSubscription)
        .where(TenantSubscription.tenant_id == tenant.id)
        .order_by(TenantSubscription.created_at.desc())
        .limit(1)
    )
    if latest_sub is not None and latest_sub.status not in ("TRIAL", "ACTIVE"):
        raise AuthError("Captive portal is currently unavailable.", status_code=404)
    return tenant


def get_public_portal_config(
    session_factory: sessionmaker[Session],
    *,
    tenant_slug: str,
    app_settings: Any | None = None,
) -> tuple[
    Tenant,
    TenantSettings | None,
    list[tuple[InternetPackage, BandwidthProfile]],
    bool,
    bool,
]:
    """Return non-secret branding, ACTIVE packages, and payment method availability."""
    from app.core.config import get_settings
    from app.modules.payments.models import PaymentGatewayAccount
    from app.modules.payments.pesapal_service import _compute_pesapal_gateway_readiness

    effective_settings = app_settings or get_settings()

    with _internal_auth_system_tx(session_factory) as session:
        tenant = _resolve_active_public_tenant(session, tenant_slug)
        tenant_settings = session.scalar(
            select(TenantSettings).where(TenantSettings.tenant_id == tenant.id)
        )
        rows = session.execute(
            select(InternetPackage, BandwidthProfile)
            .join(
                BandwidthProfile,
                BandwidthProfile.id == InternetPackage.bandwidth_profile_id,
            )
            .where(
                InternetPackage.tenant_id == tenant.id,
                InternetPackage.status == "ACTIVE",
            )
            .order_by(InternetPackage.price.asc())
        ).all()

        gateways = session.scalars(
            select(PaymentGatewayAccount).where(
                PaymentGatewayAccount.tenant_id == tenant.id,
                PaymentGatewayAccount.is_active.is_(True),
            )
        ).all()
        mpesa_enabled = any(gw.provider_code == "MPESA_DARAJA" for gw in gateways)
        pesapal_enabled = any(
            gw.provider_code == "PESAPAL"
            and _compute_pesapal_gateway_readiness(
                gw, settings=effective_settings
            ).checkout_allowed
            for gw in gateways
        )
        return tenant, tenant_settings, [(r[0], r[1]) for r in rows], mpesa_enabled, pesapal_enabled


def redeem_voucher_public(
    session_factory: sessionmaker[Session],
    *,
    tenant_slug: str,
    raw_code: str,
    phone_e164: str | None = None,
    mac_address: str | None = None,
    request_id: str | None = None,
    ip_address: str | None = None,
) -> tuple[str, str, PackageSnapshot, str, int | None, datetime | None]:
    """Atomically redeem a voucher on a tenant's captive portal and provision RADIUS access.

    - Strictly scoped to the tenant resolved server-side from `tenant_slug`.
    - Locks the voucher via `SELECT ... FOR UPDATE` to prevent double-redemption.
    - Creates a GUEST Customer + ephemeral HOTSPOT NetworkAccount and syncs `radcheck`/`radreply`.
    - Never logs the raw voucher code or ephemeral hotspot password.
    """
    now = datetime.now(UTC)
    code_hash = hash_voucher_code(raw_code)

    with _internal_auth_system_tx(session_factory) as session:
        tenant = _resolve_active_public_tenant(session, tenant_slug)

        voucher = session.scalar(
            select(Voucher)
            .where(
                Voucher.tenant_id == tenant.id,
                Voucher.code_hash == code_hash,
            )
            .with_for_update()
        )
        if voucher is None:
            raise AuthError(
                "Invalid, expired, or already used voucher code.",
                status_code=400,
                code="INVALID_VOUCHER",
            )

        if voucher.status == "REDEEMED":
            raise ConflictError("This voucher has already been redeemed.")

        if voucher.status != "AVAILABLE":
            raise AuthError(
                "Invalid, expired, or already used voucher code.",
                status_code=400,
                code="INVALID_VOUCHER",
            )

        if voucher.expires_at is not None and voucher.expires_at <= now:
            voucher.status = "EXPIRED"
            raise AuthError(
                "Invalid, expired, or already used voucher code.",
                status_code=400,
                code="VOUCHER_EXPIRED",
            )

        snapshot = session.scalar(
            select(PackageSnapshot).where(
                PackageSnapshot.tenant_id == tenant.id,
                PackageSnapshot.id == voucher.package_snapshot_id,
            )
        )
        if snapshot is None:
            raise AuthError("Voucher package snapshot not found.", status_code=500)

        # Create guest customer + globally unique ephemeral hotspot NetworkAccount
        guest = Customer(
            tenant_id=tenant.id,
            full_name=f"Guest {phone_e164}" if phone_e164 else f"Hotspot Guest {voucher.code_hint}",
            primary_phone_e164=phone_e164,
            customer_type="GUEST",
            status="ACTIVE",
        )
        session.add(guest)
        session.flush()

        hotspot_username = f"v_{tenant.slug[:16]}_{uuid4().hex[:12]}"
        hotspot_password = secrets.token_urlsafe(12)

        account = NetworkAccount(
            tenant_id=tenant.id,
            customer_id=guest.id,
            account_type="HOTSPOT",
            username=hotspot_username,
            status="ACTIVE",
        )
        session.add(account)
        session.flush()

        # Compute entitlement expiry and MikroTik rate-limit from the IMMUTABLE snapshot!
        session_timeout_seconds: int | None = None
        entitlement_expires_at: datetime | None = None
        if snapshot.validity_minutes is not None:
            session_timeout_seconds = snapshot.validity_minutes * 60
            entitlement_expires_at = now + timedelta(minutes=snapshot.validity_minutes)

        rate_limit = format_mikrotik_rate_limit(
            upload_kbps=snapshot.upload_kbps,
            download_kbps=snapshot.download_kbps,
        )

        # Sync ephemeral credentials & immutable snapshot policy into `radius.radcheck`/`radreply`
        check_rows = [
            RadCheck(
                username=hotspot_username,
                attribute="Cleartext-Password",
                op=":=",
                value=hotspot_password,
                tenant_id=tenant.id,
                network_account_id=account.id,
            ),
            RadCheck(
                username=hotspot_username,
                attribute="Simultaneous-Use",
                op=":=",
                value=str(snapshot.concurrent_session_limit),
                tenant_id=tenant.id,
                network_account_id=account.id,
            ),
        ]
        if entitlement_expires_at is not None:
            check_rows.append(
                RadCheck(
                    username=hotspot_username,
                    attribute="Expiration",
                    op=":=",
                    value=entitlement_expires_at.strftime("%d %b %Y %H:%M:%S"),
                    tenant_id=tenant.id,
                    network_account_id=account.id,
                )
            )

        reply_rows = [
            RadReply(
                username=hotspot_username,
                attribute="Mikrotik-Rate-Limit",
                op="=",
                value=rate_limit,
                tenant_id=tenant.id,
                network_account_id=account.id,
            )
        ]
        if session_timeout_seconds is not None:
            reply_rows.append(
                RadReply(
                    username=hotspot_username,
                    attribute="Session-Timeout",
                    op="=",
                    value=str(session_timeout_seconds),
                    tenant_id=tenant.id,
                    network_account_id=account.id,
                )
            )

        session.add_all(check_rows)
        session.add_all(reply_rows)

        voucher.status = "REDEEMED"
        voucher.redeemed_at = now
        voucher.redeemed_by_customer_id = guest.id
        voucher.redeemed_network_account_id = account.id
        voucher.redeemed_mac_address = mac_address.strip()[:32] if mac_address else None

        session.add(
            AuditLog(
                tenant_id=tenant.id,
                actor_user_id=None,
                action="voucher.redeemed",
                resource_type="voucher",
                resource_id=str(voucher.id),
                request_id=request_id,
                ip_address=ip_address,
                metadata_json={
                    "code_hint": voucher.code_hint,
                    "network_account_id": str(account.id),
                    "package_snapshot_id": str(snapshot.id),
                    "rate_limit": rate_limit,
                },
            )
        )
        session.flush()

        return (
            hotspot_username,
            hotspot_password,
            snapshot,
            rate_limit,
            session_timeout_seconds,
            entitlement_expires_at,
        )
