"""Milestone 11.6.4 tests: recovery orchestration, supersession, replays & circuit breaker."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
import redis
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.encryption import build_credential_aad, encrypt_secret
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.integrations.radius.coa import CoaDisconnectRequest, CoaDisconnectResult
from app.integrations.routers.base import RouterConnectionConfig, RouterHealthResult
from app.modules.customers.models import Customer, NetworkAccount
from app.modules.monitoring.models import RecoveryEvent, RecoveryOperation
from app.modules.monitoring.recovery_service import (
    RecoveryOperationLeaseLostError,
    RecoveryPolicyRejectedError,
    approve_dead_letter_job_replay,
    approve_failed_outbox_replay,
    cancel_recovery_operation,
    detect_and_enqueue_recovery_candidates,
    execute_recovery_operation,
    get_recovery_summary,
    list_recovery_events,
    run_tenant_recovery_sweep,
    supersede_expired_recovery_operations,
)
from app.modules.network.models import Router, RouterCredential
from app.modules.packages.models import BandwidthProfile, InternetPackage, PackageSnapshot
from app.modules.payments.models import OutboxEvent
from app.modules.subscriptions.models import ProvisioningJob, Subscription
from app.modules.tenants.models import Tenant


class _StubCoaAdapter:
    def send_disconnect(self, request: CoaDisconnectRequest) -> CoaDisconnectResult:
        return CoaDisconnectResult(outcome="ACKED", latency_ms=10, error_code=None)


class _StubRouterAdapter:
    def __init__(self) -> None:
        self.polled_hosts: list[str] = []

    def check_health(self, config: RouterConnectionConfig) -> RouterHealthResult:
        self.polled_hosts.append(config.host)
        return RouterHealthResult(
            reachable=True,
            status="ONLINE",
            latency_ms=12,
            cpu_load_pct=18,
            memory_used_pct=30,
            uptime_seconds=7200,
            reported_identity=config.expected_identity or "stub",
            reported_version="7.15",
            identity_verified=True,
            error_message=None,
        )


@pytest.fixture(scope="module")
def m11_6_4_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=6, max_overflow=6)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.6.4 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_6_4_session_factory(m11_6_4_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_6_4_engine)


def _seed_tenant_env(
    session_factory: sessionmaker[Session],
    settings: Settings,
) -> dict[str, UUID]:
    suffix = uuid4().hex[:8]
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        tenant = Tenant(name=f"m1164-{suffix}", slug=f"m1164-{suffix}", status="ACTIVE")
        session.add(tenant)
        session.flush()
        tenant_id = tenant.id

    ctx = VerifiedTenantContext(tenant_id=tenant_id, user_id=UUID(int=0), membership_id=UUID(int=0))
    with tenant_scoped_transaction(session_factory, ctx) as session:
        cust = Customer(tenant_id=tenant_id, full_name=f"Cust {suffix}", status="ACTIVE")
        session.add(cust)
        session.flush()
        acct = NetworkAccount(
            tenant_id=tenant_id,
            customer_id=cust.id,
            username=f"u_{suffix}",
            account_type="HOTSPOT",
            status="ACTIVE",
        )
        session.add(acct)
        session.flush()
        bp = BandwidthProfile(
            tenant_id=tenant_id,
            name=f"BP {suffix}",
            code=f"BP-{suffix}",
            upload_kbps=5000,
            download_kbps=10000,
        )
        session.add(bp)
        session.flush()
        pkg = InternetPackage(
            tenant_id=tenant_id,
            bandwidth_profile_id=bp.id,
            name=f"Pkg {suffix}",
            code=f"PKG-{suffix}",
            package_type="TIME_BASED",
            price=Decimal("500.00"),
            currency_code="KES",
            validity_minutes=60,
            concurrent_session_limit=1,
        )
        session.add(pkg)
        session.flush()
        snap = PackageSnapshot(
            tenant_id=tenant_id,
            internet_package_id=pkg.id,
            package_version=1,
            package_name=pkg.name,
            package_code=pkg.code,
            package_type="TIME_BASED",
            price=Decimal("500.00"),
            currency_code="KES",
            validity_minutes=60,
            validity_start_policy="PAYMENT_CONFIRMATION",
            is_unlimited=True,
            concurrent_session_limit=1,
            renewal_policy="MANUAL",
            bandwidth_profile_id=bp.id,
            bandwidth_profile_code=bp.code,
            upload_kbps=5000,
            download_kbps=10000,
        )
        session.add(snap)
        session.flush()
        sub = Subscription(
            tenant_id=tenant_id,
            customer_id=cust.id,
            network_account_id=acct.id,
            package_snapshot_id=snap.id,
            status="PENDING_ACTIVATION",
            validity_start_policy="PAYMENT_CONFIRMATION",
        )
        session.add(sub)
        session.flush()

        stale_router = Router(
            tenant_id=tenant_id,
            name=f"r-stale-{suffix}",
            vendor="MIKROTIK",
            management_host="10.88.0.1",
            management_port=8728,
            use_tls=False,
            identity_name=f"r-stale-{suffix}",
            nas_identifier=f"nas-stale-{suffix}",
            nas_ip_address="10.88.0.1",
            coa_port=3799,
            status="ONLINE",
            last_health_check_at=datetime.now(UTC) - timedelta(seconds=600),
        )
        maint_router = Router(
            tenant_id=tenant_id,
            name=f"r-maint-{suffix}",
            vendor="MIKROTIK",
            management_host="10.88.0.2",
            management_port=8728,
            use_tls=False,
            identity_name=f"r-maint-{suffix}",
            nas_identifier=f"nas-maint-{suffix}",
            nas_ip_address="10.88.0.2",
            coa_port=3799,
            status="MAINTENANCE",
            last_health_check_at=None,
        )
        session.add_all([stale_router, maint_router])
        session.flush()

        for r in (stale_router, maint_router):
            aad = build_credential_aad(
                tenant_id=tenant_id,
                router_id=r.id,
                credential_type="ROUTER_API",
                key_version=1,
            )
            enc = encrypt_secret(
                plaintext="pass",
                encoded_key=settings.credential_encryption_key,
                aad=aad,
                key_version=1,
            )
            session.add(
                RouterCredential(
                    tenant_id=tenant_id,
                    router_id=r.id,
                    credential_type="ROUTER_API",
                    username="admin",
                    secret_ciphertext=enc.ciphertext,
                    secret_nonce=enc.nonce,
                    key_version=1,
                    is_active=True,
                )
            )
        session.flush()

        return {
            "tenant_id": tenant_id,
            "sub_id": sub.id,
            "stale_router_id": stale_router.id,
            "maint_router_id": maint_router.id,
        }


def test_m11_6_4_automatic_sweep_recovers_eligible_and_skips_excluded_targets(
    m11_6_4_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        recovery_outbox_dispatch_grace_seconds=60,
        router_health_stale_seconds=300,
    )
    ids = _seed_tenant_env(m11_6_4_session_factory, settings)
    ctx = VerifiedTenantContext(
        tenant_id=ids["tenant_id"], user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    coa = _StubCoaAdapter()
    router_adapter = _StubRouterAdapter()
    now = datetime.now(UTC)

    with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as session:
        due_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="ACTIVATE_RADIUS",
            status="FAILED",
            idempotency_key=f"due-{uuid4().hex[:8]}",
            attempts=1,
            max_attempts=5,
            next_retry_at=now - timedelta(seconds=10),
        )
        stale_running_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="DISCONNECT_SESSION",
            status="RUNNING",
            idempotency_key=f"run-{uuid4().hex[:8]}",
            attempts=1,
            max_attempts=5,
            lease_expires_at=now - timedelta(seconds=60),
        )
        coa_upd_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="COA_UPDATE",
            status="FAILED",
            idempotency_key=f"coa-{uuid4().hex[:8]}",
            attempts=1,
            max_attempts=5,
            next_retry_at=now - timedelta(seconds=10),
        )
        orphan_evt = OutboxEvent(
            tenant_id=ids["tenant_id"],
            event_type="payment.confirmed",
            aggregate_type="payment",
            aggregate_id="orphan-1",
            payload_json={},
            status="PENDING",
            created_at=now - timedelta(seconds=120),
            next_attempt_at=now - timedelta(seconds=5),
        )
        fresh_evt = OutboxEvent(
            tenant_id=ids["tenant_id"],
            event_type="payment.confirmed",
            aggregate_type="payment",
            aggregate_id="fresh-1",
            payload_json={},
            status="PENDING",
            created_at=now - timedelta(seconds=10),
        )
        future_retry_evt = OutboxEvent(
            tenant_id=ids["tenant_id"],
            event_type="payment.confirmed",
            aggregate_type="payment",
            aggregate_id="future-1",
            payload_json={},
            status="PENDING",
            created_at=now - timedelta(seconds=120),
            next_attempt_at=now + timedelta(seconds=120),
        )
        session.add_all(
            [due_job, stale_running_job, coa_upd_job, orphan_evt, fresh_evt, future_retry_evt]
        )
        session.flush()
        due_job_id = due_job.id
        stale_running_id = stale_running_job.id
        coa_upd_id = coa_upd_job.id
        orphan_evt_id = orphan_evt.id
        fresh_evt_id = fresh_evt.id
        future_evt_id = future_retry_evt.id

    report = run_tenant_recovery_sweep(
        m11_6_4_session_factory,
        settings=settings,
        coa_adapter=coa,
        router_adapter=router_adapter,
        tenant_ctx=ctx,
    )
    assert report["detection"]["created"] == 3
    assert report["execution"]["succeeded"] == 3

    with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as session:
        assert (
            session.scalar(select(ProvisioningJob.status).where(ProvisioningJob.id == due_job_id))
            == "SUCCEEDED"
        )
        assert (
            session.scalar(
                select(ProvisioningJob.status).where(ProvisioningJob.id == stale_running_id)
            )
            == "RUNNING"
        )
        assert (
            session.scalar(select(ProvisioningJob.status).where(ProvisioningJob.id == coa_upd_id))
            == "FAILED"
        )
        assert (
            session.scalar(select(OutboxEvent.status).where(OutboxEvent.id == orphan_evt_id))
            == "PUBLISHED"
        )
        assert (
            session.scalar(select(OutboxEvent.status).where(OutboxEvent.id == fresh_evt_id))
            == "PENDING"
        )
        assert (
            session.scalar(select(OutboxEvent.status).where(OutboxEvent.id == future_evt_id))
            == "PENDING"
        )
        assert (
            session.scalar(
                select(Router.health_poll_epoch).where(Router.id == ids["stale_router_id"])
            )
            == 1
        )
        assert (
            session.scalar(
                select(Router.health_poll_epoch).where(Router.id == ids["maint_router_id"])
            )
            == 0
        )

    assert router_adapter.polled_hosts == ["10.88.0.1"]


def test_m11_6_4_ownership_supersession_and_finalization_lease_loss(
    m11_6_4_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
    )
    ids = _seed_tenant_env(m11_6_4_session_factory, settings)
    ctx = VerifiedTenantContext(
        tenant_id=ids["tenant_id"], user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    coa = _StubCoaAdapter()
    router_adapter = _StubRouterAdapter()
    now = datetime.now(UTC)

    with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as session:
        ambiguous_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="ACTIVATE_RADIUS",
            status="FAILED",
            idempotency_key=f"amb-{uuid4().hex[:8]}",
            attempts=1,
            max_attempts=5,
        )
        done_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="ACTIVATE_RADIUS",
            status="SUCCEEDED",
            idempotency_key=f"done-{uuid4().hex[:8]}",
            attempts=1,
            max_attempts=5,
        )
        session.add_all([ambiguous_job, done_job])
        session.flush()

        op_amb = RecoveryOperation(
            tenant_id=ids["tenant_id"],
            action_type="RETRY_PROVISIONING_JOB",
            target_resource_type="provisioning_job",
            target_resource_id=ambiguous_job.id,
            status="RUNNING",
            trigger_source="AUTO_SWEEP",
            idempotency_key=f"sup-amb-{uuid4().hex[:8]}",
            execution_epoch=1,
            lease_token=uuid4(),
            lease_expires_at=now - timedelta(seconds=30),
            attempts=1,
            max_attempts=3,
            reason="Expired ambiguous provisioning op.",
        )
        op_done = RecoveryOperation(
            tenant_id=ids["tenant_id"],
            action_type="RETRY_PROVISIONING_JOB",
            target_resource_type="provisioning_job",
            target_resource_id=done_job.id,
            status="RUNNING",
            trigger_source="AUTO_SWEEP",
            idempotency_key=f"sup-done-{uuid4().hex[:8]}",
            execution_epoch=1,
            lease_token=uuid4(),
            lease_expires_at=now - timedelta(seconds=30),
            attempts=1,
            max_attempts=3,
            reason="Expired op whose target succeeded.",
        )
        op_router_locked = RecoveryOperation(
            tenant_id=ids["tenant_id"],
            action_type="RECHECK_ROUTER_HEALTH",
            target_resource_type="router",
            target_resource_id=ids["stale_router_id"],
            status="RUNNING",
            trigger_source="AUTO_SWEEP",
            idempotency_key=f"sup-rlock-{uuid4().hex[:8]}",
            execution_epoch=1,
            lease_token=uuid4(),
            lease_expires_at=now - timedelta(seconds=30),
            attempts=1,
            max_attempts=3,
            reason="Expired router op with active Redis lock.",
        )
        session.add_all([op_amb, op_done, op_router_locked])
        session.flush()
        op_amb_id, op_done_id, op_rlock_id = op_amb.id, op_done.id, op_router_locked.id

    # Hold the M11.5 Redis poll lock for stale_router so supersession escalates to MANUAL_REVIEW.
    rclient = redis.Redis.from_url(settings.redis_url)
    lock_key = f"wiflow:router_poll_lock:{ids['tenant_id']}:{ids['stale_router_id']}"
    rclient.set(lock_key, "active-worker-token", ex=30)
    try:
        sup = supersede_expired_recovery_operations(
            m11_6_4_session_factory,
            settings=settings,
            tenant_ctx=ctx,
        )
    finally:
        rclient.delete(lock_key)
        rclient.close()  # type: ignore[no-untyped-call]

    assert sup["superseded"] == 3
    assert sup["resolved_succeeded"] == 1
    assert sup["escalated_manual_review"] == 2

    with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as session:
        a = session.scalar(select(RecoveryOperation).where(RecoveryOperation.id == op_amb_id))
        d = session.scalar(select(RecoveryOperation).where(RecoveryOperation.id == op_done_id))
        rl = session.scalar(select(RecoveryOperation).where(RecoveryOperation.id == op_rlock_id))
        assert a is not None and a.status == "MANUAL_REVIEW" and a.execution_epoch == 2
        assert a.lease_token is None and a.lease_expires_at is None
        assert d is not None and d.status == "SUCCEEDED" and d.execution_epoch == 2
        assert rl is not None and rl.status == "MANUAL_REVIEW" and rl.execution_epoch == 2

    # Finalization DB-clock lease expiry: worker loses lease before TX2 -> raises & logs LEASE_LOST.
    with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as session:
        op_live = RecoveryOperation(
            tenant_id=ids["tenant_id"],
            action_type="RECHECK_ROUTER_HEALTH",
            target_resource_type="router",
            target_resource_id=ids["stale_router_id"],
            status="PENDING",
            trigger_source="AUTO_SWEEP",
            idempotency_key=f"fin-exp-{uuid4().hex[:8]}",
            reason="Test finalization lease expiry.",
        )
        session.add(op_live)
        session.flush()
        op_live_id = op_live.id

    def _expire_op_before_finalize() -> None:
        with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as s:
            s.execute(
                text(
                    "UPDATE public.recovery_operations "
                    "SET lease_expires_at = clock_timestamp() - interval '5 seconds' "
                    "WHERE id = :oid"
                ),
                {"oid": op_live_id},
            )

    with pytest.raises(RecoveryOperationLeaseLostError):
        execute_recovery_operation(
            m11_6_4_session_factory,
            settings=settings,
            coa_adapter=coa,
            router_adapter=router_adapter,
            tenant_ctx=ctx,
            operation_id=op_live_id,
            on_before_finalize=_expire_op_before_finalize,
        )

    events = list_recovery_events(
        m11_6_4_session_factory, tenant_ctx=ctx, operation_id=op_live_id
    )
    assert any(e.event_type == "LEASE_LOST" for e in events)


def test_m11_6_4_manual_replays_cooldown_circuit_breaker_and_cancellation(
    m11_6_4_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        recovery_max_replay_generations=2,
        recovery_target_cooldown_seconds=300,
        recovery_circuit_breaker_failure_threshold=2,
        recovery_circuit_breaker_window_seconds=900,
    )
    ids = _seed_tenant_env(m11_6_4_session_factory, settings)
    ctx = VerifiedTenantContext(
        tenant_id=ids["tenant_id"], user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    coa = _StubCoaAdapter()
    router_adapter = _StubRouterAdapter()

    with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as session:
        dl_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="ACTIVATE_RADIUS",
            status="DEAD_LETTER",
            idempotency_key=f"dl-ok-{uuid4().hex[:8]}",
            attempts=3,
            max_attempts=3,
        )
        nb_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="DISCONNECT_SESSION",
            status="DEAD_LETTER",
            idempotency_key=f"dl-nb-{uuid4().hex[:8]}",
            attempts=1,
            max_attempts=5,
            result_json={"outcome": "NETWORK_BLOCKED"},
        )
        failed_evt = OutboxEvent(
            tenant_id=ids["tenant_id"],
            event_type="payment.confirmed",
            aggregate_type="payment",
            aggregate_id="failed-evt-1",
            payload_json={},
            status="FAILED",
        )
        session.add_all([dl_job, nb_job, failed_evt])
        session.flush()
        dl_job_id, nb_job_id, failed_evt_id = dl_job.id, nb_job.id, failed_evt.id

    # 1. NETWORK_BLOCKED replay is rejected and logs REJECTED_POLICY.
    with pytest.raises(RecoveryPolicyRejectedError):
        approve_dead_letter_job_replay(
            m11_6_4_session_factory,
            settings=settings,
            coa_adapter=coa,
            router_adapter=router_adapter,
            tenant_ctx=ctx,
            job_id=nb_job_id,
            reason="Attempt forbidden replay",
            actor_type="SYSTEM_WORKER",
        )

    # 2. Eligible DEAD_LETTER replay succeeds and preserves original attempts=3, max_attempts=3.
    op_dl = approve_dead_letter_job_replay(
        m11_6_4_session_factory,
        settings=settings,
        coa_adapter=coa,
        router_adapter=router_adapter,
        tenant_ctx=ctx,
        job_id=dl_job_id,
        reason="Operator verified NAS reachable",
        actor_type="SYSTEM_WORKER",
    )
    assert op_dl.status == "SUCCEEDED"
    assert op_dl.replay_generation == 1
    with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as session:
        j = session.scalar(select(ProvisioningJob).where(ProvisioningJob.id == dl_job_id))
        assert j is not None
        assert j.status == "SUCCEEDED"
        assert j.attempts == 3
        assert j.max_attempts == 3
        assert j.replay_generation == 1
        assert j.replay_attempts_used == 1

    # 3. Approved FAILED outbox replay transitions to PUBLISHED via existing dispatcher.
    op_outbox = approve_failed_outbox_replay(
        m11_6_4_session_factory,
        settings=settings,
        coa_adapter=coa,
        router_adapter=router_adapter,
        tenant_ctx=ctx,
        event_id=failed_evt_id,
        reason="Transient error resolved",
        actor_type="SYSTEM_WORKER",
    )
    assert op_outbox.status == "SUCCEEDED"
    with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as session:
        assert (
            session.scalar(select(OutboxEvent.status).where(OutboxEvent.id == failed_evt_id))
            == "PUBLISHED"
        )

    # 4. Cancellation of PENDING op + circuit breaker open after 2 consecutive failures.
    with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as session:
        pending_op = RecoveryOperation(
            tenant_id=ids["tenant_id"],
            action_type="RECHECK_ROUTER_HEALTH",
            target_resource_type="router",
            target_resource_id=ids["stale_router_id"],
            status="PENDING",
            trigger_source="TENANT_API",
            idempotency_key=f"cancel-{uuid4().hex[:8]}",
            reason="Will be cancelled",
        )
        session.add(pending_op)
        session.flush()
        pending_op_id = pending_op.id

    cancelled = cancel_recovery_operation(
        m11_6_4_session_factory,
        tenant_ctx=ctx,
        operation_id=pending_op_id,
        reason="No longer needed",
        actor_type="SYSTEM_WORKER",
    )
    assert cancelled.status == "CANCELLED"

    # Seed 2 consecutive EXECUTION_FAILED events to trip circuit breaker (threshold=2).
    with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as session:
        for _ in range(2):
            session.add(
                RecoveryEvent(
                    tenant_id=ids["tenant_id"],
                    recovery_operation_id=None,
                    action_type="RECHECK_ROUTER_HEALTH",
                    target_resource_type="router",
                    target_resource_id=ids["stale_router_id"],
                    event_type="EXECUTION_FAILED",
                    actor_type="SYSTEM_WORKER",
                )
            )
        session.flush()

    det = detect_and_enqueue_recovery_candidates(
        m11_6_4_session_factory,
        settings=settings,
        tenant_ctx=ctx,
    )
    assert det["circuit_open"] is True
    assert det["skipped_circuit_open"] == 1
    summary = get_recovery_summary(
        m11_6_4_session_factory, tenant_ctx=ctx, settings=settings
    )
    assert summary["circuit_breaker_open"] is True


class _FailingRouterAdapter:
    def check_health(self, config: RouterConnectionConfig) -> RouterHealthResult:
        raise RuntimeError(f"Simulated router adapter failure for {config.host}")


def test_m11_6_4_circuit_breaker_blocks_existing_and_mid_sweep_ops_but_allows_manual_replay(
    m11_6_4_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        recovery_circuit_breaker_failure_threshold=2,
        recovery_circuit_breaker_window_seconds=900,
        recovery_target_cooldown_seconds=300,
    )
    ids = _seed_tenant_env(m11_6_4_session_factory, settings)
    ctx = VerifiedTenantContext(
        tenant_id=ids["tenant_id"], user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    coa = _StubCoaAdapter()
    failing_router_adapter = _FailingRouterAdapter()
    ok_router_adapter = _StubRouterAdapter()

    # Seed 2 extra stale routers so we have 3 distinct PENDING RECHECK_ROUTER_HEALTH ops
    # plus 1 DEAD_LETTER provisioning job for manual replay verification.
    suffix = uuid4().hex[:8]
    with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as session:
        extra_routers: list[Router] = []
        for idx in (2, 3):
            r = Router(
                tenant_id=ids["tenant_id"],
                name=f"r-cb-{idx}-{suffix}",
                vendor="MIKROTIK",
                management_host=f"10.88.1.{idx}",
                management_port=8728,
                use_tls=False,
                identity_name=f"r-cb-{idx}-{suffix}",
                nas_identifier=f"nas-cb-{idx}-{suffix}",
                nas_ip_address=f"10.88.1.{idx}",
                coa_port=3799,
                status="ONLINE",
                last_health_check_at=datetime.now(UTC) - timedelta(seconds=600),
            )
            extra_routers.append(r)
        session.add_all(extra_routers)
        session.flush()
        for r in extra_routers:
            aad = build_credential_aad(
                tenant_id=ids["tenant_id"],
                router_id=r.id,
                credential_type="ROUTER_API",
                key_version=1,
            )
            enc = encrypt_secret(
                plaintext="pass",
                encoded_key=settings.credential_encryption_key,
                aad=aad,
                key_version=1,
            )
            session.add(
                RouterCredential(
                    tenant_id=ids["tenant_id"],
                    router_id=r.id,
                    credential_type="ROUTER_API",
                    username="admin",
                    secret_ciphertext=enc.ciphertext,
                    secret_nonce=enc.nonce,
                    key_version=1,
                    is_active=True,
                )
            )

        router_ids = [ids["stale_router_id"], extra_routers[0].id, extra_routers[1].id]
        op_ids: list[UUID] = []
        base_ts = datetime.now(UTC)
        for i, rid in enumerate(router_ids):
            op = RecoveryOperation(
                tenant_id=ids["tenant_id"],
                action_type="RECHECK_ROUTER_HEALTH",
                target_resource_type="router",
                target_resource_id=rid,
                status="PENDING",
                trigger_source="AUTO_SWEEP",
                idempotency_key=f"cb-mid-{i}-{uuid4().hex[:8]}",
                max_attempts=3,
                reason=f"Pre-queued router recheck {i}",
                created_at=base_ts - timedelta(seconds=30 - i * 10),
            )
            session.add(op)
            session.flush()
            op_ids.append(op.id)

        dl_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="ACTIVATE_RADIUS",
            status="DEAD_LETTER",
            idempotency_key=f"cb-dl-{uuid4().hex[:8]}",
            attempts=2,
            max_attempts=2,
        )
        session.add(dl_job)
        session.flush()
        dl_job_id = dl_job.id

    # 1. Mid-sweep circuit trip: first 2 ops fail (threshold=2), 3rd MUST NOT execute!
    mid_report = run_tenant_recovery_sweep(
        m11_6_4_session_factory,
        settings=settings,
        coa_adapter=coa,
        router_adapter=failing_router_adapter,
        tenant_ctx=ctx,
    )
    assert mid_report["execution"]["executed"] == 2
    assert mid_report["execution"]["failed"] == 2
    assert mid_report["execution"]["skipped_circuit_open"] == 1

    with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as session:
        op3 = session.scalar(select(RecoveryOperation).where(RecoveryOperation.id == op_ids[2]))
        assert op3 is not None
        assert op3.status == "PENDING"
        assert op3.attempts == 0
        assert op3.execution_epoch == 0
    op3_events = list_recovery_events(
        m11_6_4_session_factory, tenant_ctx=ctx, operation_id=op_ids[2]
    )
    assert any(e.event_type == "SKIPPED_CIRCUIT_OPEN" for e in op3_events)

    # 2. Subsequent sweep while circuit is already open: short-circuits with executed == 0!
    open_report = run_tenant_recovery_sweep(
        m11_6_4_session_factory,
        settings=settings,
        coa_adapter=coa,
        router_adapter=ok_router_adapter,
        tenant_ctx=ctx,
    )
    assert open_report["detection"]["circuit_open"] is True
    assert open_report["execution"]["executed"] == 0
    with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as session:
        op3_after = session.scalar(
            select(RecoveryOperation).where(RecoveryOperation.id == op_ids[2])
        )
        assert op3_after is not None
        assert op3_after.status == "PENDING"
        assert op3_after.attempts == 0
        assert op3_after.execution_epoch == 0

    # 3. Direct execute_recovery_operation() while circuit open also refuses without claiming.
    direct_op3 = execute_recovery_operation(
        m11_6_4_session_factory,
        settings=settings,
        coa_adapter=coa,
        router_adapter=ok_router_adapter,
        tenant_ctx=ctx,
        operation_id=op_ids[2],
    )
    assert direct_op3.status == "PENDING"
    assert direct_op3.attempts == 0
    assert direct_op3.execution_epoch == 0

    # 4. Explicitly approved manual replay STILL executes while automatic circuit breaker is open!
    manual_op = approve_dead_letter_job_replay(
        m11_6_4_session_factory,
        settings=settings,
        coa_adapter=coa,
        router_adapter=ok_router_adapter,
        tenant_ctx=ctx,
        job_id=dl_job_id,
        reason="Explicit operator replay during circuit-open window",
        actor_type="SYSTEM_WORKER",
    )
    assert manual_op.status == "SUCCEEDED"
    assert manual_op.attempts == 1
    with tenant_scoped_transaction(m11_6_4_session_factory, ctx) as session:
        j = session.scalar(select(ProvisioningJob).where(ProvisioningJob.id == dl_job_id))
        assert j is not None and j.status == "SUCCEEDED" and j.attempts == 2

