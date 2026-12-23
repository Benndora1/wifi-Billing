"""Milestone 13.3: Reconciliation, Reversals, Verification Leases & ISP Gateway Operations.

All DB, RLS, reversal accounting, reconciliation workflow, atomic job-claiming, stale-lease
recovery, gateway readiness/rotation, and operational API tests run against real PostgreSQL
with zero live Pesapal network calls (mocked via `httpx.MockTransport`).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.api.v1.auth import get_login_throttler
from app.api.v1.payments import get_pesapal_adapter
from app.celery_app import create_celery_app
from app.core.config import Settings, get_settings
from app.db.session import get_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.integrations.payments.pesapal.adapter import PesapalAdapter
from app.main import create_app
from app.modules.audit.models import AuditLog
from app.modules.identity.models import Role, TenantMembership, User, UserRole
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.payments.models import (
    OutboxEvent,
    Payment,
    PaymentReconciliation,
    PaymentRefund,
    PaymentVerificationJob,
)
from app.modules.payments.pesapal_service import (
    claim_due_pesapal_verification_jobs,
    process_due_pesapal_verification_jobs,
    recover_stale_pesapal_verification_jobs,
    verify_pesapal_payment_intent,
)


def _future_expiry_iso(seconds: int = 300) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


@pytest.fixture()
def m133_env() -> Iterator[dict[str, Any]]:
    base = get_settings()
    settings = Settings(
        app_name="WiFiFlow M13.3 Pesapal Operations",
        app_env="test",
        database_url=base.database_url,
        redis_url=base.redis_url,
        login_max_attempts_per_window=100,
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        cookie_secure=False,
        auth_expose_dev_tokens=True,
        pesapal_allowed_return_origins="https://app.wiflow.test,https://dashboard.wiflow.test",
    )
    session_factory = get_session_factory()
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_login_throttler] = lambda: LoginThrottler(settings)
    client = TestClient(app)

    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    admin_email = f"m133-admin-{suffix}@example.com"
    owner_a_email = f"m133-a-{suffix}@example.com"
    owner_b_email = f"m133-b-{suffix}@example.com"
    support_a_email = f"m133-support-a-{suffix}@example.com"
    noperm_a_email = f"m133-noperm-a-{suffix}@example.com"
    plan_code = f"m133-plan-{suffix}"

    with session_factory() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M13.3 Admin",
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

    plan_id = UUID(
        client.post(
            "/api/v1/platform/saas-plans",
            headers=admin_hdr,
            json={
                "code": plan_code,
                "name": "M13.3 Plan",
                "monthly_price": "5000.00",
                "currency_code": "KES",
            },
        ).json()["id"]
    )

    def _onboard(name: str, slug: str, email: str) -> UUID:
        resp = client.post(
            "/api/v1/platform/tenants",
            headers=admin_hdr,
            json={
                "name": name,
                "slug": slug,
                "saas_plan_code": plan_code,
                "subscription_status": "ACTIVE",
                "owner_email": email,
                "owner_full_name": f"{name} Owner",
                "owner_password": password,
            },
        )
        assert resp.status_code == 201, resp.text
        return UUID(resp.json()["tenant"]["id"])

    tenant_a_id = _onboard("M13.3 ISP A", f"m133-a-{suffix}", owner_a_email)
    tenant_b_id = _onboard("M13.3 ISP B", f"m133-b-{suffix}", owner_b_email)

    ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M13.3 setup")
    with platform_admin_transaction(session_factory, ctx, record_audit=False) as session:
        ua = session.execute(select(User).where(User.email == owner_a_email)).scalar_one()
        ub = session.execute(select(User).where(User.email == owner_b_email)).scalar_one()
        ma = session.execute(
            select(TenantMembership).where(
                TenantMembership.tenant_id == tenant_a_id,
                TenantMembership.user_id == ua.id,
            )
        ).scalar_one()
        mb = session.execute(
            select(TenantMembership).where(
                TenantMembership.tenant_id == tenant_b_id,
                TenantMembership.user_id == ub.id,
            )
        ).scalar_one()
        owner_a_id, owner_a_mem_id = ua.id, ma.id
        owner_b_id, owner_b_mem_id = ub.id, mb.id

        # Create a read-only customer_support user in Tenant A (has payments.read only).
        support_user = User(
            email=support_a_email,
            full_name="M13.3 Support A",
            password_hash=hash_password(password),
            is_active=True,
        )
        noperm_user = User(
            email=noperm_a_email,
            full_name="M13.3 NoPerm A",
            password_hash=hash_password(password),
            is_active=True,
        )
        session.add_all([support_user, noperm_user])
        session.flush()
        support_mem = TenantMembership(
            tenant_id=tenant_a_id,
            user_id=support_user.id,
            status="ACTIVE",
        )
        noperm_mem = TenantMembership(
            tenant_id=tenant_a_id,
            user_id=noperm_user.id,
            status="ACTIVE",
        )
        session.add_all([support_mem, noperm_mem])
        session.flush()
        support_role = session.scalar(select(Role).where(Role.code == "customer_support"))
        assert support_role is not None
        session.add(
            UserRole(
                tenant_id=tenant_a_id,
                membership_id=support_mem.id,
                role_id=support_role.id,
            )
        )
        session.flush()

    tok_a = client.post(
        "/api/v1/auth/token", json={"email": owner_a_email, "password": password}
    ).json()["access_token"]
    tok_b = client.post(
        "/api/v1/auth/token", json={"email": owner_b_email, "password": password}
    ).json()["access_token"]
    tok_support_a = client.post(
        "/api/v1/auth/token", json={"email": support_a_email, "password": password}
    ).json()["access_token"]
    tok_noperm_a = client.post(
        "/api/v1/auth/token", json={"email": noperm_a_email, "password": password}
    ).json()["access_token"]

    yield {
        "app": app,
        "client": client,
        "session_factory": session_factory,
        "settings": settings,
        "tenant_a_id": tenant_a_id,
        "tenant_b_id": tenant_b_id,
        "owner_a_id": owner_a_id,
        "owner_a_mem_id": owner_a_mem_id,
        "owner_b_id": owner_b_id,
        "owner_b_mem_id": owner_b_mem_id,
        "owner_a_hdr": {"Authorization": f"Bearer {tok_a}"},
        "owner_b_hdr": {"Authorization": f"Bearer {tok_b}"},
        "support_a_hdr": {"Authorization": f"Bearer {tok_support_a}"},
        "noperm_a_hdr": {"Authorization": f"Bearer {tok_noperm_a}"},
    }

    cleanup_ctx = VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="M13.3 cleanup")
    with platform_admin_transaction(session_factory, cleanup_ctx, record_audit=False) as session:
        for tid in (tenant_a_id, tenant_b_id):
            for stmt in [
                "DELETE FROM public.payment_verification_jobs WHERE tenant_id = :tid",
                "DELETE FROM public.outbox_events WHERE tenant_id = :tid",
                "DELETE FROM public.receipts WHERE tenant_id = :tid",
                "DELETE FROM public.payment_refunds WHERE tenant_id = :tid",
                "DELETE FROM public.payment_reconciliations WHERE tenant_id = :tid",
                "DELETE FROM public.payment_allocations WHERE tenant_id = :tid",
                "DELETE FROM public.payments WHERE tenant_id = :tid",
                "DELETE FROM public.payment_callbacks WHERE tenant_id = :tid",
                "DELETE FROM public.payment_intents WHERE tenant_id = :tid",
                "DELETE FROM public.payment_gateway_accounts WHERE tenant_id = :tid",
                "DELETE FROM public.tenant_subscriptions WHERE tenant_id = :tid",
                "DELETE FROM public.tenant_settings WHERE tenant_id = :tid",
                "DELETE FROM public.tenant_domains WHERE tenant_id = :tid",
                "DELETE FROM public.user_roles WHERE tenant_id = :tid",
                "DELETE FROM public.tenant_memberships WHERE tenant_id = :tid",
                "DELETE FROM audit.audit_logs WHERE tenant_id = :tid",
                "DELETE FROM public.tenants WHERE id = :tid",
            ]:
                session.execute(text(stmt), {"tid": tid})
        session.execute(text("DELETE FROM public.saas_plans WHERE id = :pid"), {"pid": plan_id})
        uids = [
            row[0]
            for row in session.execute(
                select(User.id).where(
                    User.email.in_(
                        [admin_email, owner_a_email, owner_b_email, support_a_email, noperm_a_email]
                    )
                )
            ).all()
        ]
        if uids:
            for stmt in [
                "DELETE FROM public.refresh_tokens WHERE user_id = ANY(:uids)",
                "DELETE FROM audit.audit_logs WHERE actor_user_id = ANY(:uids)",
                "DELETE FROM public.users WHERE id = ANY(:uids)",
            ]:
                session.execute(text(stmt), {"uids": uids})


def _make_mock_pesapal_adapter(
    state: dict[str, Any],
) -> PesapalAdapter:
    """Build a deterministic mocked PesapalAdapter controlled by `state`."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/Auth/RequestToken"):
            if state.get("auth_fail"):
                return httpx.Response(401, json={"error": {"message": "Invalid credentials"}})
            return httpx.Response(
                200, json={"token": "tok-m133", "expiryDate": _future_expiry_iso()}
            )
        if path.endswith("/URLSetup/GetIpnList"):
            return httpx.Response(200, json=[])
        if path.endswith("/URLSetup/RegisterIPN"):
            if state.get("ipn_fail"):
                return httpx.Response(500, json={"error": {"message": "Pesapal IPN error"}})
            body = json.loads(request.content.decode())
            return httpx.Response(
                200,
                json={
                    "ipn_id": state.get("ipn_id", f"ipn-{uuid4().hex[:8]}"),
                    "url": body["url"],
                    "ipn_notification_type": body.get("ipn_notification_type", "GET"),
                },
            )
        if path.endswith("/Transactions/SubmitOrderRequest"):
            body = json.loads(request.content.decode())
            trk = f"trk-{uuid4().hex[:10]}"
            host = (
                "pay.pesapal.com"
                if "pay.pesapal.com" in str(request.url)
                else "cybqa.pesapal.com"
            )
            return httpx.Response(
                200,
                json={
                    "order_tracking_id": trk,
                    "merchant_reference": body["id"],
                    "redirect_url": f"https://{host}/pesapalv3/ui/redirect?id={trk}",
                    "status": "200",
                },
            )
        if path.endswith("/Transactions/GetTransactionStatus"):
            if state.get("status_raise"):
                raise RuntimeError("Simulated worker crash inside adapter")
            if state.get("status_timeout"):
                raise httpx.ReadTimeout("Simulated Pesapal timeout")
            return httpx.Response(200, json=state["status_body"])
        return httpx.Response(404)

    return PesapalAdapter(http_transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------------------
# 1. Reversal accounting, validation, immutability & idempotency
# ---------------------------------------------------------------------------


def test_pesapal_provider_reversal_accounting_and_idempotency(
    m133_env: dict[str, Any],
) -> None:
    app = m133_env["app"]
    client = m133_env["client"]
    session_factory = m133_env["session_factory"]
    settings = m133_env["settings"]
    tenant_a_id = m133_env["tenant_a_id"]
    hdr_a = m133_env["owner_a_hdr"]
    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id,
        user_id=m133_env["owner_a_id"],
        membership_id=m133_env["owner_a_mem_id"],
    )

    state: dict[str, Any] = {"status_body": {}}
    adapter = _make_mock_pesapal_adapter(state)
    app.dependency_overrides[get_pesapal_adapter] = lambda: adapter

    gw_resp = client.post(
        "/api/v1/payments/pesapal/gateways",
        headers=hdr_a,
        json={
            "environment": "SANDBOX",
            "consumer_key": "ck-rev-1",
            "consumer_secret": "cs-rev-1",
            "callback_base_url": "https://api.wiflow.test",
        },
    )
    assert gw_resp.status_code == 201, gw_resp.text
    gw_id = gw_resp.json()["id"]
    callback_secret = gw_resp.json()["callback_url"].rstrip("/").split("/")[-1]

    def _checkout(idem: str, amount: str = "1000.00") -> tuple[UUID, str, str]:
        resp = client.post(
            "/api/v1/payments/pesapal/checkout",
            headers={**hdr_a, "Idempotency-Key": idem},
            json={
                "gateway_account_id": gw_id,
                "expected_amount": amount,
                "currency_code": "KES",
                "payer_phone_e164": "+254712345678",
                "description": "Monthly Fiber",
                "callback_url": "https://app.wiflow.test/cb",
            },
        )
        assert resp.status_code == 201, resp.text
        intent = resp.json()["intent"]
        return (
            UUID(intent["id"]),
            intent["internal_reference"],
            intent["provider_checkout_request_id"],
        )

    # A. Settle payment via authoritative verification first.
    intent_id, merchant_ref, trk = _checkout("idem-rev-valid", "1000.00")
    state["status_body"] = {
        "status_code": 1,
        "amount": 1000.00,
        "currency": "KES",
        "merchant_reference": merchant_ref,
        "confirmation_code": "CONF-REV-1",
        "payment_account": "+254712345678",
    }
    settle_out = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=intent_id,
        settings=settings,
        adapter=adapter,
    )
    assert settle_out.settled is True
    assert settle_out.payment_id is not None

    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        orig_payment = session.get(Payment, settle_out.payment_id)
        assert orig_payment is not None
        orig_amount = orig_payment.amount
        orig_status = orig_payment.settlement_status
        orig_ref = orig_payment.provider_transaction_ref
        outbox_before = len(
            session.scalars(
                select(OutboxEvent).where(OutboxEvent.event_type == "payment.confirmed")
            ).all()
        )
        assert outbox_before == 1

    # B. Post-settlement reversal IPN arrives -> queues post-settlement check -> sweeper runs.
    ipn_resp = client.get(
        f"/api/v1/payments/callbacks/pesapal/{gw_id}/{callback_secret}",
        params={
            "OrderTrackingId": trk,
            "OrderMerchantReference": merchant_ref,
            "OrderNotificationType": "IPNCHANGE",
        },
    )
    assert ipn_resp.status_code == 200
    assert ipn_resp.json()["accepted"] is True

    state["status_body"] = {
        "status_code": 3,
        "payment_status_description": "Reversed",
        "amount": 1000.00,
        "currency": "KES",
        "merchant_reference": merchant_ref,
        "confirmation_code": "CONF-REV-1",
    }
    sweep = process_due_pesapal_verification_jobs(
        session_factory, settings=settings, adapter=adapter
    )
    assert sweep["completed"] == 1

    # C. Duplicate reversal IPN & repeated direct verification -> strictly idempotent.
    dup_ipn = client.get(
        f"/api/v1/payments/callbacks/pesapal/{gw_id}/{callback_secret}",
        params={
            "OrderTrackingId": trk,
            "OrderMerchantReference": merchant_ref,
            "OrderNotificationType": "IPNCHANGE",
        },
    )
    assert dup_ipn.status_code == 200
    repeat_out = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=intent_id,
        settings=settings,
        adapter=adapter,
        allow_post_settlement_check=True,
    )
    assert repeat_out.provider_status == "REVERSED"
    assert repeat_out.reversal_recorded is False
    assert repeat_out.reconciliation_opened is False

    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        # Original payment row MUST remain 100% immutable.
        still_payment = session.get(Payment, settle_out.payment_id)
        assert still_payment is not None
        assert still_payment.amount == orig_amount
        assert still_payment.settlement_status == orig_status
        assert still_payment.provider_transaction_ref == orig_ref

        # Exactly 1 append-only PROVIDER_REVERSAL record (never FULL_REFUND / PARTIAL_REFUND).
        refunds = session.scalars(
            select(PaymentRefund).where(PaymentRefund.payment_id == settle_out.payment_id)
        ).all()
        assert len(refunds) == 1
        assert refunds[0].refund_type == "PROVIDER_REVERSAL"
        assert refunds[0].status == "RECORDED"
        assert refunds[0].amount == Decimal("1000.00")
        assert refunds[0].currency_code == "KES"
        assert refunds[0].provider_reference == "CONF-REV-1"

        # Exactly 1 OPEN PROVIDER_REVERSAL reconciliation finding.
        recons = session.scalars(
            select(PaymentReconciliation).where(
                PaymentReconciliation.payment_id == settle_out.payment_id
            )
        ).all()
        assert len(recons) == 1
        assert recons[0].reconciliation_type == "PROVIDER_REVERSAL"
        assert recons[0].status == "OPEN"

        # Zero duplicate payment.confirmed outbox events.
        outbox_after = len(
            session.scalars(
                select(OutboxEvent).where(OutboxEvent.event_type == "payment.confirmed")
            ).all()
        )
        assert outbox_after == outbox_before

        # AuditLog recorded for provider reversal.
        rev_audits = session.scalars(
            select(AuditLog).where(AuditLog.action == "payment.provider_reversal_recorded")
        ).all()
        assert len(rev_audits) == 1

    # D. Reversal with mismatched amount -> fails closed into reconciliation, NO bogus refund.
    id_amt, ref_amt, _ = _checkout("idem-rev-amt-mismatch", "800.00")
    state["status_body"] = {
        "status_code": 1,
        "amount": 800.00,
        "currency": "KES",
        "merchant_reference": ref_amt,
        "confirmation_code": "CONF-AMT-1",
    }
    out_amt = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=id_amt,
        settings=settings,
        adapter=adapter,
    )
    assert out_amt.settled is True
    assert out_amt.payment_id is not None

    state["status_body"] = {
        "status_code": 3,
        "amount": 500.00,  # Mismatched against 800.00
        "currency": "KES",
        "merchant_reference": ref_amt,
        "confirmation_code": "CONF-AMT-1",
    }
    rev_amt = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=id_amt,
        settings=settings,
        adapter=adapter,
        allow_post_settlement_check=True,
    )
    assert rev_amt.reversal_recorded is False
    assert rev_amt.reconciliation_opened is True
    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        assert (
            session.scalar(
                select(PaymentRefund).where(PaymentRefund.payment_id == out_amt.payment_id)
            )
            is None
        )

    # E. Reversal with missing amount or wrong currency -> fails closed, NO bogus refund.
    state["status_body"] = {
        "status_code": 3,
        "currency": "KES",
        "merchant_reference": ref_amt,
        "confirmation_code": "CONF-AMT-1",
    }
    rev_missing_amt = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=id_amt,
        settings=settings,
        adapter=adapter,
        allow_post_settlement_check=True,
    )
    assert rev_missing_amt.reversal_recorded is False
    assert rev_missing_amt.error is not None

    state["status_body"] = {
        "status_code": 3,
        "amount": 800.00,
        "currency": "USD",
        "merchant_reference": ref_amt,
        "confirmation_code": "CONF-AMT-1",
    }
    rev_bad_curr = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=id_amt,
        settings=settings,
        adapter=adapter,
        allow_post_settlement_check=True,
    )
    assert rev_bad_curr.job_status == "FAILED"
    assert rev_bad_curr.reversal_recorded is False
    assert rev_bad_curr.reconciliation_opened is True

    # E2. Reversal with mismatched merchant_reference -> fails closed, NO bogus refund.
    state["status_body"] = {
        "status_code": 3,
        "amount": 800.00,
        "currency": "KES",
        "merchant_reference": "WRONG-MERCHANT-REF",
        "confirmation_code": "CONF-AMT-1",
    }
    rev_wrong = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=id_amt,
        settings=settings,
        adapter=adapter,
        allow_post_settlement_check=True,
    )
    assert rev_wrong.job_status == "FAILED"
    assert rev_wrong.reversal_recorded is False
    assert rev_wrong.reconciliation_opened is True

    # F. Pre-settlement reversal (no settled payment) -> RECONCILIATION_REQUIRED, NO PaymentRefund.
    id_pre, ref_pre, _ = _checkout("idem-rev-pre", "400.00")
    state["status_body"] = {
        "status_code": 3,
        "amount": 400.00,
        "currency": "KES",
        "merchant_reference": ref_pre,
        "confirmation_code": "CONF-PRE-1",
    }
    rev_pre = verify_pesapal_payment_intent(
        session_factory,
        tenant_id=tenant_a_id,
        payment_intent_id=id_pre,
        settings=settings,
        adapter=adapter,
    )
    assert rev_pre.intent_status == "RECONCILIATION_REQUIRED"
    assert rev_pre.reversal_recorded is False
    assert rev_pre.reconciliation_opened is True


# ---------------------------------------------------------------------------
# 2. Reconciliation workflows, deduplication, RBAC, RLS & audit trail
# ---------------------------------------------------------------------------


def test_reconciliation_workflows_dedup_rbac_rls_and_audit(
    m133_env: dict[str, Any],
) -> None:
    app = m133_env["app"]
    client = m133_env["client"]
    session_factory = m133_env["session_factory"]
    tenant_a_id = m133_env["tenant_a_id"]
    hdr_a = m133_env["owner_a_hdr"]
    hdr_b = m133_env["owner_b_hdr"]
    support_a_hdr = m133_env["support_a_hdr"]
    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id,
        user_id=m133_env["owner_a_id"],
        membership_id=m133_env["owner_a_mem_id"],
    )

    state: dict[str, Any] = {}
    adapter = _make_mock_pesapal_adapter(state)
    app.dependency_overrides[get_pesapal_adapter] = lambda: adapter

    gw_resp = client.post(
        "/api/v1/payments/pesapal/gateways",
        headers=hdr_a,
        json={
            "environment": "SANDBOX",
            "consumer_key": "ck-rec-1",
            "consumer_secret": "cs-rec-1",
            "callback_base_url": "https://api.wiflow.test",
        },
    )
    assert gw_resp.status_code == 201
    gw_id = gw_resp.json()["id"]
    cb_secret = gw_resp.json()["callback_url"].rstrip("/").split("/")[-1]

    # Repeated unknown-tracking IPN opens ONLY ONE deduplicated VERIFICATION_FAILURE finding.
    for _ in range(3):
        r = client.get(
            f"/api/v1/payments/callbacks/pesapal/{gw_id}/{cb_secret}",
            params={
                "OrderTrackingId": "unknown-trk-dedup-1",
                "OrderMerchantReference": "WFPP-UNKNOWN-1",
                "OrderNotificationType": "IPNCHANGE",
            },
        )
        assert r.status_code == 200
        assert r.json()["accepted"] is False

    recons_resp = client.get(
        "/api/v1/payments/reconciliations",
        headers=hdr_a,
        params={"status": "OPEN", "reconciliation_type": "VERIFICATION_FAILURE"},
    )
    assert recons_resp.status_code == 200
    recons = recons_resp.json()
    assert len(recons) == 1
    recon_id = recons[0]["id"]

    # RBAC: customer_support (payments.read only) cannot update reconciliation (403).
    forbidden_patch = client.patch(
        f"/api/v1/payments/reconciliations/{recon_id}",
        headers=support_a_hdr,
        json={"status": "INVESTIGATING", "resolution_notes": "Should fail"},
    )
    assert forbidden_patch.status_code == 403

    # Cross-tenant RLS: Tenant B sees zero findings and gets 404 on PATCH.
    assert client.get("/api/v1/payments/reconciliations", headers=hdr_b).json() == []
    cross_patch = client.patch(
        f"/api/v1/payments/reconciliations/{recon_id}",
        headers=hdr_b,
        json={"status": "INVESTIGATING", "resolution_notes": "Cross-tenant attempt"},
    )
    assert cross_patch.status_code == 404

    # Operator transitions OPEN -> INVESTIGATING -> RESOLVED (requiring resolution_notes).
    inv = client.patch(
        f"/api/v1/payments/reconciliations/{recon_id}",
        headers=hdr_a,
        json={"status": "INVESTIGATING", "resolution_notes": "Checking Pesapal dashboard"},
    )
    assert inv.status_code == 200
    assert inv.json()["status"] == "INVESTIGATING"
    assert inv.json()["resolved_at"] is None

    # Resolving without resolution_notes is rejected (400).
    no_notes = client.patch(
        f"/api/v1/payments/reconciliations/{recon_id}",
        headers=hdr_a,
        json={"status": "RESOLVED", "resolution_notes": ""},
    )
    assert no_notes.status_code == 400

    resolved = client.patch(
        f"/api/v1/payments/reconciliations/{recon_id}",
        headers=hdr_a,
        json={
            "status": "RESOLVED",
            "resolution_notes": "Verified unknown tracking ID was a stale test probe",
        },
    )
    assert resolved.status_code == 200
    body = resolved.json()
    assert body["status"] == "RESOLVED"
    assert body["resolved_by_user_id"] == str(m133_env["owner_a_id"])
    assert body["resolved_at"] is not None
    assert "stale test probe" in body["resolution_notes"]

    # Terminal state cannot be transitioned again (409).
    re_resolve = client.patch(
        f"/api/v1/payments/reconciliations/{recon_id}",
        headers=hdr_a,
        json={"status": "DISMISSED", "resolution_notes": "Second attempt"},
    )
    assert re_resolve.status_code == 409

    # AuditLog records both transitions and zero payments were silently created.
    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        audits = session.scalars(
            select(AuditLog).where(AuditLog.action == "payment.reconciliation_updated")
        ).all()
        assert len(audits) == 2
        assert session.scalars(select(Payment)).all() == []


# ---------------------------------------------------------------------------
# 3. Verification-job scheduling, atomic claiming & stale lease recovery
# ---------------------------------------------------------------------------


def test_verification_scheduling_atomic_claiming_and_stale_recovery(
    m133_env: dict[str, Any],
) -> None:
    app = m133_env["app"]
    client = m133_env["client"]
    session_factory = m133_env["session_factory"]
    settings = m133_env["settings"]
    tenant_a_id = m133_env["tenant_a_id"]
    hdr_a = m133_env["owner_a_hdr"]
    ctx_a = VerifiedTenantContext(
        tenant_id=tenant_a_id,
        user_id=m133_env["owner_a_id"],
        membership_id=m133_env["owner_a_mem_id"],
    )

    # A. Celery Beat schedule is opt-in and disabled by default.
    default_beat = create_celery_app(
        Settings(celery_beat_enabled=True, celery_schedule_m13_pesapal_verification_enabled=False)
    )
    assert "sweep-pesapal-verification-jobs" not in default_beat.conf.beat_schedule

    enabled_beat = create_celery_app(
        Settings(
            celery_beat_enabled=True,
            celery_schedule_m13_pesapal_verification_enabled=True,
            celery_schedule_m13_pesapal_verification_interval_seconds=20,
        )
    )
    assert "sweep-pesapal-verification-jobs" in enabled_beat.conf.beat_schedule
    assert enabled_beat.conf.beat_schedule["sweep-pesapal-verification-jobs"]["schedule"] == 20.0

    # B. Setup gateway & checkout + IPN to create a PENDING verification job.
    state: dict[str, Any] = {"status_body": {}}
    adapter = _make_mock_pesapal_adapter(state)
    app.dependency_overrides[get_pesapal_adapter] = lambda: adapter

    gw_resp = client.post(
        "/api/v1/payments/pesapal/gateways",
        headers=hdr_a,
        json={
            "environment": "SANDBOX",
            "consumer_key": "ck-sched-1",
            "consumer_secret": "cs-sched-1",
            "callback_base_url": "https://api.wiflow.test",
        },
    )
    gw_id = gw_resp.json()["id"]
    cb_secret = gw_resp.json()["callback_url"].rstrip("/").split("/")[-1]

    ck = client.post(
        "/api/v1/payments/pesapal/checkout",
        headers={**hdr_a, "Idempotency-Key": "idem-sched-1"},
        json={
            "gateway_account_id": gw_id,
            "expected_amount": "250.00",
            "currency_code": "KES",
            "payer_phone_e164": "+254700000111",
            "description": "Day Pass",
            "callback_url": "https://app.wiflow.test/cb",
        },
    )
    intent = ck.json()["intent"]
    intent_id = UUID(intent["id"])

    client.get(
        f"/api/v1/payments/callbacks/pesapal/{gw_id}/{cb_secret}",
        params={
            "OrderTrackingId": intent["provider_checkout_request_id"],
            "OrderMerchantReference": intent["internal_reference"],
            "OrderNotificationType": "IPNCHANGE",
        },
    )

    # C. Atomic claiming: worker-1 claims job; concurrent worker-2 gets nothing.
    claimed_1 = claim_due_pesapal_verification_jobs(
        session_factory, worker_id="worker-1", limit=10, lease_seconds=120
    )
    assert any(iid == intent_id for _, _, iid in claimed_1)

    claimed_2 = claim_due_pesapal_verification_jobs(
        session_factory, worker_id="worker-2", limit=10, lease_seconds=120
    )
    assert all(iid != intent_id for _, _, iid in claimed_2)

    # D. Expire lease -> recover_stale_pesapal_verification_jobs resets RUNNING -> PENDING.
    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        job = session.scalar(
            select(PaymentVerificationJob).where(
                PaymentVerificationJob.payment_intent_id == intent_id
            )
        )
        assert job is not None
        assert job.status == "RUNNING"
        assert job.claimed_by == "worker-1"
        job.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)

    rec = recover_stale_pesapal_verification_jobs(session_factory)
    assert rec["recovered"] >= 1

    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        job = session.scalar(
            select(PaymentVerificationJob).where(
                PaymentVerificationJob.payment_intent_id == intent_id
            )
        )
        assert job is not None
        assert job.status == "PENDING"
        assert job.attempts == 1
        assert job.claimed_by is None
        assert job.lease_expires_at is None
        assert session.scalars(select(Payment)).all() == []

    # E. Worker interruption / unhandled exception releases lease and dead-letters at max_attempts.
    state["status_raise"] = True
    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        job = session.scalar(
            select(PaymentVerificationJob).where(
                PaymentVerificationJob.payment_intent_id == intent_id
            )
        )
        assert job is not None
        job.max_attempts = 2
        job.attempts = 0
        job.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)

    s1 = process_due_pesapal_verification_jobs(
        session_factory, settings=settings, adapter=adapter, worker_id="worker-crash-1"
    )
    assert s1["failed"] == 1

    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        job = session.scalar(
            select(PaymentVerificationJob).where(
                PaymentVerificationJob.payment_intent_id == intent_id
            )
        )
        assert job is not None
        assert job.status == "PENDING"
        assert job.attempts == 1
        assert job.claimed_by is None
        job.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)

    s2 = process_due_pesapal_verification_jobs(
        session_factory, settings=settings, adapter=adapter, worker_id="worker-crash-2"
    )
    assert s2["failed"] == 1

    with tenant_scoped_transaction(session_factory, ctx_a) as session:
        job = session.scalar(
            select(PaymentVerificationJob).where(
                PaymentVerificationJob.payment_intent_id == intent_id
            )
        )
        assert job is not None
        assert job.status == "DEAD_LETTER"
        dlq_recon = session.scalar(
            select(PaymentReconciliation).where(
                PaymentReconciliation.payment_intent_id == intent_id,
                PaymentReconciliation.reconciliation_type == "VERIFICATION_FAILURE",
            )
        )
        assert dlq_recon is not None


# ---------------------------------------------------------------------------
# 4. ISP Pesapal gateway readiness, credential rotation & production gate
# ---------------------------------------------------------------------------


def test_pesapal_gateway_readiness_rotation_and_production_gate(
    m133_env: dict[str, Any],
) -> None:
    app = m133_env["app"]
    client = m133_env["client"]
    hdr_a = m133_env["owner_a_hdr"]
    hdr_b = m133_env["owner_b_hdr"]
    ctx_a = VerifiedTenantContext(
        tenant_id=m133_env["tenant_a_id"],
        user_id=m133_env["owner_a_id"],
        membership_id=m133_env["owner_a_mem_id"],
    )

    state: dict[str, Any] = {"auth_fail": False, "ipn_fail": False}
    adapter = _make_mock_pesapal_adapter(state)
    app.dependency_overrides[get_pesapal_adapter] = lambda: adapter

    # A. Create SANDBOX gateway without immediate IPN -> IPN_REGISTRATION_MISSING; checkout blocked.
    gw_missing = client.post(
        "/api/v1/payments/pesapal/gateways",
        headers=hdr_a,
        json={
            "environment": "SANDBOX",
            "consumer_key": "ck-onboard-1",
            "consumer_secret": "cs-onboard-1",
            "callback_base_url": "https://api.wiflow.test",
            "register_ipn_immediately": False,
        },
    )
    assert gw_missing.status_code == 201
    gw_id = gw_missing.json()["id"]

    r_missing = client.get(
        f"/api/v1/payments/pesapal/gateways/{gw_id}/readiness", headers=hdr_a
    )
    assert r_missing.status_code == 200
    assert r_missing.json()["status"] == "IPN_REGISTRATION_MISSING"
    assert r_missing.json()["checkout_allowed"] is False

    blocked_ck = client.post(
        "/api/v1/payments/pesapal/checkout",
        headers={**hdr_a, "Idempotency-Key": "idem-blocked-incomplete"},
        json={
            "gateway_account_id": gw_id,
            "expected_amount": "100.00",
            "currency_code": "KES",
            "payer_phone_e164": "+254700000222",
            "description": "Blocked",
            "callback_url": "https://app.wiflow.test/cb",
        },
    )
    assert blocked_ck.status_code == 400

    # B. IPN registration failure -> IPN_REGISTRATION_FAILED with recorded error.
    state["ipn_fail"] = True
    fail_sync = client.post(
        f"/api/v1/payments/pesapal/gateways/{gw_id}/register-ipn", headers=hdr_a
    )
    assert fail_sync.status_code == 502
    r_failed = client.get(
        f"/api/v1/payments/pesapal/gateways/{gw_id}/readiness", headers=hdr_a
    )
    assert r_failed.json()["status"] == "IPN_REGISTRATION_FAILED"
    assert r_failed.json()["ipn_last_error"] is not None

    # C. Credential probe failure -> CREDENTIALS_INVALID.
    state["auth_fail"] = True
    r_bad_creds = client.get(
        f"/api/v1/payments/pesapal/gateways/{gw_id}/readiness",
        headers=hdr_a,
        params={"probe_credentials": "true"},
    )
    assert r_bad_creds.json()["status"] == "CREDENTIALS_INVALID"
    assert r_bad_creds.json()["checkout_allowed"] is False

    # D. Succeed IPN registration -> SANDBOX_READY.
    state["auth_fail"] = False
    state["ipn_fail"] = False
    ok_sync = client.post(
        f"/api/v1/payments/pesapal/gateways/{gw_id}/register-ipn", headers=hdr_a
    )
    assert ok_sync.status_code == 200
    r_ready = client.get(
        f"/api/v1/payments/pesapal/gateways/{gw_id}/readiness",
        headers=hdr_a,
        params={"probe_credentials": "true"},
    )
    assert r_ready.json()["status"] == "SANDBOX_READY"
    assert r_ready.json()["checkout_allowed"] is True

    # E. Credential rotation: failed probe keeps key_version; valid probe increments it.
    state["auth_fail"] = True
    bad_rot = client.post(
        f"/api/v1/payments/pesapal/gateways/{gw_id}/rotate-credentials",
        headers=hdr_a,
        json={
            "consumer_key": "ck-bad-rot",
            "consumer_secret": "cs-bad-rot",
            "validate_with_provider": True,
        },
    )
    assert bad_rot.status_code == 400

    state["auth_fail"] = False
    ok_rot = client.post(
        f"/api/v1/payments/pesapal/gateways/{gw_id}/rotate-credentials",
        headers=hdr_a,
        json={
            "consumer_key": "ck-rotated-v2",
            "consumer_secret": "cs-rotated-v2",
            "validate_with_provider": True,
        },
    )
    assert ok_rot.status_code == 200
    assert ok_rot.json()["key_version"] == 2
    assert "ck-rotated-v2" not in ok_rot.text
    assert "cs-rotated-v2" not in ok_rot.text

    with tenant_scoped_transaction(m133_env["session_factory"], ctx_a) as session:
        rot_audit = session.scalar(
            select(AuditLog).where(AuditLog.action == "payment.gateway_credentials_rotated")
        )
        assert rot_audit is not None

    # F. Tenant B cannot access Tenant A's readiness or credential rotation (404).
    assert (
        client.get(
            f"/api/v1/payments/pesapal/gateways/{gw_id}/readiness", headers=hdr_b
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/payments/pesapal/gateways/{gw_id}/rotate-credentials",
            headers=hdr_b,
            json={"consumer_key": "ck-x", "consumer_secret": "cs-x"},
        ).status_code
        == 404
    )

    # G. PRODUCTION gateway: blocked by default; allowed only when SaaS approval is granted.
    prod_gw = client.post(
        "/api/v1/payments/pesapal/gateways",
        headers=hdr_a,
        json={
            "environment": "PRODUCTION",
            "consumer_key": "ck-prod-1",
            "consumer_secret": "cs-prod-1",
            "callback_base_url": "https://api.wiflow.test",
        },
    )
    assert prod_gw.status_code == 201
    prod_gw_id = prod_gw.json()["id"]

    r_prod_blocked = client.get(
        f"/api/v1/payments/pesapal/gateways/{prod_gw_id}/readiness", headers=hdr_a
    )
    assert r_prod_blocked.json()["status"] == "PRODUCTION_PENDING_APPROVAL"
    assert r_prod_blocked.json()["checkout_allowed"] is False

    prod_ck_blocked = client.post(
        "/api/v1/payments/pesapal/checkout",
        headers={**hdr_a, "Idempotency-Key": "idem-prod-blocked"},
        json={
            "gateway_account_id": prod_gw_id,
            "expected_amount": "500.00",
            "currency_code": "KES",
            "payer_phone_e164": "+254700000333",
            "description": "Prod Blocked",
            "callback_url": "https://app.wiflow.test/cb",
        },
    )
    assert prod_ck_blocked.status_code == 403

    # Grant SaaS production approval via settings override -> register IPN -> PRODUCTION_READY.
    approved_settings = m133_env["settings"].model_copy(
        update={"pesapal_production_saas_approval_granted": True}
    )
    app.dependency_overrides[get_settings] = lambda: approved_settings
    try:
        prod_ipn_ok = client.post(
            f"/api/v1/payments/pesapal/gateways/{prod_gw_id}/register-ipn", headers=hdr_a
        )
        assert prod_ipn_ok.status_code == 200
        r_prod_ok = client.get(
            f"/api/v1/payments/pesapal/gateways/{prod_gw_id}/readiness", headers=hdr_a
        )
        assert r_prod_ok.json()["status"] == "PRODUCTION_READY"
        assert r_prod_ok.json()["checkout_allowed"] is True
    finally:
        app.dependency_overrides[get_settings] = lambda: m133_env["settings"]


# ---------------------------------------------------------------------------
# 5. Operational visibility APIs: RBAC, RLS, pagination & secret redaction
# ---------------------------------------------------------------------------


def test_pesapal_operational_visibility_apis_rbac_rls_pagination_and_redaction(
    m133_env: dict[str, Any],
) -> None:
    app = m133_env["app"]
    client = m133_env["client"]
    session_factory = m133_env["session_factory"]
    settings = m133_env["settings"]
    tenant_a_id = m133_env["tenant_a_id"]
    hdr_a = m133_env["owner_a_hdr"]
    hdr_b = m133_env["owner_b_hdr"]
    support_a_hdr = m133_env["support_a_hdr"]
    noperm_a_hdr = m133_env["noperm_a_hdr"]

    secret_key = "SUPER-SECRET-CONSUMER-KEY-999"
    secret_val = "SUPER-SECRET-CONSUMER-SECRET-999"
    state: dict[str, Any] = {"status_body": {}}
    adapter = _make_mock_pesapal_adapter(state)
    app.dependency_overrides[get_pesapal_adapter] = lambda: adapter

    gw_resp = client.post(
        "/api/v1/payments/pesapal/gateways",
        headers=hdr_a,
        json={
            "environment": "SANDBOX",
            "consumer_key": secret_key,
            "consumer_secret": secret_val,
            "callback_base_url": "https://api.wiflow.test",
        },
    )
    assert gw_resp.status_code == 201
    gw_id = gw_resp.json()["id"]
    cb_secret = gw_resp.json()["callback_url"].rstrip("/").split("/")[-1]

    # Create 2 settled + reversed transactions to populate jobs, reconciliations, and reversals.
    for idx in range(2):
        ck = client.post(
            "/api/v1/payments/pesapal/checkout",
            headers={**hdr_a, "Idempotency-Key": f"idem-ops-{idx}"},
            json={
                "gateway_account_id": gw_id,
                "expected_amount": "300.00",
                "currency_code": "KES",
                "payer_phone_e164": "+254700000444",
                "description": f"Ops Pass {idx}",
                "callback_url": "https://app.wiflow.test/cb",
            },
        )
        intent = ck.json()["intent"]
        iid = UUID(intent["id"])
        state["status_body"] = {
            "status_code": 1,
            "amount": 300.00,
            "currency": "KES",
            "merchant_reference": intent["internal_reference"],
            "confirmation_code": f"CONF-OPS-{idx}",
        }
        verify_pesapal_payment_intent(
            session_factory,
            tenant_id=tenant_a_id,
            payment_intent_id=iid,
            settings=settings,
            adapter=adapter,
        )
        state["status_body"] = {
            "status_code": 3,
            "amount": 300.00,
            "currency": "KES",
            "merchant_reference": intent["internal_reference"],
            "confirmation_code": f"CONF-OPS-{idx}",
        }
        verify_pesapal_payment_intent(
            session_factory,
            tenant_id=tenant_a_id,
            payment_intent_id=iid,
            settings=settings,
            adapter=adapter,
            allow_post_settlement_check=True,
        )

    # RBAC: unauthenticated -> 401; user without payments.read -> 403; support -> 200.
    assert client.get("/api/v1/payments/pesapal/operations/summary").status_code == 401
    assert (
        client.get("/api/v1/payments/pesapal/operations/summary", headers=noperm_a_hdr).status_code
        == 403
    )

    summary_resp = client.get(
        "/api/v1/payments/pesapal/operations/summary", headers=support_a_hdr
    )
    assert summary_resp.status_code == 200
    summary = summary_resp.json()
    assert len(summary["gateways"]) == 1
    assert summary["gateways"][0]["status"] == "SANDBOX_READY"
    assert summary["verification_jobs"]["COMPLETED"] == 2
    assert summary["reconciliations"]["OPEN"] == 2
    assert summary["provider_reversals_count"] == 2
    assert summary["production_approval_granted"] is False
    assert summary["verification_schedule_enabled"] is False

    # Secret redaction check across all operational endpoints.
    for path in [
        "/api/v1/payments/pesapal/operations/summary",
        "/api/v1/payments/pesapal/verification-jobs",
        "/api/v1/payments/pesapal/reversals",
        "/api/v1/payments/reconciliations",
    ]:
        r = client.get(path, headers=hdr_a)
        assert r.status_code == 200
        assert secret_key not in r.text
        assert secret_val not in r.text
        assert cb_secret not in r.text

    # Pagination checks.
    jobs_p1 = client.get(
        "/api/v1/payments/pesapal/verification-jobs",
        headers=hdr_a,
        params={"status": "COMPLETED", "limit": 1, "offset": 0},
    ).json()
    jobs_p2 = client.get(
        "/api/v1/payments/pesapal/verification-jobs",
        headers=hdr_a,
        params={"status": "COMPLETED", "limit": 1, "offset": 1},
    ).json()
    assert len(jobs_p1) == 1
    assert len(jobs_p2) == 1
    assert jobs_p1[0]["id"] != jobs_p2[0]["id"]

    revs_p1 = client.get(
        "/api/v1/payments/pesapal/reversals",
        headers=hdr_a,
        params={"limit": 1, "offset": 0},
    ).json()
    assert len(revs_p1) == 1
    assert revs_p1[0]["refund_type"] == "PROVIDER_REVERSAL"

    # Cross-tenant RLS isolation: Tenant B sees zero operational data from Tenant A.
    b_summary = client.get("/api/v1/payments/pesapal/operations/summary", headers=hdr_b).json()
    assert b_summary["gateways"] == []
    assert b_summary["verification_jobs"]["COMPLETED"] == 0
    assert b_summary["provider_reversals_count"] == 0
    assert client.get("/api/v1/payments/pesapal/verification-jobs", headers=hdr_b).json() == []
    assert client.get("/api/v1/payments/pesapal/reversals", headers=hdr_b).json() == []
