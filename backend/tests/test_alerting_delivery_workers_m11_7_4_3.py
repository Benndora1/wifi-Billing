"""Milestone 11.7.4.3 tests: durable delivery workers, SKIP LOCKED, lease fencing & retries."""

import threading
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

import workers.celery_app as celery_mod
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformWorkerContext,
    VerifiedTenantContext,
    platform_worker_transaction,
    tenant_scoped_transaction,
)
from app.modules.monitoring.alerting_service import (
    ClaimedNotification,
    DeliveryOutcome,
    _claim_due_notifications_in_tx,
    _finalize_notification_in_tx,
    create_platform_alert_channel,
    create_tenant_alert_channel,
    deliver_platform_notifications,
    deliver_tenant_notifications,
    update_tenant_alert_channel,
)
from app.modules.monitoring.health_service import ComponentHealth
from app.modules.monitoring.incident_service import (
    SignalDraft,
    detect_platform_incidents,
    upsert_incident_from_signal_in_tx,
)
from app.modules.monitoring.models import IncidentNotification
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def m11_7_4_3_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=8, max_overflow=8)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.7.4.3 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_7_4_3_session_factory(m11_7_4_3_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_7_4_3_engine)


def _make_settings(**overrides: Any) -> Settings:
    base = get_settings()
    kwargs: dict[str, Any] = {
        "database_url": base.database_url,
        "redis_url": base.redis_url,
        "app_secret_key": "test-secret-key-at-least-32-bytes-long-012345",
        "alert_delivery_lease_ttl_seconds": 30,
        "alert_delivery_retry_base_seconds": 5,
        "alert_delivery_retry_max_seconds": 60,
        "alert_notification_max_attempts": 3,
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


def _seed_incident(
    session_factory: sessionmaker[Session],
    ctx: VerifiedTenantContext,
    settings: Settings,
    *,
    severity: str = "MEDIUM",
    dedup_suffix: str = "",
) -> UUID:
    with tenant_scoped_transaction(session_factory, ctx) as session:
        inc, _ = upsert_incident_from_signal_in_tx(
            session,
            draft=SignalDraft(
                scope="TENANT",
                tenant_id=ctx.tenant_id,
                dedup_key=f"m11743-{dedup_suffix}-{uuid4().hex[:8]}",
                source_subsystem="QUEUE",
                category="outbox_processing_delayed",
                resource_type="outbox_event",
                resource_id=str(uuid4()),
                severity=severity,
                title=f"Incident {dedup_suffix}",
                summary="Test incident for M11.7.4.3 delivery.",
                evidence_json={},
            ),
            settings=settings,
        )
        return inc.id


def test_m11_7_4_3_concurrent_skip_locked_claim_and_stale_worker_lease_fencing(
    m11_7_4_3_session_factory: sessionmaker[Session],
) -> None:
    """Verify SKIP LOCKED zero double-delivery + lease expiry takeover + stale TX2 refusal."""
    settings = _make_settings()
    tid = _create_tenant(m11_7_4_3_session_factory, "m11743-conc")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))

    create_tenant_alert_channel(
        m11_7_4_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="Concurrent Hook",
        channel_type="WEBHOOK",
        min_severity="MEDIUM",
        config_json={"url": "https://hooks.example.com/conc"},
        secret_plaintext="whsec_conc_secret_123",
    )
    _seed_incident(m11_7_4_3_session_factory, ctx, settings, dedup_suffix="skip-lock")

    # 1. Two concurrent workers race to claim the single PENDING notification ->
    #    FOR UPDATE SKIP LOCKED guarantees EXACTLY 1 worker claims & delivers it!
    dispatched_ids: list[UUID] = []
    disp_lock = threading.Lock()
    barrier = threading.Barrier(2)
    results: list[dict[str, Any]] = []
    errors: list[BaseException] = []

    def _recording_dispatcher(claimed: ClaimedNotification, _s: Settings) -> DeliveryOutcome:
        with disp_lock:
            dispatched_ids.append(claimed.notification_id)
        return DeliveryOutcome(succeeded=True, http_status=200)

    def _worker() -> None:
        try:
            barrier.wait(timeout=5)
            r = deliver_tenant_notifications(
                m11_7_4_3_session_factory,
                settings=settings,
                tenant_ctx=ctx,
                dispatcher=_recording_dispatcher,
            )
            with disp_lock:
                results.append(r)
        except BaseException as exc:  # pragma: no cover
            with disp_lock:
                errors.append(exc)

    t1 = threading.Thread(target=_worker)
    t2 = threading.Thread(target=_worker)
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)
    assert not errors, f"Concurrent delivery failed: {errors}"
    assert sum(r["claimed"] for r in results) == 1
    assert sum(r["sent"] for r in results) == 1
    assert len(dispatched_ids) == 1

    # 2. Lease expiry takeover & stale TX2 fencing:
    #    Worker 1 claims notification, pauses during external I/O; lease expires; Worker 2
    #    takes over and delivers SENT (epoch=2); Worker 1 resumes with a failure outcome ->
    #    TX2 fencing MUST reject Worker 1 (lease_lost=1) and preserve Worker 2's SENT state!
    inc2_id = _seed_incident(m11_7_4_3_session_factory, ctx, settings, dedup_suffix="fence")
    w1_entered = threading.Event()
    w2_done = threading.Event()
    w1_result: list[dict[str, Any]] = []
    w2_result: list[dict[str, Any]] = []

    def _slow_w1_dispatcher(claimed: ClaimedNotification, _s: Settings) -> DeliveryOutcome:
        w1_entered.set()
        w2_done.wait(timeout=10)
        return DeliveryOutcome(
            succeeded=False, permanent_failure=True, http_status=500, error="Stale worker error"
        )

    def _fast_w2_dispatcher(claimed: ClaimedNotification, _s: Settings) -> DeliveryOutcome:
        assert claimed.delivery_epoch == 2
        return DeliveryOutcome(succeeded=True, http_status=202)

    def _run_w1() -> None:
        w1_result.append(
            deliver_tenant_notifications(
                m11_7_4_3_session_factory,
                settings=settings,
                tenant_ctx=ctx,
                dispatcher=_slow_w1_dispatcher,
            )
        )

    tw1 = threading.Thread(target=_run_w1)
    tw1.start()
    assert w1_entered.wait(timeout=5)

    # Expire Worker 1's lease in PostgreSQL so Worker 2 can legitimately take over.
    with tenant_scoped_transaction(m11_7_4_3_session_factory, ctx) as session:
        n_row = session.scalar(
            select(IncidentNotification).where(IncidentNotification.incident_id == inc2_id)
        )
        assert n_row is not None and n_row.status == "PROCESSING"
        n_row.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)
        session.flush()

    w2_result.append(
        deliver_tenant_notifications(
            m11_7_4_3_session_factory,
            settings=settings,
            tenant_ctx=ctx,
            dispatcher=_fast_w2_dispatcher,
        )
    )
    w2_done.set()
    tw1.join(timeout=15)

    assert w2_result[0]["sent"] == 1
    assert w1_result[0]["lease_lost"] == 1
    assert w1_result[0]["dead_lettered"] == 0

    with tenant_scoped_transaction(m11_7_4_3_session_factory, ctx) as session:
        final_row = session.scalar(
            select(IncidentNotification).where(IncidentNotification.incident_id == inc2_id)
        )
        assert final_row is not None
        assert final_row.status == "SENT"
        assert final_row.delivery_epoch == 2
        assert final_row.last_http_status == 202
        assert final_row.last_error is None


def test_m11_7_4_3_retry_backoff_dead_letter_channel_changes_and_claim_time_quiet_hours(
    m11_7_4_3_session_factory: sessionmaker[Session],
) -> None:
    """Verify transient->RETRY->DEAD_LETTER, permanent->DEAD_LETTER, channel edits, & claim QH."""
    settings = _make_settings(
        alert_notification_max_attempts=2,
        alert_delivery_retry_base_seconds=10,
    )
    tid = _create_tenant(m11_7_4_3_session_factory, "m11743-pol")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))

    ch = create_tenant_alert_channel(
        m11_7_4_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="Retry Hook",
        channel_type="WEBHOOK",
        min_severity="MEDIUM",
        config_json={"url": "https://hooks.example.com/v1"},
        secret_plaintext="whsec_v1_secret",
    )

    # 1. Transient failure -> RETRY_SCHEDULED (attempt 1/2), then attempt 2/2 -> DEAD_LETTER.
    #    Also update URL and rotate secret BEFORE attempt 2 and prove TX1 passes updated values!
    inc_retry = _seed_incident(m11_7_4_3_session_factory, ctx, settings, dedup_suffix="retry")
    seen_configs: list[tuple[str, str | None]] = []

    def _transient_fail(claimed: ClaimedNotification, _s: Settings) -> DeliveryOutcome:
        seen_configs.append((str(claimed.config_json.get("url")), claimed.secret_plaintext))
        return DeliveryOutcome(
            succeeded=False, permanent_failure=False, http_status=503, error="Service unavailable"
        )

    r1 = deliver_tenant_notifications(
        m11_7_4_3_session_factory, settings=settings, tenant_ctx=ctx, dispatcher=_transient_fail
    )
    assert r1["retry_scheduled"] == 1
    assert seen_configs[-1] == ("https://hooks.example.com/v1", "whsec_v1_secret")

    # Update channel URL & rotate secret while notification is RETRY_SCHEDULED!
    update_tenant_alert_channel(
        m11_7_4_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        channel_id=ch.id,
        config_json={"url": "https://hooks.example.com/v2"},
        secret_plaintext="whsec_v2_rotated",
    )
    with tenant_scoped_transaction(m11_7_4_3_session_factory, ctx) as session:
        n = session.scalar(
            select(IncidentNotification).where(IncidentNotification.incident_id == inc_retry)
        )
        assert n is not None and n.status == "RETRY_SCHEDULED"
        n.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        session.flush()

    r2 = deliver_tenant_notifications(
        m11_7_4_3_session_factory, settings=settings, tenant_ctx=ctx, dispatcher=_transient_fail
    )
    assert r2["dead_lettered"] == 1
    assert seen_configs[-1] == ("https://hooks.example.com/v2", "whsec_v2_rotated")

    # 2. Permanent failure (e.g. HTTP 400) goes straight to DEAD_LETTER on attempt 1 (no retries).
    inc_perm = _seed_incident(m11_7_4_3_session_factory, ctx, settings, dedup_suffix="perm")
    r_perm = deliver_tenant_notifications(
        m11_7_4_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        dispatcher=lambda _c, _s: DeliveryOutcome(
            succeeded=False, permanent_failure=True, http_status=400, error="Bad payload"
        ),
    )
    assert r_perm["dead_lettered"] == 1
    with tenant_scoped_transaction(m11_7_4_3_session_factory, ctx) as session:
        np = session.scalar(
            select(IncidentNotification).where(IncidentNotification.incident_id == inc_perm)
        )
        assert np is not None and np.status == "DEAD_LETTER" and np.attempts == 1

    # 3. Claim-time quiet hours: enqueue MEDIUM when QH disabled, then enable QH covering now,
    #    then claim -> MUST defer MEDIUM (RETRY_SCHEDULED, attempts=0) while CRITICAL delivers!
    inc_qh_med = _seed_incident(
        m11_7_4_3_session_factory, ctx, settings, severity="MEDIUM", dedup_suffix="qh-med"
    )
    inc_qh_crit = _seed_incident(
        m11_7_4_3_session_factory, ctx, settings, severity="CRITICAL", dedup_suffix="qh-crit"
    )
    cur_h = datetime.now(UTC).hour
    update_tenant_alert_channel(
        m11_7_4_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        channel_id=ch.id,
        config_json={
            "url": "https://hooks.example.com/v2",
            "quiet_hours": {
                "enabled": True,
                "start_hour_utc": cur_h,
                "end_hour_utc": (cur_h + 2) % 24,
            },
        },
    )
    r_qh = deliver_tenant_notifications(
        m11_7_4_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        dispatcher=lambda _c, _s: DeliveryOutcome(succeeded=True, http_status=200),
    )
    assert r_qh["deferred_quiet_hours"] == 1
    assert r_qh["sent"] == 1
    with tenant_scoped_transaction(m11_7_4_3_session_factory, ctx) as session:
        n_med = session.scalar(
            select(IncidentNotification).where(IncidentNotification.incident_id == inc_qh_med)
        )
        n_crit = session.scalar(
            select(IncidentNotification).where(IncidentNotification.incident_id == inc_qh_crit)
        )
        assert n_med is not None and n_med.status == "RETRY_SCHEDULED"
        assert n_med.attempts == 0 and n_med.next_attempt_at > datetime.now(UTC)
        assert n_med.last_error == "Deferred by channel quiet hours (UTC)."
        assert n_crit is not None and n_crit.status == "SENT"

    # 4. Channel disabled after enqueue -> TX1 suppresses queued notification without delivery.
    update_tenant_alert_channel(
        m11_7_4_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        channel_id=ch.id,
        config_json={"url": "https://hooks.example.com/v2", "quiet_hours": {"enabled": False}},
    )
    inc_dis = _seed_incident(m11_7_4_3_session_factory, ctx, settings, dedup_suffix="disabled")
    update_tenant_alert_channel(
        m11_7_4_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        channel_id=ch.id,
        is_enabled=False,
    )
    dispatched_on_disabled = 0

    def _should_not_run(_c: ClaimedNotification, _s: Settings) -> DeliveryOutcome:
        nonlocal dispatched_on_disabled
        dispatched_on_disabled += 1
        return DeliveryOutcome(succeeded=True)

    r_dis = deliver_tenant_notifications(
        m11_7_4_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        dispatcher=_should_not_run,
    )
    assert r_dis["suppressed_disabled"] == 1
    assert dispatched_on_disabled == 0
    with tenant_scoped_transaction(m11_7_4_3_session_factory, ctx) as session:
        n_dis = session.scalar(
            select(IncidentNotification).where(IncidentNotification.incident_id == inc_dis)
        )
        assert n_dis is not None and n_dis.status == "SUPPRESSED"


def test_m11_7_4_3_platform_worker_delivery_strictly_isolated_from_tenant_notifications(
    m11_7_4_3_session_factory: sessionmaker[Session],
) -> None:
    """Verify deliver_platform_notifications uses platform_worker_transaction only."""
    settings = _make_settings()
    tid = _create_tenant(m11_7_4_3_session_factory, "m11743-iso")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))

    create_tenant_alert_channel(
        m11_7_4_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="Tenant Inbox",
        channel_type="IN_APP",
        min_severity="LOW",
    )
    inc_t = _seed_incident(m11_7_4_3_session_factory, ctx, settings, dedup_suffix="iso-t")

    p_ch = create_platform_alert_channel(
        m11_7_4_3_session_factory,
        settings=settings,
        name=f"Platform Inbox {uuid4().hex[:6]}",
        channel_type="IN_APP",
        min_severity="HIGH",
    )
    wctx = VerifiedPlatformWorkerContext(
        worker_name="m11743-plat-worker", task_name="deliver_platform_notifications"
    )
    comp = f"redis-m11743-{uuid4().hex[:6]}"
    try:
        detect_platform_incidents(
            m11_7_4_3_session_factory,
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

        # Drain due PLATFORM batches (shared test DB may hold prior pending platform rows)
        # while verifying that TENANT notifications are NEVER touched.
        total_sent = 0
        for _ in range(20):
            p_res = deliver_platform_notifications(
                m11_7_4_3_session_factory, settings=settings, worker_ctx=wctx, batch_size=100
            )
            total_sent += int(p_res["sent"])
            if p_res["claimed"] == 0:
                break
        assert total_sent >= 1

        # Platform notification is SENT; Tenant notification MUST still be PENDING!
        with platform_worker_transaction(m11_7_4_3_session_factory, wctx) as session:
            p_notifs = list(
                session.scalars(
                    select(IncidentNotification).where(IncidentNotification.channel_id == p_ch.id)
                ).all()
            )
            assert len(p_notifs) >= 1
            assert all(n.status == "SENT" and n.sent_at is not None for n in p_notifs)

        with tenant_scoped_transaction(m11_7_4_3_session_factory, ctx) as session:
            t_notif = session.scalar(
                select(IncidentNotification).where(IncidentNotification.incident_id == inc_t)
            )
            assert t_notif is not None and t_notif.status == "PENDING"
    finally:
        with platform_worker_transaction(m11_7_4_3_session_factory, wctx) as session:
            session.execute(
                text("UPDATE public.alert_channels SET is_enabled = false WHERE id = :cid"),
                {"cid": p_ch.id},
            )


def test_m11_7_4_3_fencing_mismatch_unsupported_adapters_and_celery_tasks(
    m11_7_4_3_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify token/epoch/expiry fencing, unsupported adapters -> DEAD_LETTER, & Celery tasks."""
    settings = _make_settings()
    tid = _create_tenant(m11_7_4_3_session_factory, "m11743-cel")
    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))

    # 1. Explicit lease_token mismatch, delivery_epoch mismatch, and lease expiry before TX2.
    create_tenant_alert_channel(
        m11_7_4_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="Fence Inbox",
        channel_type="IN_APP",
        min_severity="LOW",
    )
    _seed_incident(m11_7_4_3_session_factory, ctx, settings, dedup_suffix="fence-check")
    with tenant_scoped_transaction(m11_7_4_3_session_factory, ctx) as session:
        claimed_list, _ = _claim_due_notifications_in_tx(
            session,
            scope="TENANT",
            owner_key=tid,
            settings=settings,
            batch_size=10,
            lease_ttl_seconds=30,
        )
        assert len(claimed_list) == 1
        claimed = claimed_list[0]

    with tenant_scoped_transaction(m11_7_4_3_session_factory, ctx) as session:
        assert (
            _finalize_notification_in_tx(
                session,
                claimed=replace(claimed, lease_token=uuid4()),
                outcome=DeliveryOutcome(succeeded=True),
                settings=settings,
            )
            == "LEASE_LOST"
        )
        assert (
            _finalize_notification_in_tx(
                session,
                claimed=replace(claimed, delivery_epoch=claimed.delivery_epoch + 1),
                outcome=DeliveryOutcome(succeeded=True),
                settings=settings,
            )
            == "LEASE_LOST"
        )
        # Expire lease before TX2 -> LEASE_LOST!
        row = session.scalar(
            select(IncidentNotification).where(IncidentNotification.id == claimed.notification_id)
        )
        assert row is not None
        row.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        session.flush()
        assert (
            _finalize_notification_in_tx(
                session,
                claimed=claimed,
                outcome=DeliveryOutcome(succeeded=True),
                settings=settings,
            )
            == "LEASE_LOST"
        )

    # 2. Unsupported adapters (SMS stub, unconfigured WEBHOOK) NEVER report SENT -> DEAD_LETTER.
    sms_ch = create_tenant_alert_channel(
        m11_7_4_3_session_factory,
        settings=settings,
        tenant_ctx=ctx,
        name="SMS Stub",
        channel_type="SMS",
        min_severity="LOW",
        config_json={"recipients": ["+254700000001"]},
    )
    inc_sms = _seed_incident(m11_7_4_3_session_factory, ctx, settings, dedup_suffix="sms-stub")
    deliver_tenant_notifications(m11_7_4_3_session_factory, settings=settings, tenant_ctx=ctx)
    with tenant_scoped_transaction(m11_7_4_3_session_factory, ctx) as session:
        sms_n = session.scalar(
            select(IncidentNotification).where(
                IncidentNotification.incident_id == inc_sms,
                IncidentNotification.channel_id == sms_ch.id,
            )
        )
        assert sms_n is not None and sms_n.status == "DEAD_LETTER" and sms_n.sent_at is None

    # 3. On-demand Celery tasks: idempotent, bounded, and NO new Beat schedule entries!
    beat_tasks = {
        cfg.get("task") for cfg in (celery_mod.celery_app.conf.beat_schedule or {}).values()
    }
    assert "workers.celery_app.deliver_tenant_notifications_task" not in beat_tasks
    assert "workers.celery_app.deliver_platform_notifications_task" not in beat_tasks

    monkeypatch.setattr(celery_mod, "_worker_session_factory", m11_7_4_3_session_factory)
    monkeypatch.setattr(celery_mod, "_settings", settings)
    _seed_incident(m11_7_4_3_session_factory, ctx, settings, dedup_suffix="cel-run")

    cel_res1 = celery_mod.deliver_tenant_notifications_task(str(tid), batch_size=10)
    assert cel_res1["sent"] == 1
    # Second invocation is strictly idempotent (0 claimed, 0 sent).
    cel_res2 = celery_mod.deliver_tenant_notifications_task(str(tid), batch_size=10)
    assert cel_res2["claimed"] == 0 and cel_res2["sent"] == 0

    plat_cel = celery_mod.deliver_platform_notifications_task(batch_size=10, request_id="req-1")
    assert plat_cel["scope"] == "PLATFORM"
