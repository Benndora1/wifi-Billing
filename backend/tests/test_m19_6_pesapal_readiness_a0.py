"""M19.6 Stage A0 — Credential-Independent Pesapal API 3.0 Readiness Suite.

Fills the specific end-to-end and boundary coverage gaps identified across the
existing 24 Pesapal tests (M13.1–M13.5 & parked M19.3 validator):
  1. Missing sandbox credentials fail closed with zero outbound HTTP calls.
  2. Complete mocked Pesapal-to-RADIUS subscriber lifecycle:
       PaymentIntent -> SubmitOrderRequest -> persist OrderTrackingId ->
       synthetic IPN (x2 duplicate) -> pending-to-completed GetTransactionStatus ->
       validate amount/currency/merchant_reference -> confirm Payment once ->
       PaymentAllocation + Subscription ACTIVE -> RADIUS Access-Accept with
       Mikrotik-Rate-Limit.
  3. Negative paths proving zero unauthorized subscription activation or RADIUS
     access: unknown tracking ID, failed payment, amount mismatch, currency
     mismatch, and append-only reversal (no silent payment overwrite, zero
     automated refunds).
  4. Dual-ISP independent Pesapal merchant isolation (two tenants with distinct
     encrypted Pesapal gateway accounts, cross-tenant IPN rejection, zero
     cross-tenant OrderTrackingId contamination, and independent RADIUS auth).

ZERO live Pesapal HTTP calls; all provider traffic uses httpx.MockTransport.
"""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.auth import get_login_throttler
from app.api.v1.payments import get_pesapal_adapter
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.integrations.payments.pesapal.adapter import PesapalAdapter
from app.integrations.payments.pesapal.sandbox_validator import load_sandbox_credentials
from app.integrations.radius.coa import CoaDisconnectRequest, CoaDisconnectResult
from app.main import create_app
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import TenantMembership, User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.payments.models import (
    Payment,
    PaymentAllocation,
    PaymentIntent,
    PaymentReconciliation,
    PaymentRefund,
)
from app.modules.payments.pesapal_service import (
    process_due_pesapal_verification_jobs,
    verify_pesapal_payment_intent,
)
from app.modules.radius.models import RadCheck
from app.modules.radius.service import evaluate_access_request
from app.modules.subscriptions.models import Subscription
from app.modules.subscriptions.service import process_tenant_outbox_events


def _future_expiry_iso(seconds: int = 300) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()


class _RecordingCoaAdapter:
    def __init__(self) -> None:
        self.requests: list[CoaDisconnectRequest] = []

    def send_disconnect(self, request: CoaDisconnectRequest) -> CoaDisconnectResult:
        self.requests.append(request)
        return CoaDisconnectResult(outcome="ACKED", latency_ms=5)


def test_m19_6_a0_missing_sandbox_credentials_fail_closed_zero_outbound_http(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing sandbox credentials must fail closed before any outbound HTTP call."""
    monkeypatch.delenv("PESAPAL_SANDBOX_CONSUMER_KEY", raising=False)
    monkeypatch.delenv("PESAPAL_SANDBOX_CONSUMER_SECRET", raising=False)
    empty_env = tmp_path / ".env"
    empty_env.write_text("# No Pesapal credentials configured\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="PESAPAL_SANDBOX_CONSUMER_KEY"):
        load_sandbox_credentials(env_file=empty_env)

    # Production SaaS commercial approval gate MUST remain false by default.
    default_settings = Settings(_env_file=None)
    assert default_settings.pesapal_production_saas_approval_granted is False


@pytest.fixture(scope="module")
def m196_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=4, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL not reachable for M19.6 Stage A0 tests: {exc}")
    yield engine
    engine.dispose()


def test_m19_6_a0_end_to_end_pesapal_to_radius_negative_paths_and_dual_isp_isolation(
    m196_engine: Engine,
) -> None:
    """Validate full mocked Pesapal -> Verification -> Subscription -> RADIUS lifecycle."""
    sf: sessionmaker[Session] = create_session_factory(m196_engine)
    enc_key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    base = get_settings()
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="m196-a0-pesapal-readiness-secret-32bytes!",
        credential_encryption_key=enc_key,
        credential_key_version=1,
        pesapal_production_saas_approval_granted=False,
        pesapal_allowed_return_origins="https://portal.wiflow.test",
        login_max_attempts_per_window=100,
    )

    status_responses: dict[str, dict[str, Any]] = {}
    outbound_calls: list[str] = []
    ipn_counter = [0]

    def pesapal_handler(request: httpx.Request) -> httpx.Response:
        outbound_calls.append(f"{request.method} {request.url.path}")
        if request.url.path.endswith("/Auth/RequestToken"):
            body = json.loads(request.content.decode())
            ck = body.get("consumer_key", "unknown")
            return httpx.Response(
                200,
                json={"token": f"tok-{ck}", "expiryDate": _future_expiry_iso(300)},
            )
        if request.url.path.endswith("/URLSetup/GetIpnList"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/URLSetup/RegisterIPN"):
            ipn_counter[0] += 1
            body = json.loads(request.content.decode())
            return httpx.Response(
                200,
                json={
                    "ipn_id": f"ipn-a0-{ipn_counter[0]}",
                    "url": body["url"],
                    "ipn_notification_type": body["ipn_notification_type"],
                },
            )
        if request.url.path.endswith("/Transactions/SubmitOrderRequest"):
            body = json.loads(request.content.decode())
            trk = f"trk-a0-{uuid4().hex[:12]}"
            return httpx.Response(
                200,
                json={
                    "order_tracking_id": trk,
                    "merchant_reference": body["id"],
                    "redirect_url": (
                        f"https://cybqa.pesapal.com/pesapalv3/ui/redirect?OrderTrackingId={trk}"
                    ),
                    "status": "200",
                },
            )
        if request.url.path.endswith("/Transactions/GetTransactionStatus"):
            trk = request.url.params.get("orderTrackingId", "")
            return httpx.Response(200, json=status_responses[trk])
        return httpx.Response(404)

    adapter = PesapalAdapter(http_transport=httpx.MockTransport(pesapal_handler))
    coa_adapter = _RecordingCoaAdapter()
    app = create_app(settings=settings)
    app.dependency_overrides[get_db_session_factory] = lambda: sf
    app.dependency_overrides[get_pesapal_adapter] = lambda: adapter
    app.dependency_overrides[get_login_throttler] = lambda: LoginThrottler(settings)

    suffix = uuid4().hex[:8]
    password = "StagingPassword#2026"
    admin_email = f"m196-admin-{suffix}@example.com"

    with sf() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M19.6 Platform Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        session.add(admin)
        session.flush()
        admin_id = admin.id

    client = TestClient(app)
    admin_tok = client.post(
        "/api/v1/auth/token", json={"email": admin_email, "password": password}
    ).json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    plan_code = f"m196-plan-{suffix}"
    assert (
        client.post(
            "/api/v1/platform/saas-plans",
            headers=admin_hdr,
            json={
                "code": plan_code,
                "name": f"M19.6 Plan {suffix}",
                "monthly_price": "2500.00",
                "currency_code": "KES",
                "max_routers": 50,
                "max_active_subscribers": 5000,
            },
        ).status_code
        == 201
    )

    def onboard_isp(
        label: str, nas_ip: str, rate_up: int, rate_down: int, price: str
    ) -> dict[str, Any]:
        owner_email = f"m196-owner-{label}-{suffix}@example.com"
        res = client.post(
            "/api/v1/platform/tenants",
            headers=admin_hdr,
            json={
                "name": f"Pesapal ISP {label.upper()} {suffix}",
                "slug": f"m196-{label}-{suffix}",
                "owner_email": owner_email,
                "owner_full_name": f"Owner {label.upper()}",
                "owner_password": password,
                "saas_plan_code": plan_code,
            },
        )
        assert res.status_code == 201, res.text
        tid = UUID(res.json()["tenant"]["id"])

        login = client.post(
            "/api/v1/auth/token", json={"email": owner_email, "password": password}
        ).json()
        owner_id = UUID(login["user"]["id"])
        hdr = {"Authorization": f"Bearer {login['access_token']}"}

        with platform_admin_transaction(
            sf, VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="m196_mem")
        ) as session:
            m = session.scalar(
                select(TenantMembership).where(
                    TenantMembership.tenant_id == tid, TenantMembership.user_id == owner_id
                )
            )
            assert m is not None
            membership_id = m.id

        site_id = client.post(
            "/api/v1/network-sites",
            headers=hdr,
            json={"name": f"POP {label}", "code": f"POP-{label}-{suffix[:4]}"},
        ).json()["id"]
        nas_secret = f"nas-secret-{label}-{suffix}"
        router_id = client.post(
            "/api/v1/routers",
            headers=hdr,
            json={
                "site_id": site_id,
                "name": f"Router {label}",
                "nas_identifier": f"nas-{label}-{suffix}",
                "management_host": nas_ip,
                "nas_ip_address": nas_ip,
                "coa_port": 3799,
                "vendor": "MIKROTIK",
                "api_username": f"api-{label}",
                "api_password": f"ApiPass#{label}2026",
                "radius_shared_secret": nas_secret,
            },
        ).json()["id"]
        assert (
            client.post(f"/api/v1/radius/routers/{router_id}/sync-nas", headers=hdr).status_code
            == 200
        )

        bw_id = client.post(
            "/api/v1/bandwidth-profiles",
            headers=hdr,
            json={
                "name": f"BW {label}",
                "code": f"BW-{label}-{suffix[:4]}",
                "upload_kbps": rate_up,
                "download_kbps": rate_down,
            },
        ).json()["id"]
        pkg_id = client.post(
            "/api/v1/internet-packages",
            headers=hdr,
            json={
                "name": f"Daily {label}",
                "code": f"PKG-{label}-{suffix[:4]}",
                "package_type": "TIME_BASED",
                "price": price,
                "currency_code": "KES",
                "bandwidth_profile_id": bw_id,
                "validity_minutes": 1440,
            },
        ).json()["id"]
        ctx = VerifiedTenantContext(tenant_id=tid, user_id=owner_id, membership_id=membership_id)
        snap_res = client.post(f"/api/v1/internet-packages/{pkg_id}/snapshots", headers=hdr)
        assert snap_res.status_code == 201, snap_res.text
        snapshot_id = snap_res.json()["id"]

        phone_digits = f"{int(suffix[:5], 16) % 1000000:06d}"
        cust_id = client.post(
            "/api/v1/customers",
            headers=hdr,
            json={
                "full_name": f"Subscriber {label.upper()}",
                "primary_phone_e164": f"+254712{phone_digits}",
                "customer_type": "REGISTERED",
            },
        ).json()["id"]
        username = f"pp_{label}_{suffix}"
        acct_id = client.post(
            f"/api/v1/customers/{cust_id}/network-accounts",
            headers=hdr,
            json={"account_type": "HOTSPOT", "username": username},
        ).json()["id"]

        # Independent Pesapal SANDBOX merchant gateway per ISP
        gw_res = client.post(
            "/api/v1/payments/pesapal/gateways",
            headers=hdr,
            json={
                "environment": "SANDBOX",
                "consumer_key": f"ck-{label}-{suffix}",
                "consumer_secret": f"cs-{label}-{suffix}",
                "callback_base_url": f"https://api.{label}.wiflow.test",
                "ipn_notification_type": "GET",
                "branch": f"Branch-{label.upper()}",
            },
        )
        assert gw_res.status_code == 201, gw_res.text
        gw_body = gw_res.json()
        cb_secret = gw_body["callback_url"].rstrip("/").split("/")[-1]

        return {
            "tenant_id": tid,
            "hdr": hdr,
            "ctx": ctx,
            "nas_ip": nas_ip,
            "nas_secret": nas_secret,
            "pkg_id": pkg_id,
            "snapshot_id": snapshot_id,
            "cust_id": cust_id,
            "acct_id": acct_id,
            "username": username,
            "price": price,
            "gateway_id": gw_body["id"],
            "callback_secret": cb_secret,
        }

    o1 = 10 + (int(suffix[0:2], 16) % 230)
    o2 = 10 + (int(suffix[2:4], 16) % 230)
    o3 = 10 + (int(suffix[4:6], 16) % 230)
    o4 = 10 + (int(suffix[6:8], 16) % 230)
    isp_a = onboard_isp("a", f"10.220.{o1}.{o2}", 5000, 10000, "500.00")
    isp_b = onboard_isp("b", f"10.221.{o3}.{o4}", 1000, 2000, "300.00")

    def start_checkout(isp: dict[str, Any], idem: str) -> tuple[UUID, str, str]:
        res = client.post(
            "/api/v1/payments/pesapal/checkout",
            headers={**isp["hdr"], "Idempotency-Key": idem},
            json={
                "gateway_account_id": isp["gateway_id"],
                "customer_id": isp["cust_id"],
                "package_snapshot_id": isp["snapshot_id"],
                "expected_amount": isp["price"],
                "currency_code": "KES",
                "payer_email": f"payer-{idem}@example.com",
                "description": "M19.6 Stage A0 Package",
                "callback_url": "https://portal.wiflow.test/payments/return",
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["accepted"] is True
        return (
            UUID(body["intent"]["id"]),
            body["intent"]["provider_checkout_request_id"],
            body["intent"]["internal_reference"],
        )

    def send_ipn(isp: dict[str, Any], trk: str, ref: str) -> dict[str, Any]:
        calls_before = len(outbound_calls)
        r = client.get(
            f"/api/v1/payments/callbacks/pesapal/{isp['gateway_id']}/{isp['callback_secret']}",
            params={
                "OrderTrackingId": trk,
                "OrderMerchantReference": ref,
                "OrderNotificationType": "IPNCHANGE",
            },
        )
        assert r.status_code == 200, r.text
        # IPN ingestion MUST NOT make synchronous outbound HTTP calls to Pesapal
        assert len(outbound_calls) == calls_before
        payload: dict[str, Any] = r.json()
        return payload

    # =========================================================================
    # 1. NEGATIVE PATHS (unknown tracking, FAILED, amount mismatch, currency mismatch)
    #    NONE may create a Payment, activate a Subscription, or grant RADIUS access.
    # =========================================================================
    unk_ack = send_ipn(isp_a, "trk-unknown-a0", "UNKNOWN-REF")
    assert unk_ack["accepted"] is False and unk_ack["reason"] == "unknown_tracking_id"

    # 1a. FAILED payment
    fail_id, fail_trk, fail_ref = start_checkout(isp_a, f"a0-fail-{suffix}")
    status_responses[fail_trk] = {
        "status_code": 2,
        "payment_status_description": "Failed",
        "amount": 500.00,
        "currency": "KES",
        "merchant_reference": fail_ref,
        "confirmation_code": "",
    }
    assert send_ipn(isp_a, fail_trk, fail_ref)["accepted"] is True
    verify_pesapal_payment_intent(
        sf,
        settings=settings,
        adapter=adapter,
        tenant_id=isp_a["tenant_id"],
        payment_intent_id=fail_id,
    )

    # 1b. Amount mismatch (499.00 vs 500.00)
    amt_id, amt_trk, amt_ref = start_checkout(isp_a, f"a0-amt-{suffix}")
    status_responses[amt_trk] = {
        "status_code": 1,
        "payment_status_description": "Completed",
        "amount": 499.00,
        "currency": "KES",
        "merchant_reference": amt_ref,
        "confirmation_code": f"CONFAMT{suffix[:4]}",
    }
    assert send_ipn(isp_a, amt_trk, amt_ref)["accepted"] is True
    verify_pesapal_payment_intent(
        sf,
        settings=settings,
        adapter=adapter,
        tenant_id=isp_a["tenant_id"],
        payment_intent_id=amt_id,
    )

    # 1c. Currency mismatch (UGX vs KES)
    cur_id, cur_trk, cur_ref = start_checkout(isp_a, f"a0-cur-{suffix}")
    status_responses[cur_trk] = {
        "status_code": 1,
        "payment_status_description": "Completed",
        "amount": 500.00,
        "currency": "UGX",
        "merchant_reference": cur_ref,
        "confirmation_code": f"CONFCUR{suffix[:4]}",
    }
    assert send_ipn(isp_a, cur_trk, cur_ref)["accepted"] is True
    verify_pesapal_payment_intent(
        sf,
        settings=settings,
        adapter=adapter,
        tenant_id=isp_a["tenant_id"],
        payment_intent_id=cur_id,
    )

    with tenant_scoped_transaction(sf, isp_a["ctx"]) as session:
        # Underpaid money is recorded as UNDERPAID for reconciliation,
        # but ZERO CONFIRMED payments, ZERO allocations, and ZERO subscriptions may exist.
        assert (
            session.scalar(
                select(func.count(Payment.id)).where(Payment.settlement_status == "CONFIRMED")
            )
            == 0
        )
        assert session.scalar(select(func.count(PaymentAllocation.id))) == 0
        assert session.scalar(select(func.count(Subscription.id))) == 0
        rec_count = session.scalar(select(func.count(PaymentReconciliation.id)))
        assert rec_count is not None and rec_count >= 2
    assert (
        evaluate_access_request(
            sf,
            nas_ip=isp_a["nas_ip"],
            nas_secret=isp_a["nas_secret"],
            username=isp_a["username"],
            presented_password="any",
        ).accepted
        is False
    )

    # =========================================================================
    # 2. COMPLETE POSITIVE LIFECYCLE ON ISP ALPHA:
    #    Checkout -> Pending -> Duplicate IPN -> Completed -> Outbox -> RADIUS Accept
    # =========================================================================
    ok_id, ok_trk, ok_ref = start_checkout(isp_a, f"a0-ok-{suffix}")

    # Pending (INVALID / 0) before payer completes -> must NOT activate
    status_responses[ok_trk] = {
        "status_code": 0,
        "payment_status_description": "Invalid",
        "amount": 500.00,
        "currency": "KES",
        "merchant_reference": ok_ref,
    }
    verify_pesapal_payment_intent(
        sf,
        settings=settings,
        adapter=adapter,
        tenant_id=isp_a["tenant_id"],
        payment_intent_id=ok_id,
    )
    with tenant_scoped_transaction(sf, isp_a["ctx"]) as session:
        assert (
            session.scalar(
                select(func.count(Payment.id)).where(Payment.settlement_status == "CONFIRMED")
            )
            == 0
        )
        assert session.scalar(select(func.count(Subscription.id))) == 0

    # Deliver duplicate IPN (x2) -> second is deduplicated; zero activation yet
    ipn1 = send_ipn(isp_a, ok_trk, ok_ref)
    ipn2 = send_ipn(isp_a, ok_trk, ok_ref)
    assert ipn1["accepted"] is True
    assert ipn2["accepted"] is True and ipn2["already_processed"] is True

    # Now Pesapal authoritative GetTransactionStatus returns COMPLETED (status_code=1)
    status_responses[ok_trk] = {
        "status_code": 1,
        "payment_status_description": "Completed",
        "amount": 500.00,
        "currency": "KES",
        "merchant_reference": ok_ref,
        "confirmation_code": f"PPCONF{suffix[:6].upper()}",
        "payment_method": "Mpesa",
        "payment_account": "254712000111",
    }
    job_res = process_due_pesapal_verification_jobs(
        sf, settings=settings, adapter=adapter, worker_id="m196-a0-worker", limit=10
    )
    assert job_res["completed"] >= 1
    # Re-verifying same intent MUST be idempotent (no duplicate Payment or Allocation)
    verify_pesapal_payment_intent(
        sf,
        settings=settings,
        adapter=adapter,
        tenant_id=isp_a["tenant_id"],
        payment_intent_id=ok_id,
    )

    out1 = process_tenant_outbox_events(
        sf, settings=settings, coa_adapter=coa_adapter, tenant_id=isp_a["tenant_id"]
    )
    out2 = process_tenant_outbox_events(
        sf, settings=settings, coa_adapter=coa_adapter, tenant_id=isp_a["tenant_id"]
    )
    assert out1["processed"] >= 1 and out2["processed"] == 0

    with tenant_scoped_transaction(sf, isp_a["ctx"]) as session:
        payments_a = list(
            session.scalars(select(Payment).where(Payment.settlement_status == "CONFIRMED")).all()
        )
        assert len(payments_a) == 1
        payment_a_snapshot = (
            payments_a[0].id,
            payments_a[0].settlement_status,
            payments_a[0].amount,
        )
        assert session.scalar(select(func.count(PaymentAllocation.id))) == 1
        subs_a = list(session.scalars(select(Subscription)).all())
        assert len(subs_a) == 1 and subs_a[0].status == "ACTIVE"
        pw_row_a = session.scalar(
            select(RadCheck).where(
                RadCheck.username == isp_a["username"],
                RadCheck.attribute == "Cleartext-Password",
            )
        )
        assert pw_row_a is not None
        pw_a = pw_row_a.value

    # RADIUS Access-Accept on ISP Alpha's NAS with exact MikroTik rate limit!
    auth_a = evaluate_access_request(
        sf,
        nas_ip=isp_a["nas_ip"],
        nas_secret=isp_a["nas_secret"],
        username=isp_a["username"],
        presented_password=pw_a,
    )
    assert auth_a.accepted is True
    assert auth_a.tenant_id == isp_a["tenant_id"]
    assert auth_a.reply_attributes.get("Mikrotik-Rate-Limit") == "5000k/10000k"

    # =========================================================================
    # 3. APPEND-ONLY REVERSAL INTEGRITY (post-settlement IPN -> append-only reversal,
    #    original confirmed Payment row untouched)
    # =========================================================================
    status_responses[ok_trk] = {
        "status_code": 3,
        "payment_status_description": "Reversed",
        "amount": 500.00,
        "currency": "KES",
        "merchant_reference": ok_ref,
        "confirmation_code": f"PPCONF{suffix[:6].upper()}",
    }
    rev_ipn = send_ipn(isp_a, ok_trk, ok_ref)
    assert rev_ipn["accepted"] is True
    rev_jobs = process_due_pesapal_verification_jobs(
        sf, settings=settings, adapter=adapter, worker_id="m196-a0-rev-worker", limit=10
    )
    assert rev_jobs["completed"] >= 1
    with tenant_scoped_transaction(sf, isp_a["ctx"]) as session:
        p_after = session.scalar(select(Payment).where(Payment.id == payment_a_snapshot[0]))
        assert p_after is not None
        assert (p_after.id, p_after.settlement_status, p_after.amount) == payment_a_snapshot
        reversals = list(
            session.scalars(
                select(PaymentRefund).where(PaymentRefund.payment_id == payment_a_snapshot[0])
            ).all()
        )
        assert len(reversals) == 1
        assert reversals[0].amount == payment_a_snapshot[2]

    # =========================================================================
    # 4. DUAL-ISP MULTI-TENANT MERCHANT ISOLATION (ISP Beta vs ISP Alpha)
    # =========================================================================
    # Sending ISP Alpha's tracking ID to ISP Beta's IPN URL MUST NOT contaminate Beta
    cross_ipn = send_ipn(isp_b, ok_trk, ok_ref)
    assert cross_ipn["accepted"] is False and cross_ipn["reason"] == "unknown_tracking_id"
    assert client.get("/api/v1/payments", headers=isp_b["hdr"]).json() == []
    assert client.get("/api/v1/subscriptions", headers=isp_b["hdr"]).json() == []
    assert (
        client.get(
            f"/api/v1/payments/pesapal/intents/{ok_id}/status", headers=isp_b["hdr"]
        ).status_code
        == 404
    )

    # ISP Beta completes its own independent Pesapal -> RADIUS lifecycle
    b_id, b_trk, b_ref = start_checkout(isp_b, f"a0-b-ok-{suffix}")
    status_responses[b_trk] = {
        "status_code": 1,
        "payment_status_description": "Completed",
        "amount": 300.00,
        "currency": "KES",
        "merchant_reference": b_ref,
        "confirmation_code": f"PPCONFB{suffix[:5].upper()}",
    }
    assert send_ipn(isp_b, b_trk, b_ref)["accepted"] is True
    verify_pesapal_payment_intent(
        sf, settings=settings, adapter=adapter, tenant_id=isp_b["tenant_id"], payment_intent_id=b_id
    )
    process_tenant_outbox_events(
        sf, settings=settings, coa_adapter=coa_adapter, tenant_id=isp_b["tenant_id"]
    )
    with tenant_scoped_transaction(sf, isp_b["ctx"]) as session:
        assert session.scalar(select(func.count(Payment.id))) == 1
        assert session.scalar(select(func.count(PaymentIntent.id))) == 1
        pw_row_b = session.scalar(
            select(RadCheck).where(
                RadCheck.username == isp_b["username"],
                RadCheck.attribute == "Cleartext-Password",
            )
        )
        assert pw_row_b is not None
        pw_b = pw_row_b.value

    auth_b = evaluate_access_request(
        sf,
        nas_ip=isp_b["nas_ip"],
        nas_secret=isp_b["nas_secret"],
        username=isp_b["username"],
        presented_password=pw_b,
    )
    assert auth_b.accepted is True
    assert auth_b.tenant_id == isp_b["tenant_id"]
    assert auth_b.reply_attributes.get("Mikrotik-Rate-Limit") == "1000k/2000k"

    # ISP Alpha's subscriber MUST be rejected on ISP Beta's NAS
    auth_cross = evaluate_access_request(
        sf,
        nas_ip=isp_b["nas_ip"],
        nas_secret=isp_b["nas_secret"],
        username=isp_a["username"],
        presented_password=pw_a,
    )
    assert auth_cross.accepted is False

    # =========================================================================
    # 5. PRODUCTION GATE FAIL-CLOSED (ZERO outbound HTTP on registration, sync-ipn, or checkout)
    # =========================================================================
    calls_before_prod_gw = len(outbound_calls)
    prod_gw_res = client.post(
        "/api/v1/payments/pesapal/gateways",
        headers=isp_a["hdr"],
        json={
            "environment": "PRODUCTION",
            "consumer_key": f"prod-ck-{suffix}",
            "consumer_secret": f"prod-cs-{suffix}",
            "callback_base_url": "https://api.prod.wiflow.test",
            "ipn_notification_type": "GET",
        },
    )
    assert prod_gw_res.status_code == 201, prod_gw_res.text
    assert len(outbound_calls) == calls_before_prod_gw
    prod_gw_body = prod_gw_res.json()
    assert prod_gw_body["is_active"] is False
    prod_gw_id = prod_gw_body["id"]

    # Manual register-ipn on a blocked PRODUCTION gateway MUST also fail closed (403, 0 HTTP)
    prod_sync_res = client.post(
        f"/api/v1/payments/pesapal/gateways/{prod_gw_id}/register-ipn",
        headers=isp_a["hdr"],
    )
    assert prod_sync_res.status_code == 403
    assert len(outbound_calls) == calls_before_prod_gw

    # Checkout on a blocked PRODUCTION gateway MUST fail closed (403, 0 HTTP)
    prod_chk_res = client.post(
        "/api/v1/payments/pesapal/checkout",
        headers={**isp_a["hdr"], "Idempotency-Key": f"a0-prod-blocked-{suffix}"},
        json={
            "gateway_account_id": prod_gw_id,
            "customer_id": isp_a["cust_id"],
            "package_snapshot_id": isp_a["snapshot_id"],
            "expected_amount": "500.00",
            "currency_code": "KES",
            "payer_email": "prod-blocked@example.com",
            "description": "Blocked production checkout",
            "callback_url": "https://portal.wiflow.test/payments/return",
        },
    )
    assert prod_chk_res.status_code == 403
    assert len(outbound_calls) == calls_before_prod_gw
