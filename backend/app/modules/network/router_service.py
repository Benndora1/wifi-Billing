import time
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.encryption import (
    build_credential_aad,
    decrypt_secret,
    encrypt_secret,
)
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.integrations.routers.base import (
    RouterAdapter,
    RouterConnectionConfig,
    RouterHealthResult,
)
from app.modules.audit.models import AuditLog
from app.modules.identity.service import AuthError, ConflictError
from app.modules.network.models import (
    NetworkSite,
    Router,
    RouterCredential,
    RouterHealthMetric,
)


def register_router(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    tenant_ctx: VerifiedTenantContext,
    name: str,
    vendor: str,
    site_id: UUID | None,
    model: str | None,
    management_host: str,
    management_port: int,
    use_tls: bool,
    identity_name: str | None,
    nas_identifier: str,
    nas_ip_address: str | None,
    coa_port: int,
    api_username: str,
    api_password: str,
    radius_shared_secret: str,
    request_id: str | None = None,
) -> tuple[Router, list[RouterCredential]]:
    """Register a tenant-owned router with AES-256-GCM encrypted credentials.

    Status always starts at `REGISTERED` (never `ONLINE` until a verified health check succeeds).
    """
    normalized_nas = nas_identifier.strip().lower()

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        if site_id is not None:
            site = session.scalar(select(NetworkSite).where(NetworkSite.id == site_id))
            if site is None:
                raise AuthError("Network site not found in this tenant.", status_code=404)

        router = Router(
            tenant_id=tenant_ctx.tenant_id,
            site_id=site_id,
            name=name.strip(),
            vendor=vendor,
            model=model,
            management_host=management_host.strip(),
            management_port=management_port,
            use_tls=use_tls,
            identity_name=identity_name.strip() if identity_name else None,
            nas_identifier=normalized_nas,
            nas_ip_address=nas_ip_address,
            coa_port=coa_port,
            status="REGISTERED",
        )
        session.add(router)
        try:
            session.flush()
        except IntegrityError as exc:
            raise ConflictError(
                f"NAS identifier '{normalized_nas}' is already registered."
            ) from exc

        api_aad = build_credential_aad(
            tenant_id=tenant_ctx.tenant_id,
            router_id=router.id,
            credential_type="ROUTER_API",
            key_version=settings.credential_key_version,
        )
        api_enc = encrypt_secret(
            api_password,
            encoded_key=settings.credential_encryption_key,
            key_version=settings.credential_key_version,
            aad=api_aad,
        )

        radius_aad = build_credential_aad(
            tenant_id=tenant_ctx.tenant_id,
            router_id=router.id,
            credential_type="RADIUS_NAS_SECRET",
            key_version=settings.credential_key_version,
        )
        radius_enc = encrypt_secret(
            radius_shared_secret,
            encoded_key=settings.credential_encryption_key,
            key_version=settings.credential_key_version,
            aad=radius_aad,
        )

        api_cred = RouterCredential(
            tenant_id=tenant_ctx.tenant_id,
            router_id=router.id,
            credential_type="ROUTER_API",
            username=api_username.strip(),
            secret_ciphertext=api_enc.ciphertext,
            secret_nonce=api_enc.nonce,
            key_version=api_enc.key_version,
            is_active=True,
        )
        radius_cred = RouterCredential(
            tenant_id=tenant_ctx.tenant_id,
            router_id=router.id,
            credential_type="RADIUS_NAS_SECRET",
            username=None,
            secret_ciphertext=radius_enc.ciphertext,
            secret_nonce=radius_enc.nonce,
            key_version=radius_enc.key_version,
            is_active=True,
        )
        session.add_all([api_cred, radius_cred])
        session.flush()

        # Audit metadata NEVER contains passwords, secrets, or ciphertext.
        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="network.router_registered",
                resource_type="router",
                resource_id=str(router.id),
                request_id=request_id,
                metadata_json={
                    "name": router.name,
                    "vendor": router.vendor,
                    "nas_identifier": router.nas_identifier,
                    "site_id": str(site_id) if site_id else None,
                },
            )
        )
        return router, [api_cred, radius_cred]


def list_routers(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> list[tuple[Router, list[RouterCredential]]]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        routers = list(session.scalars(select(Router).order_by(Router.created_at.desc())).all())
        results: list[tuple[Router, list[RouterCredential]]] = []
        for router in routers:
            creds = list(
                session.scalars(
                    select(RouterCredential).where(
                        RouterCredential.router_id == router.id,
                        RouterCredential.is_active.is_(True),
                    )
                ).all()
            )
            results.append((router, creds))
        return results


def get_router(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    router_id: UUID,
) -> tuple[Router, list[RouterCredential]]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        router = session.scalar(select(Router).where(Router.id == router_id))
        if router is None:
            raise AuthError("Router not found.", status_code=404)
        creds = list(
            session.scalars(
                select(RouterCredential).where(
                    RouterCredential.router_id == router.id,
                    RouterCredential.is_active.is_(True),
                )
            ).all()
        )
        return router, creds


def rotate_router_credential(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    tenant_ctx: VerifiedTenantContext,
    router_id: UUID,
    credential_type: str,
    new_secret: str,
    username: str | None = None,
    request_id: str | None = None,
) -> RouterCredential:
    now = datetime.now(UTC)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        router = session.scalar(select(Router).where(Router.id == router_id).with_for_update())
        if router is None:
            raise AuthError("Router not found.", status_code=404)

        previous = session.scalar(
            select(RouterCredential)
            .where(
                RouterCredential.router_id == router.id,
                RouterCredential.credential_type == credential_type,
                RouterCredential.is_active.is_(True),
            )
            .with_for_update()
        )
        effective_username = (
            username.strip() if username else (previous.username if previous else None)
        )
        if credential_type == "ROUTER_API" and not effective_username:
            raise AuthError("username is required for ROUTER_API credentials.", status_code=422)

        if previous is not None:
            previous.is_active = False
            previous.rotated_at = now
            session.flush()

        aad = build_credential_aad(
            tenant_id=tenant_ctx.tenant_id,
            router_id=router.id,
            credential_type=credential_type,
            key_version=settings.credential_key_version,
        )
        enc = encrypt_secret(
            new_secret,
            encoded_key=settings.credential_encryption_key,
            key_version=settings.credential_key_version,
            aad=aad,
        )
        new_cred = RouterCredential(
            tenant_id=tenant_ctx.tenant_id,
            router_id=router.id,
            credential_type=credential_type,
            username=effective_username if credential_type == "ROUTER_API" else None,
            secret_ciphertext=enc.ciphertext,
            secret_nonce=enc.nonce,
            key_version=enc.key_version,
            is_active=True,
            rotated_at=now,
        )
        session.add(new_cred)
        session.flush()

        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="network.router_credential_rotated",
                resource_type="router_credential",
                resource_id=str(new_cred.id),
                request_id=request_id,
                metadata_json={
                    "router_id": str(router.id),
                    "credential_type": credential_type,
                    "key_version": new_cred.key_version,
                },
            )
        )
        return new_cred


class RouterPollLeaseLostError(RuntimeError):
    """Raised when a router health check loses its distributed polling lease."""


def run_router_health_check(
    session_factory: sessionmaker[Session],
    settings: Settings,
    adapter: RouterAdapter,
    *,
    tenant_ctx: VerifiedTenantContext,
    router_id: UUID,
    request_id: str | None = None,
    should_abort: Callable[[], bool] | None = None,
    verify_lease_before_commit: Callable[[], bool] | None = None,
) -> tuple[Router, RouterHealthMetric]:
    """Decrypt credentials in memory only, run read-only adapter check, and record outcome.

    Bounds DB lock/statement timeouts in TX1 and TX2, bounds network I/O to remaining
    deadline, and verifies distributed lease ownership inside TX2 immediately before
    commit so stale/zombie workers roll back cleanly without persisting stale state.
    """
    op_started = time.monotonic()
    total_budget_seconds = max(0.5, settings.router_healthcheck_timeout_seconds)
    db_timeout_ms = max(1000, min(int(total_budget_seconds * 1000), 5000))
    lock_timeout_ms = min(2000, db_timeout_ms)

    # Step 1: Read router + decrypt active ROUTER_API credential inside bounded RLS TX1.
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        session.execute(
            text("SELECT set_config('lock_timeout', :lt, true)"),
            {"lt": f"{lock_timeout_ms}ms"},
        )
        session.execute(
            text("SELECT set_config('statement_timeout', :st, true)"),
            {"st": f"{db_timeout_ms}ms"},
        )
        router = session.scalar(select(Router).where(Router.id == router_id).with_for_update())
        if router is None:
            raise AuthError("Router not found.", status_code=404)

        # Claim a monotonic database-level fencing token in TX1 before releasing DB locks.
        router.health_poll_epoch += 1
        session.flush()
        claimed_epoch = router.health_poll_epoch

        api_cred = session.scalar(
            select(RouterCredential).where(
                RouterCredential.router_id == router.id,
                RouterCredential.credential_type == "ROUTER_API",
                RouterCredential.is_active.is_(True),
            )
        )
        if api_cred is None or not api_cred.username:
            raise AuthError("Active ROUTER_API credential not found.", status_code=409)

        aad = build_credential_aad(
            tenant_id=tenant_ctx.tenant_id,
            router_id=router.id,
            credential_type="ROUTER_API",
            key_version=api_cred.key_version,
        )
        plaintext_password = decrypt_secret(
            ciphertext=api_cred.secret_ciphertext,
            nonce=api_cred.secret_nonce,
            encoded_key=settings.credential_encryption_key,
            aad=aad,
        )

        remaining_net_timeout = max(0.1, total_budget_seconds - (time.monotonic() - op_started))
        conn_cfg = RouterConnectionConfig(
            host=router.management_host,
            port=router.management_port,
            use_tls=router.use_tls,
            username=api_cred.username,
            password=plaintext_password,
            timeout_seconds=remaining_net_timeout,
            expected_identity=router.identity_name,
        )

    # Step 2: Execute network I/O outside any open DB transaction.
    if should_abort is not None and should_abort():
        raise RouterPollLeaseLostError(
            f"Router health check aborted before network I/O: lease lost for router {router_id}."
        )
    result: RouterHealthResult = adapter.check_health(conn_cfg)

    # Step 3: Persist health metric & updated router status inside a fresh bounded RLS TX2.
    if should_abort is not None and should_abort():
        raise RouterPollLeaseLostError(
            f"Router health check aborted before persistence: lease lost for router {router_id}."
        )
    checked_at = datetime.now(UTC)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        session.execute(
            text("SELECT set_config('lock_timeout', :lt, true)"),
            {"lt": f"{lock_timeout_ms}ms"},
        )
        session.execute(
            text("SELECT set_config('statement_timeout', :st, true)"),
            {"st": f"{db_timeout_ms}ms"},
        )
        # Database-level fencing check: ONLY commit if no newer worker has claimed a higher epoch.
        router = session.scalar(
            select(Router)
            .where(
                Router.id == router_id,
                Router.health_poll_epoch == claimed_epoch,
            )
            .with_for_update()
        )
        if router is None:
            exists = session.scalar(select(Router.id).where(Router.id == router_id))
            if exists is None:
                raise AuthError("Router not found.", status_code=404)
            raise RouterPollLeaseLostError(
                f"Router health check aborted in TX2: DB fencing epoch {claimed_epoch} "
                f"was superseded for router {router_id}."
            )

        # Monotonic guard: never overwrite Router summary with an older check timestamp.
        if router.last_health_check_at is None or checked_at >= router.last_health_check_at:
            router.status = result.status
            router.last_health_check_at = checked_at
            router.last_health_error = result.error_message
            if result.status == "ONLINE":
                router.last_seen_at = checked_at
                if result.reported_version:
                    router.routeros_version = result.reported_version
                if result.reported_identity and not router.identity_name:
                    router.identity_name = result.reported_identity

        metric = RouterHealthMetric(
            tenant_id=tenant_ctx.tenant_id,
            router_id=router.id,
            status=result.status,
            latency_ms=result.latency_ms,
            cpu_load_pct=result.cpu_load_pct,
            memory_used_pct=result.memory_used_pct,
            uptime_seconds=result.uptime_seconds,
            reported_identity=result.reported_identity,
            reported_version=result.reported_version,
            error_message=result.error_message,
            checked_at=checked_at,
        )
        session.add(metric)
        session.flush()
        session.refresh(router)

        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id if tenant_ctx.user_id != UUID(int=0) else None,
                action="network.router_health_checked",
                resource_type="router",
                resource_id=str(router.id),
                request_id=request_id,
                metadata_json={
                    "status": result.status,
                    "latency_ms": result.latency_ms,
                    "identity_verified": result.identity_verified,
                },
            )
        )
        session.flush()

        # Final synchronous lease-ownership fence immediately before TX2 commits:
        # if lease was lost or Redis is unreachable during TX2, roll back completely.
        if verify_lease_before_commit is not None and not verify_lease_before_commit():
            raise RouterPollLeaseLostError(
                f"Router health check aborted before TX2 commit: lease lost for router {router_id}."
            )

        return router, metric


def list_router_health_metrics(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    router_id: UUID,
    limit: int = 20,
) -> list[RouterHealthMetric]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        router = session.scalar(select(Router).where(Router.id == router_id))
        if router is None:
            raise AuthError("Router not found.", status_code=404)

        return list(
            session.scalars(
                select(RouterHealthMetric)
                .where(RouterHealthMetric.router_id == router.id)
                .order_by(RouterHealthMetric.checked_at.desc())
                .limit(min(max(limit, 1), 100))
            ).all()
        )
