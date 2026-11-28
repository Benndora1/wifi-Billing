"""Milestone 11.7.4.2: Alert channel management & atomic incident notification enqueueing.

Strict architectural boundaries:
- Channel secrets are encrypted with AES-256-GCM bound via `build_alert_channel_aad`
  to `(channel_id, scope, tenant_id_or_platform, secret_purpose, key_version)`.
- Production WEBHOOK channels strictly require a configured HMAC secret.
- Quiet hours support same-day (`start < end`) and overnight (`start > end`) UTC windows,
  rejecting ambiguous `start == end` when enabled. CRITICAL incidents always bypass quiet hours.
- Storm suppression is PostgreSQL-backed and serialized per `(scope, owner_scope_key, channel_id)`
  via `pg_advisory_xact_lock` acquired in canonical `channel_id ASC` order. CRITICAL incidents
  always bypass storm suppression.
- `enqueue_notifications_for_incident_event_in_tx` executes inside the caller's active database
  transaction so IncidentEvent persistence and notification enqueueing commit or roll back
  atomically. Zero external network I/O occurs here.
"""

import hashlib
import ipaddress
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.encryption import build_alert_channel_aad, decrypt_secret, encrypt_secret
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.modules.identity.service import AuthError
from app.modules.monitoring.models import (
    AlertChannel,
    IncidentEvent,
    IncidentNotification,
    OperationalIncident,
)

VALID_CHANNEL_TYPES: frozenset[str] = frozenset({"IN_APP", "WEBHOOK", "EMAIL", "SMS"})
VALID_SEVERITIES: frozenset[str] = frozenset({"LOW", "MEDIUM", "HIGH", "CRITICAL"})
VALID_SUBSYSTEMS: frozenset[str] = frozenset(
    {"HEALTH", "WORKER", "QUEUE", "NETWORK", "RADIUS", "RECONCILIATION", "RECOVERY"}
)
ALERTABLE_EVENT_TYPES: frozenset[str] = frozenset(
    {"DETECTED", "SEVERITY_CHANGED", "REOPENED", "RESOLVED", "ESCALATED"}
)
STORM_COUNTED_STATUSES: tuple[str, ...] = (
    "PENDING",
    "PROCESSING",
    "SENT",
    "RETRY_SCHEDULED",
)
_SEVERITY_RANK: dict[str, int] = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_WEBHOOK_SECRET_PURPOSE = "WEBHOOK_HMAC_SECRET"


class AlertingError(RuntimeError):
    """Base error for alerting and notification management."""


class AlertConfigurationError(AlertingError):
    """Raised when alert channel configuration or secret requirements are invalid."""


def _db_clock_now(session: Session) -> datetime:
    db_now = session.execute(text("SELECT clock_timestamp()")).scalar_one()
    assert isinstance(db_now, datetime)
    return db_now


def _acquire_storm_advisory_lock(
    session: Session,
    *,
    scope: str,
    owner_key: UUID,
    channel_id: UUID,
) -> None:
    """Serialize storm-window counting and enqueueing per (scope, owner_key, channel_id)."""
    digest = hashlib.blake2b(
        f"wiflow:alert_storm:{scope}:{owner_key}:{channel_id}".encode(),
        digest_size=8,
    ).digest()
    lock_key = int.from_bytes(digest, byteorder="big", signed=True)
    session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": lock_key})


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if an IPv4, IPv6, or IPv4-mapped IPv6 address is non-public/disallowed."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_disallowed_ip(ip_obj.ipv4_mapped)
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return True
    return isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_NET


def validate_quiet_hours_config(quiet_hours: Any) -> dict[str, Any] | None:
    """Validate optional quiet_hours block; reject ambiguous equal start/end when enabled."""
    if quiet_hours is None:
        return None
    if not isinstance(quiet_hours, dict):
        raise AlertConfigurationError("quiet_hours must be an object.")
    enabled = bool(quiet_hours.get("enabled", False))
    if not enabled:
        return {"enabled": False}

    start_raw = quiet_hours.get("start_hour_utc")
    end_raw = quiet_hours.get("end_hour_utc")
    if (
        isinstance(start_raw, bool)
        or isinstance(end_raw, bool)
        or not isinstance(start_raw, int)
        or not isinstance(end_raw, int)
    ):
        raise AlertConfigurationError(
            "quiet_hours start_hour_utc and end_hour_utc must be integers between 0 and 23."
        )
    if not (0 <= start_raw <= 23) or not (0 <= end_raw <= 23):
        raise AlertConfigurationError(
            "quiet_hours start_hour_utc and end_hour_utc must be between 0 and 23."
        )
    if start_raw == end_raw:
        raise AlertConfigurationError(
            "quiet_hours start_hour_utc and end_hour_utc cannot be equal when enabled."
        )
    return {
        "enabled": True,
        "start_hour_utc": start_raw,
        "end_hour_utc": end_raw,
    }


def is_in_quiet_hours(config_json: dict[str, Any], *, now_utc: datetime) -> bool:
    """Evaluate same-day (start < end) or overnight (start > end) UTC quiet hours."""
    qh = config_json.get("quiet_hours")
    if not isinstance(qh, dict) or not qh.get("enabled", False):
        return False
    start = qh.get("start_hour_utc")
    end = qh.get("end_hour_utc")
    if not isinstance(start, int) or not isinstance(end, int) or start == end:
        return False
    hour = now_utc.astimezone(UTC).hour
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def _validate_webhook_url(url: Any, *, settings: Settings) -> str:
    if not isinstance(url, str) or not url.strip():
        raise AlertConfigurationError("WEBHOOK channel requires a non-empty 'url'.")
    clean_url = url.strip()
    parsed = urlparse(clean_url)
    scheme = parsed.scheme.lower()
    if scheme == "https":
        pass
    elif scheme == "http":
        if settings.is_production or not settings.alert_webhook_allow_http_in_dev:
            raise AlertConfigurationError("WEBHOOK channel URL must use https://.")
    else:
        raise AlertConfigurationError("WEBHOOK channel URL scheme must be https (or http in dev).")

    if parsed.username is not None or parsed.password is not None:
        raise AlertConfigurationError("WEBHOOK channel URL must not embed credentials.")
    hostname = (parsed.hostname or "").strip()
    if not hostname:
        raise AlertConfigurationError("WEBHOOK channel URL must include a valid hostname.")

    # Reject literal private/loopback/reserved IP addresses immediately at config time.
    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None
    if literal_ip is not None and _is_disallowed_ip(literal_ip):
        raise AlertConfigurationError("WEBHOOK channel URL cannot target private or loopback IPs.")
    return clean_url


def _validate_channel_config(
    *,
    channel_type: str,
    min_severity: str,
    subsystems: list[str] | None,
    config_json: dict[str, Any] | None,
    has_secret: bool,
    settings: Settings,
) -> tuple[list[str], dict[str, Any]]:
    if channel_type not in VALID_CHANNEL_TYPES:
        raise AlertConfigurationError(f"Unsupported channel_type: {channel_type!r}.")
    if min_severity not in VALID_SEVERITIES:
        raise AlertConfigurationError(f"Unsupported min_severity: {min_severity!r}.")

    clean_subsystems: list[str] = []
    for sub in subsystems or []:
        if sub not in VALID_SUBSYSTEMS:
            raise AlertConfigurationError(f"Unsupported subsystem filter: {sub!r}.")
        if sub not in clean_subsystems:
            clean_subsystems.append(sub)

    raw_cfg = dict(config_json or {})
    clean_cfg: dict[str, Any] = {}

    if "quiet_hours" in raw_cfg:
        qh = validate_quiet_hours_config(raw_cfg["quiet_hours"])
        if qh is not None:
            clean_cfg["quiet_hours"] = qh

    if channel_type == "WEBHOOK":
        clean_cfg["url"] = _validate_webhook_url(raw_cfg.get("url"), settings=settings)
        if not has_secret and (
            settings.is_production or not settings.alert_webhook_allow_unsigned_in_dev
        ):
            raise AlertConfigurationError(
                "WEBHOOK channel requires a configured HMAC signing secret."
            )
    elif channel_type == "EMAIL":
        recipients = raw_cfg.get("recipients")
        if not isinstance(recipients, list) or not recipients:
            raise AlertConfigurationError("EMAIL channel requires a non-empty 'recipients' list.")
        clean_recipients: list[str] = []
        for addr in recipients:
            if not isinstance(addr, str) or not _EMAIL_RE.match(addr.strip()):
                raise AlertConfigurationError(f"Invalid email recipient: {addr!r}.")
            clean_recipients.append(addr.strip().lower())
        clean_cfg["recipients"] = clean_recipients
    elif channel_type == "SMS":
        recipients = raw_cfg.get("recipients")
        if not isinstance(recipients, list) or not recipients:
            raise AlertConfigurationError("SMS channel requires a non-empty 'recipients' list.")
        clean_phones: list[str] = []
        for phone in recipients:
            if not isinstance(phone, str) or len(phone.strip()) < 7:
                raise AlertConfigurationError(f"Invalid SMS recipient: {phone!r}.")
            clean_phones.append(phone.strip())
        clean_cfg["recipients"] = clean_phones

    return clean_subsystems, clean_cfg


def decrypt_channel_secret(
    *,
    channel: AlertChannel,
    settings: Settings,
) -> str | None:
    """Decrypt a channel's secret using its channel-bound AES-256-GCM AAD."""
    if (
        channel.secret_ciphertext is None
        or channel.secret_nonce is None
        or channel.secret_key_version is None
        or channel.secret_purpose is None
    ):
        return None
    aad = build_alert_channel_aad(
        channel_id=channel.id,
        scope=channel.scope,
        tenant_id=channel.tenant_id,
        secret_purpose=channel.secret_purpose,
        key_version=channel.secret_key_version,
    )
    return decrypt_secret(
        ciphertext=channel.secret_ciphertext,
        nonce=channel.secret_nonce,
        encoded_key=settings.credential_encryption_key,
        aad=aad,
    )


def _encrypt_channel_secret(
    *,
    channel_id: UUID,
    scope: str,
    tenant_id: UUID | None,
    secret_plaintext: str,
    secret_purpose: str,
    settings: Settings,
) -> tuple[bytes, bytes, int, str]:
    aad = build_alert_channel_aad(
        channel_id=channel_id,
        scope=scope,
        tenant_id=tenant_id,
        secret_purpose=secret_purpose,
        key_version=settings.credential_key_version,
    )
    enc = encrypt_secret(
        secret_plaintext,
        encoded_key=settings.credential_encryption_key,
        key_version=settings.credential_key_version,
        aad=aad,
    )
    return enc.ciphertext, enc.nonce, enc.key_version, secret_purpose


# ---------------------------------------------------------------------------
# Channel CRUD (Tenant-Scoped & Platform-Scoped)
# ---------------------------------------------------------------------------
def create_tenant_alert_channel(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    tenant_ctx: VerifiedTenantContext,
    name: str,
    channel_type: str,
    min_severity: str = "MEDIUM",
    subsystems: list[str] | None = None,
    config_json: dict[str, Any] | None = None,
    secret_plaintext: str | None = None,
    is_enabled: bool = True,
) -> AlertChannel:
    clean_name = name.strip()
    if not clean_name or len(clean_name) > 120:
        raise AlertConfigurationError("Channel name must be 1–120 characters.")
    clean_secret = secret_plaintext.strip() if secret_plaintext else None
    clean_subs, clean_cfg = _validate_channel_config(
        channel_type=channel_type,
        min_severity=min_severity,
        subsystems=subsystems,
        config_json=config_json,
        has_secret=clean_secret is not None,
        settings=settings,
    )
    channel_id = uuid4()
    ct: bytes | None = None
    nonce: bytes | None = None
    kv: int | None = None
    purpose: str | None = None
    if clean_secret is not None:
        secret_purpose = (
            _WEBHOOK_SECRET_PURPOSE if channel_type == "WEBHOOK" else f"{channel_type}_SECRET"
        )
        ct, nonce, kv, purpose = _encrypt_channel_secret(
            channel_id=channel_id,
            scope="TENANT",
            tenant_id=tenant_ctx.tenant_id,
            secret_plaintext=clean_secret,
            secret_purpose=secret_purpose,
            settings=settings,
        )

    created_by = tenant_ctx.user_id if tenant_ctx.user_id.int != 0 else None
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        ch = AlertChannel(
            id=channel_id,
            scope="TENANT",
            tenant_id=tenant_ctx.tenant_id,
            name=clean_name,
            channel_type=channel_type,
            is_enabled=is_enabled,
            min_severity=min_severity,
            subsystems_json=clean_subs,
            config_json=clean_cfg,
            secret_ciphertext=ct,
            secret_nonce=nonce,
            secret_key_version=kv,
            secret_purpose=purpose,
            created_by_user_id=created_by,
        )
        session.add(ch)
        session.flush()
        session.refresh(ch)
        return ch


def update_tenant_alert_channel(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    tenant_ctx: VerifiedTenantContext,
    channel_id: UUID,
    name: str | None = None,
    min_severity: str | None = None,
    subsystems: list[str] | None = None,
    config_json: dict[str, Any] | None = None,
    secret_plaintext: str | None = None,
    is_enabled: bool | None = None,
) -> AlertChannel:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        ch = session.scalar(
            select(AlertChannel)
            .where(
                AlertChannel.scope == "TENANT",
                AlertChannel.tenant_id == tenant_ctx.tenant_id,
                AlertChannel.id == channel_id,
            )
            .with_for_update()
        )
        if ch is None:
            raise AuthError("Alert channel not found.", status_code=404)

        eff_name = name.strip() if name is not None else ch.name
        if not eff_name or len(eff_name) > 120:
            raise AlertConfigurationError("Channel name must be 1–120 characters.")
        eff_min_sev = min_severity if min_severity is not None else ch.min_severity
        eff_subs = subsystems if subsystems is not None else list(ch.subsystems_json)
        eff_cfg = config_json if config_json is not None else dict(ch.config_json)
        clean_secret = secret_plaintext.strip() if secret_plaintext else None
        has_secret = clean_secret is not None or ch.secret_ciphertext is not None

        valid_subs, valid_cfg = _validate_channel_config(
            channel_type=ch.channel_type,
            min_severity=eff_min_sev,
            subsystems=eff_subs,
            config_json=eff_cfg,
            has_secret=has_secret,
            settings=settings,
        )

        ch.name = eff_name
        ch.min_severity = eff_min_sev
        ch.subsystems_json = valid_subs
        ch.config_json = valid_cfg
        if is_enabled is not None:
            ch.is_enabled = is_enabled
        if clean_secret is not None:
            secret_purpose = (
                _WEBHOOK_SECRET_PURPOSE
                if ch.channel_type == "WEBHOOK"
                else f"{ch.channel_type}_SECRET"
            )
            ct, nonce, kv, purpose = _encrypt_channel_secret(
                channel_id=ch.id,
                scope="TENANT",
                tenant_id=tenant_ctx.tenant_id,
                secret_plaintext=clean_secret,
                secret_purpose=secret_purpose,
                settings=settings,
            )
            ch.secret_ciphertext = ct
            ch.secret_nonce = nonce
            ch.secret_key_version = kv
            ch.secret_purpose = purpose

        session.flush()
        session.refresh(ch)
        return ch


def list_tenant_alert_channels(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    enabled_only: bool = False,
) -> list[AlertChannel]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        stmt = select(AlertChannel).where(
            AlertChannel.scope == "TENANT",
            AlertChannel.tenant_id == tenant_ctx.tenant_id,
        )
        if enabled_only:
            stmt = stmt.where(AlertChannel.is_enabled.is_(True))
        stmt = stmt.order_by(AlertChannel.created_at.asc(), AlertChannel.id.asc())
        return list(session.scalars(stmt).all())


def get_tenant_alert_channel(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    channel_id: UUID,
) -> AlertChannel:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        ch = session.scalar(
            select(AlertChannel).where(
                AlertChannel.scope == "TENANT",
                AlertChannel.tenant_id == tenant_ctx.tenant_id,
                AlertChannel.id == channel_id,
            )
        )
        if ch is None:
            raise AuthError("Alert channel not found.", status_code=404)
        return ch


def create_platform_alert_channel(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    name: str,
    channel_type: str,
    min_severity: str = "HIGH",
    subsystems: list[str] | None = None,
    config_json: dict[str, Any] | None = None,
    secret_plaintext: str | None = None,
    is_enabled: bool = True,
    created_by_user_id: UUID | None = None,
) -> AlertChannel:
    """Create a PLATFORM-scoped alert channel under platform-admin RLS mode."""
    clean_name = name.strip()
    if not clean_name or len(clean_name) > 120:
        raise AlertConfigurationError("Channel name must be 1–120 characters.")
    clean_secret = secret_plaintext.strip() if secret_plaintext else None
    clean_subs, clean_cfg = _validate_channel_config(
        channel_type=channel_type,
        min_severity=min_severity,
        subsystems=subsystems,
        config_json=config_json,
        has_secret=clean_secret is not None,
        settings=settings,
    )
    channel_id = uuid4()
    ct: bytes | None = None
    nonce: bytes | None = None
    kv: int | None = None
    purpose: str | None = None
    if clean_secret is not None:
        secret_purpose = (
            _WEBHOOK_SECRET_PURPOSE if channel_type == "WEBHOOK" else f"{channel_type}_SECRET"
        )
        ct, nonce, kv, purpose = _encrypt_channel_secret(
            channel_id=channel_id,
            scope="PLATFORM",
            tenant_id=None,
            secret_plaintext=clean_secret,
            secret_purpose=secret_purpose,
            settings=settings,
        )

    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        ch = AlertChannel(
            id=channel_id,
            scope="PLATFORM",
            tenant_id=None,
            name=clean_name,
            channel_type=channel_type,
            is_enabled=is_enabled,
            min_severity=min_severity,
            subsystems_json=clean_subs,
            config_json=clean_cfg,
            secret_ciphertext=ct,
            secret_nonce=nonce,
            secret_key_version=kv,
            secret_purpose=purpose,
            created_by_user_id=created_by_user_id,
        )
        session.add(ch)
        session.flush()
        session.refresh(ch)
        return ch


def update_platform_alert_channel(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    channel_id: UUID,
    name: str | None = None,
    min_severity: str | None = None,
    subsystems: list[str] | None = None,
    config_json: dict[str, Any] | None = None,
    secret_plaintext: str | None = None,
    is_enabled: bool | None = None,
) -> AlertChannel:
    """Update a PLATFORM-scoped alert channel under platform-admin RLS mode."""
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        ch = session.scalar(
            select(AlertChannel)
            .where(
                AlertChannel.scope == "PLATFORM",
                AlertChannel.tenant_id.is_(None),
                AlertChannel.id == channel_id,
            )
            .with_for_update()
        )
        if ch is None:
            raise AuthError("Platform alert channel not found.", status_code=404)

        eff_name = name.strip() if name is not None else ch.name
        if not eff_name or len(eff_name) > 120:
            raise AlertConfigurationError("Channel name must be 1–120 characters.")
        eff_min_sev = min_severity if min_severity is not None else ch.min_severity
        eff_subs = subsystems if subsystems is not None else list(ch.subsystems_json)
        eff_cfg = config_json if config_json is not None else dict(ch.config_json)
        clean_secret = secret_plaintext.strip() if secret_plaintext else None
        has_secret = clean_secret is not None or ch.secret_ciphertext is not None

        valid_subs, valid_cfg = _validate_channel_config(
            channel_type=ch.channel_type,
            min_severity=eff_min_sev,
            subsystems=eff_subs,
            config_json=eff_cfg,
            has_secret=has_secret,
            settings=settings,
        )

        ch.name = eff_name
        ch.min_severity = eff_min_sev
        ch.subsystems_json = valid_subs
        ch.config_json = valid_cfg
        if is_enabled is not None:
            ch.is_enabled = is_enabled
        if clean_secret is not None:
            secret_purpose = (
                _WEBHOOK_SECRET_PURPOSE
                if ch.channel_type == "WEBHOOK"
                else f"{ch.channel_type}_SECRET"
            )
            ct, nonce, kv, purpose = _encrypt_channel_secret(
                channel_id=ch.id,
                scope="PLATFORM",
                tenant_id=None,
                secret_plaintext=clean_secret,
                secret_purpose=secret_purpose,
                settings=settings,
            )
            ch.secret_ciphertext = ct
            ch.secret_nonce = nonce
            ch.secret_key_version = kv
            ch.secret_purpose = purpose

        session.flush()
        session.refresh(ch)
        return ch


def list_platform_alert_channels(
    session_factory: sessionmaker[Session],
    *,
    enabled_only: bool = False,
) -> list[AlertChannel]:
    """List PLATFORM-scoped alert channels only (never returns tenant channels)."""
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        stmt = select(AlertChannel).where(
            AlertChannel.scope == "PLATFORM",
            AlertChannel.tenant_id.is_(None),
        )
        if enabled_only:
            stmt = stmt.where(AlertChannel.is_enabled.is_(True))
        stmt = stmt.order_by(AlertChannel.created_at.asc(), AlertChannel.id.asc())
        return list(session.scalars(stmt).all())


def get_platform_alert_channel(
    session_factory: sessionmaker[Session],
    *,
    channel_id: UUID,
) -> AlertChannel:
    """Fetch one PLATFORM-scoped alert channel (never returns a tenant channel)."""
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        ch = session.scalar(
            select(AlertChannel).where(
                AlertChannel.scope == "PLATFORM",
                AlertChannel.tenant_id.is_(None),
                AlertChannel.id == channel_id,
            )
        )
        if ch is None:
            raise AuthError("Platform alert channel not found.", status_code=404)
        return ch


# ---------------------------------------------------------------------------
# Atomic Incident-to-Notification Enqueueing (In-TX)
# ---------------------------------------------------------------------------
def _build_notification_payload(
    *,
    incident: OperationalIncident,
    event: IncidentEvent,
) -> dict[str, Any]:
    """Build a sanitized, secret-free notification payload from incident + event."""
    return {
        "incident_id": str(incident.id),
        "event_id": str(event.id),
        "event_type": event.event_type,
        "scope": incident.scope,
        "tenant_id": str(incident.tenant_id) if incident.tenant_id is not None else None,
        "dedup_key": incident.dedup_key,
        "source_subsystem": incident.source_subsystem,
        "category": incident.category,
        "resource_type": incident.resource_type,
        "resource_id": incident.resource_id,
        "severity": incident.severity,
        "status": incident.status,
        "title": incident.title,
        "summary": incident.summary,
        "occurrence_count": incident.occurrence_count,
        "status_before": event.status_before,
        "status_after": event.status_after,
        "occurred_at": event.created_at.isoformat() if event.created_at else None,
    }


def enqueue_notifications_for_incident_event_in_tx(
    session: Session,
    *,
    incident: OperationalIncident,
    event: IncidentEvent,
    settings: Settings,
    idempotency_key: str | None = None,
) -> dict[str, int]:
    """Atomically enqueue durable notifications for one IncidentEvent inside the caller's TX.

    - Enforces per-channel idempotency on `(scope, owner_scope_key, channel_id, idempotency_key)`.
    - Evaluates channel `min_severity`, `subsystems_json`, UTC quiet hours (CRITICAL bypasses),
      and concurrency-safe DB-backed storm suppression via `pg_advisory_xact_lock` in canonical
      `channel_id ASC` order (CRITICAL bypasses).
    - Performs zero external network I/O; commits or rolls back atomically with the IncidentEvent.
    """
    counts = {"enqueued": 0, "suppressed_quiet_hours": 0, "suppressed_storm": 0, "deduplicated": 0}
    if event.event_type not in ALERTABLE_EVENT_TYPES:
        return counts

    owner_key = incident.tenant_id or UUID(int=0)
    idem_key = idempotency_key or f"incident:{incident.id}:event:{event.id}"
    db_now = _db_clock_now(session)
    inc_sev_rank = _SEVERITY_RANK.get(incident.severity, 0)
    is_critical = incident.severity == "CRITICAL"

    channels = list(
        session.scalars(
            select(AlertChannel)
            .where(
                AlertChannel.scope == incident.scope,
                AlertChannel.owner_scope_key == owner_key,
                AlertChannel.is_enabled.is_(True),
            )
            .order_by(AlertChannel.id.asc())
        ).all()
    )
    if not channels:
        return counts

    payload = _build_notification_payload(incident=incident, event=event)
    storm_window_sec = max(1, settings.alert_storm_window_seconds)
    storm_limit = max(1, settings.alert_storm_max_notifications_per_channel)

    for ch in channels:
        if inc_sev_rank < _SEVERITY_RANK.get(ch.min_severity, 0):
            continue
        if ch.subsystems_json and incident.source_subsystem not in ch.subsystems_json:
            continue

        # Serialize per-channel storm check + insert across concurrent transactions.
        _acquire_storm_advisory_lock(
            session,
            scope=incident.scope,
            owner_key=owner_key,
            channel_id=ch.id,
        )

        # Determine initial status: quiet hours -> storm limit -> PENDING.
        # CRITICAL notifications always bypass both quiet hours and storm suppression.
        status = "PENDING"
        last_error: str | None = None
        if not is_critical and is_in_quiet_hours(ch.config_json, now_utc=db_now):
            status = "SUPPRESSED"
            last_error = "Suppressed by channel quiet hours (UTC)."
        elif not is_critical:
            recent_count = int(
                session.scalar(
                    select(func.count(IncidentNotification.id)).where(
                        IncidentNotification.scope == incident.scope,
                        IncidentNotification.owner_scope_key == owner_key,
                        IncidentNotification.channel_id == ch.id,
                        IncidentNotification.status.in_(STORM_COUNTED_STATUSES),
                        IncidentNotification.created_at
                        >= text("clock_timestamp() - make_interval(secs => :sec)").bindparams(
                            sec=storm_window_sec
                        ),
                    )
                )
                or 0
            )
            if recent_count >= storm_limit:
                status = "SUPPRESSED"
                last_error = "Suppressed by channel storm limit."

        stmt = (
            pg_insert(IncidentNotification)
            .values(
                id=uuid4(),
                scope=incident.scope,
                tenant_id=incident.tenant_id,
                incident_id=incident.id,
                channel_id=ch.id,
                event_type=event.event_type,
                idempotency_key=idem_key,
                status=status,
                payload_json=payload,
                attempts=0,
                max_attempts=settings.alert_notification_max_attempts,
                next_attempt_at=db_now,
                delivery_epoch=0,
                last_error=last_error,
                created_at=db_now,
                updated_at=db_now,
            )
            .on_conflict_do_nothing(
                constraint="uq_incident_notifications_owner_channel_idem",
            )
            .returning(IncidentNotification.id)
        )
        inserted_id = session.execute(stmt).scalar_one_or_none()
        if inserted_id is None:
            counts["deduplicated"] += 1
        elif status == "PENDING":
            counts["enqueued"] += 1
        elif last_error == "Suppressed by channel quiet hours (UTC).":
            counts["suppressed_quiet_hours"] += 1
        else:
            counts["suppressed_storm"] += 1

    return counts
