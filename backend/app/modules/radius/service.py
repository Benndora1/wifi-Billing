import hmac
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.encryption import build_credential_aad, decrypt_secret
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.modules.audit.models import AuditLog
from app.modules.customers.models import NetworkAccount
from app.modules.identity.service import AuthError, _internal_auth_system_tx
from app.modules.network.models import (
    NetworkSession,
    Router,
    RouterCredential,
    UsageAggregate,
)
from app.modules.packages.models import BandwidthProfile
from app.modules.radius.models import (
    RadAcct,
    RadCheck,
    RadiusNas,
    RadPostAuth,
    RadReply,
)

ACCT_STATUS_TYPES = Literal["Start", "Interim-Update", "Stop"]
logger = logging.getLogger(__name__)
MAX_RADACCT_BRIDGE_BATCH_SIZE = 500


@dataclass(frozen=True, slots=True)
class AccessEvaluationResult:
    accepted: bool
    reason: str
    reply_attributes: dict[str, str]
    tenant_id: UUID | None = None


def format_mikrotik_rate_limit(*, upload_kbps: int, download_kbps: int) -> str:
    """Format MikroTik `Mikrotik-Rate-Limit` attribute (`rx-rate/tx-rate`).

    From MikroTik's router perspective:
      - rx-rate = client upload speed (`upload_kbps`)
      - tx-rate = client download speed (`download_kbps`)
    """
    if upload_kbps <= 0 or download_kbps <= 0:
        raise ValueError("upload_kbps and download_kbps must be positive integers.")
    return f"{upload_kbps}k/{download_kbps}k"


def combine_octets_64bit(*, octets: int, gigawords: int = 0) -> int:
    """Combine 32-bit RADIUS octets and gigawords into an exact 64-bit byte counter."""
    if octets < 0 or gigawords < 0:
        raise ValueError("octets and gigawords must be non-negative.")
    return octets + (gigawords << 32)


def sync_router_to_radius_nas(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    tenant_ctx: VerifiedTenantContext,
    router_id: UUID,
    request_id: str | None = None,
) -> RadiusNas:
    """Decrypt active RADIUS_NAS_SECRET in memory and sync router into `radius.nas`."""
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        router = session.scalar(select(Router).where(Router.id == router_id))
        if router is None:
            raise AuthError("Router not found.", status_code=404)

        radius_cred = session.scalar(
            select(RouterCredential).where(
                RouterCredential.router_id == router.id,
                RouterCredential.credential_type == "RADIUS_NAS_SECRET",
                RouterCredential.is_active.is_(True),
            )
        )
        if radius_cred is None:
            raise AuthError("Active RADIUS_NAS_SECRET credential not found.", status_code=409)

        aad = build_credential_aad(
            tenant_id=tenant_ctx.tenant_id,
            router_id=router.id,
            credential_type="RADIUS_NAS_SECRET",
            key_version=radius_cred.key_version,
        )
        shared_secret = decrypt_secret(
            ciphertext=radius_cred.secret_ciphertext,
            nonce=radius_cred.secret_nonce,
            encoded_key=settings.credential_encryption_key,
            aad=aad,
        )

        nasname = str(router.nas_ip_address) if router.nas_ip_address else router.management_host
        shortname = router.nas_identifier[:32]

        nas = session.scalar(select(RadiusNas).where(RadiusNas.router_id == router.id))
        if nas is None:
            nas = RadiusNas(
                nasname=nasname,
                shortname=shortname,
                type="other",
                ports=router.coa_port,
                secret=shared_secret,
                description=router.name[:200],
                tenant_id=tenant_ctx.tenant_id,
                router_id=router.id,
            )
            session.add(nas)
        else:
            nas.nasname = nasname
            nas.shortname = shortname
            nas.ports = router.coa_port
            nas.secret = shared_secret
            nas.description = router.name[:200]
        session.flush()

        # Audit log NEVER contains the shared secret.
        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="radius.nas_synced",
                resource_type="router",
                resource_id=str(router.id),
                request_id=request_id,
                metadata_json={"nasname": nas.nasname, "shortname": nas.shortname},
            )
        )
        return nas


def sync_network_account_to_radius(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    account_id: UUID,
    network_password: str,
    password_attribute: Literal["Cleartext-Password", "NT-Password"] = "Cleartext-Password",
    bandwidth_profile_id: UUID | None = None,
    session_timeout_seconds: int | None = None,
    idle_timeout_seconds: int | None = None,
    simultaneous_use: int = 1,
    expires_at: datetime | None = None,
    framed_ip_address: str | None = None,
    request_id: str | None = None,
) -> tuple[NetworkAccount, bool, str | None, int, int]:
    """Synchronize a tenant's NetworkAccount authorization state into `radius.radcheck`/`radreply`.

    - Active, non-expired accounts receive `Cleartext-Password` (or `NT-Password`),
      `Simultaneous-Use`, optional `Expiration`, and MikroTik reply attributes.
    - Suspended, disabled, or already-expired accounts receive `Auth-Type := Reject`
      so FreeRADIUS denies access immediately without relying on scheduled jobs.
    - Passwords are NEVER logged or returned.
    """
    now = datetime.now(UTC)

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        account = session.scalar(select(NetworkAccount).where(NetworkAccount.id == account_id))
        if account is None:
            raise AuthError("Network account not found.", status_code=404)

        bw: BandwidthProfile | None = None
        if bandwidth_profile_id is not None:
            bw = session.scalar(
                select(BandwidthProfile).where(BandwidthProfile.id == bandwidth_profile_id)
            )
            if bw is None:
                raise AuthError("Bandwidth profile not found in this tenant.", status_code=404)

        # Clear previous attributes for this account atomically.
        session.execute(
            delete(RadCheck).where(
                RadCheck.tenant_id == tenant_ctx.tenant_id,
                RadCheck.username == account.username,
            )
        )
        session.execute(
            delete(RadReply).where(
                RadReply.tenant_id == tenant_ctx.tenant_id,
                RadReply.username == account.username,
            )
        )

        is_expired = expires_at is not None and expires_at <= now
        authorized = account.status == "ACTIVE" and not is_expired
        rate_limit: str | None = None
        check_rows: list[RadCheck] = []
        reply_rows: list[RadReply] = []

        if not authorized:
            check_rows.append(
                RadCheck(
                    username=account.username,
                    attribute="Auth-Type",
                    op=":=",
                    value="Reject",
                    tenant_id=tenant_ctx.tenant_id,
                    network_account_id=account.id,
                )
            )
        else:
            check_rows.append(
                RadCheck(
                    username=account.username,
                    attribute=password_attribute,
                    op=":=",
                    value=network_password,
                    tenant_id=tenant_ctx.tenant_id,
                    network_account_id=account.id,
                )
            )
            check_rows.append(
                RadCheck(
                    username=account.username,
                    attribute="Simultaneous-Use",
                    op=":=",
                    value=str(simultaneous_use),
                    tenant_id=tenant_ctx.tenant_id,
                    network_account_id=account.id,
                )
            )
            if expires_at is not None:
                exp_utc = expires_at.astimezone(UTC)
                check_rows.append(
                    RadCheck(
                        username=account.username,
                        attribute="Expiration",
                        op=":=",
                        value=exp_utc.strftime("%d %b %Y %H:%M:%S"),
                        tenant_id=tenant_ctx.tenant_id,
                        network_account_id=account.id,
                    )
                )

            if bw is not None:
                rate_limit = format_mikrotik_rate_limit(
                    upload_kbps=bw.upload_kbps,
                    download_kbps=bw.download_kbps,
                )
                reply_rows.append(
                    RadReply(
                        username=account.username,
                        attribute="Mikrotik-Rate-Limit",
                        op="=",
                        value=rate_limit,
                        tenant_id=tenant_ctx.tenant_id,
                        network_account_id=account.id,
                    )
                )
            if session_timeout_seconds is not None:
                reply_rows.append(
                    RadReply(
                        username=account.username,
                        attribute="Session-Timeout",
                        op="=",
                        value=str(session_timeout_seconds),
                        tenant_id=tenant_ctx.tenant_id,
                        network_account_id=account.id,
                    )
                )
            if idle_timeout_seconds is not None:
                reply_rows.append(
                    RadReply(
                        username=account.username,
                        attribute="Idle-Timeout",
                        op="=",
                        value=str(idle_timeout_seconds),
                        tenant_id=tenant_ctx.tenant_id,
                        network_account_id=account.id,
                    )
                )
            if framed_ip_address is not None:
                reply_rows.append(
                    RadReply(
                        username=account.username,
                        attribute="Framed-IP-Address",
                        op="=",
                        value=framed_ip_address,
                        tenant_id=tenant_ctx.tenant_id,
                        network_account_id=account.id,
                    )
                )

        session.add_all(check_rows)
        session.add_all(reply_rows)
        session.flush()

        # Audit metadata NEVER includes the network password.
        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="radius.account_synced",
                resource_type="network_account",
                resource_id=str(account.id),
                request_id=request_id,
                metadata_json={
                    "username": account.username,
                    "authorized": authorized,
                    "password_attribute": password_attribute,
                    "rate_limit": rate_limit,
                },
            )
        )
        return account, authorized, rate_limit, len(check_rows), len(reply_rows)


def evaluate_access_request(
    session_factory: sessionmaker[Session],
    *,
    nas_ip: str,
    nas_secret: str,
    username: str,
    presented_password: str,
    now: datetime | None = None,
) -> AccessEvaluationResult:
    """Evaluate a RADIUS Access-Request against `radius.*` with strict NAS & tenant isolation.

    Mirrors FreeRADIUS SQL AAA semantics:
    1. Validate NAS IP & shared secret against `radius.nas` to obtain authoritative `tenant_id`.
    2. Look up `radius.radcheck` scoped strictly to `(tenant_id, username)`.
    3. Reject if `Auth-Type := Reject`, expired `Expiration`, or password mismatch.
    4. Record outcome in `radius.radpostauth` and return `radius.radreply` attributes on accept.
    """
    current_time = now or datetime.now(UTC)

    with _internal_auth_system_tx(session_factory) as session:
        nas = session.scalar(select(RadiusNas).where(RadiusNas.nasname == nas_ip))
        if nas is None or not hmac.compare_digest(nas.secret, nas_secret):
            session.add(
                RadPostAuth(
                    username=username,
                    reply="Access-Reject",
                    nas_identifier=nas_ip,
                    tenant_id=None,
                )
            )
            return AccessEvaluationResult(
                accepted=False,
                reason="Invalid NAS identity or shared secret.",
                reply_attributes={},
                tenant_id=None,
            )

        checks = list(
            session.scalars(
                select(RadCheck).where(
                    RadCheck.tenant_id == nas.tenant_id,
                    RadCheck.username == username,
                )
            ).all()
        )
        if not checks:
            session.add(
                RadPostAuth(
                    username=username,
                    reply="Access-Reject",
                    nas_identifier=nas.shortname,
                    tenant_id=nas.tenant_id,
                )
            )
            return AccessEvaluationResult(
                accepted=False,
                reason="Subscriber not found for this tenant NAS.",
                reply_attributes={},
                tenant_id=nas.tenant_id,
            )

        check_map = {c.attribute: c.value for c in checks}
        if check_map.get("Auth-Type") == "Reject":
            session.add(
                RadPostAuth(
                    username=username,
                    reply="Access-Reject",
                    nas_identifier=nas.shortname,
                    tenant_id=nas.tenant_id,
                )
            )
            return AccessEvaluationResult(
                accepted=False,
                reason="Account is suspended or explicitly rejected.",
                reply_attributes={},
                tenant_id=nas.tenant_id,
            )

        if "Expiration" in check_map:
            exp_dt = datetime.strptime(check_map["Expiration"], "%d %b %Y %H:%M:%S").replace(
                tzinfo=UTC
            )
            if exp_dt <= current_time:
                session.add(
                    RadPostAuth(
                        username=username,
                        reply="Access-Reject",
                        nas_identifier=nas.shortname,
                        tenant_id=nas.tenant_id,
                    )
                )
                return AccessEvaluationResult(
                    accepted=False,
                    reason="Account entitlement has expired.",
                    reply_attributes={},
                    tenant_id=nas.tenant_id,
                )

        stored_pw = check_map.get("Cleartext-Password") or check_map.get("NT-Password")
        if stored_pw is None or not hmac.compare_digest(stored_pw, presented_password):
            session.add(
                RadPostAuth(
                    username=username,
                    reply="Access-Reject",
                    nas_identifier=nas.shortname,
                    tenant_id=nas.tenant_id,
                )
            )
            return AccessEvaluationResult(
                accepted=False,
                reason="Invalid subscriber credentials.",
                reply_attributes={},
                tenant_id=nas.tenant_id,
            )

        replies = list(
            session.scalars(
                select(RadReply).where(
                    RadReply.tenant_id == nas.tenant_id,
                    RadReply.username == username,
                )
            ).all()
        )
        reply_map = {r.attribute: r.value for r in replies}

        session.add(
            RadPostAuth(
                username=username,
                reply="Access-Accept",
                nas_identifier=nas.shortname,
                tenant_id=nas.tenant_id,
            )
        )
        return AccessEvaluationResult(
            accepted=True,
            reason="Authenticated.",
            reply_attributes=reply_map,
            tenant_id=nas.tenant_id,
        )


def ingest_accounting_event(
    session_factory: sessionmaker[Session],
    *,
    nas_ip: str,
    nas_secret: str,
    acct_status_type: ACCT_STATUS_TYPES,
    acct_unique_id: str,
    acct_session_id: str,
    username: str,
    event_time: datetime | None = None,
    session_duration_seconds: int = 0,
    input_octets: int = 0,
    input_gigawords: int = 0,
    output_octets: int = 0,
    output_gigawords: int = 0,
    framed_ip_address: str | None = None,
    calling_station_id: str | None = None,
    termination_cause: str | None = None,
) -> NetworkSession:
    """Idempotently ingest RADIUS Start, Interim-Update, and Stop accounting packets.

    - Authoritative `tenant_id` and `router_id` are derived strictly from verified `radius.nas`.
    - Handles 64-bit gigaword counters, duplicate packets, out-of-order Interim-Updates after
      Stop, and Stop-before-Start without double-counting usage aggregates.
    """
    ts = event_time or datetime.now(UTC)
    total_in = combine_octets_64bit(octets=input_octets, gigawords=input_gigawords)
    total_out = combine_octets_64bit(octets=output_octets, gigawords=output_gigawords)
    dur = max(0, session_duration_seconds)

    with _internal_auth_system_tx(session_factory) as session:
        nas = session.scalar(select(RadiusNas).where(RadiusNas.nasname == nas_ip))
        if nas is None or not hmac.compare_digest(nas.secret, nas_secret):
            raise AuthError("Unauthorized NAS accounting packet.", status_code=401)

        account = session.scalar(
            select(NetworkAccount).where(
                NetworkAccount.tenant_id == nas.tenant_id,
                NetworkAccount.username == username,
            )
        )

        # 1. Upsert raw radius.radacct record
        radacct = session.scalar(
            select(RadAcct).where(RadAcct.acctuniqueid == acct_unique_id).with_for_update()
        )
        if radacct is None:
            radacct = RadAcct(
                acctsessionid=acct_session_id,
                acctuniqueid=acct_unique_id,
                username=username,
                nasipaddress=nas_ip,
                acctstarttime=ts if acct_status_type == "Start" else None,
                acctupdatetime=ts if acct_status_type == "Interim-Update" else None,
                acctstoptime=ts if acct_status_type == "Stop" else None,
                acctsessiontime=dur,
                acctinputoctets=total_in,
                acctoutputoctets=total_out,
                callingstationid=calling_station_id,
                framedipaddress=framed_ip_address,
                acctterminatecause=termination_cause,
                tenant_id=nas.tenant_id,
            )
            session.add(radacct)
        else:
            if acct_status_type == "Start" and radacct.acctstarttime is None:
                radacct.acctstarttime = ts
            elif acct_status_type == "Interim-Update":
                radacct.acctupdatetime = ts
            elif acct_status_type == "Stop":
                radacct.acctstoptime = radacct.acctstoptime or ts
                radacct.acctterminatecause = termination_cause or radacct.acctterminatecause
            radacct.acctsessiontime = max(radacct.acctsessiontime or 0, dur)
            radacct.acctinputoctets = max(radacct.acctinputoctets or 0, total_in)
            radacct.acctoutputoctets = max(radacct.acctoutputoctets or 0, total_out)
            if framed_ip_address and not radacct.framedipaddress:
                radacct.framedipaddress = framed_ip_address

        # 2. Upsert normalized network.network_sessions with row-level lock
        net_sess = session.scalar(
            select(NetworkSession)
            .where(
                NetworkSession.tenant_id == nas.tenant_id,
                NetworkSession.acct_unique_id == acct_unique_id,
            )
            .with_for_update()
        )

        is_new_session = net_sess is None
        prev_in = 0
        prev_out = 0
        prev_dur = 0

        if net_sess is None:
            initial_status = "CLOSED" if acct_status_type == "Stop" else "ACTIVE"
            net_sess = NetworkSession(
                tenant_id=nas.tenant_id,
                router_id=nas.router_id,
                network_account_id=account.id if account else None,
                acct_unique_id=acct_unique_id,
                acct_session_id=acct_session_id,
                username=username,
                nas_ip_address=nas_ip,
                framed_ip_address=framed_ip_address,
                mac_address=calling_station_id,
                status=initial_status,
                started_at=ts if acct_status_type == "Start" else None,
                last_interim_at=ts if acct_status_type == "Interim-Update" else None,
                stopped_at=ts if acct_status_type == "Stop" else None,
                session_duration_seconds=dur,
                input_octets=total_in,
                output_octets=total_out,
                termination_cause=termination_cause,
            )
            session.add(net_sess)
            session.flush()
        else:
            prev_in = net_sess.input_octets
            prev_out = net_sess.output_octets
            prev_dur = net_sess.session_duration_seconds

            if acct_status_type == "Start":
                if net_sess.started_at is None:
                    net_sess.started_at = ts
            elif acct_status_type == "Interim-Update":
                # Out-of-order guard: never reopen a CLOSED session!
                if net_sess.last_interim_at is None or ts > net_sess.last_interim_at:
                    net_sess.last_interim_at = ts
            elif acct_status_type == "Stop":
                net_sess.status = "CLOSED"
                if net_sess.stopped_at is None:
                    net_sess.stopped_at = ts
                if termination_cause:
                    net_sess.termination_cause = termination_cause

            # Enforce monotonic non-decreasing counters against duplicate/out-of-order packets.
            net_sess.input_octets = max(net_sess.input_octets, total_in)
            net_sess.output_octets = max(net_sess.output_octets, total_out)
            net_sess.session_duration_seconds = max(net_sess.session_duration_seconds, dur)
            if framed_ip_address and not net_sess.framed_ip_address:
                net_sess.framed_ip_address = framed_ip_address
            if calling_station_id and not net_sess.mac_address:
                net_sess.mac_address = calling_station_id
            session.flush()

        # 3. Update daily usage_aggregates by exact monotonic delta (0 on duplicate/stale packets).
        delta_in = max(0, net_sess.input_octets - prev_in)
        delta_out = max(0, net_sess.output_octets - prev_out)
        delta_dur = max(0, net_sess.session_duration_seconds - prev_dur)

        if net_sess.network_account_id is not None and (
            is_new_session or delta_in > 0 or delta_out > 0 or delta_dur > 0
        ):
            period_day = ts.astimezone(UTC).date()
            agg = session.scalar(
                select(UsageAggregate)
                .where(
                    UsageAggregate.tenant_id == nas.tenant_id,
                    UsageAggregate.network_account_id == net_sess.network_account_id,
                    UsageAggregate.period_date == period_day,
                )
                .with_for_update()
            )
            if agg is None:
                agg = UsageAggregate(
                    tenant_id=nas.tenant_id,
                    network_account_id=net_sess.network_account_id,
                    period_date=period_day,
                    total_input_octets=delta_in,
                    total_output_octets=delta_out,
                    total_session_seconds=delta_dur,
                    session_count=1 if is_new_session else 0,
                )
                session.add(agg)
            else:
                agg.total_input_octets += delta_in
                agg.total_output_octets += delta_out
                agg.total_session_seconds += delta_dur
                if is_new_session:
                    agg.session_count += 1
            session.flush()

        session.refresh(net_sess)
        return net_sess


def sync_radacct_to_network_sessions(
    session_factory: sessionmaker[Session],
    *,
    batch_size: int = 200,
) -> dict[str, int]:
    """Idempotently bridge FreeRADIUS `radius.radacct` rows into `network.network_sessions`.

    Security & correctness invariants (M19.2-B4):
    - Authoritative `tenant_id` and `router_id` are resolved EXCLUSIVELY from trusted
      `radius.nas` matched on `nasname == host(radacct.nasipaddress)`. Client-supplied
      or mismatched tenant_ids on `radacct` are NEVER trusted.
    - Handles Start, Interim-Update, Stop, Stop-before-Start, delayed/out-of-order updates,
      and repeated runs without reopening CLOSED sessions or double-counting usage aggregates.
    - Executes strictly as a bounded DB transaction (no external HTTP calls).
    """
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError("batch_size must be a positive integer.")
    bounded_limit = min(batch_size, MAX_RADACCT_BRIDGE_BATCH_SIZE)

    scanned = 0
    created = 0
    updated = 0
    closed = 0
    unchanged = 0
    skipped_unknown_nas = 0
    skipped_tenant_mismatch = 0

    with _internal_auth_system_tx(session_factory) as session:
        # Select only radacct rows that either have no NetworkSession yet or carry newer state.
        dirty_condition = or_(
            NetworkSession.id.is_(None),
            and_(
                RadAcct.acctstoptime.is_not(None),
                or_(NetworkSession.status != "CLOSED", NetworkSession.stopped_at.is_(None)),
            ),
            and_(RadAcct.acctstarttime.is_not(None), NetworkSession.started_at.is_(None)),
            and_(
                RadAcct.acctupdatetime.is_not(None),
                or_(
                    NetworkSession.last_interim_at.is_(None),
                    RadAcct.acctupdatetime > NetworkSession.last_interim_at,
                ),
            ),
            func.coalesce(RadAcct.acctinputoctets, 0) > NetworkSession.input_octets,
            func.coalesce(RadAcct.acctoutputoctets, 0) > NetworkSession.output_octets,
            func.coalesce(RadAcct.acctsessiontime, 0) > NetworkSession.session_duration_seconds,
        )

        # Select ONLY trusted, tenant-matched dirty radacct rows via INNER JOIN on radius.nas
        # so unknown-NAS or spoofed-tenant rows can NEVER cause head-of-line starvation.
        candidates = list(
            session.execute(
                select(RadAcct, RadiusNas)
                .join(
                    RadiusNas,
                    RadiusNas.nasname == func.host(RadAcct.nasipaddress),
                )
                .outerjoin(
                    NetworkSession,
                    and_(
                        NetworkSession.tenant_id == RadiusNas.tenant_id,
                        NetworkSession.acct_unique_id == RadAcct.acctuniqueid,
                    ),
                )
                .where(
                    or_(
                        RadAcct.tenant_id.is_(None),
                        RadAcct.tenant_id == RadiusNas.tenant_id,
                    ),
                    dirty_condition,
                )
                .order_by(RadAcct.radacctid.asc())
                .limit(bounded_limit)
            ).all()
        )

        # Report diagnostic skip counts separately without ever blocking legitimate rows.
        skipped_unknown_nas = int(
            session.scalar(
                select(func.count(RadAcct.radacctid))
                .outerjoin(
                    RadiusNas,
                    RadiusNas.nasname == func.host(RadAcct.nasipaddress),
                )
                .where(RadiusNas.id.is_(None))
            )
            or 0
        )
        skipped_tenant_mismatch = int(
            session.scalar(
                select(func.count(RadAcct.radacctid))
                .join(
                    RadiusNas,
                    RadiusNas.nasname == func.host(RadAcct.nasipaddress),
                )
                .where(
                    RadAcct.tenant_id.is_not(None),
                    RadAcct.tenant_id != RadiusNas.tenant_id,
                )
            )
            or 0
        )

        for radacct, nas in candidates:
            scanned += 1
            nas_ip = str(radacct.nasipaddress).split("/", 1)[0]

            if radacct.tenant_id is None:
                radacct.tenant_id = nas.tenant_id

            raw_in = max(0, int(radacct.acctinputoctets or 0))
            raw_out = max(0, int(radacct.acctoutputoctets or 0))
            raw_dur = max(0, int(radacct.acctsessiontime or 0))
            framed_ip = (
                str(radacct.framedipaddress).split("/", 1)[0]
                if radacct.framedipaddress is not None
                else None
            )
            mac_addr = radacct.callingstationid[:32] if radacct.callingstationid else None

            account = session.scalar(
                select(NetworkAccount).where(
                    NetworkAccount.tenant_id == nas.tenant_id,
                    NetworkAccount.username == radacct.username,
                )
            )

            net_sess = session.scalar(
                select(NetworkSession)
                .where(
                    NetworkSession.tenant_id == nas.tenant_id,
                    NetworkSession.acct_unique_id == radacct.acctuniqueid,
                )
                .with_for_update()
            )

            is_new_session = net_sess is None
            prev_in = 0
            prev_out = 0
            prev_dur = 0
            mutated = False
            transitioned_to_closed = False

            if net_sess is None:
                initial_status = "CLOSED" if radacct.acctstoptime is not None else "ACTIVE"
                net_sess = NetworkSession(
                    tenant_id=nas.tenant_id,
                    router_id=nas.router_id,
                    network_account_id=account.id if account else None,
                    acct_unique_id=radacct.acctuniqueid,
                    acct_session_id=radacct.acctsessionid,
                    username=radacct.username,
                    nas_ip_address=nas_ip,
                    framed_ip_address=framed_ip,
                    mac_address=mac_addr,
                    status=initial_status,
                    started_at=radacct.acctstarttime,
                    last_interim_at=radacct.acctupdatetime,
                    stopped_at=radacct.acctstoptime,
                    session_duration_seconds=raw_dur,
                    input_octets=raw_in,
                    output_octets=raw_out,
                    termination_cause=radacct.acctterminatecause,
                )
                session.add(net_sess)
                session.flush()
                created += 1
                mutated = True
                if initial_status == "CLOSED":
                    closed += 1
            else:
                prev_in = net_sess.input_octets
                prev_out = net_sess.output_octets
                prev_dur = net_sess.session_duration_seconds

                if radacct.acctstarttime is not None and net_sess.started_at is None:
                    net_sess.started_at = radacct.acctstarttime
                    mutated = True

                if radacct.acctupdatetime is not None and (
                    net_sess.last_interim_at is None
                    or radacct.acctupdatetime > net_sess.last_interim_at
                ):
                    net_sess.last_interim_at = radacct.acctupdatetime
                    mutated = True

                # Out-of-order guard: never reopen a CLOSED session.
                if radacct.acctstoptime is not None:
                    if net_sess.status != "CLOSED":
                        net_sess.status = "CLOSED"
                        transitioned_to_closed = True
                        mutated = True
                    if net_sess.stopped_at is None:
                        net_sess.stopped_at = radacct.acctstoptime
                        mutated = True
                    if radacct.acctterminatecause and not net_sess.termination_cause:
                        net_sess.termination_cause = radacct.acctterminatecause
                        mutated = True

                new_in = max(prev_in, raw_in)
                new_out = max(prev_out, raw_out)
                new_dur = max(prev_dur, raw_dur)
                if new_in != prev_in:
                    net_sess.input_octets = new_in
                    mutated = True
                if new_out != prev_out:
                    net_sess.output_octets = new_out
                    mutated = True
                if new_dur != prev_dur:
                    net_sess.session_duration_seconds = new_dur
                    mutated = True
                if framed_ip and not net_sess.framed_ip_address:
                    net_sess.framed_ip_address = framed_ip
                    mutated = True
                if mac_addr and not net_sess.mac_address:
                    net_sess.mac_address = mac_addr
                    mutated = True
                if net_sess.network_account_id is None and account is not None:
                    net_sess.network_account_id = account.id
                    mutated = True

                if mutated:
                    session.flush()
                    updated += 1
                    if transitioned_to_closed:
                        closed += 1
                else:
                    unchanged += 1

            delta_in = max(0, net_sess.input_octets - prev_in)
            delta_out = max(0, net_sess.output_octets - prev_out)
            delta_dur = max(0, net_sess.session_duration_seconds - prev_dur)

            if net_sess.network_account_id is not None and (
                is_new_session or delta_in > 0 or delta_out > 0 or delta_dur > 0
            ):
                event_ts = (
                    radacct.acctstoptime
                    or radacct.acctupdatetime
                    or radacct.acctstarttime
                    or datetime.now(UTC)
                )
                period_day = event_ts.astimezone(UTC).date()
                agg = session.scalar(
                    select(UsageAggregate)
                    .where(
                        UsageAggregate.tenant_id == nas.tenant_id,
                        UsageAggregate.network_account_id == net_sess.network_account_id,
                        UsageAggregate.period_date == period_day,
                    )
                    .with_for_update()
                )
                if agg is None:
                    agg = UsageAggregate(
                        tenant_id=nas.tenant_id,
                        network_account_id=net_sess.network_account_id,
                        period_date=period_day,
                        total_input_octets=delta_in,
                        total_output_octets=delta_out,
                        total_session_seconds=delta_dur,
                        session_count=1 if is_new_session else 0,
                    )
                    session.add(agg)
                else:
                    agg.total_input_octets += delta_in
                    agg.total_output_octets += delta_out
                    agg.total_session_seconds += delta_dur
                    if is_new_session:
                        agg.session_count += 1
                session.flush()

    return {
        "scanned": scanned,
        "created": created,
        "updated": updated,
        "closed": closed,
        "unchanged": unchanged,
        "skipped_unknown_nas": skipped_unknown_nas,
        "skipped_tenant_mismatch": skipped_tenant_mismatch,
    }


def list_tenant_sessions(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    limit: int = 50,
) -> list[NetworkSession]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(
                select(NetworkSession)
                .order_by(NetworkSession.created_at.desc())
                .limit(min(max(limit, 1), 200))
            ).all()
        )


def list_tenant_usage_aggregates(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    limit: int = 50,
) -> list[UsageAggregate]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(
                select(UsageAggregate)
                .order_by(UsageAggregate.period_date.desc())
                .limit(min(max(limit, 1), 200))
            ).all()
        )
