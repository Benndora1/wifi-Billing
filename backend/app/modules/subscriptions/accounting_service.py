import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.integrations.radius.coa import SessionControlAdapter
from app.modules.audit.models import AuditLog
from app.modules.customers.models import NetworkAccount
from app.modules.identity.service import AuthError, _internal_auth_system_tx
from app.modules.network.models import NetworkSession
from app.modules.packages.models import PackageSnapshot
from app.modules.radius.models import RadiusNas
from app.modules.radius.service import combine_octets_64bit
from app.modules.subscriptions.models import (
    AccountingAnomaly,
    AccountingEventReceipt,
    Subscription,
    SubscriptionUsageWatermark,
)
from app.modules.subscriptions.service import (
    enqueue_disconnect_jobs_for_subscription_in_tx,
    execute_provisioning_job,
    revoke_radius_for_account_in_tx,
)

TWO_POW_32 = 1 << 32


@dataclass(frozen=True, slots=True)
class AccountingProcessResult:
    processing_status: str
    tier: str
    confidence_level: str
    session_id: UUID | None = None
    subscription_id: UUID | None = None
    delta_bytes_applied: int = 0
    anomaly_type: str | None = None


def _compute_canonical_event_key(
    *,
    tenant_id: UUID,
    router_id: UUID,
    session_identity: str,
    acct_status_type: str,
    event_timestamp: int | None,
    acct_session_time: int | None,
    acct_delay_time: int | None,
    in_64: int,
    out_64: int,
    server_received_at: datetime,
) -> tuple[str, str, str]:
    """Compute `(event_key, tier, confidence_level)`.

    - Tier 1 (`DETERMINISTIC`): `Event-Timestamp` present (`Acct-Delay-Time` excluded).
    - Tier 2 (`DETERMINISTIC`): `Event-Timestamp` missing, `Acct-Session-Time` present.
    - Tier 3 (`BEST_EFFORT_HEURISTIC`): both missing; 10s emission bucket (NOT guaranteed exact).
    """
    if event_timestamp is not None:
        raw = (
            f"T1|{tenant_id}|{router_id}|{session_identity}|{acct_status_type}|"
            f"{event_timestamp}|{in_64}|{out_64}"
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest(), "T1", "DETERMINISTIC"

    if acct_session_time is not None:
        raw = (
            f"T2|{tenant_id}|{router_id}|{session_identity}|{acct_status_type}|"
            f"{acct_session_time}|{in_64}|{out_64}"
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest(), "T2", "DETERMINISTIC"

    delay = acct_delay_time or 0
    approx_epoch = int(server_received_at.timestamp()) - delay
    bucket = (approx_epoch // 10) * 10
    raw = (
        f"T3|{tenant_id}|{router_id}|{session_identity}|{acct_status_type}|"
        f"{bucket}|{in_64}|{out_64}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest(), "T3", "BEST_EFFORT_HEURISTIC"


def _resolve_active_subscription(
    session: Session,
    *,
    tenant_id: UUID,
    network_account_id: UUID,
) -> Subscription | None:
    return session.scalar(
        select(Subscription)
        .where(
            Subscription.tenant_id == tenant_id,
            Subscription.network_account_id == network_account_id,
            Subscription.status.in_(["ACTIVE", "READY_FOR_FIRST_USE"]),
        )
        .order_by(Subscription.created_at.desc())
        .with_for_update()
    )


def process_subscription_accounting_event(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    coa_adapter: SessionControlAdapter,
    nas_ip_address: str,
    nas_secret: str,
    acct_status_type: str,
    username: str,
    acct_session_id: str,
    acct_unique_id: str | None = None,
    calling_station_id: str | None = None,
    framed_ip_address: str | None = None,
    event_timestamp: int | None = None,
    acct_delay_time: int | None = None,
    acct_session_time: int | None = None,
    input_octets: int = 0,
    output_octets: int = 0,
    input_gigawords: int = 0,
    output_gigawords: int = 0,
    server_received_at: datetime | None = None,
) -> AccountingProcessResult:
    """Process RADIUS accounting with M10 session identity, Tier 1/2/3 dedup, and watermarks."""
    # Step 1: Authenticate NAS and resolve authoritative (tenant_id, router_id).
    with _internal_auth_system_tx(session_factory) as session:
        nas = session.scalar(select(RadiusNas).where(RadiusNas.nasname == nas_ip_address.strip()))
        if nas is None or not hmac.compare_digest(nas.secret, nas_secret):
            raise AuthError("Unauthorized NAS accounting request.", status_code=401)
        tenant_id = nas.tenant_id
        router_id = nas.router_id

    received_at = server_received_at or datetime.now(UTC)
    in_64 = combine_octets_64bit(octets=input_octets, gigawords=input_gigawords)
    out_64 = combine_octets_64bit(octets=output_octets, gigawords=output_gigawords)
    session_identity_for_key = acct_unique_id or f"{acct_session_id}:{username}"

    event_key, tier, confidence = _compute_canonical_event_key(
        tenant_id=tenant_id,
        router_id=router_id,
        session_identity=session_identity_for_key,
        acct_status_type=acct_status_type,
        event_timestamp=event_timestamp,
        acct_session_time=acct_session_time,
        acct_delay_time=acct_delay_time,
        in_64=in_64,
        out_64=out_64,
        server_received_at=received_at,
    )

    worker_ctx = VerifiedTenantContext(
        tenant_id=tenant_id,
        user_id=UUID(int=0),
        membership_id=UUID(int=0),
    )
    disc_job_ids: list[UUID] = []

    with tenant_scoped_transaction(session_factory, worker_ctx) as session:
        # Handle NAS reboot signals (`Accounting-On` / `Accounting-Off`) cleanly.
        if acct_status_type in ("Accounting-On", "Accounting-Off"):
            open_sessions = session.scalars(
                select(NetworkSession).where(
                    NetworkSession.tenant_id == tenant_id,
                    NetworkSession.router_id == router_id,
                    NetworkSession.status == "ACTIVE",
                )
            ).all()
            for osess in open_sessions:
                osess.status = "CLOSED"
                osess.stopped_at = received_at
                osess.termination_cause = "NAS-Reboot"
                wm = session.scalar(
                    select(SubscriptionUsageWatermark).where(
                        SubscriptionUsageWatermark.tenant_id == tenant_id,
                        SubscriptionUsageWatermark.network_session_id == osess.id,
                    )
                )
                if wm is not None:
                    wm.is_closed = True
                    wm.session_ended_at = received_at
            session.flush()
            return AccountingProcessResult(
                processing_status="APPLIED",
                tier=tier,
                confidence_level=confidence,
            )

        # Step 2: Check recorded accounting_event_receipts first (deterministic Tier 1/2
        # & best-effort Tier 3 same-bucket dedup).
        existing_receipt = session.scalar(
            select(AccountingEventReceipt).where(
                AccountingEventReceipt.tenant_id == tenant_id,
                AccountingEventReceipt.event_key == event_key,
            )
        )
        if existing_receipt is not None:
            return AccountingProcessResult(
                processing_status="DUPLICATE_DROPPED",
                tier=tier,
                confidence_level=confidence,
            )

        account = session.scalar(
            select(NetworkAccount).where(
                NetworkAccount.tenant_id == tenant_id,
                NetworkAccount.username == username,
            )
        )
        sub = (
            _resolve_active_subscription(
                session, tenant_id=tenant_id, network_account_id=account.id
            )
            if account is not None
            else None
        )

        # Helper to record receipt row
        def _add_receipt(status_str: str) -> None:
            session.add(
                AccountingEventReceipt(
                    tenant_id=tenant_id,
                    router_id=router_id,
                    event_key=event_key,
                    tier=tier,
                    confidence_level=confidence,
                    acct_status_type=acct_status_type,
                    acct_session_id=acct_session_id,
                    acct_unique_id=acct_unique_id,
                    processing_status=status_str,
                    received_at=received_at,
                )
            )

        # Step 3: Resolve session identity for Accounting-Start (handling delayed Start-after-Stop).
        if acct_status_type == "Start":
            if acct_unique_id:
                existing_by_uid = session.scalar(
                    select(NetworkSession).where(
                        NetworkSession.tenant_id == tenant_id,
                        NetworkSession.router_id == router_id,
                        NetworkSession.acct_unique_id == acct_unique_id,
                    )
                )
                if existing_by_uid is not None:
                    p_status = (
                        "STALE_START_BEFORE_STOP"
                        if existing_by_uid.status == "CLOSED"
                        else "DUPLICATE_DROPPED"
                    )
                    _add_receipt(p_status)
                    session.flush()
                    return AccountingProcessResult(
                        processing_status=p_status,
                        tier=tier,
                        confidence_level=confidence,
                        session_id=existing_by_uid.id,
                        subscription_id=sub.id if sub else None,
                    )
                resolved_unique_id = acct_unique_id
            else:
                # Fallback when Acct-Unique-Session-Id is missing: inspect latest matching session.
                latest_sess = session.scalar(
                    select(NetworkSession)
                    .where(
                        NetworkSession.tenant_id == tenant_id,
                        NetworkSession.router_id == router_id,
                        NetworkSession.acct_session_id == acct_session_id,
                        NetworkSession.username == username,
                    )
                    .order_by(NetworkSession.started_at.desc())
                )
                if latest_sess is not None:
                    if latest_sess.status == "ACTIVE":
                        incoming_ts = (
                            datetime.fromtimestamp(event_timestamp, tz=UTC)
                            if event_timestamp is not None
                            else received_at
                        )
                        if (
                            latest_sess.started_at is not None
                            and abs((incoming_ts - latest_sess.started_at).total_seconds()) <= 300
                            and (
                                calling_station_id is None
                                or latest_sess.mac_address == calling_station_id
                            )
                        ):
                            _add_receipt("DUPLICATE_DROPPED")
                            session.flush()
                            return AccountingProcessResult(
                                processing_status="DUPLICATE_DROPPED",
                                tier=tier,
                                confidence_level=confidence,
                                session_id=latest_sess.id,
                                subscription_id=sub.id if sub else None,
                            )
                        session.add(
                            AccountingAnomaly(
                                tenant_id=tenant_id,
                                router_id=router_id,
                                subscription_id=sub.id if sub else None,
                                network_session_id=latest_sess.id,
                                anomaly_type="AMBIGUOUS_START_ON_OPEN_SESSION",
                                details_json={
                                    "acct_session_id": acct_session_id,
                                    "username": username,
                                    "event_timestamp": event_timestamp,
                                },
                            )
                        )
                        _add_receipt("QUARANTINED_AMBIGUOUS")
                        session.flush()
                        return AccountingProcessResult(
                            processing_status="QUARANTINED_AMBIGUOUS",
                            tier=tier,
                            confidence_level=confidence,
                            session_id=latest_sess.id,
                            subscription_id=sub.id if sub else None,
                            anomaly_type="AMBIGUOUS_START_ON_OPEN_SESSION",
                        )

                    # Existing session is CLOSED: distinguish delayed Start vs new reused session!
                    if event_timestamp is None:
                        session.add(
                            AccountingAnomaly(
                                tenant_id=tenant_id,
                                router_id=router_id,
                                subscription_id=sub.id if sub else None,
                                network_session_id=latest_sess.id,
                                anomaly_type="AMBIGUOUS_START_AFTER_STOP",
                                details_json={
                                    "acct_session_id": acct_session_id,
                                    "username": username,
                                    "closed_session_id": str(latest_sess.id),
                                },
                            )
                        )
                        _add_receipt("QUARANTINED_AMBIGUOUS")
                        session.flush()
                        return AccountingProcessResult(
                            processing_status="QUARANTINED_AMBIGUOUS",
                            tier=tier,
                            confidence_level=confidence,
                            session_id=latest_sess.id,
                            subscription_id=sub.id if sub else None,
                            anomaly_type="AMBIGUOUS_START_AFTER_STOP",
                        )

                    incoming_start_dt = datetime.fromtimestamp(event_timestamp, tz=UTC)
                    closed_end = latest_sess.stopped_at or latest_sess.updated_at
                    if closed_end is not None and incoming_start_dt <= closed_end:
                        _add_receipt("STALE_START_BEFORE_STOP")
                        session.flush()
                        return AccountingProcessResult(
                            processing_status="STALE_START_BEFORE_STOP",
                            tier=tier,
                            confidence_level=confidence,
                            session_id=latest_sess.id,
                            subscription_id=sub.id if sub else None,
                        )

                # Legitimate new session reusing Acct-Session-Id -> distinct server-generated ID!
                resolved_unique_id = f"gen_{uuid4().hex[:28]}"

            start_dt = (
                datetime.fromtimestamp(event_timestamp, tz=UTC)
                if event_timestamp is not None
                else received_at - timedelta(seconds=acct_delay_time or 0)
            )
            new_sess = NetworkSession(
                tenant_id=tenant_id,
                router_id=router_id,
                network_account_id=account.id if account else None,
                acct_unique_id=resolved_unique_id,
                acct_session_id=acct_session_id,
                username=username,
                nas_ip_address=nas_ip_address.strip(),
                framed_ip_address=framed_ip_address,
                mac_address=calling_station_id,
                status="ACTIVE",
                started_at=start_dt,
                last_interim_at=received_at,
                input_octets=in_64,
                output_octets=out_64,
                session_duration_seconds=acct_session_time or 0,
            )
            session.add(new_sess)
            session.flush()

            if sub is not None:
                # Activate FIRST_AUTHENTICATION subscription on its first legitimate Start!
                if sub.status == "READY_FOR_FIRST_USE":
                    snap = session.scalar(
                        select(PackageSnapshot).where(PackageSnapshot.id == sub.package_snapshot_id)
                    )
                    sub.status = "ACTIVE"
                    sub.starts_at = start_dt
                    if snap and snap.validity_minutes:
                        sub.expires_at = start_dt + timedelta(minutes=snap.validity_minutes)
                    session.add(
                        AuditLog(
                            tenant_id=tenant_id,
                            actor_user_id=None,
                            action="subscription.activated_on_first_auth",
                            resource_type="subscription",
                            resource_id=str(sub.id),
                            metadata_json={
                                "network_session_id": str(new_sess.id),
                                "starts_at": start_dt.isoformat(),
                            },
                        )
                    )

                session.add(
                    SubscriptionUsageWatermark(
                        tenant_id=tenant_id,
                        subscription_id=sub.id,
                        network_session_id=new_sess.id,
                        session_started_at=start_dt,
                        last_event_timestamp=event_timestamp,
                        last_acct_session_time=acct_session_time or 0,
                        last_raw_in_bytes=in_64,
                        last_raw_out_bytes=out_64,
                        cumulative_in_bytes=in_64,
                        cumulative_out_bytes=out_64,
                        is_closed=False,
                    )
                )
                if in_64 + out_64 > 0:
                    sub.data_used_bytes += in_64 + out_64

            _add_receipt("APPLIED")
            session.flush()
            return AccountingProcessResult(
                processing_status="APPLIED",
                tier=tier,
                confidence_level=confidence,
                session_id=new_sess.id,
                subscription_id=sub.id if sub else None,
                delta_bytes_applied=in_64 + out_64,
            )

        # Step 4: Resolve session for Interim-Update / Stop.
        net_sess: NetworkSession | None = None
        if acct_unique_id:
            net_sess = session.scalar(
                select(NetworkSession)
                .where(
                    NetworkSession.tenant_id == tenant_id,
                    NetworkSession.router_id == router_id,
                    NetworkSession.acct_unique_id == acct_unique_id,
                )
                .with_for_update()
            )
        else:
            candidates = list(
                session.scalars(
                    select(NetworkSession)
                    .where(
                        NetworkSession.tenant_id == tenant_id,
                        NetworkSession.router_id == router_id,
                        NetworkSession.acct_session_id == acct_session_id,
                        NetworkSession.username == username,
                    )
                    .order_by(NetworkSession.started_at.desc())
                    .with_for_update()
                ).all()
            )
            open_candidates = [c for c in candidates if c.status == "ACTIVE"]
            if len(open_candidates) == 1:
                net_sess = open_candidates[0]
            elif len(open_candidates) == 0 and len(candidates) >= 1:
                net_sess = candidates[0]  # Latest closed session (for late-after-stop check)
            else:
                net_sess = None

        if net_sess is None:
            session.add(
                AccountingAnomaly(
                    tenant_id=tenant_id,
                    router_id=router_id,
                    subscription_id=sub.id if sub else None,
                    anomaly_type="UNRESOLVABLE_SESSION_IDENTITY",
                    details_json={
                        "acct_status_type": acct_status_type,
                        "acct_session_id": acct_session_id,
                        "username": username,
                    },
                )
            )
            _add_receipt("QUARANTINED_AMBIGUOUS")
            session.flush()
            return AccountingProcessResult(
                processing_status="QUARANTINED_AMBIGUOUS",
                tier=tier,
                confidence_level=confidence,
                anomaly_type="UNRESOLVABLE_SESSION_IDENTITY",
            )

        wm = (
            session.scalar(
                select(SubscriptionUsageWatermark)
                .where(
                    SubscriptionUsageWatermark.tenant_id == tenant_id,
                    SubscriptionUsageWatermark.network_session_id == net_sess.id,
                )
                .with_for_update()
            )
            if sub is not None
            else None
        )

        # Delayed Interim-Update after Stop -> STALE_AFTER_STOP (0 bytes added)
        if acct_status_type == "Interim-Update" and (
            net_sess.status == "CLOSED" or (wm is not None and wm.is_closed)
        ):
            _add_receipt("STALE_AFTER_STOP")
            session.flush()
            return AccountingProcessResult(
                processing_status="STALE_AFTER_STOP",
                tier=tier,
                confidence_level=confidence,
                session_id=net_sess.id,
                subscription_id=sub.id if sub else None,
            )

        # Stale out-of-order check
        if wm is not None:
            if (
                event_timestamp is not None
                and wm.last_event_timestamp is not None
                and event_timestamp < wm.last_event_timestamp
                and in_64 <= wm.last_raw_in_bytes
                and out_64 <= wm.last_raw_out_bytes
            ) or (
                acct_session_time is not None
                and acct_session_time < wm.last_acct_session_time
                and in_64 <= wm.last_raw_in_bytes
                and out_64 <= wm.last_raw_out_bytes
            ):
                _add_receipt("STALE_OUT_OF_ORDER")
                session.flush()
                return AccountingProcessResult(
                    processing_status="STALE_OUT_OF_ORDER",
                    tier=tier,
                    confidence_level=confidence,
                    session_id=net_sess.id,
                    subscription_id=sub.id if sub else None,
                )

            # Tier 3 cross-boundary zero-delta replay detection (never double-counts!)
            if (
                tier == "T3"
                and acct_status_type == "Interim-Update"
                and in_64 == wm.last_raw_in_bytes
                and out_64 == wm.last_raw_out_bytes
            ):
                session.add(
                    AccountingAnomaly(
                        tenant_id=tenant_id,
                        router_id=router_id,
                        subscription_id=sub.id if sub else None,
                        network_session_id=net_sess.id,
                        anomaly_type="TIER3_CROSS_BOUNDARY_ZERO_DELTA_REPLAY",
                        details_json={
                            "acct_session_id": acct_session_id,
                            "in_64": in_64,
                            "out_64": out_64,
                        },
                    )
                )
                _add_receipt("ZERO_DELTA_REPLAY")
                session.flush()
                return AccountingProcessResult(
                    processing_status="ZERO_DELTA_REPLAY",
                    tier=tier,
                    confidence_level=confidence,
                    session_id=net_sess.id,
                    subscription_id=sub.id if sub else None,
                    delta_bytes_applied=0,
                    anomaly_type="TIER3_CROSS_BOUNDARY_ZERO_DELTA_REPLAY",
                )

            # Counter regression / missing gigawords check (never blindly classify as reboot!)
            in_regressed = in_64 < wm.last_raw_in_bytes
            out_regressed = out_64 < wm.last_raw_out_bytes
            if in_regressed or out_regressed:
                suspected_missing_gw = (
                    in_regressed and wm.last_raw_in_bytes >= TWO_POW_32 and input_gigawords == 0
                ) or (
                    out_regressed and wm.last_raw_out_bytes >= TWO_POW_32 and output_gigawords == 0
                )
                anomaly_kind = (
                    "GIGAWORDS_MISSING_SUSPECTED"
                    if suspected_missing_gw
                    else "AMBIGUOUS_COUNTER_REGRESSION"
                )
                session.add(
                    AccountingAnomaly(
                        tenant_id=tenant_id,
                        router_id=router_id,
                        subscription_id=sub.id if sub else None,
                        network_session_id=net_sess.id,
                        anomaly_type=anomaly_kind,
                        details_json={
                            "previous_in": wm.last_raw_in_bytes,
                            "observed_in": in_64,
                            "previous_out": wm.last_raw_out_bytes,
                            "observed_out": out_64,
                            "acct_session_time": acct_session_time,
                        },
                    )
                )
                _add_receipt("QUARANTINED_AMBIGUOUS")
                session.flush()
                return AccountingProcessResult(
                    processing_status="QUARANTINED_AMBIGUOUS",
                    tier=tier,
                    confidence_level=confidence,
                    session_id=net_sess.id,
                    subscription_id=sub.id if sub else None,
                    delta_bytes_applied=0,
                    anomaly_type=anomaly_kind,
                )

            delta_in = max(0, in_64 - wm.last_raw_in_bytes)
            delta_out = max(0, out_64 - wm.last_raw_out_bytes)
            delta_total = delta_in + delta_out

            wm.last_raw_in_bytes = in_64
            wm.last_raw_out_bytes = out_64
            wm.cumulative_in_bytes += delta_in
            wm.cumulative_out_bytes += delta_out
            if event_timestamp is not None:
                wm.last_event_timestamp = max(wm.last_event_timestamp or 0, event_timestamp)
            if acct_session_time is not None:
                wm.last_acct_session_time = max(wm.last_acct_session_time, acct_session_time)

            if acct_status_type == "Stop":
                stop_dt = (
                    datetime.fromtimestamp(event_timestamp, tz=UTC)
                    if event_timestamp is not None
                    else received_at
                )
                wm.is_closed = True
                wm.session_ended_at = stop_dt
                net_sess.status = "CLOSED"
                net_sess.stopped_at = stop_dt

            net_sess.last_interim_at = received_at
            net_sess.input_octets = max(net_sess.input_octets, in_64)
            net_sess.output_octets = max(net_sess.output_octets, out_64)
            if acct_session_time is not None:
                net_sess.session_duration_seconds = max(
                    net_sess.session_duration_seconds, acct_session_time
                )

            if sub is not None and delta_total > 0:
                sub.data_used_bytes += delta_total
                if (
                    sub.data_allowance_bytes is not None
                    and sub.data_used_bytes >= sub.data_allowance_bytes
                    and sub.status == "ACTIVE"
                ):
                    sub.status = "EXPIRED"
                    sub.expired_at = received_at
                    sub.status_reason = "Data allowance exhausted."
                    revoke_radius_for_account_in_tx(
                        session,
                        tenant_id=tenant_id,
                        network_account_id=sub.network_account_id,
                    )
                    disc_jobs = enqueue_disconnect_jobs_for_subscription_in_tx(
                        session,
                        tenant_id=tenant_id,
                        subscription=sub,
                        reason_key="quota_exhausted",
                    )
                    disc_job_ids = [j.id for j in disc_jobs]

            _add_receipt("APPLIED")
            session.flush()
            result = AccountingProcessResult(
                processing_status="APPLIED",
                tier=tier,
                confidence_level=confidence,
                session_id=net_sess.id,
                subscription_id=sub.id if sub else None,
                delta_bytes_applied=delta_total,
            )
        else:
            if acct_status_type == "Stop":
                net_sess.status = "CLOSED"
                net_sess.stopped_at = received_at
            _add_receipt("APPLIED")
            session.flush()
            result = AccountingProcessResult(
                processing_status="APPLIED",
                tier=tier,
                confidence_level=confidence,
                session_id=net_sess.id,
                subscription_id=sub.id if sub else None,
                delta_bytes_applied=0,
            )

    for jid in disc_job_ids:
        execute_provisioning_job(
            session_factory,
            settings=settings,
            coa_adapter=coa_adapter,
            tenant_ctx=worker_ctx,
            job_id=jid,
        )

    return result
