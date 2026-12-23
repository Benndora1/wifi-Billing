import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

import app.modules.monitoring.reconciliation_service as recon_mod
from app.api.v1.auth import get_login_throttler
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.main import create_app
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import User
from app.modules.identity.security import hash_password
from app.modules.identity.service import ConflictError
from app.modules.identity.throttling import LoginThrottler
from app.modules.monitoring.models import ReconciliationFinding, ReconciliationRun
from app.modules.monitoring.reconciliation_service import run_tenant_reconciliation
from app.modules.payments.models import (
    Payment,
    PaymentAllocation,
    PaymentGatewayAccount,
    PaymentIntent,
    PaymentRefund,
)
from app.modules.subscriptions.models import (
    PaymentRefundAllocation,
    ProvisioningJob,
    Subscription,
    SubscriptionAllocation,
)


@pytest.fixture(scope="module")
def m11_4_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=6, max_overflow=6)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.4 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_4_session_factory(m11_4_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_4_engine)


@pytest.fixture()
def m11_4_env(
    m11_4_session_factory: sessionmaker[Session],
) -> Iterator[dict[str, object]]:
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M11.4 Reconciliation API",
        app_env="test",
        database_url=base.database_url,
        redis_url="redis://127.0.0.1:1/0",
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        login_max_attempts_per_window=100,
        stuck_job_threshold_seconds=300,
        cookie_secure=False,
        auth_expose_dev_tokens=True,
    )
    app = create_app(settings)
    throttler = LoginThrottler(settings)
    app.dependency_overrides[get_db_session_factory] = lambda: m11_4_session_factory
    app.dependency_overrides[get_login_throttler] = lambda: throttler
    client = TestClient(app)

    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m114-admin-{suffix}@example.com"
    owner_a_email = f"m114-owner-a-{suffix}@example.com"
    owner_b_email = f"m114-owner-b-{suffix}@example.com"
    plan_code = f"m114-plan-{suffix}"

    with m11_4_session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M11.4 Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        session.add(admin)
        session.flush()
        admin_id = admin.id

    admin_tok = client.post(
        "/api/v1/auth/token", json={"email": admin_email, "password": password}
    ).json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    plan_id = client.post(
        "/api/v1/platform/saas-plans",
        headers=admin_hdr,
        json={
            "code": plan_code,
            "name": "M11.4 Plan",
            "monthly_price": "5000.00",
            "currency_code": "KES",
        },
    ).json()["id"]

    t_a = client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": "M11.4 ISP A",
            "slug": f"m114-a-{suffix}",
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_a_email,
            "owner_full_name": "Owner A",
            "owner_password": password,
        },
    ).json()
    t_b = client.post(
        "/api/v1/platform/tenants",
        headers=admin_hdr,
        json={
            "name": "M11.4 ISP B",
            "slug": f"m114-b-{suffix}",
            "saas_plan_code": plan_code,
            "subscription_status": "ACTIVE",
            "owner_email": owner_b_email,
            "owner_full_name": "Owner B",
            "owner_password": password,
        },
    ).json()
    tenant_a_id = UUID(t_a["tenant"]["id"])
    tenant_b_id = UUID(t_b["tenant"]["id"])

    tok_a = client.post(
        "/api/v1/auth/token", json={"email": owner_a_email, "password": password}
    ).json()["access_token"]
    tok_b = client.post(
        "/api/v1/auth/token", json={"email": owner_b_email, "password": password}
    ).json()["access_token"]
    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    hdr_b = {"Authorization": f"Bearer {tok_b}"}

    # Seed Tenant A customer, network account, bandwidth profile, package & snapshot
    cust_id = UUID(
        client.post(
            "/api/v1/customers",
            headers=hdr_a,
            json={
                "customer_code": f"M114-{suffix}",
                "customer_type": "REGISTERED",
                "full_name": "Recon Customer",
            },
        ).json()["id"]
    )
    acct_id = UUID(
        client.post(
            f"/api/v1/customers/{cust_id}/network-accounts",
            headers=hdr_a,
            json={"account_type": "HOTSPOT", "username": f"m114u_{suffix}"},
        ).json()["id"]
    )
    bw_id = client.post(
        "/api/v1/bandwidth-profiles",
        headers=hdr_a,
        json={
            "name": "M11.4 10M",
            "code": f"m114-10m-{suffix}",
            "download_kbps": 10240,
            "upload_kbps": 5120,
        },
    ).json()["id"]
    pkg_id = client.post(
        "/api/v1/internet-packages",
        headers=hdr_a,
        json={
            "bandwidth_profile_id": bw_id,
            "name": "M11.4 Daily",
            "code": f"m114-day-{suffix}",
            "package_type": "TIME_BASED",
            "price": "100.00",
            "currency_code": "KES",
            "validity_minutes": 1440,
            "validity_start_policy": "PAYMENT_CONFIRMATION",
            "is_unlimited": False,
        },
    ).json()["id"]
    snap_id = UUID(
        client.post(f"/api/v1/internet-packages/{pkg_id}/snapshots", headers=hdr_a).json()["id"]
    )

    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        gw = PaymentGatewayAccount(
            tenant_id=tenant_a_id,
            provider_code="MPESA_DARAJA",
            environment="SANDBOX",
            shortcode="174379",
            shortcode_type="PAYBILL",
            callback_base_url="https://api.example.com",
            callback_secret_hash="a" * 64,
            credentials_ciphertext=b"cipher",
            credentials_nonce=b"123456789012",
            key_version=1,
            is_active=True,
        )
        session.add(gw)
        session.flush()
        gw_id = gw.id

    yield {
        "client": client,
        "settings": settings,
        "admin_hdr": admin_hdr,
        "hdr_a": hdr_a,
        "hdr_b": hdr_b,
        "tenant_a_id": tenant_a_id,
        "tenant_b_id": tenant_b_id,
        "cust_id": cust_id,
        "acct_id": acct_id,
        "snap_id": snap_id,
        "gw_id": gw_id,
        "suffix": suffix,
        "ctx_a": ctx_a,
    }

    admin_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M11.4 test cleanup")
    with platform_admin_transaction(
        m11_4_session_factory, admin_ctx, record_audit=False
    ) as session:
        tids = [tenant_a_id, tenant_b_id]
        for stmt in [
            "DELETE FROM public.reconciliation_findings WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.reconciliation_runs WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.provisioning_jobs WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.subscription_allocations WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.subscriptions WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.payment_refund_allocations WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.payment_refunds WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.payment_allocations WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.payments WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.payment_intents WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.payment_gateway_accounts WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.package_snapshots WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.internet_packages WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.bandwidth_profiles WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.network_accounts WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.customers WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_subscriptions WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_settings WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_domains WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.user_roles WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenant_memberships WHERE tenant_id = ANY(:tids)",
            "DELETE FROM audit.audit_logs WHERE tenant_id = ANY(:tids)",
            "DELETE FROM public.tenants WHERE id = ANY(:tids)",
        ]:
            session.execute(text(stmt), {"tids": tids})
        session.execute(
            text("DELETE FROM public.saas_plans WHERE id = :pid"), {"pid": UUID(plan_id)}
        )


def _make_intent(
    tenant_id: UUID,
    gw_id: UUID,
    cust_id: UUID,
    snap_id: UUID,
    *,
    tag: str,
    amount: Decimal = Decimal("100.00"),
    status: str = "CONFIRMED",
) -> PaymentIntent:
    return PaymentIntent(
        tenant_id=tenant_id,
        gateway_account_id=gw_id,
        customer_id=cust_id,
        package_snapshot_id=snap_id,
        idempotency_key=f"idem-{tag}-{uuid4().hex[:6]}",
        request_fingerprint=uuid4().hex,
        internal_reference=f"WF{uuid4().hex[:8].upper()}",
        expected_amount=amount,
        currency_code="KES",
        payer_phone_e164="+254700000001",
        provider_code="MPESA_DARAJA",
        status=status,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )


def test_m11_4_valid_payment_overpayment_subscription_and_scheduled_produce_zero_findings(
    m11_4_session_factory: sessionmaker[Session],
    m11_4_env: dict[str, object],
) -> None:
    """Valid payments, valid overpayments, active subs, and future scheduled subs -> 0 findings."""
    client = m11_4_env["client"]
    hdr_a = m11_4_env["hdr_a"]
    tenant_a_id = m11_4_env["tenant_a_id"]
    gw_id = m11_4_env["gw_id"]
    cust_id = m11_4_env["cust_id"]
    acct_id = m11_4_env["acct_id"]
    snap_id = m11_4_env["snap_id"]
    ctx_a = m11_4_env["ctx_a"]
    assert isinstance(client, TestClient) and isinstance(hdr_a, dict)
    assert isinstance(tenant_a_id, UUID) and isinstance(gw_id, UUID)
    assert isinstance(cust_id, UUID) and isinstance(acct_id, UUID) and isinstance(snap_id, UUID)
    assert isinstance(ctx_a, VerifiedTenantContext)

    now = datetime.now(UTC)
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        # 1. Valid exact payment + PACKAGE_PURCHASE allocation + active subscription + SUCCEEDED job
        i_ok = _make_intent(tenant_a_id, gw_id, cust_id, snap_id, tag="ok")
        session.add(i_ok)
        session.flush()
        p_ok = Payment(
            tenant_id=tenant_a_id,
            payment_intent_id=i_ok.id,
            gateway_account_id=gw_id,
            customer_id=cust_id,
            provider_code="MPESA_DARAJA",
            provider_transaction_ref=f"ws_CO_ok_{uuid4().hex[:8]}",
            amount=Decimal("100.00"),
            currency_code="KES",
            settlement_status="CONFIRMED",
        )
        session.add(p_ok)
        session.flush()
        pa_ok = PaymentAllocation(
            tenant_id=tenant_a_id,
            payment_id=p_ok.id,
            customer_id=cust_id,
            allocation_type="PACKAGE_PURCHASE",
            amount=Decimal("100.00"),
            currency_code="KES",
            target_resource_type="package_snapshot",
            target_resource_id=str(snap_id),
        )
        session.add(pa_ok)
        session.flush()
        sub_ok = Subscription(
            tenant_id=tenant_a_id,
            customer_id=cust_id,
            network_account_id=acct_id,
            package_snapshot_id=snap_id,
            status="ACTIVE",
            validity_start_policy="PAYMENT_CONFIRMATION",
            starts_at=now,
            expires_at=now + timedelta(hours=24),
        )
        session.add(sub_ok)
        session.flush()
        session.add(
            SubscriptionAllocation(
                tenant_id=tenant_a_id,
                subscription_id=sub_ok.id,
                payment_allocation_id=pa_ok.id,
                allocated_amount=Decimal("100.00"),
                currency_code="KES",
            )
        )
        session.add(
            ProvisioningJob(
                tenant_id=tenant_a_id,
                subscription_id=sub_ok.id,
                job_type="ACTIVATE_RADIUS",
                status="SUCCEEDED",
                idempotency_key=f"act-ok-{uuid4().hex[:6]}",
                attempts=1,
                max_attempts=5,
            )
        )

        # 2. Valid M9 overpayment (150 paid, 100 PACKAGE_PURCHASE + 50 OVERPAYMENT_CREDIT)
        #    + legitimately future SCHEDULED subscription
        i_over = _make_intent(tenant_a_id, gw_id, cust_id, snap_id, tag="over")
        session.add(i_over)
        session.flush()
        p_over = Payment(
            tenant_id=tenant_a_id,
            payment_intent_id=i_over.id,
            gateway_account_id=gw_id,
            customer_id=cust_id,
            provider_code="MPESA_DARAJA",
            provider_transaction_ref=f"ws_CO_over_{uuid4().hex[:8]}",
            amount=Decimal("150.00"),
            currency_code="KES",
            settlement_status="OVERPAID",
        )
        session.add(p_over)
        session.flush()
        pa_over_pkg = PaymentAllocation(
            tenant_id=tenant_a_id,
            payment_id=p_over.id,
            customer_id=cust_id,
            allocation_type="PACKAGE_PURCHASE",
            amount=Decimal("100.00"),
            currency_code="KES",
            target_resource_type="package_snapshot",
            target_resource_id=str(snap_id),
        )
        pa_over_credit = PaymentAllocation(
            tenant_id=tenant_a_id,
            payment_id=p_over.id,
            customer_id=cust_id,
            allocation_type="OVERPAYMENT_CREDIT",
            amount=Decimal("50.00"),
            currency_code="KES",
            target_resource_type="customer_credit",
            target_resource_id=str(cust_id),
        )
        session.add_all([pa_over_pkg, pa_over_credit])
        session.flush()
        sub_sched = Subscription(
            tenant_id=tenant_a_id,
            customer_id=cust_id,
            network_account_id=acct_id,
            package_snapshot_id=snap_id,
            status="SCHEDULED",
            validity_start_policy="SCHEDULED_START",
            scheduled_start_at=now + timedelta(hours=6),
        )
        session.add(sub_sched)
        session.flush()
        session.add(
            SubscriptionAllocation(
                tenant_id=tenant_a_id,
                subscription_id=sub_sched.id,
                payment_allocation_id=pa_over_pkg.id,
                allocated_amount=Decimal("100.00"),
                currency_code="KES",
            )
        )

    res = client.post("/api/v1/ops/reconciliation/run", headers=hdr_a, json={"batch_size": 50})
    assert res.status_code == 201
    run_body = res.json()
    assert run_body["status"] == "COMPLETED"
    assert run_body["findings_created"] == 0
    assert run_body["rules_failed_json"] == []
    assert set(run_body["rules_evaluated_json"]) == {
        "payments",
        "refunds",
        "subscriptions",
        "provisioning",
    }
    assert client.get("/api/v1/ops/reconciliation/findings", headers=hdr_a).json() == []


def test_m11_4_discrepancies_idempotency_immutability_isolation_and_review(
    m11_4_session_factory: sessionmaker[Session],
    m11_4_env: dict[str, object],
) -> None:
    """Detect all payment, overpayment, refund, subscription, and provisioning discrepancies."""
    client = m11_4_env["client"]
    hdr_a = m11_4_env["hdr_a"]
    hdr_b = m11_4_env["hdr_b"]
    tenant_a_id = m11_4_env["tenant_a_id"]
    gw_id = m11_4_env["gw_id"]
    cust_id = m11_4_env["cust_id"]
    acct_id = m11_4_env["acct_id"]
    snap_id = m11_4_env["snap_id"]
    ctx_a = m11_4_env["ctx_a"]
    assert isinstance(client, TestClient) and isinstance(hdr_a, dict) and isinstance(hdr_b, dict)
    assert isinstance(tenant_a_id, UUID) and isinstance(gw_id, UUID)
    assert isinstance(cust_id, UUID) and isinstance(acct_id, UUID) and isinstance(snap_id, UUID)
    assert isinstance(ctx_a, VerifiedTenantContext)

    now = datetime.now(UTC)
    old_ts = now - timedelta(minutes=20)

    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        # 1. Confirmed payment without allocation
        i_noalloc = _make_intent(tenant_a_id, gw_id, cust_id, snap_id, tag="noalloc")
        session.add(i_noalloc)
        session.flush()
        p_noalloc = Payment(
            tenant_id=tenant_a_id,
            payment_intent_id=i_noalloc.id,
            gateway_account_id=gw_id,
            customer_id=cust_id,
            provider_code="MPESA_DARAJA",
            provider_transaction_ref=f"ws_noalloc_{uuid4().hex[:8]}",
            amount=Decimal("100.00"),
            currency_code="KES",
            settlement_status="CONFIRMED",
        )
        session.add(p_noalloc)

        # 2. Allocation total mismatch (100 paid, only 70 allocated)
        i_mismatch = _make_intent(tenant_a_id, gw_id, cust_id, snap_id, tag="mismatch")
        session.add(i_mismatch)
        session.flush()
        p_mismatch = Payment(
            tenant_id=tenant_a_id,
            payment_intent_id=i_mismatch.id,
            gateway_account_id=gw_id,
            customer_id=cust_id,
            provider_code="MPESA_DARAJA",
            provider_transaction_ref=f"ws_mismatch_{uuid4().hex[:8]}",
            amount=Decimal("100.00"),
            currency_code="KES",
            settlement_status="CONFIRMED",
        )
        session.add(p_mismatch)
        session.flush()
        pa_mismatch = PaymentAllocation(
            tenant_id=tenant_a_id,
            payment_id=p_mismatch.id,
            customer_id=cust_id,
            allocation_type="PACKAGE_PURCHASE",
            amount=Decimal("70.00"),
            currency_code="KES",
            target_resource_type="package_snapshot",
            target_resource_id=str(snap_id),
        )
        session.add(pa_mismatch)

        # 3. Invalid overpayment allocation (150 paid on 100 expected, all in PACKAGE_PURCHASE)
        i_badover = _make_intent(tenant_a_id, gw_id, cust_id, snap_id, tag="badover")
        session.add(i_badover)
        session.flush()
        p_badover = Payment(
            tenant_id=tenant_a_id,
            payment_intent_id=i_badover.id,
            gateway_account_id=gw_id,
            customer_id=cust_id,
            provider_code="MPESA_DARAJA",
            provider_transaction_ref=f"ws_badover_{uuid4().hex[:8]}",
            amount=Decimal("150.00"),
            currency_code="KES",
            settlement_status="OVERPAID",
        )
        session.add(p_badover)
        session.flush()
        session.add(
            PaymentAllocation(
                tenant_id=tenant_a_id,
                payment_id=p_badover.id,
                customer_id=cust_id,
                allocation_type="PACKAGE_PURCHASE",
                amount=Decimal("150.00"),
                currency_code="KES",
                target_resource_type="package_snapshot",
                target_resource_id=str(snap_id),
            )
        )

        # 4. Refund allocation inconsistencies:
        #    - Refund amount (80) != sum of refund allocations (90)
        #    - Refund allocation (90) > source allocation (70)
        #    - Refund allocation pointing to allocation on a different payment
        ref_bad = PaymentRefund(
            tenant_id=tenant_a_id,
            payment_id=p_mismatch.id,
            refund_type="PARTIAL_REFUND",
            amount=Decimal("80.00"),
            currency_code="KES",
            reason="Test inconsistent refund",
            status="RECORDED",
        )
        session.add(ref_bad)
        session.flush()
        session.add(
            PaymentRefundAllocation(
                tenant_id=tenant_a_id,
                payment_refund_id=ref_bad.id,
                payment_allocation_id=pa_mismatch.id,
                amount=Decimal("90.00"),
                currency_code="KES",
            )
        )

        # 5. Subscription without valid purchase allocation & expired still ACTIVE
        sub_orphan = Subscription(
            tenant_id=tenant_a_id,
            customer_id=cust_id,
            network_account_id=acct_id,
            package_snapshot_id=snap_id,
            status="ACTIVE",
            validity_start_policy="PAYMENT_CONFIRMATION",
            starts_at=old_ts - timedelta(hours=25),
            expires_at=old_ts,
        )
        session.add(sub_orphan)
        session.flush()

        # 6. Subscription requiring provisioning lacking job & stuck RUNNING job + DEAD_LETTER job
        sub_nojob = Subscription(
            tenant_id=tenant_a_id,
            customer_id=cust_id,
            network_account_id=acct_id,
            package_snapshot_id=snap_id,
            status="PENDING_ACTIVATION",
            validity_start_policy="PAYMENT_CONFIRMATION",
        )
        session.add(sub_nojob)
        session.flush()

        stuck_job = ProvisioningJob(
            tenant_id=tenant_a_id,
            subscription_id=sub_orphan.id,
            job_type="ACTIVATE_RADIUS",
            status="RUNNING",
            idempotency_key=f"stuck-{uuid4().hex[:6]}",
            attempts=1,
            max_attempts=5,
        )
        dl_job = ProvisioningJob(
            tenant_id=tenant_a_id,
            subscription_id=sub_orphan.id,
            job_type="DISCONNECT_SESSION",
            status="DEAD_LETTER",
            idempotency_key=f"dl-{uuid4().hex[:6]}",
            attempts=5,
            max_attempts=5,
        )
        session.add_all([stuck_job, dl_job])
        session.flush()
        stuck_job_id = stuck_job.id
        p_noalloc_id = p_noalloc.id
        sub_orphan_id = sub_orphan.id
        session.execute(
            text("UPDATE public.provisioning_jobs SET updated_at = :ts WHERE id = :jid"),
            {"ts": old_ts, "jid": stuck_job_id},
        )

    # Snapshot source financial & subscription state BEFORE reconciliation
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        before_payment_count = len(session.scalars(select(Payment)).all())
        before_alloc_count = len(session.scalars(select(PaymentAllocation)).all())
        before_sub_status = session.scalar(
            select(Subscription.status).where(Subscription.id == sub_orphan_id)
        )
        before_job_status = session.scalar(
            select(ProvisioningJob.status).where(ProvisioningJob.id == stuck_job_id)
        )

    # Run 1
    run1_res = client.post("/api/v1/ops/reconciliation/run", headers=hdr_a, json={"batch_size": 2})
    assert run1_res.status_code == 201
    run1 = run1_res.json()
    assert run1["status"] == "COMPLETED"
    assert run1["findings_created"] >= 8
    assert run1["findings_updated"] == 0

    findings_1 = client.get("/api/v1/ops/reconciliation/findings", headers=hdr_a).json()
    rule_codes = {f["rule_code"] for f in findings_1}
    assert {
        "PAY_CONFIRMED_MISSING_ALLOCATION",
        "PAY_ALLOCATION_TOTAL_MISMATCH",
        "PAY_OVERPAYMENT_ALLOCATION_INVALID",
        "REFUND_ALLOCATION_TOTAL_MISMATCH",
        "REFUND_EXCEEDS_SOURCE_ALLOCATION",
        "SUB_ACTIVE_MISSING_PURCHASE_ALLOCATION",
        "SUB_EXPIRED_STILL_ACTIVE",
        "PROV_SUBSCRIPTION_MISSING_JOB",
        "PROV_JOB_STUCK_RUNNING",
        "PROV_DEAD_LETTER_ON_ACTIVE_SUB",
    }.issubset(rule_codes)

    # Verify ZERO PII (no phone numbers) in finding evidence_json
    for f in findings_1:
        assert "+254700000001" not in str(f["evidence_json"])

    # Run 2 (idempotent): ZERO new findings created, existing ones updated with occurrence_count=2
    run2_res = client.post("/api/v1/ops/reconciliation/run", headers=hdr_a, json={"batch_size": 2})
    assert run2_res.status_code == 201
    run2 = run2_res.json()
    assert run2["findings_created"] == 0
    assert run2["findings_updated"] == len(findings_1)

    findings_2 = client.get("/api/v1/ops/reconciliation/findings", headers=hdr_a).json()
    assert len(findings_2) == len(findings_1)
    assert all(f["occurrence_count"] == 2 for f in findings_2)

    # Review a finding (marks RESOLVED without touching financial records); next run reopens it
    target_finding = next(
        f for f in findings_2 if f["rule_code"] == "PAY_CONFIRMED_MISSING_ALLOCATION"
    )
    patch_res = client.patch(
        f"/api/v1/ops/reconciliation/findings/{target_finding['id']}",
        headers=hdr_a,
        json={"resolution_status": "RESOLVED", "resolution_notes": "Investigated manually"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["resolution_status"] == "RESOLVED"
    assert patch_res.json()["resolved_at"] is not None

    # Re-run while underlying issue still exists -> finding is REOPENED cleanly
    run3 = client.post("/api/v1/ops/reconciliation/run", headers=hdr_a).json()
    assert run3["findings_reopened"] == 1
    reopened = client.get(
        f"/api/v1/ops/reconciliation/findings/{target_finding['id']}", headers=hdr_a
    ).json()
    assert reopened["resolution_status"] == "OPEN"
    assert reopened["occurrence_count"] == 3

    # Summary & runs endpoints
    summary_res = client.get("/api/v1/ops/reconciliation/summary", headers=hdr_a)
    assert summary_res.status_code == 200
    assert summary_res.json()["open_findings"] == len(findings_1)
    assert summary_res.json()["latest_run"]["id"] == run3["id"]

    runs_list = client.get("/api/v1/ops/reconciliation/runs", headers=hdr_a).json()
    assert len(runs_list) == 3
    assert (
        client.get(f"/api/v1/ops/reconciliation/runs/{run1['id']}", headers=hdr_a).status_code
        == 200
    )

    # Strict tenant isolation & unauthorized access checks
    assert client.post("/api/v1/ops/reconciliation/run").status_code == 401
    assert client.get("/api/v1/ops/reconciliation/findings").status_code == 401
    assert client.get("/api/v1/ops/reconciliation/summary").status_code == 401

    assert client.get("/api/v1/ops/reconciliation/findings", headers=hdr_b).json() == []
    assert client.get("/api/v1/ops/reconciliation/runs", headers=hdr_b).json() == []
    assert (
        client.get(f"/api/v1/ops/reconciliation/runs/{run1['id']}", headers=hdr_b).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/ops/reconciliation/findings/{target_finding['id']}", headers=hdr_b
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/ops/reconciliation/findings/{target_finding['id']}",
            headers=hdr_b,
            json={"resolution_status": "DISMISSED"},
        ).status_code
        == 404
    )

    # Confirm source financial & subscription records remain 100% UNCHANGED
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        assert len(session.scalars(select(Payment)).all()) == before_payment_count
        assert len(session.scalars(select(PaymentAllocation)).all()) == before_alloc_count
        assert (
            session.scalar(select(Subscription.status).where(Subscription.id == sub_orphan_id))
            == before_sub_status
        )
        assert (
            session.scalar(select(ProvisioningJob.status).where(ProvisioningJob.id == stuck_job_id))
            == before_job_status
        )
        p_check = session.scalar(select(Payment).where(Payment.id == p_noalloc_id))
        assert p_check is not None and p_check.amount == Decimal("100.00")


def test_m11_4_concurrent_execution_and_partial_failure_handling(
    m11_4_session_factory: sessionmaker[Session],
    m11_4_env: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent runs reject overlap (409); partial failures never mark COMPLETED."""
    settings = m11_4_env["settings"]
    ctx_a = m11_4_env["ctx_a"]
    assert isinstance(settings, Settings) and isinstance(ctx_a, VerifiedTenantContext)

    # 1. Partial failure: one rule group fails -> status == PARTIAL_FAILURE (never COMPLETED!)
    def _failing_refund_group(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("Simulated DB timeout during refund reconciliation")

    monkeypatch.setitem(recon_mod._RULE_EVALUATORS, "refunds", _failing_refund_group)
    partial_run = run_tenant_reconciliation(
        m11_4_session_factory,
        tenant_ctx=ctx_a,
        settings=settings,
    )
    assert partial_run.status == "PARTIAL_FAILURE"
    assert partial_run.rules_failed_json == ["refunds"]
    assert set(partial_run.rules_evaluated_json) == {"payments", "subscriptions", "provisioning"}
    assert (
        partial_run.error_summary is not None
        and "refunds: RuntimeError" in partial_run.error_summary
    )
    monkeypatch.undo()

    # 2. Concurrent execution: 2 threads race -> 1 succeeds, 1 conflicts
    entered = threading.Event()
    release = threading.Event()
    real_pay_eval = recon_mod._RULE_EVALUATORS["payments"]

    def _slow_pay_eval(*args: object, **kwargs: object) -> object:
        entered.set()
        release.wait(timeout=5.0)
        return real_pay_eval(*args, **kwargs)

    monkeypatch.setitem(recon_mod._RULE_EVALUATORS, "payments", _slow_pay_eval)
    outcomes: list[str] = []

    def _run_one(is_first: bool) -> None:
        if not is_first:
            assert entered.wait(timeout=5.0)
        try:
            r = run_tenant_reconciliation(
                m11_4_session_factory,
                tenant_ctx=ctx_a,
                settings=settings,
            )
            outcomes.append(r.status)
        except ConflictError:
            outcomes.append("CONFLICT")
        finally:
            if not is_first:
                release.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_run_one, True)
        f2 = pool.submit(_run_one, False)
        f1.result()
        f2.result()

    assert sorted(outcomes) == ["COMPLETED", "CONFLICT"]

    # Confirm no stuck RUNNING runs remain after completion
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        running = session.scalars(
            select(ReconciliationRun).where(ReconciliationRun.status == "RUNNING")
        ).all()
        assert running == []
        # Confirm ReconciliationFinding table is cleanly queryable under RLS
        assert isinstance(session.scalars(select(ReconciliationFinding)).all(), list)


def test_m11_4_celery_task_e2e_tenant_isolation_failure_and_consistency(
    m11_4_session_factory: sessionmaker[Session],
    m11_4_env: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end Celery task tests for tenant RLS isolation, pagination, failures & audit."""
    from sqlalchemy.exc import DBAPIError

    import workers.celery_app as celery_mod
    from app.modules.audit.models import AuditLog

    client = m11_4_env["client"]
    hdr_a = m11_4_env["hdr_a"]
    hdr_b = m11_4_env["hdr_b"]
    tenant_a_id = m11_4_env["tenant_a_id"]
    tenant_b_id = m11_4_env["tenant_b_id"]
    gw_id = m11_4_env["gw_id"]
    cust_id = m11_4_env["cust_id"]
    snap_id = m11_4_env["snap_id"]
    ctx_a = m11_4_env["ctx_a"]
    assert isinstance(client, TestClient) and isinstance(hdr_a, dict) and isinstance(hdr_b, dict)
    assert isinstance(tenant_a_id, UUID) and isinstance(tenant_b_id, UUID)
    assert isinstance(gw_id, UUID) and isinstance(cust_id, UUID) and isinstance(snap_id, UUID)
    assert isinstance(ctx_a, VerifiedTenantContext)

    # 8. Celery task is registered and discoverable on celery_app
    task_name = "workers.celery_app.reconcile_tenant_task"
    assert task_name in celery_mod.celery_app.tasks
    assert celery_mod.celery_app.tasks[task_name].name == task_name

    # Bind worker session factory to test pool so connection reuse is exercised directly
    monkeypatch.setattr(celery_mod, "_worker_session_factory", m11_4_session_factory)

    # Seed 3 discrepant payments in Tenant A (to exercise multi-batch keyset pagination batch=1)
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        a_payment_ids: list[UUID] = []
        for idx in range(3):
            intent = _make_intent(tenant_a_id, gw_id, cust_id, snap_id, tag=f"cel-a-{idx}")
            session.add(intent)
            session.flush()
            pay = Payment(
                tenant_id=tenant_a_id,
                payment_intent_id=intent.id,
                gateway_account_id=gw_id,
                customer_id=cust_id,
                provider_code="MPESA_DARAJA",
                provider_transaction_ref=f"ws_cel_a_{idx}_{uuid4().hex[:6]}",
                amount=Decimal("100.00"),
                currency_code="KES",
                settlement_status="CONFIRMED",
            )
            session.add(pay)
            session.flush()
            a_payment_ids.append(pay.id)

    # Seed 1 discrepant payment in Tenant B
    ctx_b = VerifiedTenantContext(
        tenant_id=tenant_b_id, user_id=UUID(int=0), membership_id=UUID(int=0)
    )
    with tenant_scoped_transaction(m11_4_session_factory, ctx_b) as session:
        gw_b = PaymentGatewayAccount(
            tenant_id=tenant_b_id,
            provider_code="MPESA_DARAJA",
            environment="SANDBOX",
            shortcode="174380",
            shortcode_type="PAYBILL",
            callback_base_url="https://api.example.com",
            callback_secret_hash="b" * 64,
            credentials_ciphertext=b"cipher_b",
            credentials_nonce=b"123456789012",
            key_version=1,
            is_active=True,
        )
        session.add(gw_b)
        session.flush()
        pay_b = Payment(
            tenant_id=tenant_b_id,
            payment_intent_id=None,
            gateway_account_id=gw_b.id,
            customer_id=None,
            provider_code="MPESA_DARAJA",
            provider_transaction_ref=f"ws_cel_b_{uuid4().hex[:6]}",
            amount=Decimal("250.00"),
            currency_code="KES",
            settlement_status="CONFIRMED",
        )
        session.add(pay_b)
        session.flush()
        b_payment_id = pay_b.id

    # 1. Execute actual Celery task for Tenant A with batch_size=1 (3 batches for 3 payments)
    res_a = celery_mod.reconcile_tenant_task.apply(args=[str(tenant_a_id), 1]).get()
    assert res_a["status"] == "COMPLETED"
    assert res_a["tenant_id"] == str(tenant_a_id)
    assert res_a["findings_created"] == 3
    run_a_id = UUID(res_a["run_id"])

    # Tenant A sees ONLY its 3 findings; Tenant B still has 0 findings
    findings_a = client.get("/api/v1/ops/reconciliation/findings", headers=hdr_a).json()
    assert len(findings_a) == 3
    assert {UUID(f["resource_id"]) for f in findings_a} == set(a_payment_ids)
    assert client.get("/api/v1/ops/reconciliation/findings", headers=hdr_b).json() == []

    # 2 & 5. Execute actual Celery task for Tenant B sequentially on the SAME worker/pool
    res_b = celery_mod.reconcile_tenant_task.apply(args=[str(tenant_b_id), 1]).get()
    assert res_b["status"] == "COMPLETED"
    assert res_b["tenant_id"] == str(tenant_b_id)
    assert res_b["findings_created"] == 1

    # 3. Cross-tenant isolation: Tenant B sees ONLY Tenant B's finding; Tenant A cannot access it
    findings_b = client.get("/api/v1/ops/reconciliation/findings", headers=hdr_b).json()
    assert len(findings_b) == 1
    assert UUID(findings_b[0]["resource_id"]) == b_payment_id
    assert (
        client.get(
            f"/api/v1/ops/reconciliation/findings/{findings_b[0]['id']}", headers=hdr_a
        ).status_code
        == 404
    )

    # Sequential re-run for Tenant A after Tenant B: zero leak, idempotent update
    res_a2 = celery_mod.reconcile_tenant_task.apply(args=[str(tenant_a_id), 1]).get()
    assert res_a2["status"] == "COMPLETED"
    assert res_a2["findings_created"] == 0
    assert res_a2["findings_updated"] == 3

    # 4. A task/transaction for Tenant A CANNOT create a finding under Tenant B (FORCE RLS)
    with pytest.raises(DBAPIError), tenant_scoped_transaction(m11_4_session_factory, ctx_a) as sess:
        sess.add(
            ReconciliationFinding(
                tenant_id=tenant_b_id,
                dedup_key=f"CROSS_TENANT:{uuid4().hex}",
                rule_code="PAY_CONFIRMED_MISSING_ALLOCATION",
                classification="DETERMINISTIC",
                severity="HIGH",
                resource_type="payment",
                resource_id=str(b_payment_id),
                summary="Cross-tenant write attempt must fail under FORCE RLS",
                evidence_json={},
                last_run_id=run_a_id,
            )
        )
        sess.flush()

    # Finding review creates immutable AuditLog entry with source_records_modified=False
    review_res = client.patch(
        f"/api/v1/ops/reconciliation/findings/{findings_a[0]['id']}",
        headers=hdr_a,
        json={"resolution_status": "ACKNOWLEDGED", "resolution_notes": "Checked in Celery test"},
    )
    assert review_res.status_code == 200
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        audit_row = session.scalar(
            select(AuditLog).where(
                AuditLog.tenant_id == tenant_a_id,
                AuditLog.action == "reconciliation.finding_reviewed",
                AuditLog.resource_id == findings_a[0]["id"],
            )
        )
        assert audit_row is not None
        assert audit_row.metadata_json.get("source_records_modified") is False

    # 6. Database failure in all rule groups produces FAILED run state (never stuck RUNNING)
    def _db_boom(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("Simulated PostgreSQL failure")

    for g in recon_mod.ALL_RULE_GROUPS:
        monkeypatch.setitem(recon_mod._RULE_EVALUATORS, g, _db_boom)
    res_fail = celery_mod.reconcile_tenant_task.apply(args=[str(tenant_a_id), 10]).get()
    assert res_fail["status"] == "FAILED"
    monkeypatch.undo()
    monkeypatch.setattr(celery_mod, "_worker_session_factory", m11_4_session_factory)

    # 7. Orphaned stale RUNNING run (simulated crashed worker) is detected & marked FAILED
    stale_run_id = uuid4()
    stale_ts = datetime.now(UTC) - timedelta(hours=2)
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        session.add(
            ReconciliationRun(
                id=stale_run_id,
                tenant_id=tenant_a_id,
                status="RUNNING",
                trigger_source="CELERY_SCHEDULED",
                batch_size=50,
                started_at=stale_ts,
                last_progress_at=stale_ts,
                lease_token=uuid4(),
            )
        )
    res_recover = celery_mod.reconcile_tenant_task.apply(
        args=[str(tenant_a_id), 50, 60]
    ).get()
    assert res_recover["status"] == "COMPLETED"
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        stale_row = session.scalar(
            select(ReconciliationRun).where(ReconciliationRun.id == stale_run_id)
        )
        assert stale_row is not None
        assert stale_row.status == "FAILED"
        assert stale_row.finished_at is not None
        assert stale_row.error_summary is not None and "stale" in stale_row.error_summary.lower()

    # Celery broker submission failure leaves ZERO orphaned RUNNING runs
    from kombu.exceptions import (  # type: ignore[import-untyped]
        OperationalError as KombuOperationalError,
    )
    from redis.exceptions import RedisError

    with tenant_scoped_transaction(m11_4_session_factory, ctx_b) as session:
        runs_before = len(session.scalars(select(ReconciliationRun)).all())
    monkeypatch.setattr(celery_mod.celery_app.conf, "broker_url", "redis://127.0.0.1:1/0")
    with pytest.raises((KombuOperationalError, RedisError, OSError)):
        celery_mod.reconcile_tenant_task.apply_async(
            args=[str(tenant_b_id)], retry=False
        )
    with tenant_scoped_transaction(m11_4_session_factory, ctx_b) as session:
        runs_after = session.scalars(select(ReconciliationRun)).all()
        assert len(runs_after) == runs_before
        assert all(r.status != "RUNNING" for r in runs_after)


def test_m11_4_stale_run_progress_lease_fencing_and_race_protection(
    m11_4_session_factory: sessionmaker[Session],
    m11_4_env: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify progress-based stale detection, lease fencing, and zombie-task race protection."""
    settings = m11_4_env["settings"]
    tenant_a_id = m11_4_env["tenant_a_id"]
    gw_id = m11_4_env["gw_id"]
    cust_id = m11_4_env["cust_id"]
    snap_id = m11_4_env["snap_id"]
    ctx_a = m11_4_env["ctx_a"]
    assert isinstance(settings, Settings) and isinstance(ctx_a, VerifiedTenantContext)
    assert isinstance(tenant_a_id, UUID) and isinstance(gw_id, UUID)
    assert isinstance(cust_id, UUID) and isinstance(snap_id, UUID)

    now = datetime.now(UTC)

    # 1. Slow but ACTIVE run (started 2h ago, last_progress_at 5s ago) MUST NOT be marked FAILED!
    slow_active_id = uuid4()
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        session.add(
            ReconciliationRun(
                id=slow_active_id,
                tenant_id=tenant_a_id,
                status="RUNNING",
                trigger_source="CELERY_SCHEDULED",
                batch_size=50,
                started_at=now - timedelta(hours=2),
                last_progress_at=now - timedelta(seconds=5),
                lease_token=uuid4(),
            )
        )

    with pytest.raises(ConflictError):
        run_tenant_reconciliation(
            m11_4_session_factory,
            tenant_ctx=ctx_a,
            settings=settings,
            stale_run_timeout_seconds=60,
        )

    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        still_running = session.scalar(
            select(ReconciliationRun).where(ReconciliationRun.id == slow_active_id)
        )
        assert still_running is not None
        assert still_running.status == "RUNNING"

    # 2. Genuinely abandoned run (last_progress_at > timeout) IS recovered to FAILED & unblocks
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        session.execute(
            text(
                "UPDATE public.reconciliation_runs SET last_progress_at = :ts WHERE id = :rid"
            ),
            {"ts": now - timedelta(hours=2), "rid": slow_active_id},
        )

    recovered_run = run_tenant_reconciliation(
        m11_4_session_factory,
        tenant_ctx=ctx_a,
        settings=settings,
        stale_run_timeout_seconds=60,
    )
    assert recovered_run.status == "COMPLETED"
    assert recovered_run.last_progress_at >= recovered_run.started_at
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        abandoned = session.scalar(
            select(ReconciliationRun).where(ReconciliationRun.id == slow_active_id)
        )
        assert abandoned is not None
        assert abandoned.status == "FAILED"
        assert abandoned.finished_at is not None

    # 3. Zombie task loses lease mid-run: MUST NOT write findings & MUST NOT overwrite FAILED!
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        intent = _make_intent(tenant_a_id, gw_id, cust_id, snap_id, tag="zombie")
        session.add(intent)
        session.flush()
        session.add(
            Payment(
                tenant_id=tenant_a_id,
                payment_intent_id=intent.id,
                gateway_account_id=gw_id,
                customer_id=cust_id,
                provider_code="MPESA_DARAJA",
                provider_transaction_ref=f"ws_zombie_{uuid4().hex[:6]}",
                amount=Decimal("100.00"),
                currency_code="KES",
                settlement_status="CONFIRMED",
            )
        )

    real_pay_eval = recon_mod._RULE_EVALUATORS["payments"]
    zombie_run_ids: list[UUID] = []

    def _zombie_pay_eval(*args: object, **kwargs: object) -> object:
        rid = kwargs["run_id"]
        assert isinstance(rid, UUID)
        zombie_run_ids.append(rid)
        # Simulate another worker marking this run FAILED as stale right before batch writes
        with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as s:
            row = s.scalar(select(ReconciliationRun).where(ReconciliationRun.id == rid))
            assert row is not None
            row.status = "FAILED"
            row.finished_at = datetime.now(UTC)
            row.error_summary = "Recovered as stale externally"
        return real_pay_eval(*args, **kwargs)

    monkeypatch.setitem(recon_mod._RULE_EVALUATORS, "payments", _zombie_pay_eval)
    zombie_result = run_tenant_reconciliation(
        m11_4_session_factory,
        tenant_ctx=ctx_a,
        settings=settings,
    )
    monkeypatch.undo()

    assert zombie_result.status == "FAILED"
    assert zombie_result.error_summary == "Recovered as stale externally"
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        # Zero findings written after lease loss!
        zombie_findings = session.scalars(
            select(ReconciliationFinding).where(
                ReconciliationFinding.last_run_id == zombie_run_ids[0]
            )
        ).all()
        assert zombie_findings == []

    # 4. Lease lost right before finalization: fenced finalization preserves FAILED
    real_prov_eval = recon_mod._RULE_EVALUATORS["provisioning"]

    def _post_batch_stolen_eval(*args: object, **kwargs: object) -> object:
        res = real_prov_eval(*args, **kwargs)
        rid = kwargs["run_id"]
        assert isinstance(rid, UUID)
        with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as s:
            row = s.scalar(select(ReconciliationRun).where(ReconciliationRun.id == rid))
            assert row is not None
            row.status = "FAILED"
            row.finished_at = datetime.now(UTC)
            row.error_summary = "Marked FAILED right before finalization"
        return res

    monkeypatch.setitem(recon_mod._RULE_EVALUATORS, "provisioning", _post_batch_stolen_eval)
    post_res = run_tenant_reconciliation(
        m11_4_session_factory,
        tenant_ctx=ctx_a,
        settings=settings,
        rule_groups=("provisioning",),
    )
    monkeypatch.undo()
    assert post_res.status == "FAILED"
    assert post_res.error_summary == "Marked FAILED right before finalization"


def test_m11_4_slow_batch_exceeding_timeout_is_not_reclaimed_and_proceeds(
    m11_4_session_factory: sessionmaker[Session],
    m11_4_env: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A batch exceeding stale_run_timeout_seconds is NOT reclaimed mid-batch or post-commit."""
    import time

    settings = m11_4_env["settings"]
    tenant_a_id = m11_4_env["tenant_a_id"]
    gw_id = m11_4_env["gw_id"]
    cust_id = m11_4_env["cust_id"]
    snap_id = m11_4_env["snap_id"]
    ctx_a = m11_4_env["ctx_a"]
    assert isinstance(settings, Settings) and isinstance(ctx_a, VerifiedTenantContext)
    assert isinstance(tenant_a_id, UUID) and isinstance(gw_id, UUID)
    assert isinstance(cust_id, UUID) and isinstance(snap_id, UUID)

    # Seed 2 discrepant payments so batch_size=1 requires multiple sequential payment batches
    with tenant_scoped_transaction(m11_4_session_factory, ctx_a) as session:
        for idx in range(2):
            intent = _make_intent(tenant_a_id, gw_id, cust_id, snap_id, tag=f"slow-{idx}")
            session.add(intent)
            session.flush()
            session.add(
                Payment(
                    tenant_id=tenant_a_id,
                    payment_intent_id=intent.id,
                    gateway_account_id=gw_id,
                    customer_id=cust_id,
                    provider_code="MPESA_DARAJA",
                    provider_transaction_ref=f"ws_slow_{idx}_{uuid4().hex[:6]}",
                    amount=Decimal("100.00"),
                    currency_code="KES",
                    settlement_status="CONFIRMED",
                )
            )

    in_slow_batch = threading.Event()
    mid_batch_attempt_done = threading.Event()
    mid_batch_outcome: list[str] = []
    post_batch1_outcome: list[str] = []
    batch_counter = {"payment_batches": 0}
    real_upsert = recon_mod._upsert_findings_in_tx

    def _slow_first_payment_batch(
        session: Session,
        *,
        tenant_id: UUID,
        run_id: UUID,
        lease_token: UUID,
        drafts: list[recon_mod.FindingDraft],
        now: datetime,
    ) -> tuple[int, int, int]:
        if drafts and drafts[0].rule_code == "PAY_CONFIRMED_MISSING_ALLOCATION":
            batch_counter["payment_batches"] += 1
            if batch_counter["payment_batches"] == 1:
                # Hold batch 1 open LONGER than stale_run_timeout_seconds=1
                in_slow_batch.set()
                time.sleep(1.25)
                assert mid_batch_attempt_done.wait(timeout=3.0)
            elif batch_counter["payment_batches"] == 2:
                # Immediately after batch 1 committed, verify another worker STILL cannot reclaim
                # because last_progress_at was refreshed at the END of batch 1 before commit!
                try:
                    run_tenant_reconciliation(
                        m11_4_session_factory,
                        tenant_ctx=ctx_a,
                        settings=settings,
                        stale_run_timeout_seconds=1,
                        rule_groups=("payments",),
                    )
                    post_batch1_outcome.append("UNEXPECTED_SUCCESS")
                except ConflictError:
                    post_batch1_outcome.append("CONFLICT")
        return real_upsert(
            session,
            tenant_id=tenant_id,
            run_id=run_id,
            lease_token=lease_token,
            drafts=drafts,
            now=now,
        )

    def _competing_recovery_mid_batch() -> None:
        assert in_slow_batch.wait(timeout=5.0)
        # Wait past stale_run_timeout_seconds=1 while batch 1 still holds its FOR UPDATE lock
        time.sleep(1.05)
        try:
            run_tenant_reconciliation(
                m11_4_session_factory,
                tenant_ctx=ctx_a,
                settings=settings,
                stale_run_timeout_seconds=1,
                rule_groups=("payments",),
            )
            mid_batch_outcome.append("UNEXPECTED_SUCCESS")
        except ConflictError:
            mid_batch_outcome.append("CONFLICT")
        finally:
            mid_batch_attempt_done.set()

    monkeypatch.setattr(recon_mod, "_upsert_findings_in_tx", _slow_first_payment_batch)
    with ThreadPoolExecutor(max_workers=1) as pool:
        rival = pool.submit(_competing_recovery_mid_batch)
        slow_run = run_tenant_reconciliation(
            m11_4_session_factory,
            tenant_ctx=ctx_a,
            settings=settings,
            batch_size=1,
            stale_run_timeout_seconds=1,
            rule_groups=("payments",),
        )
        rival.result()
    monkeypatch.undo()

    # Neither mid-batch nor post-batch-1 recovery reclaimed the active run!
    assert mid_batch_outcome == ["CONFLICT"]
    assert post_batch1_outcome == ["CONFLICT"]
    assert batch_counter["payment_batches"] == 2
    assert slow_run.status == "COMPLETED"
    assert slow_run.findings_created == 2
    assert (slow_run.last_progress_at - slow_run.started_at).total_seconds() >= 1.2
