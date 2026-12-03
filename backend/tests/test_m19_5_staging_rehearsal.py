"""M19.5 Staging Integration Rehearsal — End-to-End Acceptance Scenarios A through F.

Validates the complete WiFlow platform lifecycle using deterministic test adapters
(ZERO live Pesapal or Safaricom Daraja calls, ZERO physical MikroTik connections):
  - Scenario A: Successful subscriber lifecycle (Tenant -> Package -> Purchase -> Verified
                synthetic payment -> Outbox activation -> RADIUS Accept -> Accounting -> Usage)
  - Scenario B: Failed payment -> subscription remains inactive -> RADIUS Access-Reject
  - Scenario C: Expired subscription -> expiry sweep -> Auth-Type := Reject + CoA Disconnect
  - Scenario D: Tenant isolation across API, PostgreSQL FORCE RLS, and RADIUS NAS
  - Scenario E: Operational recovery & alerting without financial mutation
  - Scenario F: Duplicate payment callbacks, outbox sweeps, and accounting idempotency
"""

from __future__ import annotations

import base64
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.auth import get_login_throttler
from app.api.v1.payments import get_payment_adapter
from app.api.v1.subscriptions import get_coa_adapter
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.integrations.payments.base import (
    GatewayCredentialsConfig,
    ParsedPaymentCallback,
    ProviderInitiationResult,
    ProviderStatusResult,
    StkPushRequest,
)
from app.integrations.payments.mpesa.daraja import DarajaMpesaAdapter
from app.integrations.radius.coa import CoaDisconnectRequest, CoaDisconnectResult
from app.integrations.routers.base import RouterHealthResult
from app.main import create_app
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import TenantMembership, User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.monitoring.alerting_service import (
    create_tenant_alert_channel,
    deliver_tenant_notifications,
)
from app.modules.monitoring.incident_service import (
    acknowledge_incident,
    detect_tenant_incidents,
)
from app.modules.monitoring.reconciliation_service import run_tenant_reconciliation
from app.modules.monitoring.recovery_service import run_tenant_recovery_sweep
from app.modules.network.models import NetworkSession, UsageAggregate
from app.modules.payments.models import Payment, PaymentAllocation, PaymentIntent, PaymentRefund
from app.modules.radius.models import RadAcct, RadCheck, RadReply
from app.modules.radius.service import (
    evaluate_access_request,
    sync_radacct_to_network_sessions,
)
from app.modules.subscriptions.models import ProvisioningJob, Subscription
from app.modules.subscriptions.service import (
    process_tenant_outbox_events,
    sweep_due_subscriptions_for_tenant,
)


class _DeterministicStagingDarajaAdapter:
    """Test-only deterministic payment adapter (never calls live Safaricom APIs)."""

    def __init__(self) -> None:
        self._real = DarajaMpesaAdapter()

    def initiate_stk_push(
        self, config: GatewayCredentialsConfig, request: StkPushRequest
    ) -> ProviderInitiationResult:
        suffix = uuid4().hex[:10].upper()
        return ProviderInitiationResult(
            accepted=True,
            checkout_request_id=f"ws_CO_M195_{suffix}",
            merchant_request_id=f"mr_M195_{suffix}",
            response_code="0",
            response_description="Accepted (synthetic staging)",
        )

    def query_transaction_status(
        self, config: GatewayCredentialsConfig, checkout_request_id: str
    ) -> ProviderStatusResult:
        return ProviderStatusResult(
            reachable=True,
            settled=True,
            failed=False,
            result_code=0,
            result_desc="Processed (synthetic staging)",
        )

    def parse_stk_callback(self, raw_payload: dict[str, Any]) -> ParsedPaymentCallback:
        return self._real.parse_stk_callback(raw_payload)


class _RecordingCoaAdapter:
    def __init__(self) -> None:
        self.requests: list[CoaDisconnectRequest] = []

    def send_disconnect(self, request: CoaDisconnectRequest) -> CoaDisconnectResult:
        self.requests.append(request)
        return CoaDisconnectResult(outcome="ACKED", latency_ms=8)


class _StubRouterAdapter:
    def check_health(self, config: Any) -> RouterHealthResult:
        return RouterHealthResult(
            reachable=True,
            status="ONLINE",
            latency_ms=12,
            cpu_load_pct=18,
            memory_used_pct=35,
            uptime_seconds=86400,
            reported_version="7.15-lab",
        )


def _stk_success_payload(
    *, checkout_id: str, amount: str, receipt: str, phone: str = "254712345678"
) -> dict[str, Any]:
    return {
        "Body": {
            "stkCallback": {
                "MerchantRequestID": checkout_id.replace("ws_CO_", "mr_"),
                "CheckoutRequestID": checkout_id,
                "ResultCode": 0,
                "ResultDesc": "The service request is processed successfully.",
                "CallbackMetadata": {
                    "Item": [
                        {"Name": "Amount", "Value": float(amount)},
                        {"Name": "MpesaReceiptNumber", "Value": receipt},
                        {"Name": "PhoneNumber", "Value": int(phone)},
                    ]
                },
            }
        }
    }


def _stk_failed_payload(*, checkout_id: str) -> dict[str, Any]:
    return {
        "Body": {
            "stkCallback": {
                "MerchantRequestID": checkout_id.replace("ws_CO_", "mr_"),
                "CheckoutRequestID": checkout_id,
                "ResultCode": 1032,
                "ResultDesc": "Request cancelled by user",
            }
        }
    }


@pytest.fixture(scope="module")
def m195_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=4, max_overflow=4)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - environment guard
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M19.5 staging rehearsal tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m195_env(m195_engine: Engine) -> Iterator[dict[str, Any]]:
    sf = create_session_factory(m195_engine)
    enc_key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    base = get_settings()
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="m195-staging-rehearsal-secret-key-32bytes!",
        credential_encryption_key=enc_key,
        credential_key_version=1,
        coa_allowed_management_cidrs="10.0.0.0/8",
        coa_require_allowlist=True,
        login_max_attempts_per_window=100,
    )
    pay_adapter = _DeterministicStagingDarajaAdapter()
    coa_adapter = _RecordingCoaAdapter()
    app = create_app(settings=settings)
    app.dependency_overrides[get_db_session_factory] = lambda: sf
    app.dependency_overrides[get_payment_adapter] = lambda: pay_adapter
    app.dependency_overrides[get_coa_adapter] = lambda: coa_adapter
    app.dependency_overrides[get_login_throttler] = lambda: LoginThrottler(settings)

    suffix = uuid4().hex[:8]
    password = "StagingPassword#2026"
    admin_email = f"m195-admin-{suffix}@example.com"

    with sf() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M19.5 Platform Admin",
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

    plan_code = f"m195-plan-{suffix}"
    plan_res = client.post(
        "/api/v1/platform/saas-plans",
        headers=admin_hdr,
        json={
            "code": plan_code,
            "name": f"M19.5 Plan {suffix}",
            "monthly_price": "2500.00",
            "currency_code": "KES",
            "max_routers": 50,
            "max_active_subscribers": 5000,
        },
    )
    assert plan_res.status_code == 201, plan_res.text

    def onboard_isp(label: str, nas_ip: str, rate_up: int, rate_down: int) -> dict[str, Any]:
        owner_email = f"owner-{label}-{suffix}@example.com"
        res = client.post(
            "/api/v1/platform/tenants",
            headers=admin_hdr,
            json={
                "name": f"Staging ISP {label.upper()} {suffix}",
                "slug": f"m195-{label}-{suffix}",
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
            sf, VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="m195_membership")
        ) as session:
            m = session.scalar(
                select(TenantMembership).where(
                    TenantMembership.tenant_id == tid, TenantMembership.user_id == owner_id
                )
            )
            assert m is not None
            membership_id = m.id

        # Site, Router (with encrypted NAS secret) + NAS sync
        site_res = client.post(
            "/api/v1/network-sites",
            headers=hdr,
            json={"name": f"POP {label}", "code": f"POP-{label}-{suffix[:4]}"},
        )
        assert site_res.status_code == 201, site_res.text
        site_id = site_res.json()["id"]
        nas_secret = f"nas-secret-{label}-{suffix}"
        router_res = client.post(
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
        )
        assert router_res.status_code == 201, router_res.text
        router_id = router_res.json()["id"]
        sync_res = client.post(f"/api/v1/radius/routers/{router_id}/sync-nas", headers=hdr)
        assert sync_res.status_code == 200, sync_res.text

        # Bandwidth profile & Package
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
                "price": "300.00",
                "currency_code": "KES",
                "bandwidth_profile_id": bw_id,
                "validity_minutes": 1440,
            },
        ).json()["id"]

        # Customer & NetworkAccount
        phone_digits = f"{int(suffix[:5], 16) % 1000000:06d}"
        cust_res = client.post(
            "/api/v1/customers",
            headers=hdr,
            json={
                "full_name": f"Subscriber {label.upper()}",
                "primary_phone_e164": f"+254712{phone_digits}",
                "customer_type": "REGISTERED",
            },
        )
        assert cust_res.status_code == 201, cust_res.text
        cust_id = cust_res.json()["id"]
        username = f"sub_{label}_{suffix}"
        acct_res = client.post(
            f"/api/v1/customers/{cust_id}/network-accounts",
            headers=hdr,
            json={"account_type": "HOTSPOT", "username": username},
        )
        assert acct_res.status_code == 201, acct_res.text
        acct_id = acct_res.json()["id"]

        # Synthetic M-Pesa gateway account (test adapter only; zero live calls)
        gw_res = client.post(
            "/api/v1/payments/gateways",
            headers=hdr,
            json={
                "provider_code": "MPESA_DARAJA",
                "environment": "SANDBOX",
                "shortcode": "174379",
                "callback_base_url": "https://api.staging.wiflow.test",
                "consumer_key": "synthetic-key",
                "consumer_secret": "synthetic-secret",
                "passkey": "synthetic-passkey",
            },
        )
        assert gw_res.status_code == 201, gw_res.text
        gw_body = gw_res.json()
        callback_secret = gw_body["callback_url"].rstrip("/").split("/")[-1]

        return {
            "tenant_id": tid,
            "owner_id": owner_id,
            "membership_id": membership_id,
            "hdr": hdr,
            "ctx": VerifiedTenantContext(
                tenant_id=tid, user_id=owner_id, membership_id=membership_id
            ),
            "router_id": UUID(router_id),
            "nas_ip": nas_ip,
            "nas_secret": nas_secret,
            "pkg_id": pkg_id,
            "cust_id": cust_id,
            "acct_id": acct_id,
            "username": username,
            "gateway_id": gw_body["id"],
            "callback_secret": callback_secret,
        }

    o1 = 10 + (int(suffix[0:2], 16) % 230)
    o2 = 10 + (int(suffix[2:4], 16) % 230)
    o3 = 10 + (int(suffix[4:6], 16) % 230)
    o4 = 10 + (int(suffix[6:8], 16) % 230)
    isp_a = onboard_isp("a", f"10.210.{o1}.{o2}", 5000, 10000)
    isp_b = onboard_isp("b", f"10.211.{o3}.{o4}", 1000, 2000)

    yield {
        "client": client,
        "sf": sf,
        "settings": settings,
        "coa_adapter": coa_adapter,
        "admin_id": admin_id,
        "suffix": suffix,
        "isp_a": isp_a,
        "isp_b": isp_b,
    }


def test_m19_5_scenarios_a_b_c_d_e_f_integrated_rehearsal(m195_env: dict[str, Any]) -> None:
    """Execute all 6 M19.5 End-to-End Acceptance Scenarios (A-F) in one integrated flow."""
    client: TestClient = m195_env["client"]
    sf: sessionmaker[Session] = m195_env["sf"]
    settings: Settings = m195_env["settings"]
    coa_adapter: _RecordingCoaAdapter = m195_env["coa_adapter"]
    admin_id: UUID = m195_env["admin_id"]
    suffix: str = m195_env["suffix"]
    isp_a: dict[str, Any] = m195_env["isp_a"]
    isp_b: dict[str, Any] = m195_env["isp_b"]

    # =========================================================================
    # SCENARIO B: Failed payment -> subscription inactive -> RADIUS denied
    # =========================================================================
    fail_intent_res = client.post(
        "/api/v1/payments/stk-push",
        headers={**isp_a["hdr"], "Idempotency-Key": f"m195-fail-{suffix}"},
        json={
            "gateway_account_id": isp_a["gateway_id"],
            "internet_package_id": isp_a["pkg_id"],
            "customer_id": isp_a["cust_id"],
            "expected_amount": "300.00",
            "currency_code": "KES",
            "payer_phone_e164": "+254712345678",
        },
    )
    assert fail_intent_res.status_code == 201, fail_intent_res.text
    fail_checkout_id = fail_intent_res.json()["provider_checkout_request_id"]

    fail_cb_res = client.post(
        f"/api/v1/payments/callbacks/mpesa/{isp_a['gateway_id']}/{isp_a['callback_secret']}",
        json=_stk_failed_payload(checkout_id=fail_checkout_id),
    )
    assert fail_cb_res.status_code == 200
    with tenant_scoped_transaction(sf, isp_a["ctx"]) as session:
        assert session.scalar(select(func.count(Subscription.id))) == 0
        assert session.scalar(select(func.count(Payment.id))) == 0

    auth_before = evaluate_access_request(
        sf,
        nas_ip=isp_a["nas_ip"],
        nas_secret=isp_a["nas_secret"],
        username=isp_a["username"],
        presented_password="any",
    )
    assert auth_before.accepted is False

    # =========================================================================
    # SCENARIO A & F: Successful purchase -> verified callback (x2 duplicate) ->
    # outbox activation (x2 duplicate) -> RADIUS Access-Accept -> Accounting ->
    # UsageAggregate (x2 duplicate)
    # =========================================================================
    ok_intent_res = client.post(
        "/api/v1/payments/stk-push",
        headers={**isp_a["hdr"], "Idempotency-Key": f"m195-ok-{suffix}"},
        json={
            "gateway_account_id": isp_a["gateway_id"],
            "internet_package_id": isp_a["pkg_id"],
            "customer_id": isp_a["cust_id"],
            "expected_amount": "300.00",
            "currency_code": "KES",
            "payer_phone_e164": "+254712345678",
        },
    )
    assert ok_intent_res.status_code == 201, ok_intent_res.text
    ok_checkout_id = ok_intent_res.json()["provider_checkout_request_id"]
    receipt = f"M195RCPT{suffix[:6].upper()}"
    cb_url = f"/api/v1/payments/callbacks/mpesa/{isp_a['gateway_id']}/{isp_a['callback_secret']}"
    cb_body = _stk_success_payload(checkout_id=ok_checkout_id, amount="300.00", receipt=receipt)

    # Deliver verified synthetic callback TWICE (Scenario F duplicate payment callback)
    assert client.post(cb_url, json=cb_body).status_code == 200
    assert client.post(cb_url, json=cb_body).status_code == 200

    # Process outbox TWICE (Scenario F duplicate outbox sweep)
    out1 = process_tenant_outbox_events(
        sf, settings=settings, coa_adapter=coa_adapter, tenant_id=isp_a["tenant_id"]
    )
    out2 = process_tenant_outbox_events(
        sf, settings=settings, coa_adapter=coa_adapter, tenant_id=isp_a["tenant_id"]
    )
    assert out1["processed"] >= 1
    assert out2["processed"] == 0

    with tenant_scoped_transaction(sf, isp_a["ctx"]) as session:
        assert session.scalar(select(func.count(Payment.id))) == 1
        assert session.scalar(select(func.count(PaymentAllocation.id))) == 1
        subs = list(session.scalars(select(Subscription)).all())
        assert len(subs) == 1
        sub_a = subs[0]
        assert sub_a.status == "ACTIVE"
        sub_a_id = sub_a.id
        pw_row = session.scalar(
            select(RadCheck).where(
                RadCheck.username == isp_a["username"],
                RadCheck.attribute == "Cleartext-Password",
            )
        )
        assert pw_row is not None
        provisioned_password = pw_row.value

    # RADIUS Access-Accept with exact MikroTik rate limit
    auth_ok = evaluate_access_request(
        sf,
        nas_ip=isp_a["nas_ip"],
        nas_secret=isp_a["nas_secret"],
        username=isp_a["username"],
        presented_password=provisioned_password,
    )
    assert auth_ok.accepted is True
    assert auth_ok.tenant_id == isp_a["tenant_id"]
    assert auth_ok.reply_attributes.get("Mikrotik-Rate-Limit") == "5000k/10000k"

    # Accounting Start -> Interim -> Stop -> Bridge (x2 duplicate idempotency)
    t0 = datetime.now(UTC).replace(microsecond=0)
    acct_uid = f"m195-acct-{suffix}"
    with platform_admin_transaction(
        sf, VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="m195_radacct")
    ) as session:
        session.add(
            RadAcct(
                acctsessionid=f"m195-sess-{suffix}",
                acctuniqueid=acct_uid,
                username=isp_a["username"],
                nasipaddress=isp_a["nas_ip"],
                acctstarttime=t0,
                acctupdatetime=t0 + timedelta(minutes=5),
                acctstoptime=t0 + timedelta(minutes=10),
                acctsessiontime=600,
                acctinputoctets=1_200_000,
                acctoutputoctets=4_800_000,
                acctterminatecause="User-Request",
                tenant_id=None,
            )
        )
    br1 = sync_radacct_to_network_sessions(sf)
    br2 = sync_radacct_to_network_sessions(sf)
    assert br1["created"] >= 1
    assert br2["created"] == 0 and br2["updated"] == 0

    with tenant_scoped_transaction(sf, isp_a["ctx"]) as session:
        ns = session.scalar(select(NetworkSession).where(NetworkSession.acct_unique_id == acct_uid))
        assert ns is not None and ns.status == "CLOSED"
        agg = session.scalar(
            select(UsageAggregate).where(
                UsageAggregate.network_account_id == UUID(isp_a["acct_id"])
            )
        )
        assert agg is not None
        assert agg.session_count == 1
        assert agg.total_input_octets == 1_200_000
        assert agg.total_output_octets == 4_800_000

    # =========================================================================
    # SCENARIO D: Tenant isolation (API + FORCE RLS + overlapping RADIUS username)
    # =========================================================================
    shared_u = f"overlap_{suffix}"
    with platform_admin_transaction(
        sf, VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="m195_overlap")
    ) as session:
        session.add_all(
            [
                RadCheck(
                    username=shared_u,
                    attribute="Cleartext-Password",
                    op=":=",
                    value="passA",
                    tenant_id=isp_a["tenant_id"],
                ),
                RadReply(
                    username=shared_u,
                    attribute="Mikrotik-Rate-Limit",
                    op="=",
                    value="5000k/10000k",
                    tenant_id=isp_a["tenant_id"],
                ),
                RadCheck(
                    username=shared_u,
                    attribute="Cleartext-Password",
                    op=":=",
                    value="passB",
                    tenant_id=isp_b["tenant_id"],
                ),
                RadReply(
                    username=shared_u,
                    attribute="Mikrotik-Rate-Limit",
                    op="=",
                    value="1000k/2000k",
                    tenant_id=isp_b["tenant_id"],
                ),
            ]
        )
    ra_a = evaluate_access_request(
        sf,
        nas_ip=isp_a["nas_ip"],
        nas_secret=isp_a["nas_secret"],
        username=shared_u,
        presented_password="passA",
    )
    ra_b = evaluate_access_request(
        sf,
        nas_ip=isp_b["nas_ip"],
        nas_secret=isp_b["nas_secret"],
        username=shared_u,
        presented_password="passB",
    )
    ra_cross = evaluate_access_request(
        sf,
        nas_ip=isp_b["nas_ip"],
        nas_secret=isp_b["nas_secret"],
        username=shared_u,
        presented_password="passA",
    )
    assert ra_a.accepted is True and ra_a.reply_attributes["Mikrotik-Rate-Limit"] == "5000k/10000k"
    assert ra_b.accepted is True and ra_b.reply_attributes["Mikrotik-Rate-Limit"] == "1000k/2000k"
    assert ra_cross.accepted is False

    # Tenant B API cannot see Tenant A's subscriptions or payments
    b_subs = client.get("/api/v1/subscriptions", headers=isp_b["hdr"]).json()
    b_pays = client.get("/api/v1/payments", headers=isp_b["hdr"]).json()
    assert b_subs == []
    assert b_pays == []

    # =========================================================================
    # SCENARIO C: Expired subscription -> expiry sweep -> access restricted
    # =========================================================================
    with tenant_scoped_transaction(sf, isp_a["ctx"]) as session:
        sub_row = session.scalar(select(Subscription).where(Subscription.id == sub_a_id))
        assert sub_row is not None
        sub_row.expires_at = datetime.now(UTC) - timedelta(minutes=5)
        # Seed an active session so expiry sweep triggers CoA Disconnect
        session.add(
            NetworkSession(
                tenant_id=isp_a["tenant_id"],
                router_id=isp_a["router_id"],
                network_account_id=UUID(isp_a["acct_id"]),
                acct_unique_id=f"m195-active-{suffix}",
                acct_session_id=f"m195-act-sess-{suffix}",
                username=isp_a["username"],
                nas_ip_address=isp_a["nas_ip"],
                status="ACTIVE",
                started_at=t0,
            )
        )

    exp1 = sweep_due_subscriptions_for_tenant(
        sf, settings=settings, coa_adapter=coa_adapter, tenant_id=isp_a["tenant_id"]
    )
    exp2 = sweep_due_subscriptions_for_tenant(
        sf, settings=settings, coa_adapter=coa_adapter, tenant_id=isp_a["tenant_id"]
    )
    assert exp1["expired"] == 1
    assert exp2["expired"] == 0
    assert len(coa_adapter.requests) >= 1

    auth_expired = evaluate_access_request(
        sf,
        nas_ip=isp_a["nas_ip"],
        nas_secret=isp_a["nas_secret"],
        username=isp_a["username"],
        presented_password=provisioned_password,
    )
    assert auth_expired.accepted is False

    with tenant_scoped_transaction(sf, isp_a["ctx"]) as session:
        expired_sub = session.scalar(select(Subscription).where(Subscription.id == sub_a_id))
        assert expired_sub is not None and expired_sub.status == "EXPIRED"
        active_pw_after = session.scalar(
            select(RadCheck).where(
                RadCheck.username == isp_a["username"],
                RadCheck.attribute == "Cleartext-Password",
            )
        )
        reject_row = session.scalar(
            select(RadCheck).where(
                RadCheck.username == isp_a["username"],
                RadCheck.attribute == "Auth-Type",
                RadCheck.value == "Reject",
            )
        )
        assert active_pw_after is None or reject_row is not None

    # =========================================================================
    # SCENARIO E: Operational recovery, reconciliation & alerting (ZERO financial mutation)
    # =========================================================================
    create_tenant_alert_channel(
        sf,
        settings=settings,
        tenant_ctx=isp_a["ctx"],
        name="Staging NOC Inbox",
        channel_type="IN_APP",
        min_severity="LOW",
    )
    # Capture financial baseline (counts AND immutable row snapshots) before operational recovery
    with tenant_scoped_transaction(sf, isp_a["ctx"]) as session:
        payments_before = [
            (p.id, p.settlement_status, p.amount)
            for p in session.scalars(select(Payment).order_by(Payment.id)).all()
        ]
        intents_before = [
            (pi.id, pi.status, pi.expected_amount)
            for pi in session.scalars(select(PaymentIntent).order_by(PaymentIntent.id)).all()
        ]
        alloc_count_before = session.scalar(select(func.count(PaymentAllocation.id)))
        refund_count_before = session.scalar(select(func.count(PaymentRefund.id)))
        # Seed a failed provisioning job to exercise incident detection + bounded recovery
        session.add(
            ProvisioningJob(
                tenant_id=isp_a["tenant_id"],
                subscription_id=sub_a_id,
                job_type="DISCONNECT_SESSION",
                idempotency_key=f"m195-rec-{suffix}",
                status="FAILED",
                attempts=1,
                max_attempts=3,
                last_error="synthetic_transient_timeout",
            )
        )

    rec_run = run_tenant_reconciliation(sf, tenant_ctx=isp_a["ctx"], settings=settings)
    assert rec_run.status == "COMPLETED"

    detect_tenant_incidents(sf, settings=settings, tenant_ctx=isp_a["ctx"])
    notif_res = deliver_tenant_notifications(sf, settings=settings, tenant_ctx=isp_a["ctx"])
    assert isinstance(notif_res, dict) and "sent" in notif_res

    recovery_report = run_tenant_recovery_sweep(
        sf,
        settings=settings,
        coa_adapter=coa_adapter,
        router_adapter=_StubRouterAdapter(),
        tenant_ctx=isp_a["ctx"],
        trigger_source="AUTO_SWEEP",
        max_operations=10,
    )
    assert recovery_report["tenant_id"] == isp_a["tenant_id"]

    # Financial invariants MUST remain 100% untouched (counts + immutable status/amount values)
    with tenant_scoped_transaction(sf, isp_a["ctx"]) as session:
        payments_after = [
            (p.id, p.settlement_status, p.amount)
            for p in session.scalars(select(Payment).order_by(Payment.id)).all()
        ]
        intents_after = [
            (pi.id, pi.status, pi.expected_amount)
            for pi in session.scalars(select(PaymentIntent).order_by(PaymentIntent.id)).all()
        ]
        assert payments_after == payments_before
        assert intents_after == intents_before
        assert session.scalar(select(func.count(PaymentAllocation.id))) == alloc_count_before
        assert session.scalar(select(func.count(PaymentRefund.id))) == refund_count_before

    # Acknowledge any open tenant incident via incident service (verify operational workflow)
    from app.modules.monitoring.models import OperationalIncident

    with tenant_scoped_transaction(sf, isp_a["ctx"]) as session:
        open_inc = session.scalar(
            select(OperationalIncident).where(OperationalIncident.status == "OPEN")
        )
    if open_inc is not None:
        acked = acknowledge_incident(
            sf,
            tenant_ctx=isp_a["ctx"],
            incident_id=open_inc.id,
            reason="Acknowledged in M19.5 staging rehearsal",
        )
        assert acked.status == "ACKNOWLEDGED"
