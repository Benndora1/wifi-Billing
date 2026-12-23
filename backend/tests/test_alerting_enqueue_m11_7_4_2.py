"""Milestone 11.7.4.2 tests: channel CRUD, validation, atomic enqueue, quiet hours & storm."""

import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformWorkerContext,
    VerifiedTenantContext,
    platform_worker_transaction,
    tenant_scoped_transaction,
)
from app.modules.identity.service import AuthError
from app.modules.monitoring.alerting_service import (
    AlertConfigurationError,
    create_platform_alert_channel,
    create_tenant_alert_channel,
    decrypt_channel_secret,
    enqueue_notifications_for_incident_event_in_tx,
    get_platform_alert_channel,
    get_tenant_alert_channel,
    is_in_quiet_hours,
    list_platform_alert_channels,
    list_tenant_alert_channels,
    update_platform_alert_channel,
    update_tenant_alert_channel,
)
from app.modules.monitoring.health_service import ComponentHealth
from app.modules.monitoring.incident_service import (
    SignalDraft,
    detect_platform_incidents,
    detect_tenant_incidents,
    upsert_incident_from_signal_in_tx,
)
from app.modules.monitoring.models import IncidentEvent, IncidentNotification, OperationalIncident
from app.modules.payments.models import OutboxEvent
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def m11_7_4_2_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=8, max_overflow=8)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.7.4.2 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_7_4_2_session_factory(m11_7_4_2_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_7_4_2_engine)


def _make_settings(**overrides: Any) -> Settings:
    base = get_settings()
    kwargs: dict[str, Any] = {
        "database_url": base.database_url,
        "redis_url": base.redis_url,
        "app_secret_key": "test-secret-key-at-least-32-bytes-long-012345",
        "credential_encryption_key": "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE=",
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


def test_m11_7_4_2_channel_crud_validation_secret_aad_and_quiet_hours_rules(
    m11_7_4_2_session_factory: sessionmaker[Session],
) -> None:
    """Verify channel CRUD, prod HMAC rule, quiet-hours overnight/equal-hour, & tenant RLS."""
    prod_settings = _make_settings(app_env="production")
    tid_a = _create_tenant(m11_7_4_2_session_factory, "m11742-a")
    tid_b = _create_tenant(m11_7_4_2_session_factory, "m11742-b")
    ctx_a = VerifiedTenantContext(tenant_id=tid_a, user_id=UUID(int=0), membership_id=UUID(int=0))
    ctx_b = VerifiedTenantContext(tenant_id=tid_b, user_id=UUID(int=0), membership_id=UUID(int=0))

    # Production WEBHOOK without HMAC secret MUST be rejected.
    with pytest.raises(AlertConfigurationError):
        create_tenant_alert_channel(
            m11_7_4_2_session_factory,
            settings=prod_settings,
            tenant_ctx=ctx_a,
            name="Unsigned Prod Hook",
            channel_type="WEBHOOK",
            config_json={"url": "https://hooks.example.com/ops"},
            secret_plaintext=None,
        )

    # HTTP URL or private literal IP MUST be rejected.
    with pytest.raises(AlertConfigurationError):
        create_tenant_alert_channel(
            m11_7_4_2_session_factory,
            settings=prod_settings,
            tenant_ctx=ctx_a,
            name="Plain HTTP Hook",
            channel_type="WEBHOOK",
            config_json={"url": "http://hooks.example.com/ops"},
            secret_plaintext="whsec_test_123456",
        )
    with pytest.raises(AlertConfigurationError):
        create_tenant_alert_channel(
            m11_7_4_2_session_factory,
            settings=prod_settings,
            tenant_ctx=ctx_a,
            name="Loopback Hook",
            channel_type="WEBHOOK",
            config_json={"url": "https://127.0.0.1/ops"},
            secret_plaintext="whsec_test_123456",
        )

    # Equal start_hour_utc == end_hour_utc when enabled MUST be rejected.
    with pytest.raises(AlertConfigurationError):
        create_tenant_alert_channel(
            m11_7_4_2_session_factory,
            settings=prod_settings,
            tenant_ctx=ctx_a,
            name="Ambiguous QH",
            channel_type="IN_APP",
            config_json={
                "quiet_hours": {"enabled": True, "start_hour_utc": 10, "end_hour_utc": 10}
            },
        )

    # Same-day & overnight quiet-hours evaluation logic.
    same_day = {"quiet_hours": {"enabled": True, "start_hour_utc": 9, "end_hour_utc": 17}}
    assert is_in_quiet_hours(same_day, now_utc=datetime(2026, 11, 28, 9, 0, tzinfo=UTC)) is True
    assert is_in_quiet_hours(same_day, now_utc=datetime(2026, 11, 28, 16, 59, tzinfo=UTC)) is True
    assert is_in_quiet_hours(same_day, now_utc=datetime(2026, 11, 28, 17, 0, tzinfo=UTC)) is False
    overnight = {"quiet_hours": {"enabled": True, "start_hour_utc": 22, "end_hour_utc": 6}}
    assert is_in_quiet_hours(overnight, now_utc=datetime(2026, 11, 28, 23, 30, tzinfo=UTC)) is True
    assert is_in_quiet_hours(overnight, now_utc=datetime(2026, 11, 28, 3, 15, tzinfo=UTC)) is True
    assert is_in_quiet_hours(overnight, now_utc=datetime(2026, 11, 28, 6, 0, tzinfo=UTC)) is False
    assert is_in_quiet_hours(overnight, now_utc=datetime(2026, 11, 28, 14, 0, tzinfo=UTC)) is False

    # Valid production WEBHOOK with HMAC secret -> encrypted with channel-bound AAD & rotatable.
    ch = create_tenant_alert_channel(
        m11_7_4_2_session_factory,
        settings=prod_settings,
        tenant_ctx=ctx_a,
        name="Prod Webhook",
        channel_type="WEBHOOK",
        min_severity="MEDIUM",
        config_json={
            "url": "https://hooks.example.com/ops",
            "quiet_hours": {"enabled": True, "start_hour_utc": 22, "end_hour_utc": 6},
        },
        secret_plaintext="whsec_initial_secret_001",
    )
    assert ch.secret_ciphertext is not None
    assert decrypt_channel_secret(channel=ch, settings=prod_settings) == "whsec_initial_secret_001"

    updated = update_tenant_alert_channel(
        m11_7_4_2_session_factory,
        settings=prod_settings,
        tenant_ctx=ctx_a,
        channel_id=ch.id,
        secret_plaintext="whsec_rotated_secret_002",
        min_severity="HIGH",
    )
    assert updated.min_severity == "HIGH"
    assert decrypt_channel_secret(channel=updated, settings=prod_settings) == (
        "whsec_rotated_secret_002"
    )

    # Cross-tenant isolation: Tenant B cannot read or list Tenant A's channel.
    assert list_tenant_alert_channels(m11_7_4_2_session_factory, tenant_ctx=ctx_b) == []
    with pytest.raises(AuthError):
        get_tenant_alert_channel(m11_7_4_2_session_factory, tenant_ctx=ctx_b, channel_id=ch.id)

    # Platform channel CRUD (create, list, get, update + secret rotation) & tenant isolation:
    p_ch = create_platform_alert_channel(
        m11_7_4_2_session_factory,
        settings=prod_settings,
        name=f"Platform Hook {uuid4().hex[:6]}",
        channel_type="WEBHOOK",
        min_severity="HIGH",
        config_json={"url": "https://hooks.example.com/platform"},
        secret_plaintext="whsec_platform_init_001",
    )
    assert get_platform_alert_channel(m11_7_4_2_session_factory, channel_id=p_ch.id).id == p_ch.id
    listed_p = list_platform_alert_channels(m11_7_4_2_session_factory)
    assert any(c.id == p_ch.id for c in listed_p)
    assert all(c.scope == "PLATFORM" and c.tenant_id is None for c in listed_p)

    p_updated = update_platform_alert_channel(
        m11_7_4_2_session_factory,
        settings=prod_settings,
        channel_id=p_ch.id,
        min_severity="CRITICAL",
        secret_plaintext="whsec_platform_rot_002",
        is_enabled=False,
    )
    assert p_updated.min_severity == "CRITICAL" and p_updated.is_enabled is False
    assert decrypt_channel_secret(channel=p_updated, settings=prod_settings) == (
        "whsec_platform_rot_002"
    )
    # Platform get/update MUST NOT return or modify a TENANT channel, and tenant MUST NOT see it.
    with pytest.raises(AuthError):
        get_platform_alert_channel(m11_7_4_2_session_factory, channel_id=ch.id)
    with pytest.raises(AuthError):
        get_tenant_alert_channel(m11_7_4_2_session_factory, tenant_ctx=ctx_a, channel_id=p_ch.id)
    with pytest.raises(AuthError):
        update_tenant_alert_channel(
            m11_7_4_2_session_factory,
            settings=prod_settings,
            tenant_ctx=ctx_a,
            channel_id=p_ch.id,
            min_severity="LOW",
        )


def test_m11_7_4_2_atomic_enqueue_rollback_multi_channel_and_platform_isolation(
    m11_7_4_2_session_factory: sessionmaker[Session],
) -> None:
    """Verify atomic commit/rollback of IncidentEvent + IncidentNotification, fan-out & scope."""
    settings = _make_settings(outbox_delay_threshold_seconds=60)
    tid = _create_tenant(m11_7_4_2_session_factory, "m11742-atom")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))
    now = datetime.now(UTC)

    # Create 2 tenant channels (IN_APP + WEBHOOK) -> single event must fan out to BOTH channels!
    ch1 = create_tenant_alert_channel(
        m11_7_4_2_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="Tenant NOC Inbox",
        channel_type="IN_APP",
        min_severity="MEDIUM",
    )
    ch2 = create_tenant_alert_channel(
        m11_7_4_2_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="Tenant Ops Hook",
        channel_type="WEBHOOK",
        min_severity="MEDIUM",
        config_json={"url": "https://hooks.example.com/tenant"},
        secret_plaintext="whsec_tenant_secret_abc",
    )

    # 1. Transaction rollback test: if the outer TX rolls back after upsert_incident_from_signal,
    #    NEITHER the incident/event NOR the notifications may be persisted!
    rb_key = f"rollback-test-{uuid4().hex[:8]}"
    with (
        pytest.raises(RuntimeError, match="forced-rollback"),
        tenant_scoped_transaction(m11_7_4_2_session_factory, ctx) as session,
    ):
        upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid,
                dedup_key=rb_key,
                source_subsystem="QUEUE",
                category="outbox_processing_delayed",
                resource_type="outbox_event",
                resource_id="rb-1",
                severity="MEDIUM",
                title="Rollback test",
                summary="Must roll back atomically.",
                evidence_json={},
            ),
            settings=settings,
        )
        raise RuntimeError("forced-rollback")

    with tenant_scoped_transaction(m11_7_4_2_session_factory, ctx) as session:
        assert session.scalars(select(OperationalIncident)).all() == []
        assert session.scalars(select(IncidentNotification)).all() == []

    # 2. Committed detection atomically enqueues 2 PENDING notifications (1 per channel)
    #    and never leaks channel secrets into payload_json.
    with tenant_scoped_transaction(m11_7_4_2_session_factory, ctx) as session:
        session.add(
            OutboxEvent(
                tenant_id=tid,
                event_type="payment.confirmed",
                aggregate_type="payment",
                aggregate_id="p-atom",
                payload_json={},
                status="PENDING",
                created_at=now - timedelta(seconds=180),
            )
        )
        session.flush()

    detect_tenant_incidents(m11_7_4_2_session_factory, settings=settings, tenant_ctx=ctx)
    with tenant_scoped_transaction(m11_7_4_2_session_factory, ctx) as session:
        notifs = list(session.scalars(select(IncidentNotification)).all())
        assert len(notifs) == 2
        assert {n.channel_id for n in notifs} == {ch1.id, ch2.id}
        assert all(n.status == "PENDING" and n.event_type == "DETECTED" for n in notifs)
        assert all("whsec_" not in str(n.payload_json) for n in notifs)

        # Re-invoking enqueue for the exact same IncidentEvent is strictly idempotent.
        inc = session.scalars(select(OperationalIncident)).first()
        evt = session.scalars(select(IncidentEvent)).first()
        assert inc is not None and evt is not None
        dup_counts = enqueue_notifications_for_incident_event_in_tx(
            session, incident=inc, event=evt, settings=settings
        )
        assert dup_counts["deduplicated"] == 2
        assert dup_counts["enqueued"] == 0

    # 3. Platform-scoped detection enqueues strictly PLATFORM notifications under worker RLS
    #    and never touches TENANT channels.
    p_ch = create_platform_alert_channel(
        m11_7_4_2_session_factory,
        settings=settings,
        name=f"Platform NOC {uuid4().hex[:6]}",
        channel_type="IN_APP",
        min_severity="HIGH",
    )
    wctx = VerifiedPlatformWorkerContext(
        worker_name="m11742-worker", task_name="detect_platform_incidents"
    )
    comp = f"redis-m11742-{uuid4().hex[:6]}"
    detect_platform_incidents(
        m11_7_4_2_session_factory,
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
    with platform_worker_transaction(m11_7_4_2_session_factory, wctx) as session:
        p_notifs = list(
            session.scalars(
                select(IncidentNotification).where(IncidentNotification.channel_id == p_ch.id)
            ).all()
        )
        assert len(p_notifs) >= 1
        assert all(n.scope == "PLATFORM" and n.tenant_id is None for n in p_notifs)
        # Platform worker still sees zero tenant notifications.
        assert (
            session.scalars(
                select(IncidentNotification).where(
                    IncidentNotification.channel_id.in_([ch1.id, ch2.id])
                )
            ).all()
            == []
        )


def test_m11_7_4_2_concurrent_storm_suppression_and_critical_bypass(
    m11_7_4_2_session_factory: sessionmaker[Session],
) -> None:
    """Verify barrier-synchronized concurrent storm suppression + CRITICAL bypass of QH & storm."""
    storm_limit = 3
    settings = _make_settings(
        alert_storm_window_seconds=300,
        alert_storm_max_notifications_per_channel=storm_limit,
    )
    tid = _create_tenant(m11_7_4_2_session_factory, "m11742-storm")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))

    ch_storm = create_tenant_alert_channel(
        m11_7_4_2_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="Storm Channel",
        channel_type="IN_APP",
        min_severity="LOW",
    )

    # Fire 6 concurrent barrier-synchronized MEDIUM detections on the same channel (limit = 3):
    # PostgreSQL pg_advisory_xact_lock MUST enforce EXACTLY 3 PENDING and 3 SUPPRESSED!
    n_threads = 6
    barrier = threading.Barrier(n_threads)
    errors: list[BaseException] = []
    err_lock = threading.Lock()

    def _worker(idx: int) -> None:
        try:
            barrier.wait(timeout=10)
            with tenant_scoped_transaction(m11_7_4_2_session_factory, ctx) as session:
                upsert_incident_from_signal_in_tx(
                    session,
                    draft=SignalDraft(
                        scope="TENANT",
                        tenant_id=tid,
                        dedup_key=f"storm-sig-{idx}-{uuid4().hex[:6]}",
                        source_subsystem="QUEUE",
                        category="outbox_processing_delayed",
                        resource_type="outbox_event",
                        resource_id=f"storm-{idx}",
                        severity="MEDIUM",
                        title=f"Storm signal {idx}",
                        summary="Concurrent storm test.",
                        evidence_json={},
                    ),
                    settings=settings,
                )
        except BaseException as exc:  # pragma: no cover
            with err_lock:
                errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)
    assert not errors, f"Concurrent storm workers failed: {errors}"

    with tenant_scoped_transaction(m11_7_4_2_session_factory, ctx) as session:
        rows = list(
            session.scalars(
                select(IncidentNotification).where(IncidentNotification.channel_id == ch_storm.id)
            ).all()
        )
        pending_rows = [r for r in rows if r.status == "PENDING"]
        suppressed_rows = [r for r in rows if r.status == "SUPPRESSED"]
        assert len(pending_rows) == storm_limit
        assert len(suppressed_rows) == n_threads - storm_limit
        assert all(r.last_error == "Suppressed by channel storm limit." for r in suppressed_rows)

    # Now enable quiet hours covering the current UTC hour on a second channel AND verify:
    # - MEDIUM is suppressed by quiet hours
    # - CRITICAL bypasses BOTH quiet hours AND the full storm channel!
    cur_hour = datetime.now(UTC).hour
    end_hour = (cur_hour + 2) % 24
    ch_qh = create_tenant_alert_channel(
        m11_7_4_2_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="Quiet Hours Channel",
        channel_type="IN_APP",
        min_severity="LOW",
        config_json={
            "quiet_hours": {
                "enabled": True,
                "start_hour_utc": cur_hour,
                "end_hour_utc": end_hour,
            }
        },
    )

    with tenant_scoped_transaction(m11_7_4_2_session_factory, ctx) as session:
        upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid,
                dedup_key=f"qh-med-{uuid4().hex[:6]}",
                source_subsystem="QUEUE",
                category="outbox_processing_delayed",
                resource_type="outbox_event",
                resource_id="qh-med",
                severity="MEDIUM",
                title="Medium during quiet hours",
                summary="Should be suppressed by QH.",
                evidence_json={},
            ),
            settings=settings,
        )
        crit_inc, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=tid,
                dedup_key=f"qh-crit-{uuid4().hex[:6]}",
                source_subsystem="RECOVERY",
                category="recovery_circuit_open",
                resource_type="tenant",
                resource_id=str(tid),
                severity="CRITICAL",
                title="Critical circuit open",
                summary="Must bypass both quiet hours and storm suppression.",
                evidence_json={},
            ),
            settings=settings,
        )
        crit_inc_id = crit_inc.id

    with tenant_scoped_transaction(m11_7_4_2_session_factory, ctx) as session:
        qh_notifs = list(
            session.scalars(
                select(IncidentNotification).where(IncidentNotification.channel_id == ch_qh.id)
            ).all()
        )
        by_inc = {n.incident_id: n for n in qh_notifs}
        assert len(qh_notifs) == 2
        assert by_inc[crit_inc_id].status == "PENDING"
        med_notif = [n for n in qh_notifs if n.incident_id != crit_inc_id][0]
        assert med_notif.status == "SUPPRESSED"
        assert med_notif.last_error == "Suppressed by channel quiet hours (UTC)."

        # CRITICAL also bypassed the already-full storm channel!
        storm_crit = session.scalar(
            select(IncidentNotification).where(
                IncidentNotification.channel_id == ch_storm.id,
                IncidentNotification.incident_id == crit_inc_id,
            )
        )
        assert storm_crit is not None and storm_crit.status == "PENDING"
