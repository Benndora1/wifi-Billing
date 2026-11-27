"""Milestone 11.6.6 hardening: concurrency, SQL-error savepoints, supersession & invariants."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

import app.modules.subscriptions.service as sub_service_mod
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
    execute_recovery_operation,
    run_tenant_recovery_sweep,
    supersede_expired_recovery_operations,
)
from app.modules.network.models import NetworkSession, Router, RouterCredential
from app.modules.packages.models import BandwidthProfile, InternetPackage, PackageSnapshot
from app.modules.payments.models import OutboxEvent
from app.modules.radius.models import RadCheck, RadReply
from app.modules.subscriptions.models import DisconnectAttempt, ProvisioningJob, Subscription
from app.modules.subscriptions.service import (
    ProvisioningJobLeaseLostError,
    execute_provisioning_job,
)
from app.modules.tenants.models import Tenant


class _StubCoaAdapter:
    def send_disconnect(self, request: CoaDisconnectRequest) -> CoaDisconnectResult:
        return CoaDisconnectResult(outcome="ACKED", latency_ms=10, error_code=None)


class _StubRouterAdapter:
    def check_health(self, config: RouterConnectionConfig) -> RouterHealthResult:
        return RouterHealthResult(
            reachable=True,
            status="ONLINE",
            latency_ms=14,
            cpu_load_pct=22,
            memory_used_pct=31,
            uptime_seconds=5400,
            reported_identity=config.expected_identity or "stub",
            reported_version="7.15",
            identity_verified=True,
            error_message=None,
        )


@pytest.fixture(scope="module")
def m11_6_6_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=8, max_overflow=8)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.6.6 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_6_6_session_factory(m11_6_6_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_6_6_engine)


def _seed_hardening_tenant(
    session_factory: sessionmaker[Session],
    settings: Settings,
) -> dict[str, UUID]:
    suffix = uuid4().hex[:8]
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        tenant = Tenant(name=f"m1166-{suffix}", slug=f"m1166-{suffix}", status="ACTIVE")
        session.add(tenant)
        session.flush()
        tid = tenant.id

    ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))
    with tenant_scoped_transaction(session_factory, ctx) as session:
        cust = Customer(tenant_id=tid, full_name=f"Cust {suffix}", status="ACTIVE")
        session.add(cust)
        session.flush()
        acct = NetworkAccount(
            tenant_id=tid,
            customer_id=cust.id,
            username=f"u_{suffix}",
            account_type="HOTSPOT",
            status="ACTIVE",
        )
        session.add(acct)
        session.flush()
        bp = BandwidthProfile(
            tenant_id=tid,
            name=f"BP {suffix}",
            code=f"BP-{suffix}",
            upload_kbps=5000,
            download_kbps=10000,
        )
        session.add(bp)
        session.flush()
        pkg = InternetPackage(
            tenant_id=tid,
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
            tenant_id=tid,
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
            tenant_id=tid,
            customer_id=cust.id,
            network_account_id=acct.id,
            package_snapshot_id=snap.id,
            status="PENDING_ACTIVATION",
            validity_start_policy="PAYMENT_CONFIRMATION",
        )
        session.add(sub)
        session.flush()

        router = Router(
            tenant_id=tid,
            name=f"r-{suffix}",
            vendor="MIKROTIK",
            management_host="10.77.0.1",
            management_port=8728,
            use_tls=False,
            identity_name=f"r-{suffix}",
            nas_identifier=f"nas-h-{suffix}",
            nas_ip_address="10.77.0.1",
            coa_port=3799,
            status="ONLINE",
            last_health_check_at=datetime.now(UTC) - timedelta(seconds=600),
        )
        session.add(router)
        session.flush()

        api_aad = build_credential_aad(
            tenant_id=tid, router_id=router.id, credential_type="ROUTER_API", key_version=1
        )
        api_enc = encrypt_secret(
            plaintext="pass",
            encoded_key=settings.credential_encryption_key,
            aad=api_aad,
            key_version=1,
        )
        coa_aad = build_credential_aad(
            tenant_id=tid, router_id=router.id, credential_type="RADIUS_COA_SECRET", key_version=1
        )
        coa_enc = encrypt_secret(
            plaintext="coa-sec",
            encoded_key=settings.credential_encryption_key,
            aad=coa_aad,
            key_version=1,
        )
        session.add_all(
            [
                RouterCredential(
                    tenant_id=tid,
                    router_id=router.id,
                    credential_type="ROUTER_API",
                    username="admin",
                    secret_ciphertext=api_enc.ciphertext,
                    secret_nonce=api_enc.nonce,
                    key_version=1,
                    is_active=True,
                ),
                RouterCredential(
                    tenant_id=tid,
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
            tenant_id=tid,
            router_id=router.id,
            network_account_id=acct.id,
            acct_unique_id=f"auid-h-{suffix}",
            acct_session_id=f"asid-h-{suffix}",
            username=acct.username,
            nas_ip_address="10.77.0.1",
            framed_ip_address="10.77.1.10",
            status="ACTIVE",
            started_at=datetime.now(UTC),
        )
        session.add(net_sess)
        session.flush()
        return {
            "tenant_id": tid,
            "account_id": acct.id,
            "sub_id": sub.id,
            "router_id": router.id,
            "session_id": net_sess.id,
        }


def test_m11_6_6_concurrent_sweeps_prevent_duplicate_ops_and_double_execution(
    m11_6_6_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        recovery_outbox_dispatch_grace_seconds=60,
    )
    ids = _seed_hardening_tenant(m11_6_6_session_factory, settings)
    ctx = VerifiedTenantContext(
        tenant_id=ids["tenant_id"], user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    now = datetime.now(UTC)

    with tenant_scoped_transaction(m11_6_6_session_factory, ctx) as session:
        job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="ACTIVATE_RADIUS",
            status="FAILED",
            idempotency_key=f"conc-job-{uuid4().hex[:8]}",
            attempts=1,
            max_attempts=5,
            next_retry_at=now - timedelta(seconds=10),
        )
        evt = OutboxEvent(
            tenant_id=ids["tenant_id"],
            event_type="payment.confirmed",
            aggregate_type="payment",
            aggregate_id="conc-1",
            payload_json={},
            status="PENDING",
            created_at=now - timedelta(seconds=120),
        )
        session.add_all([job, evt])
        session.flush()
        job_id, evt_id = job.id, evt.id

    def _run_sweep() -> dict[str, Any]:
        return run_tenant_recovery_sweep(
            m11_6_6_session_factory,
            settings=settings,
            coa_adapter=_StubCoaAdapter(),
            router_adapter=_StubRouterAdapter(),
            tenant_ctx=ctx,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_run_sweep)
        f2 = pool.submit(_run_sweep)
        r1 = f1.result()
        r2 = f2.result()

    assert r1["execution"]["succeeded"] + r2["execution"]["succeeded"] >= 2

    with tenant_scoped_transaction(m11_6_6_session_factory, ctx) as session:
        j = session.scalar(select(ProvisioningJob).where(ProvisioningJob.id == job_id))
        e = session.scalar(select(OutboxEvent).where(OutboxEvent.id == evt_id))
        job_ops = session.scalars(
            select(RecoveryOperation).where(
                RecoveryOperation.target_resource_id == job_id,
                RecoveryOperation.action_type == "RETRY_PROVISIONING_JOB",
            )
        ).all()
        assert j is not None and j.status == "SUCCEEDED" and j.attempts == 2
        assert e is not None and e.status == "PUBLISHED" and e.attempts == 1
        assert len(job_ops) == 1


def test_m11_6_6_tx2_rejects_superseded_epoch_even_when_lease_unexpired(
    m11_6_6_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        coa_allowed_management_cidrs="10.77.0.0/24",
    )
    ids = _seed_hardening_tenant(m11_6_6_session_factory, settings)
    ctx = VerifiedTenantContext(
        tenant_id=ids["tenant_id"], user_id=UUID(int=0), membership_id=UUID(int=0)
    )

    with tenant_scoped_transaction(m11_6_6_session_factory, ctx) as session:
        disc_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            network_session_id=ids["session_id"],
            job_type="DISCONNECT_SESSION",
            status="PENDING",
            idempotency_key=f"sup-ep-{uuid4().hex[:8]}",
            max_attempts=3,
        )
        session.add(disc_job)
        session.flush()
        disc_id = disc_job.id

    newer_token = uuid4()

    def _supersede_with_unexpired_lease() -> None:
        with tenant_scoped_transaction(m11_6_6_session_factory, ctx) as s:
            s.execute(
                text(
                    "UPDATE public.provisioning_jobs "
                    "SET execution_epoch = execution_epoch + 1, "
                    "    lease_token = :tok, "
                    "    lease_expires_at = clock_timestamp() + interval '60 seconds' "
                    "WHERE id = :jid"
                ),
                {"tok": newer_token, "jid": disc_id},
            )

    with pytest.raises(ProvisioningJobLeaseLostError):
        execute_provisioning_job(
            m11_6_6_session_factory,
            settings=settings,
            coa_adapter=_StubCoaAdapter(),
            tenant_ctx=ctx,
            job_id=disc_id,
            on_before_tx2=_supersede_with_unexpired_lease,
        )

    with tenant_scoped_transaction(m11_6_6_session_factory, ctx) as session:
        j = session.scalar(select(ProvisioningJob).where(ProvisioningJob.id == disc_id))
        atts = session.scalars(
            select(DisconnectAttempt).where(DisconnectAttempt.provisioning_job_id == disc_id)
        ).all()
        assert j is not None
        assert j.execution_epoch == 2
        assert j.lease_token == newer_token
        assert atts == []


def test_m11_6_6_sql_integrity_error_in_savepoint_rolls_back_and_keeps_outer_tx_healthy(
    m11_6_6_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
    )
    ids = _seed_hardening_tenant(m11_6_6_session_factory, settings)
    ctx = VerifiedTenantContext(
        tenant_id=ids["tenant_id"], user_id=UUID(int=0), membership_id=UUID(int=0)
    )

    with tenant_scoped_transaction(m11_6_6_session_factory, ctx) as session:
        job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="ACTIVATE_RADIUS",
            status="PENDING",
            idempotency_key=f"sql-err-{uuid4().hex[:8]}",
            max_attempts=3,
        )
        session.add(job)
        session.flush()
        job_id = job.id

    def _failing_sync_with_sql_error(
        session: Session, *, tenant_id: UUID, account: NetworkAccount, **_kwargs: Any
    ) -> dict[str, Any]:
        # Write a valid RadCheck row first, then trigger a real PostgreSQL SQL IntegrityError.
        session.add(
            RadCheck(
                username=account.username,
                attribute="Cleartext-Password",
                op=":=",
                value="temp-secret",
                tenant_id=tenant_id,
                network_account_id=account.id,
            )
        )
        session.flush()
        session.execute(
            text(
                "INSERT INTO radius.radreply (username, attribute, op, value) "
                "VALUES (NULL, 'a', '=', 'b')"
            )
        )
        return {"radcheck": True, "radreply": True}

    monkeypatch.setattr(
        sub_service_mod, "_sync_radius_for_subscription_in_tx", _failing_sync_with_sql_error
    )

    res = execute_provisioning_job(
        m11_6_6_session_factory,
        settings=settings,
        coa_adapter=_StubCoaAdapter(),
        tenant_ctx=ctx,
        job_id=job_id,
    )
    assert res.status == "FAILED"
    assert res.attempts == 1
    assert res.execution_epoch == 1
    assert res.next_retry_at is not None

    # Savepoint rolled back the RadCheck row AND kept the outer transaction usable!
    with tenant_scoped_transaction(m11_6_6_session_factory, ctx) as session:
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


def test_m11_6_6_superseded_recovery_worker_cannot_finalize_and_replay_ceiling_enforced(
    m11_6_6_session_factory: sessionmaker[Session],
) -> None:
    base = get_settings()
    settings = Settings(
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        recovery_max_replay_generations=2,
    )
    ids = _seed_hardening_tenant(m11_6_6_session_factory, settings)
    ctx = VerifiedTenantContext(
        tenant_id=ids["tenant_id"], user_id=UUID(int=0), membership_id=UUID(int=0)
    )

    # 1. Worker A runs execute_recovery_operation; before TX2, op expires & is superseded!
    with tenant_scoped_transaction(m11_6_6_session_factory, ctx) as session:
        op = RecoveryOperation(
            tenant_id=ids["tenant_id"],
            action_type="RECHECK_ROUTER_HEALTH",
            target_resource_type="router",
            target_resource_id=ids["router_id"],
            status="PENDING",
            trigger_source="AUTO_SWEEP",
            idempotency_key=f"sup-race-{uuid4().hex[:8]}",
            reason="Test supersession race",
        )
        dl_job = ProvisioningJob(
            tenant_id=ids["tenant_id"],
            subscription_id=ids["sub_id"],
            job_type="ACTIVATE_RADIUS",
            status="DEAD_LETTER",
            idempotency_key=f"ceil-dl-{uuid4().hex[:8]}",
            attempts=3,
            max_attempts=3,
            replay_generation=2,
            replay_attempts_used=2,
            replay_budget_max=2,
        )
        session.add_all([op, dl_job])
        session.flush()
        op_id, dl_job_id = op.id, dl_job.id

    def _expire_and_supersede() -> None:
        with tenant_scoped_transaction(m11_6_6_session_factory, ctx) as s:
            s.execute(
                text(
                    "UPDATE public.recovery_operations "
                    "SET lease_expires_at = clock_timestamp() - interval '10 seconds' "
                    "WHERE id = :oid"
                ),
                {"oid": op_id},
            )
        supersede_expired_recovery_operations(
            m11_6_6_session_factory, settings=settings, tenant_ctx=ctx
        )

    with pytest.raises(RecoveryOperationLeaseLostError):
        execute_recovery_operation(
            m11_6_6_session_factory,
            settings=settings,
            coa_adapter=_StubCoaAdapter(),
            router_adapter=_StubRouterAdapter(),
            tenant_ctx=ctx,
            operation_id=op_id,
            on_before_finalize=_expire_and_supersede,
        )

    with tenant_scoped_transaction(m11_6_6_session_factory, ctx) as session:
        final_op = session.scalar(select(RecoveryOperation).where(RecoveryOperation.id == op_id))
        assert final_op is not None and final_op.execution_epoch == 2

    # 2. Replay generation ceiling (2) rejects a 3rd replay and logs REJECTED_POLICY.
    with pytest.raises(RecoveryPolicyRejectedError):
        approve_dead_letter_job_replay(
            m11_6_6_session_factory,
            settings=settings,
            coa_adapter=_StubCoaAdapter(),
            router_adapter=_StubRouterAdapter(),
            tenant_ctx=ctx,
            job_id=dl_job_id,
            reason="Exceeds replay ceiling",
            actor_type="SYSTEM_WORKER",
        )
    with tenant_scoped_transaction(m11_6_6_session_factory, ctx) as session:
        rej = session.scalar(
            select(RecoveryEvent).where(
                RecoveryEvent.target_resource_id == dl_job_id,
                RecoveryEvent.event_type == "REJECTED_POLICY",
            )
        )
        assert rej is not None
