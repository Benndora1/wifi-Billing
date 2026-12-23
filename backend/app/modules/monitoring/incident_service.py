"""Milestone 11.7.3: Incident detection, stable deduplication, correlation & lifecycle service.

Strict architectural boundaries:
- Consumes existing M11.2–M11.6 signals read-only; NEVER triggers M11.6 recovery execution.
- Tenant detection runs strictly inside `tenant_scoped_transaction`.
- Platform detection runs strictly inside `platform_worker_transaction` (zero tenant access).
- Serializes per-dedup_key creation/recurrence via transaction-scoped PostgreSQL advisory locks
  (`pg_advisory_xact_lock`) with savepoint conflict fallback so concurrent sweeps never crash.
- Auto-resolves LOW/MEDIUM infrastructure incidents ONLY after 2 distinct positive healthy
  observations separated by at least `min_clear_interval_seconds`, never on missing/truncated
  probes, maintenance routers, or incidents that previously reached HIGH/CRITICAL severity.
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.tenant_context import (
    VerifiedPlatformWorkerContext,
    VerifiedTenantContext,
    platform_worker_transaction,
    tenant_scoped_transaction,
)
from app.modules.identity.models import TenantMembership
from app.modules.identity.service import AuthError
from app.modules.monitoring.alerting_service import (
    ALERTABLE_EVENT_TYPES,
    VALID_SUBSYSTEMS,
    enqueue_notifications_for_incident_event_in_tx,
)
from app.modules.monitoring.health_service import ComponentHealth
from app.modules.monitoring.models import (
    IncidentEvent,
    OperationalIncident,
    ReconciliationFinding,
    RecoveryOperation,
    WorkerHeartbeat,
)
from app.modules.monitoring.recovery_service import _is_tenant_circuit_open
from app.modules.monitoring.worker_service import evaluate_worker_health
from app.modules.network.models import Router, RouterHealthMetric
from app.modules.payments.models import OutboxEvent
from app.modules.radius.models import RadiusNas
from app.modules.subscriptions.models import ProvisioningJob
from app.modules.tenants.models import Tenant

ACTIVE_INCIDENT_STATUSES: tuple[str, ...] = (
    "OPEN",
    "ACKNOWLEDGED",
    "INVESTIGATING",
    "SUPPRESSED",
)
# Explicit central incident lifecycle transition table (R1: includes SUPPRESSED -> OPEN
# for both manual unsuppression and automatic suppression-window expiry).
ALLOWED_LIFECYCLE_TRANSITIONS: dict[str, frozenset[str]] = {
    "OPEN": frozenset({"ACKNOWLEDGED", "INVESTIGATING", "SUPPRESSED", "RESOLVED"}),
    "ACKNOWLEDGED": frozenset({"INVESTIGATING", "SUPPRESSED", "RESOLVED"}),
    "INVESTIGATING": frozenset({"SUPPRESSED", "RESOLVED"}),
    "SUPPRESSED": frozenset({"OPEN", "RESOLVED"}),
    "RESOLVED": frozenset({"OPEN", "CLOSED"}),
    "CLOSED": frozenset(),
}
AUTO_RESOLVABLE_SUBSYSTEMS: frozenset[str] = frozenset(
    {"HEALTH", "WORKER", "QUEUE", "NETWORK", "RADIUS"}
)
AUTO_RESOLVABLE_SEVERITIES: frozenset[str] = frozenset({"LOW", "MEDIUM"})
_HIGH_SEVERITIES: tuple[str, str] = ("HIGH", "CRITICAL")
_SEVERITY_RANK: dict[str, int] = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
_ACK_SLA_MINUTES: dict[str, int] = {"CRITICAL": 15, "HIGH": 30, "MEDIUM": 120, "LOW": 480}
_RESOLVE_SLA_HOURS: dict[str, int] = {"CRITICAL": 4, "HIGH": 8, "MEDIUM": 24, "LOW": 72}
_NEXT_ESCALATED_SEVERITY: dict[str, str] = {
    "LOW": "MEDIUM",
    "MEDIUM": "HIGH",
    "HIGH": "CRITICAL",
    "CRITICAL": "CRITICAL",
}

# Default minimum elapsed seconds between two distinct healthy observations for hysteresis
DEFAULT_MIN_CLEAR_INTERVAL_SECONDS: int = 30


class IncidentError(RuntimeError):
    """Base error for incident management."""


class IncidentTransitionError(IncidentError):
    """Raised on invalid lifecycle transition, missing reason, or invalid assignment."""


@dataclass(frozen=True, slots=True)
class SignalDraft:
    scope: str
    tenant_id: UUID | None
    dedup_key: str
    source_subsystem: str
    category: str
    resource_type: str
    resource_id: str
    severity: str
    title: str
    summary: str
    evidence_json: dict[str, Any]


def _db_clock_now(session: Session) -> datetime:
    db_now = session.execute(text("SELECT clock_timestamp()")).scalar_one()
    assert isinstance(db_now, datetime)
    return db_now


def _compute_sla_deadlines(severity: str, now: datetime) -> tuple[datetime, datetime]:
    ack_due = now + timedelta(minutes=_ACK_SLA_MINUTES.get(severity, 120))
    resolve_due = now + timedelta(hours=_RESOLVE_SLA_HOURS.get(severity, 24))
    return ack_due, resolve_due


def _acquire_dedup_advisory_lock(
    session: Session,
    *,
    scope: str,
    owner_key: UUID,
    dedup_key: str,
) -> None:
    """Serialize concurrent creation/reopen for one (scope, owner_key, dedup_key) inside the TX."""
    digest = hashlib.blake2b(
        f"wiflow:incident:{scope}:{owner_key}:{dedup_key}".encode(),
        digest_size=8,
    ).digest()
    lock_key = int.from_bytes(digest, byteorder="big", signed=True)
    session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": lock_key})


def _is_active_dedup_unique_violation(exc: IntegrityError) -> bool:
    """Return True strictly for PostgreSQL 23505 on uq_incidents_active_dedup."""
    orig = exc.orig
    if orig is None:
        return False
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate != "23505":
        return False
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None) if diag is not None else None
    return constraint_name == "uq_incidents_active_dedup"


def _resolve_actor(
    tenant_ctx: VerifiedTenantContext | None,
    *,
    actor_type: str | None = None,
    actor_user_id: UUID | None = None,
) -> tuple[str, UUID | None]:
    if actor_type is not None:
        uid = actor_user_id
        if uid is None and tenant_ctx is not None and tenant_ctx.user_id.int != 0:
            uid = tenant_ctx.user_id
        return actor_type, (None if actor_type == "SYSTEM_WORKER" else uid)
    if tenant_ctx is None or tenant_ctx.user_id.int == 0:
        return "SYSTEM_WORKER", None
    return "TENANT_USER", tenant_ctx.user_id


def _append_incident_event(
    session: Session,
    *,
    incident: OperationalIncident,
    event_type: str,
    actor_type: str,
    actor_user_id: UUID | None,
    status_before: str | None,
    status_after: str | None,
    reason: str | None = None,
    details_json: dict[str, Any] | None = None,
    request_id: str | None = None,
    settings: Settings | None = None,
) -> IncidentEvent:
    evt = IncidentEvent(
        scope=incident.scope,
        tenant_id=incident.tenant_id,
        incident_id=incident.id,
        event_type=event_type,
        status_before=status_before,
        status_after=status_after,
        actor_type=actor_type,
        actor_user_id=None if actor_type == "SYSTEM_WORKER" else actor_user_id,
        reason=reason[:500] if reason else None,
        details_json=details_json or {},
        request_id=request_id,
        created_at=_db_clock_now(session),
    )
    session.add(evt)
    if settings is not None and event_type in ALERTABLE_EVENT_TYPES:
        session.flush()
        enqueue_notifications_for_incident_event_in_tx(
            session,
            incident=incident,
            event=evt,
            settings=settings,
        )
    return evt


def _update_active_incident_in_tx(
    session: Session,
    *,
    active: OperationalIncident,
    draft: SignalDraft,
    db_now: datetime,
    actor_type: str,
    actor_user_id: UUID | None,
    request_id: str | None,
    settings: Settings | None = None,
) -> tuple[OperationalIncident, str]:
    prior_status = active.status
    prior_severity = active.severity
    active.last_seen_at = db_now
    active.occurrence_count += 1
    # Reset healthy hysteresis counter immediately on recurrence.
    active.clear_observation_count = 0
    active.last_clear_observed_at = None
    active.title = draft.title[:240]
    active.summary = draft.summary[:1000]
    active.evidence_json = draft.evidence_json

    unsuppressed = False
    if (
        active.status == "SUPPRESSED"
        and active.suppressed_until is not None
        and active.suppressed_until <= db_now
    ):
        _unsuppress_incident_in_tx(
            session,
            incident=active,
            db_now=db_now,
            actor_type=actor_type,
            actor_user_id=actor_user_id,
            reason="Suppression window expired while signal remained active.",
            settings=settings,
            request_id=request_id,
            extra_details_json={"occurrence_count": active.occurrence_count},
        )
        # Advance prior_status so any subsequent event in this sweep reflects OPEN accurately.
        prior_status = "OPEN"
        unsuppressed = True

    if prior_severity != draft.severity:
        active.severity = draft.severity
        if _SEVERITY_RANK.get(draft.severity, 0) > _SEVERITY_RANK.get(prior_severity, 0):
            ack_due, res_due = _compute_sla_deadlines(draft.severity, db_now)
            if active.acknowledged_at is None:
                active.ack_sla_due_at = ack_due
            active.resolve_sla_due_at = res_due
        _append_incident_event(
            session,
            incident=active,
            event_type="SEVERITY_CHANGED",
            actor_type=actor_type,
            actor_user_id=actor_user_id,
            status_before=prior_status,
            status_after=active.status,
            details_json={
                "severity_before": prior_severity,
                "severity_after": draft.severity,
                "occurrence_count": active.occurrence_count,
            },
            request_id=request_id,
            settings=settings,
        )
        session.flush()
        return active, "SEVERITY_CHANGED"

    if unsuppressed:
        session.flush()
        return active, "REOPENED"

    _append_incident_event(
        session,
        incident=active,
        event_type="REOCCURRED",
        actor_type=actor_type,
        actor_user_id=actor_user_id,
        status_before=prior_status,
        status_after=active.status,
        details_json={"occurrence_count": active.occurrence_count},
        request_id=request_id,
    )
    session.flush()
    return active, "UPDATED"


def upsert_incident_from_signal_in_tx(
    session: Session,
    *,
    draft: SignalDraft,
    actor_type: str = "SYSTEM_WORKER",
    actor_user_id: UUID | None = None,
    request_id: str | None = None,
    settings: Settings | None = None,
) -> tuple[OperationalIncident, str]:
    """Correlate one operational signal into a deduplicated incident inside the active TX.

    Serializes per `(scope, owner_scope_key, dedup_key)` via `pg_advisory_xact_lock` and wraps
    creation in a savepoint so concurrent sweeps never crash on `uq_incidents_active_dedup`.
    Returns `(incident, action)` where `action` is one of:
    `'CREATED'`, `'UPDATED'`, `'SEVERITY_CHANGED'`, `'REOPENED'`.
    """
    owner_key = draft.tenant_id or UUID(int=0)
    _acquire_dedup_advisory_lock(
        session,
        scope=draft.scope,
        owner_key=owner_key,
        dedup_key=draft.dedup_key,
    )
    db_now = _db_clock_now(session)

    active = session.scalar(
        select(OperationalIncident)
        .where(
            OperationalIncident.scope == draft.scope,
            OperationalIncident.owner_scope_key == owner_key,
            OperationalIncident.dedup_key == draft.dedup_key,
            OperationalIncident.status.in_(ACTIVE_INCIDENT_STATUSES),
        )
        .with_for_update()
    )
    if active is not None:
        return _update_active_incident_in_tx(
            session,
            active=active,
            draft=draft,
            db_now=db_now,
            actor_type=actor_type,
            actor_user_id=actor_user_id,
            request_id=request_id,
            settings=settings,
        )

    # Check latest historical incident for this dedup_key (RESOLVED -> reopen; CLOSED -> new child).
    latest_prior = session.scalar(
        select(OperationalIncident)
        .where(
            OperationalIncident.scope == draft.scope,
            OperationalIncident.owner_scope_key == owner_key,
            OperationalIncident.dedup_key == draft.dedup_key,
            OperationalIncident.status.in_(("RESOLVED", "CLOSED")),
        )
        .order_by(OperationalIncident.updated_at.desc(), OperationalIncident.id.desc())
        .limit(1)
        .with_for_update()
    )
    if latest_prior is not None and latest_prior.status == "RESOLVED":
        ack_due, res_due = _compute_sla_deadlines(draft.severity, db_now)
        latest_prior.status = "OPEN"
        latest_prior.severity = draft.severity
        latest_prior.title = draft.title[:240]
        latest_prior.summary = draft.summary[:1000]
        latest_prior.evidence_json = draft.evidence_json
        latest_prior.last_seen_at = db_now
        latest_prior.occurrence_count += 1
        latest_prior.clear_observation_count = 0
        latest_prior.last_clear_observed_at = None
        latest_prior.escalation_level = 0
        latest_prior.resolved_at = None
        latest_prior.resolved_by_user_id = None
        latest_prior.resolution_notes = None
        latest_prior.acknowledged_at = None
        latest_prior.acknowledged_by_user_id = None
        latest_prior.ack_sla_due_at = ack_due
        latest_prior.resolve_sla_due_at = res_due
        _append_incident_event(
            session,
            incident=latest_prior,
            event_type="REOPENED",
            actor_type=actor_type,
            actor_user_id=actor_user_id,
            status_before="RESOLVED",
            status_after="OPEN",
            reason="Operational signal recurred after resolution.",
            details_json={
                "occurrence_count": latest_prior.occurrence_count,
                "severity": draft.severity,
            },
            request_id=request_id,
            settings=settings,
        )
        session.flush()
        return latest_prior, "REOPENED"

    # No active or RESOLVED incident -> open a brand-new incident (linking CLOSED parent if any).
    # Use a savepoint as defense-in-depth if an external writer raced on uq_incidents_active_dedup.
    ack_due, res_due = _compute_sla_deadlines(draft.severity, db_now)
    inc = OperationalIncident(
        scope=draft.scope,
        tenant_id=draft.tenant_id,
        dedup_key=draft.dedup_key,
        source_subsystem=draft.source_subsystem,
        category=draft.category,
        resource_type=draft.resource_type,
        resource_id=draft.resource_id,
        severity=draft.severity,
        status="OPEN",
        title=draft.title[:240],
        summary=draft.summary[:1000],
        evidence_json=draft.evidence_json,
        occurrence_count=1,
        first_detected_at=db_now,
        last_seen_at=db_now,
        clear_observation_count=0,
        last_clear_observed_at=None,
        ack_sla_due_at=ack_due,
        resolve_sla_due_at=res_due,
        parent_incident_id=latest_prior.id if latest_prior is not None else None,
    )
    try:
        with session.begin_nested():
            session.add(inc)
            session.flush()
            _append_incident_event(
                session,
                incident=inc,
                event_type="DETECTED",
                actor_type=actor_type,
                actor_user_id=actor_user_id,
                status_before=None,
                status_after="OPEN",
                details_json={
                    "severity": draft.severity,
                    "source_subsystem": draft.source_subsystem,
                },
                request_id=request_id,
                settings=settings,
            )
            session.flush()
        return inc, "CREATED"
    except IntegrityError as exc:
        if not _is_active_dedup_unique_violation(exc):
            raise
        winner = session.scalar(
            select(OperationalIncident)
            .where(
                OperationalIncident.scope == draft.scope,
                OperationalIncident.owner_scope_key == owner_key,
                OperationalIncident.dedup_key == draft.dedup_key,
                OperationalIncident.status.in_(ACTIVE_INCIDENT_STATUSES),
            )
            .with_for_update()
        )
        if winner is None:
            raise
        return _update_active_incident_in_tx(
            session,
            active=winner,
            draft=draft,
            db_now=_db_clock_now(session),
            actor_type=actor_type,
            actor_user_id=actor_user_id,
            request_id=request_id,
            settings=settings,
        )


def _incident_ever_reached_high_severity(
    session: Session, *, incident: OperationalIncident
) -> bool:
    """Return True if the incident currently has or previously recorded HIGH/CRITICAL severity."""
    if incident.severity in _HIGH_SEVERITIES:
        return True
    prior_high = session.scalar(
        select(IncidentEvent.id)
        .where(
            IncidentEvent.scope == incident.scope,
            IncidentEvent.owner_scope_key == incident.owner_scope_key,
            IncidentEvent.incident_id == incident.id,
            or_(
                IncidentEvent.details_json["severity"].astext.in_(_HIGH_SEVERITIES),
                IncidentEvent.details_json["severity_before"].astext.in_(_HIGH_SEVERITIES),
                IncidentEvent.details_json["severity_after"].astext.in_(_HIGH_SEVERITIES),
            ),
        )
        .limit(1)
    )
    return prior_high is not None


def _process_healthy_observations_in_tx(
    session: Session,
    *,
    scope: str,
    owner_key: UUID,
    positive_healthy_keys: set[str],
    complete_absence_subsystems: set[str],
    active_signal_keys: set[str],
    min_clear_interval_seconds: int = DEFAULT_MIN_CLEAR_INTERVAL_SECONDS,
    request_id: str | None = None,
    settings: Settings | None = None,
) -> int:
    """Increment durable clear_observation_count and auto-resolve eligible LOW/MEDIUM incidents.

    Strictly enforces:
    - Positive healthy evidence per dedup_key for probe/router/worker subsystems.
    - Complete (non-truncated) query evidence for set-based subsystems (e.g. QUEUE).
    - Minimum elapsed interval since `last_clear_observed_at` so concurrent or back-to-back
      sweeps cannot double-increment hysteresis within the same observation window.
    - Never auto-resolves incidents that are HIGH/CRITICAL or ever reached HIGH/CRITICAL severity,
      nor any RECONCILIATION/RECOVERY incidents.
    """
    if not positive_healthy_keys and not complete_absence_subsystems:
        return 0

    db_now = _db_clock_now(session)
    eff_min_interval = max(0, min_clear_interval_seconds)
    auto_resolved = 0

    candidates_filter = []
    if positive_healthy_keys:
        candidates_filter.append(OperationalIncident.dedup_key.in_(positive_healthy_keys))
    if complete_absence_subsystems:
        candidates_filter.append(
            OperationalIncident.source_subsystem.in_(complete_absence_subsystems)
        )

    open_incidents = session.scalars(
        select(OperationalIncident)
        .where(
            OperationalIncident.scope == scope,
            OperationalIncident.owner_scope_key == owner_key,
            OperationalIncident.status.in_(ACTIVE_INCIDENT_STATUSES),
            or_(*candidates_filter),
        )
        .order_by(OperationalIncident.id.asc())
        .with_for_update()
    ).all()

    for inc in open_incidents:
        if inc.dedup_key in active_signal_keys:
            continue
        is_positively_healthy = (
            inc.dedup_key in positive_healthy_keys
            or inc.source_subsystem in complete_absence_subsystems
        )
        if not is_positively_healthy:
            continue

        # Enforce minimum distinct observation interval so rapid/concurrent sweeps cannot
        # satisfy the 2-observation hysteresis threshold within a single window.
        if inc.last_clear_observed_at is not None and eff_min_interval > 0:
            elapsed = (db_now - inc.last_clear_observed_at).total_seconds()
            if elapsed < eff_min_interval:
                continue

        inc.clear_observation_count += 1
        inc.last_clear_observed_at = db_now

        if (
            inc.source_subsystem in AUTO_RESOLVABLE_SUBSYSTEMS
            and inc.severity in AUTO_RESOLVABLE_SEVERITIES
            and inc.clear_observation_count >= 2
            and not _incident_ever_reached_high_severity(session, incident=inc)
        ):
            prior = inc.status
            inc.status = "RESOLVED"
            inc.resolved_at = db_now
            inc.resolution_notes = "Auto-resolved after 2 consecutive healthy observations."
            _append_incident_event(
                session,
                incident=inc,
                event_type="RESOLVED",
                actor_type="SYSTEM_WORKER",
                actor_user_id=None,
                status_before=prior,
                status_after="RESOLVED",
                reason=inc.resolution_notes,
                details_json={"clear_observation_count": inc.clear_observation_count},
                request_id=request_id,
                settings=settings,
            )
            auto_resolved += 1

    session.flush()
    return auto_resolved


def detect_tenant_incidents(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    tenant_ctx: VerifiedTenantContext,
    max_items: int = 100,
    min_clear_interval_seconds: int = DEFAULT_MIN_CLEAR_INTERVAL_SECONDS,
    actor_type: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Detect and correlate tenant-scoped operational incidents from existing M11.3–M11.6 signals.

    Strictly read-only against source tables; NEVER invokes M11.6 recovery execution.
    """
    eff_limit = max(1, min(max_items, 200))
    eff_actor_type, eff_actor_uid = _resolve_actor(tenant_ctx, actor_type=actor_type)
    counts = {
        "created": 0,
        "updated": 0,
        "severity_changed": 0,
        "reopened": 0,
        "auto_resolved": 0,
    }

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        tenant = session.scalar(select(Tenant).where(Tenant.id == tenant_ctx.tenant_id))
        if tenant is None or tenant.status != "ACTIVE":
            return {"tenant_id": tenant_ctx.tenant_id, **counts}

        db_now = _db_clock_now(session)
        drafts: list[SignalDraft] = []
        positive_healthy_keys: set[str] = set()
        complete_absence_subsystems: set[str] = set()

        # 1. NETWORK: Router connectivity & resource pressure (skip MAINTENANCE, require hysteresis)
        router_rows = list(
            session.scalars(
                select(Router)
                .where(
                    Router.tenant_id == tenant_ctx.tenant_id,
                    Router.status != "MAINTENANCE",
                )
                .order_by(Router.id.asc())
                .limit(eff_limit + 1)
            ).all()
        )
        routers = router_rows[:eff_limit]
        router_ids = [r.id for r in routers]

        nas_by_router: dict[UUID, RadiusNas] = {}
        if router_ids:
            nas_by_router = {
                nas.router_id: nas
                for nas in session.scalars(
                    select(RadiusNas).where(
                        RadiusNas.tenant_id == tenant_ctx.tenant_id,
                        RadiusNas.router_id.in_(router_ids),
                    )
                ).all()
                if nas.router_id is not None
            }

        metric_fresh_cutoff = db_now - timedelta(seconds=settings.router_health_stale_seconds)

        for router in routers:
            recent_metrics = list(
                session.scalars(
                    select(RouterHealthMetric)
                    .where(
                        RouterHealthMetric.tenant_id == tenant_ctx.tenant_id,
                        RouterHealthMetric.router_id == router.id,
                    )
                    .order_by(RouterHealthMetric.checked_at.desc(), RouterHealthMetric.id.desc())
                    .limit(3)
                ).all()
            )
            latest_is_fresh = bool(
                recent_metrics and recent_metrics[0].checked_at >= metric_fresh_cutoff
            )
            consec_offline = 0
            consec_degraded_or_offline = 0
            for m in recent_metrics:
                if m.checked_at < metric_fresh_cutoff:
                    break
                if m.status == "OFFLINE":
                    consec_offline += 1
                    consec_degraded_or_offline += 1
                elif m.status == "DEGRADED":
                    consec_degraded_or_offline += 1
                else:
                    break

            conn_key = f"router:{router.id}:connectivity"
            if consec_offline >= 2:
                drafts.append(
                    SignalDraft(
                        scope="TENANT",
                        tenant_id=tenant_ctx.tenant_id,
                        dedup_key=conn_key,
                        source_subsystem="NETWORK",
                        category="router_connectivity",
                        resource_type="router",
                        resource_id=str(router.id),
                        severity="HIGH",
                        title=f"Router '{router.name}' is OFFLINE",
                        summary=(
                            f"Router failed {consec_offline} consecutive health checks "
                            f"(last status: {router.status})."
                        ),
                        evidence_json={
                            "router_id": str(router.id),
                            "status": router.status,
                            "consecutive_offline": consec_offline,
                        },
                    )
                )
            elif consec_degraded_or_offline >= 2:
                drafts.append(
                    SignalDraft(
                        scope="TENANT",
                        tenant_id=tenant_ctx.tenant_id,
                        dedup_key=conn_key,
                        source_subsystem="NETWORK",
                        category="router_connectivity",
                        resource_type="router",
                        resource_id=str(router.id),
                        severity="MEDIUM",
                        title=f"Router '{router.name}' is DEGRADED",
                        summary=(
                            f"Router reported degraded health across "
                            f"{consec_degraded_or_offline} consecutive checks."
                        ),
                        evidence_json={
                            "router_id": str(router.id),
                            "status": router.status,
                            "consecutive_degraded": consec_degraded_or_offline,
                        },
                    )
                )
            elif latest_is_fresh and recent_metrics[0].status == "ONLINE":
                # Only a fresh, explicit ONLINE metric counts as a positive healthy observation.
                positive_healthy_keys.add(conn_key)

            # 1b. NETWORK: Router CPU / memory resource pressure (evaluated independently against
            #     accepted M11.5 Settings warning thresholds on existing RouterHealthMetric rows).
            consec_cpu_warn = 0
            for m in recent_metrics:
                if (
                    m.checked_at >= metric_fresh_cutoff
                    and m.cpu_load_pct is not None
                    and m.cpu_load_pct >= settings.router_cpu_warning_pct
                ):
                    consec_cpu_warn += 1
                else:
                    break

            consec_mem_warn = 0
            for m in recent_metrics:
                if (
                    m.checked_at >= metric_fresh_cutoff
                    and m.memory_used_pct is not None
                    and m.memory_used_pct >= settings.router_memory_warning_pct
                ):
                    consec_mem_warn += 1
                else:
                    break

            res_key = f"router:{router.id}:resource_pressure"
            if consec_cpu_warn >= 2 or consec_mem_warn >= 2:
                latest_m = recent_metrics[0]
                breached = []
                if consec_cpu_warn >= 2:
                    breached.append(f"CPU >= {settings.router_cpu_warning_pct}%")
                if consec_mem_warn >= 2:
                    breached.append(f"memory >= {settings.router_memory_warning_pct}%")
                drafts.append(
                    SignalDraft(
                        scope="TENANT",
                        tenant_id=tenant_ctx.tenant_id,
                        dedup_key=res_key,
                        source_subsystem="NETWORK",
                        category="router_resource_pressure",
                        resource_type="router",
                        resource_id=str(router.id),
                        severity="MEDIUM",
                        title=f"Router '{router.name}' under elevated resource pressure",
                        summary=(
                            f"Router exceeded threshold ({', '.join(breached)}) across "
                            f"2+ consecutive fresh health checks."
                        ),
                        evidence_json={
                            "router_id": str(router.id),
                            "cpu_load_pct": latest_m.cpu_load_pct,
                            "memory_used_pct": latest_m.memory_used_pct,
                            "cpu_warning_pct": settings.router_cpu_warning_pct,
                            "memory_warning_pct": settings.router_memory_warning_pct,
                            "consecutive_cpu_warn": consec_cpu_warn,
                            "consecutive_memory_warn": consec_mem_warn,
                        },
                    )
                )
            elif latest_is_fresh:
                # Require complete, fresh CPU and memory telemetry before counting as healthy.
                latest_m = recent_metrics[0]
                if (
                    latest_m.cpu_load_pct is not None
                    and latest_m.memory_used_pct is not None
                    and latest_m.cpu_load_pct < settings.router_cpu_warning_pct
                    and latest_m.memory_used_pct < settings.router_memory_warning_pct
                ):
                    positive_healthy_keys.add(res_key)

            # 2. RADIUS: NAS sync drift (router registered with nas_ip but missing NAS entry)
            nas_key = f"radius:nas_sync:{router.id}"
            if router.nas_ip_address and router.id not in nas_by_router:
                drafts.append(
                    SignalDraft(
                        scope="TENANT",
                        tenant_id=tenant_ctx.tenant_id,
                        dedup_key=nas_key,
                        source_subsystem="RADIUS",
                        category="nas_sync_drift",
                        resource_type="router",
                        resource_id=str(router.id),
                        severity="HIGH",
                        title=f"RADIUS NAS entry missing for router '{router.name}'",
                        summary=(
                            "Router has a NAS IP configured but no synchronized radius.nas row."
                        ),
                        evidence_json={"router_id": str(router.id)},
                    )
                )
            elif router.nas_ip_address and router.id in nas_by_router:
                positive_healthy_keys.add(nas_key)

        # 3. QUEUE: Stuck RUNNING provisioning jobs (OBSERVE_ONLY) & delayed PENDING outbox
        stuck_cutoff = db_now - timedelta(seconds=settings.stuck_job_threshold_seconds)
        stuck_rows = list(
            session.scalars(
                select(ProvisioningJob)
                .where(
                    ProvisioningJob.tenant_id == tenant_ctx.tenant_id,
                    ProvisioningJob.status == "RUNNING",
                    ProvisioningJob.updated_at <= stuck_cutoff,
                )
                .order_by(ProvisioningJob.id.asc())
                .limit(eff_limit + 1)
            ).all()
        )
        stuck_truncated = len(stuck_rows) > eff_limit
        for job in stuck_rows[:eff_limit]:
            drafts.append(
                SignalDraft(
                    scope="TENANT",
                    tenant_id=tenant_ctx.tenant_id,
                    dedup_key=f"queue:provisioning_job:{job.id}:stuck_running",
                    source_subsystem="QUEUE",
                    category="stuck_provisioning_job",
                    resource_type="provisioning_job",
                    resource_id=str(job.id),
                    severity="HIGH",
                    title=f"Stuck RUNNING {job.job_type} provisioning job",
                    summary=(
                        "Provisioning job remained RUNNING past threshold "
                        "(OBSERVE_ONLY; requires operator review)."
                    ),
                    evidence_json={
                        "job_id": str(job.id),
                        "job_type": job.job_type,
                        "attempts": job.attempts,
                    },
                )
            )

        outbox_cutoff = db_now - timedelta(seconds=settings.outbox_delay_threshold_seconds)
        outbox_rows = list(
            session.scalars(
                select(OutboxEvent)
                .where(
                    OutboxEvent.tenant_id == tenant_ctx.tenant_id,
                    OutboxEvent.status == "PENDING",
                    OutboxEvent.created_at <= outbox_cutoff,
                )
                .order_by(OutboxEvent.id.asc())
                .limit(eff_limit + 1)
            ).all()
        )
        outbox_truncated = len(outbox_rows) > eff_limit
        for evt in outbox_rows[:eff_limit]:
            drafts.append(
                SignalDraft(
                    scope="TENANT",
                    tenant_id=tenant_ctx.tenant_id,
                    dedup_key=f"queue:outbox_event:{evt.id}:delayed",
                    source_subsystem="QUEUE",
                    category="outbox_processing_delayed",
                    resource_type="outbox_event",
                    resource_id=str(evt.id),
                    severity="MEDIUM",
                    title=f"Delayed outbox event ({evt.event_type})",
                    summary="Outbox event remained PENDING past configured delay threshold.",
                    evidence_json={"outbox_event_id": str(evt.id), "event_type": evt.event_type},
                )
            )

        # 4. RECONCILIATION: Open HIGH/CRITICAL deterministic or manual-review findings
        recon_findings = session.scalars(
            select(ReconciliationFinding)
            .where(
                ReconciliationFinding.tenant_id == tenant_ctx.tenant_id,
                ReconciliationFinding.resolution_status == "OPEN",
                ReconciliationFinding.severity.in_(("HIGH", "CRITICAL")),
                ReconciliationFinding.classification.in_(
                    ("DETERMINISTIC", "REQUIRES_MANUAL_REVIEW")
                ),
            )
            .order_by(ReconciliationFinding.id.asc())
            .limit(eff_limit)
        ).all()
        for finding in recon_findings:
            drafts.append(
                SignalDraft(
                    scope="TENANT",
                    tenant_id=tenant_ctx.tenant_id,
                    dedup_key=f"recon:{finding.dedup_key}",
                    source_subsystem="RECONCILIATION",
                    category=finding.rule_code,
                    resource_type=finding.resource_type,
                    resource_id=finding.resource_id,
                    severity=finding.severity,
                    title=f"Reconciliation discrepancy ({finding.rule_code})",
                    summary=finding.summary[:1000],
                    evidence_json={
                        "finding_id": str(finding.id),
                        "rule_code": finding.rule_code,
                        "classification": finding.classification,
                    },
                )
            )

        # 5. RECOVERY: Exhausted / MANUAL_REVIEW recovery operations & open circuit breaker
        failed_ops = session.scalars(
            select(RecoveryOperation)
            .where(
                RecoveryOperation.tenant_id == tenant_ctx.tenant_id,
                RecoveryOperation.status.in_(("EXHAUSTED", "MANUAL_REVIEW")),
            )
            .order_by(RecoveryOperation.id.asc())
            .limit(eff_limit)
        ).all()
        for op in failed_ops:
            drafts.append(
                SignalDraft(
                    scope="TENANT",
                    tenant_id=tenant_ctx.tenant_id,
                    dedup_key=f"recovery:op:{op.id}",
                    source_subsystem="RECOVERY",
                    category=f"recovery_{op.status.lower()}",
                    resource_type="recovery_operation",
                    resource_id=str(op.id),
                    severity="HIGH",
                    title=f"Recovery operation {op.status} ({op.action_type})",
                    summary=op.last_error or f"Recovery operation ended in {op.status}.",
                    evidence_json={
                        "recovery_operation_id": str(op.id),
                        "action_type": op.action_type,
                        "target_resource_type": op.target_resource_type,
                        "target_resource_id": str(op.target_resource_id),
                    },
                )
            )

        if _is_tenant_circuit_open(session, tenant_id=tenant_ctx.tenant_id, settings=settings):
            drafts.append(
                SignalDraft(
                    scope="TENANT",
                    tenant_id=tenant_ctx.tenant_id,
                    dedup_key=f"recovery:circuit_open:{tenant_ctx.tenant_id}",
                    source_subsystem="RECOVERY",
                    category="recovery_circuit_open",
                    resource_type="tenant",
                    resource_id=str(tenant_ctx.tenant_id),
                    severity="CRITICAL",
                    title="Automated recovery circuit breaker is OPEN",
                    summary=(
                        "Consecutive automated recovery failures exceeded threshold; "
                        "automatic recovery is paused."
                    ),
                    evidence_json={
                        "threshold": settings.recovery_circuit_breaker_failure_threshold,
                        "window_seconds": settings.recovery_circuit_breaker_window_seconds,
                    },
                )
            )

        # 6. Provisioning failure burst (>= 3 DEAD_LETTER jobs in last 15 minutes)
        burst_cutoff = db_now - timedelta(minutes=15)
        dl_burst_count = int(
            session.scalar(
                select(func.count(ProvisioningJob.id)).where(
                    ProvisioningJob.tenant_id == tenant_ctx.tenant_id,
                    ProvisioningJob.status == "DEAD_LETTER",
                    ProvisioningJob.updated_at >= burst_cutoff,
                )
            )
            or 0
        )
        if dl_burst_count >= 3:
            drafts.append(
                SignalDraft(
                    scope="TENANT",
                    tenant_id=tenant_ctx.tenant_id,
                    dedup_key=f"provisioning:failure_burst:{tenant_ctx.tenant_id}",
                    source_subsystem="QUEUE",
                    category="provisioning_failure_burst",
                    resource_type="tenant",
                    resource_id=str(tenant_ctx.tenant_id),
                    severity="HIGH",
                    title="Repeated provisioning DEAD_LETTER failures",
                    summary=f"{dl_burst_count} provisioning jobs entered DEAD_LETTER in 15m.",
                    evidence_json={"dead_letter_count_15m": dl_burst_count},
                )
            )

        # Sort drafts deterministically by dedup_key so advisory locks are acquired in canonical
        # order across concurrent sweeps (preventing deadlocks).
        drafts.sort(key=lambda d: d.dedup_key)
        drafts_truncated = len(drafts) > eff_limit
        all_active_keys: set[str] = {d.dedup_key for d in drafts}

        for draft in drafts[:eff_limit]:
            _inc, action = upsert_incident_from_signal_in_tx(
                session,
                draft=draft,
                actor_type=eff_actor_type,
                actor_user_id=eff_actor_uid,
                request_id=request_id,
                settings=settings,
            )
            if action == "CREATED":
                counts["created"] += 1
            elif action == "UPDATED":
                counts["updated"] += 1
            elif action == "SEVERITY_CHANGED":
                counts["severity_changed"] += 1
            elif action == "REOPENED":
                counts["reopened"] += 1

        # QUEUE is only eligible for absence-based healthy evaluation when BOTH queue queries
        # AND the overall draft batch were complete (non-truncated).
        if not stuck_truncated and not outbox_truncated and not drafts_truncated:
            complete_absence_subsystems.add("QUEUE")

        counts["auto_resolved"] = _process_healthy_observations_in_tx(
            session,
            scope="TENANT",
            owner_key=tenant_ctx.tenant_id,
            positive_healthy_keys=positive_healthy_keys - all_active_keys,
            complete_absence_subsystems=complete_absence_subsystems,
            active_signal_keys=all_active_keys,
            min_clear_interval_seconds=min_clear_interval_seconds,
            request_id=request_id,
            settings=settings,
        )

    return {"tenant_id": tenant_ctx.tenant_id, **counts}


def detect_platform_incidents(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    worker_ctx: VerifiedPlatformWorkerContext,
    component_health: list[ComponentHealth] | None = None,
    max_items: int = 100,
    min_clear_interval_seconds: int = DEFAULT_MIN_CLEAR_INTERVAL_SECONDS,
) -> dict[str, Any]:
    """Detect platform-scoped incidents (DB/Redis health & worker heartbeats) under worker RLS.

    Uses `platform_worker_transaction` (`app.platform_worker_mode = 'true'`), which is physically
    blocked by PostgreSQL RLS from reading or mutating any tenant-scoped rows.
    """
    eff_limit = max(1, min(max_items, 200))
    counts = {
        "created": 0,
        "updated": 0,
        "severity_changed": 0,
        "reopened": 0,
        "auto_resolved": 0,
    }

    with platform_worker_transaction(session_factory, worker_ctx) as session:
        db_now = _db_clock_now(session)
        drafts: list[SignalDraft] = []
        positive_healthy_keys: set[str] = set()

        # 1. HEALTH: External DB/Redis probes passed in (probed strictly outside DB TX).
        # Missing/omitted or failed/UNKNOWN probes NEVER count as healthy.
        for comp in component_health or []:
            health_key = f"health:{comp.name}:availability"
            if comp.status in ("UNAVAILABLE", "DEGRADED"):
                sev = "CRITICAL" if comp.status == "UNAVAILABLE" else "HIGH"
                drafts.append(
                    SignalDraft(
                        scope="PLATFORM",
                        tenant_id=None,
                        dedup_key=health_key,
                        source_subsystem="HEALTH",
                        category="dependency_health",
                        resource_type="dependency",
                        resource_id=comp.name,
                        severity=sev,
                        title=f"Core dependency '{comp.name}' is {comp.status}",
                        summary=comp.error or f"Dependency {comp.name} reported {comp.status}.",
                        evidence_json={
                            "component": comp.name,
                            "status": comp.status,
                            "latency_ms": comp.latency_ms,
                        },
                    )
                )
            elif comp.status in ("HEALTHY", "OK"):
                positive_healthy_keys.add(health_key)

        # 2. WORKER: Stale or degraded worker heartbeat instances (keyed by WorkerHeartbeat.id)
        hb_rows = list(
            session.scalars(
                select(WorkerHeartbeat)
                .order_by(WorkerHeartbeat.id.asc())
                .limit(eff_limit + 1)
            ).all()
        )
        for hb in hb_rows[:eff_limit]:
            ev = evaluate_worker_health(hb, settings=settings, now=db_now)
            worker_key = f"worker:{hb.id}:liveness"
            if ev.liveness_status == "STALE":
                drafts.append(
                    SignalDraft(
                        scope="PLATFORM",
                        tenant_id=None,
                        dedup_key=worker_key,
                        source_subsystem="WORKER",
                        category="worker_stale",
                        resource_type="worker_heartbeat",
                        resource_id=str(hb.id),
                        severity="HIGH",
                        title=f"Background worker '{hb.worker_name}' heartbeat is STALE",
                        summary=(
                            f"Worker {hb.worker_name} ({hb.worker_type}, pid={hb.pid}) "
                            f"missed heartbeat for {ev.heartbeat_age_seconds}s."
                        ),
                        evidence_json={
                            "worker_id": str(hb.id),
                            "worker_name": hb.worker_name,
                            "worker_type": hb.worker_type,
                            "heartbeat_age_seconds": ev.heartbeat_age_seconds,
                        },
                    )
                )
            elif ev.execution_health == "DEGRADED":
                drafts.append(
                    SignalDraft(
                        scope="PLATFORM",
                        tenant_id=None,
                        dedup_key=worker_key,
                        source_subsystem="WORKER",
                        category="worker_degraded",
                        resource_type="worker_heartbeat",
                        resource_id=str(hb.id),
                        severity="MEDIUM",
                        title=f"Background worker '{hb.worker_name}' is DEGRADED",
                        summary=(
                            f"Worker {hb.worker_name} recorded {hb.consecutive_failures} "
                            f"consecutive failures."
                        ),
                        evidence_json={
                            "worker_id": str(hb.id),
                            "worker_name": hb.worker_name,
                            "consecutive_failures": hb.consecutive_failures,
                        },
                    )
                )
            elif ev.liveness_status == "ALIVE" and ev.execution_health == "HEALTHY":
                positive_healthy_keys.add(worker_key)

        drafts.sort(key=lambda d: d.dedup_key)
        all_active_keys: set[str] = {d.dedup_key for d in drafts}

        for draft in drafts[:eff_limit]:
            _inc, action = upsert_incident_from_signal_in_tx(
                session,
                draft=draft,
                actor_type="SYSTEM_WORKER",
                actor_user_id=None,
                request_id=worker_ctx.request_id,
                settings=settings,
            )
            if action == "CREATED":
                counts["created"] += 1
            elif action == "UPDATED":
                counts["updated"] += 1
            elif action == "SEVERITY_CHANGED":
                counts["severity_changed"] += 1
            elif action == "REOPENED":
                counts["reopened"] += 1

        counts["auto_resolved"] = _process_healthy_observations_in_tx(
            session,
            scope="PLATFORM",
            owner_key=UUID(int=0),
            positive_healthy_keys=positive_healthy_keys - all_active_keys,
            complete_absence_subsystems=set(),
            active_signal_keys=all_active_keys,
            min_clear_interval_seconds=min_clear_interval_seconds,
            request_id=worker_ctx.request_id,
            settings=settings,
        )

    return {"scope": "PLATFORM", **counts}


# ---------------------------------------------------------------------------
# Explicit Incident Lifecycle State Transitions
# ---------------------------------------------------------------------------
def _require_non_empty_reason(reason: str | None, action: str) -> str:
    clean = (reason or "").strip()
    if not clean:
        raise IncidentTransitionError(f"A non-empty reason is required to {action} an incident.")
    return clean


def _load_incident_for_update(
    session: Session,
    *,
    tenant_id: UUID,
    incident_id: UUID,
) -> OperationalIncident:
    inc = session.scalar(
        select(OperationalIncident)
        .where(
            OperationalIncident.scope == "TENANT",
            OperationalIncident.tenant_id == tenant_id,
            OperationalIncident.id == incident_id,
        )
        .with_for_update()
    )
    if inc is None:
        raise AuthError("Incident not found.", status_code=404)
    return inc


def acknowledge_incident(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    incident_id: UUID,
    reason: str | None = None,
    actor_type: str = "TENANT_USER",
    request_id: str | None = None,
) -> OperationalIncident:
    eff_actor, actor_uid = _resolve_actor(tenant_ctx, actor_type=actor_type)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        inc = _load_incident_for_update(
            session, tenant_id=tenant_ctx.tenant_id, incident_id=incident_id
        )
        if inc.status != "OPEN":
            raise IncidentTransitionError(
                f"Cannot acknowledge incident in status '{inc.status}'; expected 'OPEN'."
            )
        db_now = _db_clock_now(session)
        inc.status = "ACKNOWLEDGED"
        inc.acknowledged_at = db_now
        inc.acknowledged_by_user_id = actor_uid
        _append_incident_event(
            session,
            incident=inc,
            event_type="ACKNOWLEDGED",
            actor_type=eff_actor,
            actor_user_id=actor_uid,
            status_before="OPEN",
            status_after="ACKNOWLEDGED",
            reason=reason.strip() if reason else None,
            request_id=request_id,
        )
        session.flush()
        session.refresh(inc)
        return inc


def start_investigating_incident(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    incident_id: UUID,
    assigned_to_user_id: UUID | None = None,
    reason: str | None = None,
    actor_type: str = "TENANT_USER",
    request_id: str | None = None,
) -> OperationalIncident:
    eff_actor, actor_uid = _resolve_actor(tenant_ctx, actor_type=actor_type)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        inc = _load_incident_for_update(
            session, tenant_id=tenant_ctx.tenant_id, incident_id=incident_id
        )
        if inc.status not in ("OPEN", "ACKNOWLEDGED"):
            raise IncidentTransitionError(
                f"Cannot move incident from '{inc.status}' to 'INVESTIGATING'."
            )
        if assigned_to_user_id is not None:
            active_member = session.scalar(
                select(TenantMembership.id).where(
                    TenantMembership.tenant_id == tenant_ctx.tenant_id,
                    TenantMembership.user_id == assigned_to_user_id,
                    TenantMembership.status == "ACTIVE",
                )
            )
            if active_member is None:
                raise IncidentTransitionError(
                    "Assigned user must be an active member of this tenant."
                )
        db_now = _db_clock_now(session)
        prior = inc.status
        inc.status = "INVESTIGATING"
        if inc.acknowledged_at is None:
            inc.acknowledged_at = db_now
            inc.acknowledged_by_user_id = actor_uid
        if assigned_to_user_id is not None:
            inc.assigned_to_user_id = assigned_to_user_id
        _append_incident_event(
            session,
            incident=inc,
            event_type="INVESTIGATING",
            actor_type=eff_actor,
            actor_user_id=actor_uid,
            status_before=prior,
            status_after="INVESTIGATING",
            reason=reason.strip() if reason else None,
            details_json=(
                {"assigned_to_user_id": str(assigned_to_user_id)}
                if assigned_to_user_id is not None
                else {}
            ),
            request_id=request_id,
        )
        session.flush()
        session.refresh(inc)
        return inc


def suppress_incident(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    incident_id: UUID,
    suppressed_until: datetime,
    reason: str,
    actor_type: str = "TENANT_USER",
    request_id: str | None = None,
    settings: Settings | None = None,
) -> OperationalIncident:
    clean_reason = _require_non_empty_reason(reason, "suppress")
    if suppressed_until.tzinfo is None or suppressed_until.utcoffset() is None:
        raise IncidentTransitionError("suppressed_until must be timezone-aware.")
    eff_actor, actor_uid = _resolve_actor(tenant_ctx, actor_type=actor_type)
    eff_settings = settings or get_settings()
    max_hours = max(1, eff_settings.incident_max_suppression_hours)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        inc = _load_incident_for_update(
            session, tenant_id=tenant_ctx.tenant_id, incident_id=incident_id
        )
        if "SUPPRESSED" not in ALLOWED_LIFECYCLE_TRANSITIONS.get(inc.status, frozenset()):
            raise IncidentTransitionError(
                f"Cannot suppress incident in status '{inc.status}'."
            )
        db_now = _db_clock_now(session)
        if suppressed_until <= db_now:
            raise IncidentTransitionError("suppressed_until must be in the future.")
        if suppressed_until > db_now + timedelta(hours=max_hours):
            raise IncidentTransitionError(
                f"suppressed_until cannot exceed the maximum suppression window of {max_hours}h."
            )
        prior = inc.status
        inc.status = "SUPPRESSED"
        inc.suppressed_until = suppressed_until
        inc.updated_at = db_now
        _append_incident_event(
            session,
            incident=inc,
            event_type="SUPPRESSED",
            actor_type=eff_actor,
            actor_user_id=actor_uid,
            status_before=prior,
            status_after="SUPPRESSED",
            reason=clean_reason,
            details_json={"suppressed_until": suppressed_until.isoformat()},
            request_id=request_id,
            settings=eff_settings,
        )
        session.flush()
        session.refresh(inc)
        return inc


def _unsuppress_incident_in_tx(
    session: Session,
    *,
    incident: OperationalIncident,
    db_now: datetime,
    actor_type: str,
    actor_user_id: UUID | None,
    reason: str,
    settings: Settings | None = None,
    request_id: str | None = None,
    extra_details_json: dict[str, Any] | None = None,
) -> OperationalIncident:
    """Validated SUPPRESSED -> OPEN transition (manual unsuppression or automatic expiry)."""
    if (
        incident.status != "SUPPRESSED"
        or "OPEN" not in ALLOWED_LIFECYCLE_TRANSITIONS.get(incident.status, frozenset())
    ):
        raise IncidentTransitionError(
            f"Only SUPPRESSED incidents can be unsuppressed; status is '{incident.status}'."
        )
    ack_due, res_due = _compute_sla_deadlines(incident.severity, db_now)
    incident.status = "OPEN"
    incident.suppressed_until = None
    incident.acknowledged_at = None
    incident.acknowledged_by_user_id = None
    incident.escalation_level = 0
    incident.clear_observation_count = 0
    incident.last_clear_observed_at = None
    incident.ack_sla_due_at = ack_due
    incident.resolve_sla_due_at = res_due
    incident.updated_at = db_now
    details: dict[str, Any] = {
        "ack_sla_due_at": ack_due.isoformat(),
        "resolve_sla_due_at": res_due.isoformat(),
    }
    if extra_details_json:
        details.update(extra_details_json)
    _append_incident_event(
        session,
        incident=incident,
        event_type="REOPENED",
        actor_type=actor_type,
        actor_user_id=actor_user_id,
        status_before="SUPPRESSED",
        status_after="OPEN",
        reason=reason,
        details_json=details,
        request_id=request_id,
        settings=settings,
    )
    return incident


def unsuppress_incident(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    incident_id: UUID,
    reason: str,
    actor_type: str = "TENANT_USER",
    request_id: str | None = None,
    settings: Settings | None = None,
) -> OperationalIncident:
    """Manually lift suppression (SUPPRESSED -> OPEN) with mandatory reason and fresh SLAs."""
    clean_reason = _require_non_empty_reason(reason, "unsuppress")
    eff_actor, actor_uid = _resolve_actor(tenant_ctx, actor_type=actor_type)
    eff_settings = settings or get_settings()
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        inc = _load_incident_for_update(
            session, tenant_id=tenant_ctx.tenant_id, incident_id=incident_id
        )
        db_now = _db_clock_now(session)
        _unsuppress_incident_in_tx(
            session,
            incident=inc,
            db_now=db_now,
            actor_type=eff_actor,
            actor_user_id=actor_uid,
            reason=clean_reason,
            settings=eff_settings,
            request_id=request_id,
        )
        session.flush()
        session.refresh(inc)
        return inc


def resolve_incident(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    incident_id: UUID,
    reason: str,
    actor_type: str = "TENANT_USER",
    request_id: str | None = None,
    settings: Settings | None = None,
) -> OperationalIncident:
    clean_reason = _require_non_empty_reason(reason, "resolve")
    eff_actor, actor_uid = _resolve_actor(tenant_ctx, actor_type=actor_type)
    eff_settings = settings or get_settings()
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        inc = _load_incident_for_update(
            session, tenant_id=tenant_ctx.tenant_id, incident_id=incident_id
        )
        if inc.status not in ACTIVE_INCIDENT_STATUSES:
            raise IncidentTransitionError(
                f"Cannot resolve incident in status '{inc.status}'."
            )
        db_now = _db_clock_now(session)
        prior = inc.status
        inc.status = "RESOLVED"
        inc.resolved_at = db_now
        inc.resolved_by_user_id = actor_uid
        inc.resolution_notes = clean_reason
        inc.suppressed_until = None
        _append_incident_event(
            session,
            incident=inc,
            event_type="RESOLVED",
            actor_type=eff_actor,
            actor_user_id=actor_uid,
            status_before=prior,
            status_after="RESOLVED",
            reason=clean_reason,
            request_id=request_id,
            settings=eff_settings,
        )
        session.flush()
        session.refresh(inc)
        return inc


def reopen_incident(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    incident_id: UUID,
    reason: str,
    actor_type: str = "TENANT_USER",
    request_id: str | None = None,
    settings: Settings | None = None,
) -> OperationalIncident:
    clean_reason = _require_non_empty_reason(reason, "reopen")
    eff_actor, actor_uid = _resolve_actor(tenant_ctx, actor_type=actor_type)
    eff_settings = settings or get_settings()
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        inc = _load_incident_for_update(
            session, tenant_id=tenant_ctx.tenant_id, incident_id=incident_id
        )
        if inc.status != "RESOLVED":
            raise IncidentTransitionError(
                f"Only RESOLVED incidents can be reopened; status is '{inc.status}'."
            )
        db_now = _db_clock_now(session)
        ack_due, res_due = _compute_sla_deadlines(inc.severity, db_now)
        inc.status = "OPEN"
        inc.resolved_at = None
        inc.resolved_by_user_id = None
        inc.resolution_notes = None
        inc.acknowledged_at = None
        inc.acknowledged_by_user_id = None
        inc.clear_observation_count = 0
        inc.last_clear_observed_at = None
        inc.escalation_level = 0
        inc.ack_sla_due_at = ack_due
        inc.resolve_sla_due_at = res_due
        _append_incident_event(
            session,
            incident=inc,
            event_type="REOPENED",
            actor_type=eff_actor,
            actor_user_id=actor_uid,
            status_before="RESOLVED",
            status_after="OPEN",
            reason=clean_reason,
            request_id=request_id,
            settings=eff_settings,
        )
        session.flush()
        session.refresh(inc)
        return inc


def close_incident(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    incident_id: UUID,
    reason: str,
    actor_type: str = "TENANT_USER",
    request_id: str | None = None,
) -> OperationalIncident:
    clean_reason = _require_non_empty_reason(reason, "close")
    eff_actor, actor_uid = _resolve_actor(tenant_ctx, actor_type=actor_type)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        inc = _load_incident_for_update(
            session, tenant_id=tenant_ctx.tenant_id, incident_id=incident_id
        )
        if inc.status != "RESOLVED":
            raise IncidentTransitionError(
                f"Only RESOLVED incidents can be closed; status is '{inc.status}'."
            )
        db_now = _db_clock_now(session)
        inc.status = "CLOSED"
        inc.closed_at = db_now
        inc.closed_by_user_id = actor_uid
        _append_incident_event(
            session,
            incident=inc,
            event_type="CLOSED",
            actor_type=eff_actor,
            actor_user_id=actor_uid,
            status_before="RESOLVED",
            status_after="CLOSED",
            reason=clean_reason,
            request_id=request_id,
        )
        session.flush()
        session.refresh(inc)
        return inc


def add_incident_comment(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    incident_id: UUID,
    comment: str,
    actor_type: str = "TENANT_USER",
    request_id: str | None = None,
) -> IncidentEvent:
    clean_comment = _require_non_empty_reason(comment, "comment on")
    eff_actor, actor_uid = _resolve_actor(tenant_ctx, actor_type=actor_type)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        inc = _load_incident_for_update(
            session, tenant_id=tenant_ctx.tenant_id, incident_id=incident_id
        )
        if inc.status == "CLOSED":
            raise IncidentTransitionError("Cannot comment on a CLOSED incident.")
        evt = _append_incident_event(
            session,
            incident=inc,
            event_type="COMMENTED",
            actor_type=eff_actor,
            actor_user_id=actor_uid,
            status_before=inc.status,
            status_after=inc.status,
            reason=clean_comment,
            request_id=request_id,
        )
        session.flush()
        session.refresh(evt)
        return evt


def list_tenant_incidents(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    status: str | None = None,
    severity: str | None = None,
    source_subsystem: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[OperationalIncident]:
    eff_limit = max(1, min(limit, 200))
    eff_offset = max(0, offset)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        stmt = select(OperationalIncident).where(
            OperationalIncident.scope == "TENANT",
            OperationalIncident.tenant_id == tenant_ctx.tenant_id,
        )
        if status is not None:
            stmt = stmt.where(OperationalIncident.status == status)
        if severity is not None:
            stmt = stmt.where(OperationalIncident.severity == severity)
        if source_subsystem is not None:
            stmt = stmt.where(OperationalIncident.source_subsystem == source_subsystem)
        stmt = (
            stmt.order_by(OperationalIncident.last_seen_at.desc(), OperationalIncident.id.desc())
            .limit(eff_limit)
            .offset(eff_offset)
        )
        return list(session.scalars(stmt).all())


def get_tenant_incident(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    incident_id: UUID,
) -> OperationalIncident:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        inc = session.scalar(
            select(OperationalIncident).where(
                OperationalIncident.scope == "TENANT",
                OperationalIncident.tenant_id == tenant_ctx.tenant_id,
                OperationalIncident.id == incident_id,
            )
        )
        if inc is None:
            raise AuthError("Incident not found.", status_code=404)
        return inc


def list_tenant_incident_events(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    incident_id: UUID,
    limit: int = 100,
    offset: int = 0,
) -> list[IncidentEvent]:
    eff_limit = max(1, min(limit, 200))
    eff_offset = max(0, offset)
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        stmt = (
            select(IncidentEvent)
            .where(
                IncidentEvent.scope == "TENANT",
                IncidentEvent.tenant_id == tenant_ctx.tenant_id,
                IncidentEvent.incident_id == incident_id,
            )
            .order_by(IncidentEvent.created_at.asc(), IncidentEvent.id.asc())
            .limit(eff_limit)
            .offset(eff_offset)
        )
        return list(session.scalars(stmt).all())


# ---------------------------------------------------------------------------
# Milestone 11.7.5.1: Durable SLA Escalation Engine (0 -> 1 -> 2)
# ---------------------------------------------------------------------------
_ESCALATABLE_STATUSES: tuple[str, ...] = ("OPEN", "ACKNOWLEDGED", "INVESTIGATING")


def _evaluate_sla_escalations_in_tx(
    session: Session,
    *,
    scope: str,
    owner_key: UUID,
    settings: Settings,
    max_items: int = 100,
    request_id: str | None = None,
) -> dict[str, int]:
    """Evaluate overdue ACK (Level 1) and Resolve (Level 2) SLAs using FOR UPDATE SKIP LOCKED.

    Revalidates every candidate row against PostgreSQL `clock_timestamp()` AFTER acquiring
    its row lock (R5) so resolved/suppressed incidents are never escalated and concurrent
    sweeps cannot emit duplicate ESCALATED events.
    """
    eff_limit = max(1, min(max_items, 200))
    db_now = _db_clock_now(session)
    counts = {
        "evaluated": 0,
        "escalated_level_1": 0,
        "escalated_level_2": 0,
    }

    due_filter = or_(
        and_(
            OperationalIncident.status == "OPEN",
            OperationalIncident.escalation_level == 0,
            OperationalIncident.ack_sla_due_at.is_not(None),
            OperationalIncident.ack_sla_due_at <= db_now,
        ),
        and_(
            OperationalIncident.status.in_(_ESCALATABLE_STATUSES),
            OperationalIncident.escalation_level < 2,
            OperationalIncident.resolve_sla_due_at.is_not(None),
            OperationalIncident.resolve_sla_due_at <= db_now,
        ),
    )

    candidates = list(
        session.scalars(
            select(OperationalIncident)
            .where(
                OperationalIncident.scope == scope,
                OperationalIncident.owner_scope_key == owner_key,
                OperationalIncident.status.in_(_ESCALATABLE_STATUSES),
                OperationalIncident.escalation_level < 2,
                due_filter,
            )
            .order_by(OperationalIncident.id.asc())
            .limit(eff_limit)
            .with_for_update(skip_locked=True)
        ).all()
    )

    for inc in candidates:
        counts["evaluated"] += 1
        # Post-lock revalidation against PostgreSQL clock_timestamp() (R5).
        post_lock_now = _db_clock_now(session)
        if inc.status not in _ESCALATABLE_STATUSES:
            continue

        # Level 2 (Resolve SLA breached) takes precedence if already past resolve_sla_due_at.
        if (
            inc.escalation_level < 2
            and inc.resolve_sla_due_at is not None
            and inc.resolve_sla_due_at <= post_lock_now
        ):
            sev_before = inc.severity
            sev_after = _NEXT_ESCALATED_SEVERITY.get(sev_before, sev_before)
            inc.escalation_level = 2
            inc.severity = sev_after
            inc.updated_at = post_lock_now
            _append_incident_event(
                session,
                incident=inc,
                event_type="ESCALATED",
                actor_type="SYSTEM_WORKER",
                actor_user_id=None,
                status_before=inc.status,
                status_after=inc.status,
                reason="Resolution SLA breached.",
                details_json={
                    "escalation_level": 2,
                    "reason_code": "RESOLVE_SLA_BREACHED",
                    "severity_before": sev_before,
                    "severity_after": sev_after,
                    "resolve_sla_due_at": inc.resolve_sla_due_at.isoformat(),
                },
                request_id=request_id,
                settings=settings,
            )
            counts["escalated_level_2"] += 1
            continue

        # Level 1 (Ack SLA breached on unacknowledged OPEN incident).
        if (
            inc.status == "OPEN"
            and inc.escalation_level == 0
            and inc.ack_sla_due_at is not None
            and inc.ack_sla_due_at <= post_lock_now
        ):
            inc.escalation_level = 1
            inc.updated_at = post_lock_now
            _append_incident_event(
                session,
                incident=inc,
                event_type="ESCALATED",
                actor_type="SYSTEM_WORKER",
                actor_user_id=None,
                status_before="OPEN",
                status_after="OPEN",
                reason="Acknowledgement SLA breached.",
                details_json={
                    "escalation_level": 1,
                    "reason_code": "ACK_SLA_BREACHED",
                    "severity": inc.severity,
                    "ack_sla_due_at": inc.ack_sla_due_at.isoformat(),
                },
                request_id=request_id,
                settings=settings,
            )
            counts["escalated_level_1"] += 1

    session.flush()
    return counts


def evaluate_tenant_sla_escalations(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    tenant_ctx: VerifiedTenantContext,
    max_items: int = 100,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Evaluate due TENANT SLA escalations strictly inside `tenant_scoped_transaction`.

    Verifies inside the same RLS-enforced transaction that the tenant exists and is ACTIVE.
    """
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        tenant_status = session.scalar(
            select(Tenant.status).where(Tenant.id == tenant_ctx.tenant_id)
        )
        if tenant_status != "ACTIVE":
            return {
                "tenant_id": tenant_ctx.tenant_id,
                "evaluated": 0,
                "escalated_level_1": 0,
                "escalated_level_2": 0,
            }
        counts = _evaluate_sla_escalations_in_tx(
            session,
            scope="TENANT",
            owner_key=tenant_ctx.tenant_id,
            settings=settings,
            max_items=max_items,
            request_id=request_id,
        )
    return {"tenant_id": tenant_ctx.tenant_id, **counts}


def evaluate_platform_sla_escalations(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    worker_ctx: VerifiedPlatformWorkerContext,
    max_items: int = 100,
) -> dict[str, Any]:
    """Evaluate due PLATFORM SLA escalations strictly inside `platform_worker_transaction`."""
    with platform_worker_transaction(session_factory, worker_ctx) as session:
        counts = _evaluate_sla_escalations_in_tx(
            session,
            scope="PLATFORM",
            owner_key=UUID(int=0),
            settings=settings,
            max_items=max_items,
            request_id=worker_ctx.request_id,
        )
    return {"scope": "PLATFORM", **counts}


# ---------------------------------------------------------------------------
# Milestone 11.7.5.2: Proactive Automatic Suppression Expiry
# ---------------------------------------------------------------------------
def _expire_suppressed_incidents_in_tx(
    session: Session,
    *,
    scope: str,
    owner_key: UUID,
    settings: Settings,
    max_items: int = 100,
    request_id: str | None = None,
) -> dict[str, int]:
    """Proactively reopen expired SUPPRESSED incidents using FOR UPDATE SKIP LOCKED (R1/R2/R5)."""
    eff_limit = max(1, min(max_items, 200))
    db_now = _db_clock_now(session)
    counts = {"evaluated": 0, "expired_reopened": 0}

    candidates = list(
        session.scalars(
            select(OperationalIncident)
            .where(
                OperationalIncident.scope == scope,
                OperationalIncident.owner_scope_key == owner_key,
                OperationalIncident.status == "SUPPRESSED",
                OperationalIncident.suppressed_until.is_not(None),
                OperationalIncident.suppressed_until <= db_now,
            )
            .order_by(OperationalIncident.id.asc())
            .limit(eff_limit)
            .with_for_update(skip_locked=True)
        ).all()
    )

    for inc in candidates:
        counts["evaluated"] += 1
        # Post-lock revalidation against PostgreSQL clock_timestamp() (R5):
        # ensures an extended suppression or resolved incident is never wrongly reopened.
        post_lock_now = _db_clock_now(session)
        if (
            inc.status != "SUPPRESSED"
            or inc.suppressed_until is None
            or inc.suppressed_until > post_lock_now
        ):
            continue
        _unsuppress_incident_in_tx(
            session,
            incident=inc,
            db_now=post_lock_now,
            actor_type="SYSTEM_WORKER",
            actor_user_id=None,
            reason="Suppression window expired.",
            settings=settings,
            request_id=request_id,
        )
        counts["expired_reopened"] += 1

    session.flush()
    return counts


def expire_tenant_suppressed_incidents(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    tenant_ctx: VerifiedTenantContext,
    max_items: int = 100,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Expire overdue TENANT suppressions strictly inside `tenant_scoped_transaction`.

    Verifies inside the same RLS-enforced transaction that the tenant exists and is ACTIVE.
    """
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        tenant_status = session.scalar(
            select(Tenant.status).where(Tenant.id == tenant_ctx.tenant_id)
        )
        if tenant_status != "ACTIVE":
            return {
                "tenant_id": tenant_ctx.tenant_id,
                "evaluated": 0,
                "expired_reopened": 0,
            }
        counts = _expire_suppressed_incidents_in_tx(
            session,
            scope="TENANT",
            owner_key=tenant_ctx.tenant_id,
            settings=settings,
            max_items=max_items,
            request_id=request_id,
        )
    return {"tenant_id": tenant_ctx.tenant_id, **counts}


def expire_platform_suppressed_incidents(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    worker_ctx: VerifiedPlatformWorkerContext,
    max_items: int = 100,
) -> dict[str, Any]:
    """Expire overdue PLATFORM suppressions strictly inside `platform_worker_transaction`."""
    with platform_worker_transaction(session_factory, worker_ctx) as session:
        counts = _expire_suppressed_incidents_in_tx(
            session,
            scope="PLATFORM",
            owner_key=UUID(int=0),
            settings=settings,
            max_items=max_items,
            request_id=worker_ctx.request_id,
        )
    return {"scope": "PLATFORM", **counts}


# ---------------------------------------------------------------------------
# Milestone 11.7.5.3: Scoped Tenant Maintenance Suppression (Atomic Bulk)
# ---------------------------------------------------------------------------
_SUPPRESSIBLE_STATUSES: tuple[str, ...] = ("OPEN", "ACKNOWLEDGED", "INVESTIGATING")


def suppress_scoped_tenant_incidents(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    source_subsystem: str,
    suppressed_until: datetime,
    reason: str,
    resource_type: str | None = None,
    resource_id: str | None = None,
    max_items: int = 100,
    actor_type: str = "TENANT_USER",
    request_id: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Atomically suppress matching active TENANT incidents for a planned maintenance scope.

    - Locks matching incidents in canonical `id ASC` order via `FOR UPDATE`.
    - Suppresses only `OPEN`, `ACKNOWLEDGED`, and `INVESTIGATING` rows.
    - Appends one immutable `SUPPRESSED` event and atomically enqueues eligible notifications
      for each affected incident in the same transaction (all-or-nothing rollback on failure).
    """
    clean_reason = _require_non_empty_reason(reason, "suppress")
    if source_subsystem not in VALID_SUBSYSTEMS:
        raise IncidentTransitionError(f"Unsupported source_subsystem: {source_subsystem!r}.")
    if suppressed_until.tzinfo is None or suppressed_until.utcoffset() is None:
        raise IncidentTransitionError("suppressed_until must be timezone-aware.")

    clean_rtype = resource_type.strip() if resource_type is not None else None
    clean_rid = resource_id.strip() if resource_id is not None else None
    if clean_rid and not clean_rtype:
        raise IncidentTransitionError("resource_type is required when resource_id is specified.")

    eff_limit = max(1, min(max_items, 200))
    eff_actor, actor_uid = _resolve_actor(tenant_ctx, actor_type=actor_type)
    eff_settings = settings or get_settings()
    max_hours = max(1, eff_settings.incident_max_suppression_hours)

    affected_ids: list[UUID] = []
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        db_now = _db_clock_now(session)
        if suppressed_until <= db_now:
            raise IncidentTransitionError("suppressed_until must be in the future.")
        if suppressed_until > db_now + timedelta(hours=max_hours):
            raise IncidentTransitionError(
                f"suppressed_until cannot exceed the maximum suppression window of {max_hours}h."
            )

        stmt = select(OperationalIncident).where(
            OperationalIncident.scope == "TENANT",
            OperationalIncident.tenant_id == tenant_ctx.tenant_id,
            OperationalIncident.source_subsystem == source_subsystem,
            OperationalIncident.status.in_(_SUPPRESSIBLE_STATUSES),
        )
        if clean_rtype:
            stmt = stmt.where(OperationalIncident.resource_type == clean_rtype)
        if clean_rid:
            stmt = stmt.where(OperationalIncident.resource_id == clean_rid)

        incidents = list(
            session.scalars(
                stmt.order_by(OperationalIncident.id.asc())
                .limit(eff_limit + 1)
                .with_for_update()
            ).all()
        )
        truncated = len(incidents) > eff_limit
        if truncated:
            incidents = incidents[:eff_limit]

        for inc in incidents:
            if "SUPPRESSED" not in ALLOWED_LIFECYCLE_TRANSITIONS.get(inc.status, frozenset()):
                continue
            prior = inc.status
            inc.status = "SUPPRESSED"
            inc.suppressed_until = suppressed_until
            inc.updated_at = db_now
            _append_incident_event(
                session,
                incident=inc,
                event_type="SUPPRESSED",
                actor_type=eff_actor,
                actor_user_id=actor_uid,
                status_before=prior,
                status_after="SUPPRESSED",
                reason=clean_reason,
                details_json={
                    "suppressed_until": suppressed_until.isoformat(),
                    "scoped_maintenance": True,
                    "source_subsystem": source_subsystem,
                    "resource_type": clean_rtype,
                    "resource_id": clean_rid,
                },
                request_id=request_id,
                settings=eff_settings,
            )
            affected_ids.append(inc.id)

        session.flush()

    return {
        "tenant_id": tenant_ctx.tenant_id,
        "source_subsystem": source_subsystem,
        "resource_type": clean_rtype,
        "resource_id": clean_rid,
        "suppressed_count": len(affected_ids),
        "incident_ids": affected_ids,
        "truncated": truncated,
    }
