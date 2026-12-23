"""Milestone 11.7.4.5 tests: in-app NOC inbox, shared read-state, SMS stub & audit queries."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformWorkerContext,
    VerifiedTenantContext,
    tenant_scoped_transaction,
)
from app.modules.identity.models import TenantMembership, User
from app.modules.identity.service import AuthError
from app.modules.monitoring.alert_adapters import deliver_sms_notification
from app.modules.monitoring.alerting_service import (
    ClaimedNotification,
    DeliveryOutcome,
    create_platform_alert_channel,
    create_tenant_alert_channel,
    deliver_platform_notifications,
    deliver_tenant_notifications,
    list_platform_in_app_notifications,
    list_platform_incident_notifications,
    list_tenant_in_app_notifications,
    list_tenant_incident_notifications,
    mark_platform_in_app_notification_read,
    mark_tenant_in_app_notification_read,
)
from app.modules.monitoring.health_service import ComponentHealth
from app.modules.monitoring.incident_service import (
    SignalDraft,
    detect_platform_incidents,
    upsert_incident_from_signal_in_tx,
)
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def m11_7_4_5_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=6, max_overflow=6)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.7.4.5 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_7_4_5_session_factory(m11_7_4_5_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_7_4_5_engine)


def _make_settings(**overrides: Any) -> Settings:
    base = get_settings()
    kwargs: dict[str, Any] = {
        "database_url": base.database_url,
        "redis_url": base.redis_url,
        "app_secret_key": "test-secret-key-at-least-32-bytes-long-012345",
    }
    kwargs.update(overrides)
    return Settings(**kwargs)


def _create_tenant(session_factory: sessionmaker[Session], prefix: str) -> UUID:
    suffix = uuid4().hex[:8]
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        t = Tenant(name=f"{prefix}-{suffix}", slug=f"{prefix}-{suffix}", status="ACTIVE")
        session.add(t)
        session.flush()
        return t.id


def _create_user(
    session_factory: sessionmaker[Session],
    prefix: str,
    *,
    tenant_id: UUID | None = None,
) -> UUID:
    suffix = uuid4().hex[:8]
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        u = User(
            email=f"{prefix}-{suffix}@wiflow.test",
            full_name=f"Operator {suffix}",
            password_hash="not-used",
            is_active=True,
            email_verified_at=datetime.now(UTC),
        )
        session.add(u)
        session.flush()
        if tenant_id is not None:
            session.add(TenantMembership(tenant_id=tenant_id, user_id=u.id, status="ACTIVE"))
            session.flush()
        return u.id


def test_m11_7_4_5_in_app_shared_noc_inbox_read_state_and_cross_scope_isolation(
    m11_7_4_5_session_factory: sessionmaker[Session],
) -> None:
    """Verify IN_APP enqueue != delivery, shared NOC read-state, idempotency, & RLS isolation."""
    settings = _make_settings()
    tid_a = _create_tenant(m11_7_4_5_session_factory, "m11745-a")
    tid_b = _create_tenant(m11_7_4_5_session_factory, "m11745-b")
    user_a1 = _create_user(m11_7_4_5_session_factory, "op-a1", tenant_id=tid_a)
    user_a2 = _create_user(m11_7_4_5_session_factory, "op-a2", tenant_id=tid_a)
    user_b = _create_user(m11_7_4_5_session_factory, "op-b", tenant_id=tid_b)
    plat_admin = _create_user(m11_7_4_5_session_factory, "plat-admin")

    ctx_a1 = VerifiedTenantContext(tenant_id=tid_a, user_id=user_a1, membership_id=uuid4())
    ctx_a2 = VerifiedTenantContext(tenant_id=tid_a, user_id=user_a2, membership_id=uuid4())
    ctx_b = VerifiedTenantContext(tenant_id=tid_b, user_id=user_b, membership_id=uuid4())

    create_tenant_alert_channel(
        m11_7_4_5_session_factory,
        settings=settings,
        tenant_ctx=ctx_a1,
        name="Tenant NOC Inbox",
        channel_type="IN_APP",
        min_severity="MEDIUM",
    )

    with tenant_scoped_transaction(m11_7_4_5_session_factory, ctx_a1) as session:
        inc_a, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid_a,
                dedup_key=f"inapp-a-{uuid4().hex[:8]}",
                source_subsystem="QUEUE",
                category="outbox_processing_delayed",
                resource_type="outbox_event",
                resource_id="ev-1",
                severity="MEDIUM",
                title="Outbox delayed",
                summary="Outbox event delayed.",
                evidence_json={},
            ),
            settings=settings,
        )
        inc_a_id = inc_a.id

    # Before delivery worker runs: notification is PENDING, so inbox MUST be empty (enqueue!=SENT).
    assert list_tenant_in_app_notifications(m11_7_4_5_session_factory, tenant_ctx=ctx_a1) == []
    audit_before = list_tenant_incident_notifications(
        m11_7_4_5_session_factory, tenant_ctx=ctx_a1, incident_id=inc_a_id
    )
    assert len(audit_before) == 1 and audit_before[0].status == "PENDING"

    # Deliver -> publishes to in-app inbox (SENT).
    res = deliver_tenant_notifications(
        m11_7_4_5_session_factory, settings=settings, tenant_ctx=ctx_a1
    )
    assert res["sent"] == 1

    unread_a1 = list_tenant_in_app_notifications(
        m11_7_4_5_session_factory, tenant_ctx=ctx_a1, unread_only=True
    )
    assert len(unread_a1) == 1
    notif_a_id = unread_a1[0].id
    assert unread_a1[0].read_at is None and unread_a1[0].sent_at is not None

    # User A1 marks it read -> shared NOC inbox read-state records A1's timestamp & user_id.
    read_1 = mark_tenant_in_app_notification_read(
        m11_7_4_5_session_factory, tenant_ctx=ctx_a1, notification_id=notif_a_id
    )
    assert read_1.read_at is not None and read_1.read_by_user_id == user_a1
    first_read_at = read_1.read_at

    # User A2 (same tenant) sees it as already read, and calling mark_read again is idempotent
    # (does not overwrite user_a1's original read_at / read_by_user_id).
    assert (
        list_tenant_in_app_notifications(
            m11_7_4_5_session_factory, tenant_ctx=ctx_a2, unread_only=True
        )
        == []
    )
    read_2 = mark_tenant_in_app_notification_read(
        m11_7_4_5_session_factory, tenant_ctx=ctx_a2, notification_id=notif_a_id
    )
    assert read_2.read_at == first_read_at and read_2.read_by_user_id == user_a1

    # Cross-tenant isolation: Tenant B cannot see or mark read Tenant A's notification.
    assert list_tenant_in_app_notifications(m11_7_4_5_session_factory, tenant_ctx=ctx_b) == []
    with pytest.raises(AuthError):
        mark_tenant_in_app_notification_read(
            m11_7_4_5_session_factory, tenant_ctx=ctx_b, notification_id=notif_a_id
        )

    # Platform IN_APP inbox & isolation from tenant notifications.
    p_ch = create_platform_alert_channel(
        m11_7_4_5_session_factory,
        settings=settings,
        name=f"Platform Inbox {uuid4().hex[:6]}",
        channel_type="IN_APP",
        min_severity="HIGH",
    )
    wctx = VerifiedPlatformWorkerContext(
        worker_name="m11745-worker", task_name="deliver_platform_notifications"
    )
    comp = f"redis-m11745-{uuid4().hex[:6]}"
    try:
        detect_platform_incidents(
            m11_7_4_5_session_factory,
            settings=settings,
            worker_ctx=wctx,
            component_health=[
                ComponentHealth(
                    name=comp,
                    status="UNAVAILABLE",
                    latency_ms=10.0,
                    last_successful_check=None,
                    error="down",
                )
            ],
        )
        total_sent = 0
        for _ in range(20):
            p_res = deliver_platform_notifications(
                m11_7_4_5_session_factory, settings=settings, worker_ctx=wctx, batch_size=100
            )
            total_sent += int(p_res["sent"])
            if p_res["claimed"] == 0:
                break
        assert total_sent >= 1

        plat_inbox = list_platform_in_app_notifications(
            m11_7_4_5_session_factory, unread_only=True
        )
        assert len(plat_inbox) >= 1
        assert all(n.scope == "PLATFORM" and n.tenant_id is None for n in plat_inbox)
        plat_nid = plat_inbox[0].id

        # Platform mark_read works on platform notification and rejects tenant notification IDs.
        p_read = mark_platform_in_app_notification_read(
            m11_7_4_5_session_factory, notification_id=plat_nid, actor_user_id=plat_admin
        )
        assert p_read.read_at is not None and p_read.read_by_user_id == plat_admin
        with pytest.raises(AuthError):
            mark_platform_in_app_notification_read(
                m11_7_4_5_session_factory, notification_id=notif_a_id, actor_user_id=plat_admin
            )
        # Tenant cannot mark read a PLATFORM notification.
        with pytest.raises(AuthError):
            mark_tenant_in_app_notification_read(
                m11_7_4_5_session_factory, tenant_ctx=ctx_a1, notification_id=plat_nid
            )
        plat_audit = list_platform_incident_notifications(m11_7_4_5_session_factory)
        assert any(n.id == plat_nid for n in plat_audit)
        assert all(n.scope == "PLATFORM" for n in plat_audit)
    finally:
        with m11_7_4_5_session_factory() as session, session.begin():
            session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
            session.execute(
                text("UPDATE public.alert_channels SET is_enabled = false WHERE id = :cid"),
                {"cid": p_ch.id},
            )


def test_m11_7_4_5_sms_stub_never_sent_and_pluggable_sms_adapter_contract(
    m11_7_4_5_session_factory: sessionmaker[Session],
) -> None:
    """Verify SMS stub transitions to DEAD_LETTER (never SENT) & pluggable SmsAlertAdapter works."""
    settings = _make_settings()
    tid = _create_tenant(m11_7_4_5_session_factory, "m11745-sms")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))

    create_tenant_alert_channel(
        m11_7_4_5_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="Ops SMS",
        channel_type="SMS",
        min_severity="MEDIUM",
        config_json={"recipients": ["+254700000010"]},
    )
    with tenant_scoped_transaction(m11_7_4_5_session_factory, ctx) as session:
        inc, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid,
                dedup_key=f"sms-e2e-{uuid4().hex[:8]}",
                source_subsystem="QUEUE",
                category="outbox_processing_delayed",
                resource_type="outbox_event",
                resource_id="sms-1",
                severity="HIGH",
                title="Stuck queue",
                summary="Queue stuck.",
                evidence_json={},
            ),
            settings=settings,
        )
        inc_id = inc.id

    # Default StubSmsAlertAdapter MUST finalize to DEAD_LETTER on attempt 1 (never SENT).
    res = deliver_tenant_notifications(
        m11_7_4_5_session_factory, settings=settings, tenant_ctx=ctx
    )
    assert res["dead_lettered"] == 1 and res["sent"] == 0
    audit = list_tenant_incident_notifications(
        m11_7_4_5_session_factory, tenant_ctx=ctx, incident_id=inc_id
    )
    assert len(audit) == 1
    assert audit[0].status == "DEAD_LETTER"
    assert audit[0].attempts == 1
    assert audit[0].sent_at is None

    # Pluggable custom SmsAlertAdapter contract verification.
    class _RecordingSmsAdapter:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def send_sms(
            self,
            *,
            recipients: list[str],
            message: str,
            delivery_id: str,
            idempotency_key: str,
        ) -> DeliveryOutcome:
            self.calls.append(
                {
                    "recipients": recipients,
                    "message": message,
                    "delivery_id": delivery_id,
                    "idempotency_key": idempotency_key,
                }
            )
            return DeliveryOutcome(succeeded=True)

    adapter = _RecordingSmsAdapter()
    claimed = ClaimedNotification(
        notification_id=uuid4(),
        scope="TENANT",
        tenant_id=tid,
        owner_scope_key=tid,
        incident_id=inc_id,
        channel_id=uuid4(),
        channel_type="SMS",
        channel_name="Ops SMS",
        config_json={"recipients": ["+254700000010"]},
        secret_plaintext=None,
        event_type="DETECTED",
        idempotency_key="incident:1:event:1",
        payload_json={"severity": "HIGH", "title": "Router offline"},
        attempts=1,
        max_attempts=3,
        delivery_epoch=1,
        lease_token=uuid4(),
    )
    outcome = deliver_sms_notification(claimed, settings, sms_adapter=adapter)
    assert outcome.succeeded is True
    assert len(adapter.calls) == 1
    assert adapter.calls[0]["recipients"] == ["+254700000010"]
    assert adapter.calls[0]["idempotency_key"] == "incident:1:event:1"
