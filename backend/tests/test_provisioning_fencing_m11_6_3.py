"""Milestone 11.6.3 tests: savepoint atomicity, DB-clock fencing, replay rules & targeted hooks."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.encryption import build_credential_aad, encrypt_secret
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.integrations.radius.coa import CoaDisconnectRequest, CoaDisconnectResult
from app.integrations.routers.base import RouterConnectionConfig, RouterHealthResult
from app.modules.customers.models import Customer, NetworkAccount
from app.modules.monitoring.network_monitoring_service import poll_tenant_routers_health
from app.modules.network.models import NetworkSession, Router, RouterCredential
from app.modules.packages.models import BandwidthProfile, InternetPackage, PackageSnapshot
from app.modules.payments.models import OutboxEvent
from app.modules.radius.models import RadCheck, RadReply
from app.modules.subscriptions.models import DisconnectAttempt, ProvisioningJob, Subscription
from app.modules.subscriptions.service import (
    ProvisioningJobInProgressError,
    ProvisioningJobLeaseLostError,
    ProvisioningJobStaleRunningError,
    ProvisioningReplayNotAllowedError,
    UnsupportedProvisioningJobTypeError,
    execute_provisioning_job,
    process_tenant_outbox_events,
)
from app.modules.tenants.models import Tenant


class _StubCoaAdapter:
    def __init__(
        self,
        outcome: Literal["ACKED", "NAKED", "TIMED_OUT", "NETWORK_BLOCKED", "ERROR"] = "ACKED",
    ) -> None:
        self.outcome: Literal["ACKED", "NAKED", "TIMED_OUT", "NETWORK_BLOCKED", "ERROR"] = outcome
        self.calls: list[CoaDisconnectRequest] = []

    def send_disconnect(self, request: CoaDisconnectRequest) -> CoaDisconnectResult:
        self.calls.append(request)
        return CoaDisconnectResult(
            outcome=self.outcome,
            latency_ms=12,
            error_code=None if self.outcome == "ACKED" else "timeout",
        )


class _StubRouterAdapter:
    def __init__(self) -> None:
        self.polled_hosts: list[str] = []

    def check_health(self, config: RouterConnectionConfig) -> RouterHealthResult:
        self.polled_hosts.append(config.host)
        return RouterHealthResult(
            reachable=True,
            status="ONLINE",
            latency_ms=15,
            cpu_load_pct=20,
            memory_used_pct=35,
            uptime_seconds=3600,
            reported_identity=config.expected_identity or "stub-router",
            reported_version="7.15",
            identity_verified=True,
            error_message=None,
        )


@pytest.fixture(scope="module")
def m11_6_3_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=6, max_overflow=6)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.6.3 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_6_3_session_factory(m11_6_3_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_6_3_engine)


def _seed_tenant_with_sub_and_router(
    session_factory: sessionmaker[Session],
    settings: Settings,
) -> dict[str, UUID]:
    suffix = uuid4().hex[:8]
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        tenant = Tenant(name=f"m1163-{suffix}", slug=f"m1163-{suffix}", status="ACTIVE")
        session.add(tenant)
        session.flush()
        tenant_id = tenant.id

    ctx = VerifiedTenantContext(tenant_id=tenant_id, user_id=UUID(int=0), membership_id=UUID(int=0))
    with tenant_scoped_transaction(session_factory, ctx) as session:
        cust = Customer(
            tenant_id=tenant_id,
            full_name=f"Cust {suffix}",
            status="ACTIVE",
        )
        session.add(cust)
        session.flush()

        acct = NetworkAccount(
            tenant_id=tenant_id,
            customer_id=cust.id,
            username=f"user_{suffix}",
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

        router1 = Router(
            tenant_id=tenant_id,
            name=f"r1-{suffix}",
            vendor="MIKROTIK",
            management_host="10.99.0.1",
            management_port=8728,
            use_tls=False,
            identity_name=f"r1-{suffix}",
            nas_identifier=f"nas-r1-{suffix}",
            nas_ip_address="10.99.0.1",
            coa_port=3799,
            status="ONLINE",
        )
        router2 = Router(
            tenant_id=tenant_id,
            name=f"r2-{suffix}",
            vendor="MIKROTIK",
            management_host="10.99.0.2",
            management_port=8728,
            use_tls=False,
            identity_name=f"r2-{suffix}",
            nas_identifier=f"nas-r2-{suffix}",
            nas_ip_address="10.99.0.2",
            coa_port=3799,
            status="ONLINE",
        )
        session.add_all([router1, router2])
        session.flush()

        for router in (router1, router2):
            api_aad = build_credential_aad(
                tenant_id=tenant_id,
                router_id=router.id,
                credential_type="ROUTER_API",
                key_version=1,
            )
            api_enc = encrypt_secret(
                plaintext="api-pass",
                encoded_key=settings.credential_encryption_key,
                aad=api_aad,
                key_version=1,
            )
            coa_aad = build_credential_aad(
                tenant_id=tenant_id,
                router_id=router.id,
                credential_type="RADIUS_COA_SECRET",
                key_version=1,
            )
            coa_enc = encrypt_secret(
                plaintext="coa-secret",
                encoded_key=settings.credential_encryption_key,
                aad=coa_aad,
                key_version=1,
            )
            session.add_all(
                [
                    RouterCredential(
                        tenant_id=tenant_id,
                        router_id=router.id,
                        credential_type="ROUTER_API",
                        username="admin",
                        secret_ciphertext=api_enc.ciphertext,
                        secret_nonce=api_enc.nonce,
                        key_version=1,
                        is_active=True,
                    ),
                    RouterCredential(
                        tenant_id=tenant_id,
                        router_id=router.id,
                        credential_type="RADIUS_COA_SECRET",
                        username=None,
                        secret_ciphertext=coa_enc.ciphertext,
                        secret_nonce=coa_enc.nonce,
                        key_version=1,
                        is_active=True,
                    ),
                ]
            )

        net_sess = NetworkSession(
            tenant_id=tenant_id,
            router_id=router1.id,
            network_account_id=acct.id,
            acct_unique_id=f"auid-{suffix}",
            acct_session_id=f"asid-{suffix}",
            username=acct.username,
            nas_ip_address="10.99.0.1",
            framed_ip_address="10.99.1.10",
            status="ACTIVE",
            started_at=datetime.now(UTC),
        )
        session.add(net_sess)
        session.flush()

        return {
            "tenant_id": tenant_id,
            "account_id": acct.id,
            "sub_id": sub.id,
            "router1_id": router1.id,
            "router2_id": router2.id,
            "session_id": net_sess.id,
        }


def test_m11_6_3_activate_radius_savepoint_rolls_back_partial_writes_and_preserves_partial_retry(
    m11_6_3_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        coa_allowed_management_cidrs="10.99.0.0/24",
    )
    ids = _seed_tenant_with_sub_and_router(m11_6_3_session_factory, settings)
    ctx = VerifiedTenantContext(
        tenant_id=ids["tenant_id"], user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    coa = _StubCoaAdapter()

    with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session:
        job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="ACTIVATE_RADIUS",
            status="PENDING",
            idempotency_key=f"sp-act-{uuid4().hex[:8]}",
            max_attempts=3,
        )
        session.add(job)
        session.flush()
        job_id = job.id

    # Fail at radreply AFTER radcheck was flushed inside the savepoint.
    j1 = execute_provisioning_job(
        m11_6_3_session_factory,
        settings=settings,
        coa_adapter=coa,
        tenant_ctx=ctx,
        job_id=job_id,
        simulate_failure_step="radreply",
    )
    assert j1.status == "PARTIAL_RETRY"
    assert j1.attempts == 1
    assert j1.execution_epoch == 1
    assert j1.lease_token is None
    assert j1.lease_expires_at is None
    assert j1.next_retry_at is not None

    # CRITICAL: Savepoint MUST have rolled back 100% of RadCheck/RadReply and Subscription writes!
    with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session:
        rc = session.scalars(
            select(RadCheck).where(RadCheck.network_account_id == ids["account_id"])
        ).all()
        rr = session.scalars(
            select(RadReply).where(RadReply.network_account_id == ids["account_id"])
        ).all()
        sub = session.scalar(select(Subscription).where(Subscription.id == ids["sub_id"]))
        assert rc == []
        assert rr == []
        assert sub is not None and sub.status == "PENDING_ACTIVATION"

    # Subsequent retry succeeds atomically, writing BOTH RadCheck and RadReply!
    j2 = execute_provisioning_job(
        m11_6_3_session_factory,
        settings=settings,
        coa_adapter=coa,
        tenant_ctx=ctx,
        job_id=job_id,
    )
    assert j2.status == "SUCCEEDED"
    assert j2.attempts == 2
    assert j2.execution_epoch == 2
    with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session:
        rc = session.scalars(
            select(RadCheck).where(RadCheck.network_account_id == ids["account_id"])
        ).all()
        rr = session.scalars(
            select(RadReply).where(RadReply.network_account_id == ids["account_id"])
        ).all()
        sub = session.scalar(select(Subscription).where(Subscription.id == ids["sub_id"]))
        assert len(rc) >= 2
        assert len(rr) >= 1
        assert sub is not None and sub.status == "ACTIVE"


def test_m11_6_3_revoke_radius_savepoint_rolls_back_partial_delete_and_records_failure(
    m11_6_3_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        coa_allowed_management_cidrs="10.99.0.0/24",
    )
    ids = _seed_tenant_with_sub_and_router(m11_6_3_session_factory, settings)
    ctx = VerifiedTenantContext(
        tenant_id=ids["tenant_id"], user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    coa = _StubCoaAdapter()

    # First activate cleanly so RadCheck + RadReply exist.
    with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session:
        act_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="ACTIVATE_RADIUS",
            status="PENDING",
            idempotency_key=f"sp-rev-act-{uuid4().hex[:8]}",
            max_attempts=3,
        )
        rev_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="REVOKE_RADIUS",
            status="PENDING",
            idempotency_key=f"sp-rev-{uuid4().hex[:8]}",
            max_attempts=3,
        )
        session.add_all([act_job, rev_job])
        session.flush()
        act_id, rev_id = act_job.id, rev_job.id

    execute_provisioning_job(
        m11_6_3_session_factory,
        settings=settings,
        coa_adapter=coa,
        tenant_ctx=ctx,
        job_id=act_id,
    )

    # Simulate partial revocation failure: deletes RadCheck then raises inside savepoint.
    r1 = execute_provisioning_job(
        m11_6_3_session_factory,
        settings=settings,
        coa_adapter=coa,
        tenant_ctx=ctx,
        job_id=rev_id,
        simulate_failure_step="revoke_radreply",
    )
    assert r1.status == "FAILED"
    assert r1.attempts == 1
    assert r1.execution_epoch == 1
    assert r1.next_retry_at is not None

    # Savepoint rolled back the RadCheck delete so both RadCheck & RadReply remain intact.
    with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session:
        assert (
            len(
                session.scalars(
                    select(RadCheck).where(RadCheck.network_account_id == ids["account_id"])
                ).all()
            )
            >= 2
        )
        assert (
            len(
                session.scalars(
                    select(RadReply).where(RadReply.network_account_id == ids["account_id"])
                ).all()
            )
            >= 1
        )

    # Retry succeeds atomically and revokes both tables.
    r2 = execute_provisioning_job(
        m11_6_3_session_factory,
        settings=settings,
        coa_adapter=coa,
        tenant_ctx=ctx,
        job_id=rev_id,
    )
    assert r2.status == "SUCCEEDED"
    assert r2.execution_epoch == 2
    with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session:
        assert (
            session.scalars(
                select(RadCheck).where(RadCheck.network_account_id == ids["account_id"])
            ).all()
            == []
        )
        assert (
            session.scalars(
                select(RadReply).where(RadReply.network_account_id == ids["account_id"])
            ).all()
            == []
        )


def test_m11_6_3_disconnect_db_clock_lease_fencing_observe_only_and_coa_update_rejection(
    m11_6_3_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        coa_allowed_management_cidrs="10.99.0.0/24",
    )
    ids = _seed_tenant_with_sub_and_router(m11_6_3_session_factory, settings)
    ctx = VerifiedTenantContext(
        tenant_id=ids["tenant_id"], user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    coa = _StubCoaAdapter(outcome="ACKED")

    with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session:
        disc_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            network_session_id=ids["session_id"],
            job_type="DISCONNECT_SESSION",
            status="PENDING",
            idempotency_key=f"disc-exp-{uuid4().hex[:8]}",
            max_attempts=3,
        )
        coa_upd_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="COA_UPDATE",
            status="PENDING",
            idempotency_key=f"coa-upd-{uuid4().hex[:8]}",
            max_attempts=3,
        )
        session.add_all([disc_job, coa_upd_job])
        session.flush()
        disc_id, coa_upd_id = disc_job.id, coa_upd_job.id

    # 1. COA_UPDATE must be rejected without mutating attempts/epoch/status.
    with pytest.raises(UnsupportedProvisioningJobTypeError):
        execute_provisioning_job(
            m11_6_3_session_factory,
            settings=settings,
            coa_adapter=coa,
            tenant_ctx=ctx,
            job_id=coa_upd_id,
        )
    with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session:
        cu = session.scalar(select(ProvisioningJob).where(ProvisioningJob.id == coa_upd_id))
        assert cu is not None and cu.status == "PENDING" and cu.attempts == 0

    # 2. Lease expires before TX2 (DB clock_timestamp()) -> TX2 rolls back with zero writes!
    def _expire_lease_before_tx2() -> None:
        with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as s:
            s.execute(
                text(
                    "UPDATE public.provisioning_jobs "
                    "SET lease_expires_at = clock_timestamp() - interval '5 seconds' "
                    "WHERE id = :jid"
                ),
                {"jid": disc_id},
            )

    with pytest.raises(ProvisioningJobLeaseLostError):
        execute_provisioning_job(
            m11_6_3_session_factory,
            settings=settings,
            coa_adapter=coa,
            tenant_ctx=ctx,
            job_id=disc_id,
            on_before_tx2=_expire_lease_before_tx2,
        )

    with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session:
        dj = session.scalar(select(ProvisioningJob).where(ProvisioningJob.id == disc_id))
        attempts_rows = session.scalars(
            select(DisconnectAttempt).where(DisconnectAttempt.provisioning_job_id == disc_id)
        ).all()
        assert dj is not None and dj.status == "RUNNING"
        assert attempts_rows == []

    # 3. Stale RUNNING job is strictly OBSERVE_ONLY -> ProvisioningJobStaleRunningError.
    with pytest.raises(ProvisioningJobStaleRunningError):
        execute_provisioning_job(
            m11_6_3_session_factory,
            settings=settings,
            coa_adapter=coa,
            tenant_ctx=ctx,
            job_id=disc_id,
        )

    # 4. Active RUNNING job (future lease_expires_at) -> ProvisioningJobInProgressError.
    with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session:
        session.execute(
            text(
                "UPDATE public.provisioning_jobs "
                "SET lease_expires_at = clock_timestamp() + interval '60 seconds' "
                "WHERE id = :jid"
            ),
            {"jid": disc_id},
        )
    with pytest.raises(ProvisioningJobInProgressError):
        execute_provisioning_job(
            m11_6_3_session_factory,
            settings=settings,
            coa_adapter=coa,
            tenant_ctx=ctx,
            job_id=disc_id,
        )


def test_m11_6_3_replay_budget_network_blocked_refusal_and_targeted_pathway_hooks(
    m11_6_3_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        coa_allowed_management_cidrs="10.99.0.0/24",
    )
    ids = _seed_tenant_with_sub_and_router(m11_6_3_session_factory, settings)
    ctx = VerifiedTenantContext(
        tenant_id=ids["tenant_id"], user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    coa = _StubCoaAdapter(outcome="ACKED")

    # 1. NETWORK_BLOCKED DEAD_LETTER job must NEVER be replayed even with replay_budget_max=1.
    with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session:
        blocked_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            network_session_id=ids["session_id"],
            job_type="DISCONNECT_SESSION",
            status="DEAD_LETTER",
            idempotency_key=f"nb-dl-{uuid4().hex[:8]}",
            attempts=1,
            max_attempts=5,
            result_json={"outcome": "NETWORK_BLOCKED", "reason": "outside_allowlist"},
            replay_generation=1,
            replay_budget_max=1,
        )
        dl_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="ACTIVATE_RADIUS",
            status="DEAD_LETTER",
            idempotency_key=f"ok-dl-{uuid4().hex[:8]}",
            attempts=2,
            max_attempts=2,
            replay_generation=1,
            replay_budget_max=1,
        )
        session.add_all([blocked_job, dl_job])
        session.flush()
        blocked_id, dl_id = blocked_job.id, dl_job.id

    with pytest.raises(ProvisioningReplayNotAllowedError):
        execute_provisioning_job(
            m11_6_3_session_factory,
            settings=settings,
            coa_adapter=coa,
            tenant_ctx=ctx,
            job_id=blocked_id,
            is_replay=True,
        )

    # 2. Eligible DEAD_LETTER replay preserves original attempts & max_attempts.
    replayed = execute_provisioning_job(
        m11_6_3_session_factory,
        settings=settings,
        coa_adapter=coa,
        tenant_ctx=ctx,
        job_id=dl_id,
        is_replay=True,
    )
    assert replayed.status == "SUCCEEDED"
    assert replayed.attempts == 2
    assert replayed.max_attempts == 2
    assert replayed.replay_attempts_used == 1
    assert replayed.replay_budget_max == 1

    # DB CHECK constraint prevents replay_attempts_used > replay_budget_max.
    with (
        pytest.raises(IntegrityError),
        tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session,
    ):
        session.execute(
            text(
                "UPDATE public.provisioning_jobs SET replay_attempts_used = 5 WHERE id = :jid"
            ),
            {"jid": dl_id},
        )

    # 3. Targeted process_tenant_outbox_events(..., event_id=...) touches ONLY the target event.
    with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session:
        e1 = OutboxEvent(
            tenant_id=ids["tenant_id"],
            event_type="custom.noop.1",
            aggregate_type="test",
            aggregate_id="1",
            payload_json={},
            status="PENDING",
            created_at=datetime.now(UTC) - timedelta(seconds=120),
        )
        e2 = OutboxEvent(
            tenant_id=ids["tenant_id"],
            event_type="custom.noop.2",
            aggregate_type="test",
            aggregate_id="2",
            payload_json={},
            status="PENDING",
            created_at=datetime.now(UTC) - timedelta(seconds=120),
        )
        session.add_all([e1, e2])
        session.flush()
        e1_id, e2_id = e1.id, e2.id

    res = process_tenant_outbox_events(
        m11_6_3_session_factory,
        settings=settings,
        coa_adapter=coa,
        tenant_id=ids["tenant_id"],
        event_id=e1_id,
    )
    assert res["processed"] == 1
    with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session:
        s1 = session.scalar(select(OutboxEvent.status).where(OutboxEvent.id == e1_id))
        s2 = session.scalar(select(OutboxEvent.status).where(OutboxEvent.id == e2_id))
        assert s1 == "PUBLISHED"
        assert s2 == "PENDING"

    # 4. Targeted poll_tenant_routers_health(..., router_ids=[router1_id]) polls ONLY router1.
    router_adapter = _StubRouterAdapter()
    sweep = poll_tenant_routers_health(
        m11_6_3_session_factory,
        settings=settings,
        adapter=router_adapter,
        tenant_ctx=ctx,
        router_ids=[ids["router1_id"]],
        batch_size=1,
        max_routers=1,
        max_concurrency=1,
    )
    assert sweep["total_eligible"] == 1
    assert sweep["polled"] == 1
    assert router_adapter.polled_hosts == ["10.99.0.1"]
    with tenant_scoped_transaction(m11_6_3_session_factory, ctx) as session:
        r1_epoch = session.scalar(
            select(Router.health_poll_epoch).where(Router.id == ids["router1_id"])
        )
        r2_epoch = session.scalar(
            select(Router.health_poll_epoch).where(Router.id == ids["router2_id"])
        )
        assert r1_epoch == 1
        assert r2_epoch == 0
