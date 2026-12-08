"""M19.7 Stage A0 — Credential-Independent M-Pesa Daraja Hardening & Readiness Suite.

Covers all 5 authorized Stage A0 work packages using deterministic httpx.MockTransport:
  1. OAuth token caching, expires_in refresh margin, multi-merchant/env cache isolation,
     HTTP 429/5xx/timeout/401 handling, EAT (Africa/Nairobi) timestamps, zero secret leaks.
  2. STK Push PayBill vs. BuyGoods (TILL) with configurable PartyB & backward compatibility.
  3. Callback edge-case parsing (parse_stk_callback).
  4. Daraja sandbox_validator.py fail-closed loading & Stage A report redaction.
  5. Production HTTPS callback safeguard (400 with zero outbound HTTP) and end-to-end
     Daraja -> STK Query -> Outbox -> Subscription -> RADIUS Access-Accept + dual-ISP isolation.

ZERO live Safaricom Daraja API calls.
"""

from __future__ import annotations

import base64
import json
import logging
import os
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.auth import get_login_throttler
from app.api.v1.payments import get_payment_adapter
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.integrations.payments.base import GatewayCredentialsConfig, StkPushRequest
from app.integrations.payments.mpesa.daraja import (
    DarajaApiError,
    DarajaMpesaAdapter,
    _credential_cache_key,
)
from app.integrations.payments.mpesa.sandbox_validator import (
    load_daraja_sandbox_credential_status,
    load_daraja_sandbox_credentials,
    run_stage_a,
)
from app.integrations.radius.coa import CoaDisconnectRequest, CoaDisconnectResult
from app.main import create_app
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import TenantMembership, User
from app.modules.identity.security import hash_password
from app.modules.identity.throttling import LoginThrottler
from app.modules.payments.models import Payment, PaymentAllocation
from app.modules.radius.models import RadCheck
from app.modules.radius.service import evaluate_access_request
from app.modules.subscriptions.models import Subscription
from app.modules.subscriptions.service import process_tenant_outbox_events

_NAIROBI_TZ = ZoneInfo("Africa/Nairobi")


class _RecordingCoaAdapter:
    def __init__(self) -> None:
        self.requests: list[CoaDisconnectRequest] = []

    def send_disconnect(self, request: CoaDisconnectRequest) -> CoaDisconnectResult:
        self.requests.append(request)
        return CoaDisconnectResult(outcome="ACKED", latency_ms=5)


def _cfg(
    *,
    env: str = "SANDBOX",
    key: str = "syn_daraja_key_a",
    secret: str = "syn_daraja_secret_a",
    shortcode: str = "174379",
    shortcode_type: str = "PAYBILL",
    party_b: str | None = None,
    callback_url: str = "https://api.wiflow.test/api/v1/payments/callbacks/mpesa/1/sec",
) -> GatewayCredentialsConfig:
    return GatewayCredentialsConfig(
        environment=env,  # type: ignore[arg-type]
        shortcode=shortcode,
        shortcode_type=shortcode_type,  # type: ignore[arg-type]
        consumer_key=key,
        consumer_secret=secret,
        passkey="syn_daraja_passkey_001",
        callback_url=callback_url,
        party_b=party_b,
        timeout_seconds=5.0,
    )


# ---------------------------------------------------------------------------
# 1. Adapter OAuth caching, expiry, multi-merchant isolation, 429 & redaction
# ---------------------------------------------------------------------------


def test_daraja_oauth_caching_expiry_isolation_and_error_classification(
    caplog: pytest.LogCaptureFixture,
) -> None:
    now_clock = [1000.0]
    oauth_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal oauth_calls
        if request.url.path.endswith("/oauth/v1/generate"):
            oauth_calls += 1
            return httpx.Response(
                200,
                json={"access_token": f"daraja-tok-{oauth_calls}", "expires_in": "3599"},
            )
        return httpx.Response(404)

    adapter = DarajaMpesaAdapter(
        http_transport=httpx.MockTransport(handler),
        clock=lambda: now_clock[0],
    )
    cfg_a = _cfg(key="merchant_a_ck", secret="merchant_a_cs")
    cfg_b = _cfg(key="merchant_b_ck", secret="merchant_b_cs")
    cfg_prod = _cfg(env="PRODUCTION", key="merchant_a_ck", secret="merchant_a_cs")

    assert (
        len(
            {
                _credential_cache_key(cfg_a),
                _credential_cache_key(cfg_b),
                _credential_cache_key(cfg_prod),
            }
        )
        == 3
    )

    with caplog.at_level(logging.DEBUG):
        t1 = adapter.get_access_token(cfg_a)
        now_clock[0] += 1000.0
        t2 = adapter.get_access_token(cfg_a)
        assert t1 == t2 == "daraja-tok-1"
        assert oauth_calls == 1

        # Independent merchant gets its own token without sharing merchant A's cache
        tb = adapter.get_access_token(cfg_b)
        assert tb == "daraja-tok-2"
        assert oauth_calls == 2

        # After expires_in (3599s) - 60s margin = 3539s -> refreshes automatically
        now_clock[0] += 2600.0
        t3 = adapter.get_access_token(cfg_a)
        assert t3 == "daraja-tok-3"
        assert oauth_calls == 3

    # FastAPI DI singleton must reuse the same DarajaMpesaAdapter across HTTP requests
    assert get_payment_adapter() is get_payment_adapter()

    # Zero secret leakage in logs
    assert "merchant_a_cs" not in caplog.text
    assert "merchant_b_cs" not in caplog.text
    assert "daraja-tok-" not in caplog.text

    # HTTP 429 -> transient; HTTP 401 -> non-transient; Timeout -> transient
    adapter_429 = DarajaMpesaAdapter(
        http_transport=httpx.MockTransport(lambda _r: httpx.Response(429, json={"error": "rate"}))
    )
    with pytest.raises(DarajaApiError) as exc_429:
        adapter_429.get_access_token(cfg_a)
    assert exc_429.value.transient is True and exc_429.value.status_code == 429

    adapter_401 = DarajaMpesaAdapter(
        http_transport=httpx.MockTransport(lambda _r: httpx.Response(401, json={"error": "bad"}))
    )
    with pytest.raises(DarajaApiError) as exc_401:
        adapter_401.get_access_token(cfg_a)
    assert exc_401.value.transient is False and exc_401.value.status_code == 401

    def _timeout(_r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    adapter_to = DarajaMpesaAdapter(http_transport=httpx.MockTransport(_timeout))
    with pytest.raises(DarajaApiError) as exc_to:
        adapter_to.get_access_token(cfg_a)
    assert exc_to.value.transient is True


# ---------------------------------------------------------------------------
# 2. STK Push PayBill vs. BuyGoods (PartyB), EAT Timestamp, and HTTP 429
# ---------------------------------------------------------------------------


def test_daraja_stk_push_paybill_buygoods_party_b_eat_timestamp_and_429() -> None:
    captured_payloads: list[dict[str, Any]] = []
    mode = {"status": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth/v1/generate"):
            return httpx.Response(200, json={"access_token": "tok-stk", "expires_in": "3599"})
        if request.url.path.endswith("/mpesa/stkpush/v1/processrequest"):
            captured_payloads.append(json.loads(request.content.decode("utf-8")))
            if mode["status"] == 429:
                return httpx.Response(429, json={"errorMessage": "Too Many Requests"})
            return httpx.Response(
                200,
                json={
                    "MerchantRequestID": "MR-1",
                    "CheckoutRequestID": "ws_CO_TEST_001",
                    "ResponseCode": "0",
                    "ResponseDescription": "Success",
                },
            )
        if request.url.path.endswith("/mpesa/stkpushquery/v1/query"):
            if mode["status"] == 429:
                return httpx.Response(429, json={"errorMessage": "Too Many Requests"})
            return httpx.Response(
                200,
                json={
                    "CheckoutRequestID": "ws_CO_TEST_001",
                    "MerchantRequestID": "MR-1",
                    "ResultCode": "0",
                    "ResultDesc": "Processed successfully",
                },
            )
        return httpx.Response(404)

    adapter = DarajaMpesaAdapter(http_transport=httpx.MockTransport(handler))
    req = StkPushRequest(
        amount=Decimal("250.00"),
        currency_code="KES",
        payer_phone_e164="+254712345678",
        account_reference="WIFLOW-123456789",
        transaction_desc="Daily Wi-Fi Package",
    )

    # A. PayBill -> CustomerPayBillOnline, PartyB == BusinessShortCode
    res_pb = adapter.initiate_stk_push(_cfg(shortcode="174379", shortcode_type="PAYBILL"), req)
    assert res_pb.accepted is True and res_pb.checkout_request_id == "ws_CO_TEST_001"
    pb_body = captured_payloads[-1]
    assert pb_body["TransactionType"] == "CustomerPayBillOnline"
    assert pb_body["BusinessShortCode"] == "174379"
    assert pb_body["PartyB"] == "174379"
    # Verify EAT (Africa/Nairobi) timestamp within +-10 seconds of local Nairobi time
    ts_dt = datetime.strptime(pb_body["Timestamp"], "%Y%m%d%H%M%S").replace(tzinfo=_NAIROBI_TZ)
    assert abs((datetime.now(_NAIROBI_TZ) - ts_dt).total_seconds()) < 10.0
    expected_pw = base64.b64encode(
        f"174379syn_daraja_passkey_001{pb_body['Timestamp']}".encode()
    ).decode("ascii")
    assert pb_body["Password"] == expected_pw

    # B. BuyGoods (TILL) with explicit distinct PartyB (Till Number != Head-Office Shortcode)
    res_till = adapter.initiate_stk_push(
        _cfg(shortcode="600111", shortcode_type="TILL", party_b="7654321"), req
    )
    assert res_till.accepted is True
    till_body = captured_payloads[-1]
    assert till_body["TransactionType"] == "CustomerBuyGoodsOnline"
    assert till_body["BusinessShortCode"] == "600111"
    assert till_body["PartyB"] == "7654321"

    # C. BuyGoods (TILL) without party_b -> backward-compatible fallback PartyB == shortcode
    res_till_compat = adapter.initiate_stk_push(
        _cfg(shortcode="600222", shortcode_type="TILL", party_b=None), req
    )
    assert res_till_compat.accepted is True
    assert captured_payloads[-1]["PartyB"] == "600222"

    # D. HTTP 429 -> ambiguous=True on STK Push and reachable=False on STK Query
    mode["status"] = 429
    res_429 = adapter.initiate_stk_push(_cfg(), req)
    assert res_429.accepted is False and res_429.ambiguous is True
    q_429 = adapter.query_transaction_status(_cfg(), "ws_CO_TEST_001")
    assert q_429.reachable is False and q_429.settled is False and q_429.failed is False

    # E. Live Daraja quirk: HTTP 500 with errorCode 500.001.1001 -> reachable=True, unsettled
    adapter_500_known = DarajaMpesaAdapter(
        http_transport=httpx.MockTransport(
            lambda r: (
                httpx.Response(200, json={"access_token": "tok-500", "expires_in": "3599"})
                if r.url.path.endswith("/oauth/v1/generate")
                else httpx.Response(
                    500,
                    json={
                        "requestId": "req-1",
                        "errorCode": "500.001.1001",
                        "errorMessage": "",
                    },
                )
            )
        )
    )
    q_known = adapter_500_known.query_transaction_status(_cfg(), "ws_CO_PENDING_001")
    assert q_known.reachable is True and q_known.settled is False and q_known.failed is False


# ---------------------------------------------------------------------------
# 3. Callback edge-case parsing
# ---------------------------------------------------------------------------


def test_daraja_parse_stk_callback_edge_cases() -> None:
    adapter = DarajaMpesaAdapter()

    bad_payloads: tuple[dict[str, Any], ...] = (
        {},
        {"Body": {}},
        {"Body": {"stkCallback": {"ResultCode": 0}}},
        {"Body": {"stkCallback": {"CheckoutRequestID": "ws_1"}}},
        {
            "Body": {
                "stkCallback": {
                    "CheckoutRequestID": "ws_1",
                    "ResultCode": 0,
                    "CallbackMetadata": {"Item": [{"Name": "Amount", "Value": "not-a-number"}]},
                }
            }
        },
    )
    for bad_payload in bad_payloads:
        with pytest.raises(ValueError):
            adapter.parse_stk_callback(bad_payload)

    # Cancelled callback (ResultCode=1032, no CallbackMetadata)
    cancelled = adapter.parse_stk_callback(
        {
            "Body": {
                "stkCallback": {
                    "MerchantRequestID": "MR-CANCEL",
                    "CheckoutRequestID": "ws_CANCEL_1",
                    "ResultCode": 1032,
                    "ResultDesc": "Request cancelled by user",
                }
            }
        }
    )
    assert cancelled.result_code == 1032
    assert cancelled.paid_amount is None
    assert cancelled.provider_transaction_ref is None

    # Valid callback metadata extraction
    ok = adapter.parse_stk_callback(
        {
            "Body": {
                "stkCallback": {
                    "MerchantRequestID": "MR-OK",
                    "CheckoutRequestID": "ws_OK_1",
                    "ResultCode": 0,
                    "ResultDesc": "Success",
                    "CallbackMetadata": {
                        "Item": [
                            {"Name": "Amount", "Value": 300},
                            {"Name": "MpesaReceiptNumber", "Value": "QWE1234567"},
                            {"Name": "PhoneNumber", "Value": 254712345678},
                        ]
                    },
                }
            }
        }
    )
    assert ok.paid_amount == Decimal("300.00")
    assert ok.provider_transaction_ref == "QWE1234567"
    assert ok.payer_phone_e164 == "+254712345678"


# ---------------------------------------------------------------------------
# 4. Daraja sandbox_validator.py fail-closed loading & redaction
# ---------------------------------------------------------------------------


def _clear_daraja_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "DARAJA_SANDBOX_CONSUMER_KEY",
        "DARAJA_SANDBOX_CONSUMER_SECRET",
        "DARAJA_SANDBOX_SHORTCODE",
        "DARAJA_SANDBOX_PASSKEY",
        "DARAJA_SANDBOX_SHORTCODE_TYPE",
        "DARAJA_SANDBOX_PARTY_B",
        "DARAJA_SANDBOX_CALLBACK_URL",
    ):
        monkeypatch.delenv(var, raising=False)


def test_daraja_sandbox_validator_loading_and_stage_a_redaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_daraja_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text("# empty\n", encoding="utf-8")

    # Unconfigured -> fails closed
    st_empty = load_daraja_sandbox_credential_status(env_file=env_file)
    assert st_empty.status == "UNCONFIGURED" and st_empty.config is None
    with pytest.raises(RuntimeError, match="DARAJA_SANDBOX_CONSUMER_KEY"):
        load_daraja_sandbox_credentials(env_file=env_file)

    # Incomplete -> INVALID, zero secret leakage
    secret_val = "daraja_secret_never_leak_555"
    env_file.write_text(
        f"DARAJA_SANDBOX_CONSUMER_KEY=key1\nDARAJA_SANDBOX_CONSUMER_SECRET={secret_val}\n",
        encoding="utf-8",
    )
    st_inc = load_daraja_sandbox_credential_status(env_file=env_file)
    assert st_inc.status == "INVALID" and secret_val not in (st_inc.error or "")

    # Placeholder -> INVALID
    env_file.write_text(
        "DARAJA_SANDBOX_CONSUMER_KEY=<your-key>\n"
        "DARAJA_SANDBOX_CONSUMER_SECRET=sec\n"
        "DARAJA_SANDBOX_SHORTCODE=174379\n"
        "DARAJA_SANDBOX_PASSKEY=pk\n",
        encoding="utf-8",
    )
    assert load_daraja_sandbox_credential_status(env_file=env_file).status == "INVALID"

    # Valid TILL with party_b -> CONFIGURED, repr hides secrets
    env_file.write_text(
        "DARAJA_SANDBOX_CONSUMER_KEY=syn_ck_ok\n"
        f"DARAJA_SANDBOX_CONSUMER_SECRET={secret_val}\n"
        "DARAJA_SANDBOX_SHORTCODE=174379\n"
        "DARAJA_SANDBOX_PASSKEY=syn_pk_ok\n"
        "DARAJA_SANDBOX_SHORTCODE_TYPE=TILL\n"
        "DARAJA_SANDBOX_PARTY_B=7654321\n",
        encoding="utf-8",
    )
    st_ok = load_daraja_sandbox_credential_status(env_file=env_file)
    assert st_ok.is_configured is True and st_ok.config is not None
    assert st_ok.config.environment == "SANDBOX" and st_ok.config.party_b == "7654321"
    assert secret_val not in repr(st_ok) and "syn_pk_ok" not in repr(st_ok)

    # Refuses PRODUCTION config
    with pytest.raises(ValueError, match="SANDBOX"):
        run_stage_a(_cfg(env="PRODUCTION"))

    # Mocked Stage A passes & never leaks secrets/tokens
    tok_n = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal tok_n
        if request.url.path.endswith("/oauth/v1/generate"):
            auth_hdr = request.headers.get("Authorization", "")
            raw = base64.b64decode(auth_hdr.split(" ", 1)[1]).decode("utf-8")
            if not raw.endswith(f":{secret_val}"):
                return httpx.Response(401, json={"errorMessage": "Invalid credentials"})
            tok_n += 1
            return httpx.Response(
                200, json={"access_token": f"live-tok-{tok_n}", "expires_in": "3599"}
            )
        if request.url.path.endswith("/mpesa/stkpushquery/v1/query"):
            return httpx.Response(
                400, json={"errorCode": "500.001.1001", "errorMessage": "Does not exist"}
            )
        return httpx.Response(404)

    report = run_stage_a(
        st_ok.config,
        adapter=DarajaMpesaAdapter(http_transport=httpx.MockTransport(handler)),
    )
    blob = json.dumps(report)
    assert report["all_passed"] is True
    assert secret_val not in blob and "syn_pk_ok" not in blob and "live-tok-" not in blob


# ---------------------------------------------------------------------------
# 5. Production HTTPS safeguard + Daraja-to-RADIUS dual-ISP integration test
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def m197_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=4, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL not reachable for M19.7 Stage A0 tests: {exc}")
    yield engine
    engine.dispose()


def test_m19_7_a0_production_https_guard_and_daraja_to_radius_dual_isp(
    m197_engine: Engine,
) -> None:
    sf: sessionmaker[Session] = create_session_factory(m197_engine)
    enc_key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    base = get_settings()
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=base.database_url,
        redis_url=base.redis_url,
        app_secret_key="m197-a0-daraja-readiness-secret-32bytes!",
        credential_encryption_key=enc_key,
        credential_key_version=1,
        login_max_attempts_per_window=100,
    )

    outbound_stk_payloads: list[dict[str, Any]] = []
    status_by_checkout: dict[str, dict[str, Any]] = {}

    def daraja_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth/v1/generate"):
            return httpx.Response(200, json={"access_token": "tok-a0-daraja", "expires_in": "3599"})
        if request.url.path.endswith("/mpesa/stkpush/v1/processrequest"):
            body = json.loads(request.content.decode("utf-8"))
            outbound_stk_payloads.append(body)
            chk_id = f"ws_CO_M197_{uuid4().hex[:10]}"
            return httpx.Response(
                200,
                json={
                    "MerchantRequestID": f"MR_{uuid4().hex[:8]}",
                    "CheckoutRequestID": chk_id,
                    "ResponseCode": "0",
                    "ResponseDescription": "Success",
                },
            )
        if request.url.path.endswith("/mpesa/stkpushquery/v1/query"):
            body = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json=status_by_checkout[body["CheckoutRequestID"]])
        return httpx.Response(404)

    adapter = DarajaMpesaAdapter(http_transport=httpx.MockTransport(daraja_handler))
    coa_adapter = _RecordingCoaAdapter()
    app = create_app(settings=settings)
    app.dependency_overrides[get_db_session_factory] = lambda: sf
    app.dependency_overrides[get_payment_adapter] = lambda: adapter
    app.dependency_overrides[get_login_throttler] = lambda: LoginThrottler(settings)

    suffix = uuid4().hex[:8]
    password = "StagingPassword#2026"
    admin_email = f"m197-admin-{suffix}@example.com"
    with sf() as session, session.begin():
        admin = User(
            email=admin_email,
            full_name="M19.7 Admin",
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
    plan_code = f"m197-plan-{suffix}"
    assert (
        client.post(
            "/api/v1/platform/saas-plans",
            headers=admin_hdr,
            json={
                "code": plan_code,
                "name": f"M19.7 Plan {suffix}",
                "monthly_price": "2500.00",
                "currency_code": "KES",
                "max_routers": 50,
                "max_active_subscribers": 5000,
            },
        ).status_code
        == 201
    )

    def onboard_isp(
        label: str,
        nas_ip: str,
        rate_up: int,
        rate_down: int,
        shortcode_type: str,
        party_b: str | None,
    ) -> dict[str, Any]:
        owner_email = f"m197-owner-{label}-{suffix}@example.com"
        tid = UUID(
            client.post(
                "/api/v1/platform/tenants",
                headers=admin_hdr,
                json={
                    "name": f"Daraja ISP {label.upper()} {suffix}",
                    "slug": f"m197-{label}-{suffix}",
                    "owner_email": owner_email,
                    "owner_full_name": f"Owner {label.upper()}",
                    "owner_password": password,
                    "saas_plan_code": plan_code,
                },
            ).json()["tenant"]["id"]
        )
        login = client.post(
            "/api/v1/auth/token", json={"email": owner_email, "password": password}
        ).json()
        owner_id = UUID(login["user"]["id"])
        hdr = {"Authorization": f"Bearer {login['access_token']}"}
        with platform_admin_transaction(
            sf, VerifiedPlatformAdminContext(actor_user_id=admin_id, reason="m197_mem")
        ) as session:
            m = session.scalar(
                select(TenantMembership).where(
                    TenantMembership.tenant_id == tid, TenantMembership.user_id == owner_id
                )
            )
            assert m is not None
            mem_id = m.id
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
                "price": "300.00",
                "currency_code": "KES",
                "bandwidth_profile_id": bw_id,
                "validity_minutes": 1440,
            },
        ).json()["id"]
        phone_digits = f"{int(suffix[:5], 16) % 1000000:06d}"
        cust_id = client.post(
            "/api/v1/customers",
            headers=hdr,
            json={
                "full_name": f"Sub {label.upper()}",
                "primary_phone_e164": f"+254712{phone_digits}",
                "customer_type": "REGISTERED",
            },
        ).json()["id"]
        username = f"dj_{label}_{suffix}"
        client.post(
            f"/api/v1/customers/{cust_id}/network-accounts",
            headers=hdr,
            json={"account_type": "HOTSPOT", "username": username},
        )
        gw_payload: dict[str, Any] = {
            "provider_code": "MPESA_DARAJA",
            "environment": "SANDBOX",
            "shortcode": "174379",
            "shortcode_type": shortcode_type,
            "callback_base_url": f"https://api.{label}.wiflow.test",
            "consumer_key": f"ck-{label}-{suffix}",
            "consumer_secret": f"cs-{label}-{suffix}",
            "passkey": f"pk-{label}-{suffix}",
        }
        if party_b is not None:
            gw_payload["party_b"] = party_b
        gw_res = client.post("/api/v1/payments/gateways", headers=hdr, json=gw_payload)
        assert gw_res.status_code == 201, gw_res.text
        gw_body = gw_res.json()
        return {
            "tenant_id": tid,
            "hdr": hdr,
            "ctx": VerifiedTenantContext(tenant_id=tid, user_id=owner_id, membership_id=mem_id),
            "nas_ip": nas_ip,
            "nas_secret": nas_secret,
            "pkg_id": pkg_id,
            "cust_id": cust_id,
            "username": username,
            "gateway_id": gw_body["id"],
            "callback_secret": gw_body["callback_url"].rstrip("/").split("/")[-1],
        }

    o1 = 10 + (int(suffix[0:2], 16) % 230)
    o2 = 10 + (int(suffix[2:4], 16) % 230)
    o3 = 10 + (int(suffix[4:6], 16) % 230)
    o4 = 10 + (int(suffix[6:8], 16) % 230)
    isp_a = onboard_isp("a", f"10.230.{o1}.{o2}", 5000, 10000, "TILL", "7654321")
    isp_b = onboard_isp("b", f"10.231.{o3}.{o4}", 1000, 2000, "PAYBILL", None)

    # 5a. Production HTTPS guard: non-HTTPS production callback MUST fail 400 with 0 outbound HTTP
    stk_count_before = len(outbound_stk_payloads)
    bad_prod = client.post(
        "/api/v1/payments/gateways",
        headers=isp_a["hdr"],
        json={
            "provider_code": "MPESA_DARAJA",
            "environment": "PRODUCTION",
            "shortcode": "174379",
            "shortcode_type": "PAYBILL",
            "callback_base_url": "http://insecure.wiflow.test",
            "consumer_key": "prod-ck",
            "consumer_secret": "prod-cs",
            "passkey": "prod-pk",
        },
    )
    assert bad_prod.status_code == 400
    assert len(outbound_stk_payloads) == stk_count_before

    # 5b. Failed/cancelled STK Push -> 0 payments, 0 subscriptions, RADIUS Access-Reject
    fail_res = client.post(
        "/api/v1/payments/stk-push",
        headers={**isp_a["hdr"], "Idempotency-Key": f"dj-fail-{suffix}"},
        json={
            "gateway_account_id": isp_a["gateway_id"],
            "customer_id": isp_a["cust_id"],
            "internet_package_id": isp_a["pkg_id"],
            "expected_amount": "300.00",
            "currency_code": "KES",
            "payer_phone_e164": "+254712345678",
        },
    )
    assert fail_res.status_code == 201, fail_res.text
    # Verify BuyGoods Till PartyB was actually sent on the wire!
    assert outbound_stk_payloads[-1]["TransactionType"] == "CustomerBuyGoodsOnline"
    assert outbound_stk_payloads[-1]["PartyB"] == "7654321"
    fail_chk = fail_res.json()["provider_checkout_request_id"]
    status_by_checkout[fail_chk] = {
        "CheckoutRequestID": fail_chk,
        "ResultCode": "1032",
        "ResultDesc": "Cancelled by user",
    }
    cb_url_a = f"/api/v1/payments/callbacks/mpesa/{isp_a['gateway_id']}/{isp_a['callback_secret']}"
    assert (
        client.post(
            cb_url_a,
            json={
                "Body": {
                    "stkCallback": {
                        "CheckoutRequestID": fail_chk,
                        "ResultCode": 1032,
                        "ResultDesc": "Cancelled by user",
                    }
                }
            },
        ).status_code
        == 200
    )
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

    # 5c. Successful STK Push + duplicate callback -> STK Query -> Outbox -> RADIUS Access-Accept
    ok_res = client.post(
        "/api/v1/payments/stk-push",
        headers={**isp_a["hdr"], "Idempotency-Key": f"dj-ok-{suffix}"},
        json={
            "gateway_account_id": isp_a["gateway_id"],
            "customer_id": isp_a["cust_id"],
            "internet_package_id": isp_a["pkg_id"],
            "expected_amount": "300.00",
            "currency_code": "KES",
            "payer_phone_e164": "+254712345678",
        },
    )
    assert ok_res.status_code == 201, ok_res.text
    ok_chk = ok_res.json()["provider_checkout_request_id"]
    status_by_checkout[ok_chk] = {
        "CheckoutRequestID": ok_chk,
        "ResultCode": "0",
        "ResultDesc": "Processed successfully",
    }
    ok_cb = {
        "Body": {
            "stkCallback": {
                "CheckoutRequestID": ok_chk,
                "ResultCode": 0,
                "ResultDesc": "Success",
                "CallbackMetadata": {
                    "Item": [
                        {"Name": "Amount", "Value": 300},
                        {"Name": "MpesaReceiptNumber", "Value": f"DJR{suffix[:6].upper()}"},
                        {"Name": "PhoneNumber", "Value": 254712345678},
                    ]
                },
            }
        }
    }
    assert client.post(cb_url_a, json=ok_cb).status_code == 200
    assert client.post(cb_url_a, json=ok_cb).status_code == 200

    out1 = process_tenant_outbox_events(
        sf, settings=settings, coa_adapter=coa_adapter, tenant_id=isp_a["tenant_id"]
    )
    out2 = process_tenant_outbox_events(
        sf, settings=settings, coa_adapter=coa_adapter, tenant_id=isp_a["tenant_id"]
    )
    assert out1["processed"] >= 1 and out2["processed"] == 0

    with tenant_scoped_transaction(sf, isp_a["ctx"]) as session:
        assert session.scalar(select(func.count(Payment.id))) == 1
        assert session.scalar(select(func.count(PaymentAllocation.id))) == 1
        subs = list(session.scalars(select(Subscription)).all())
        assert len(subs) == 1 and subs[0].status == "ACTIVE"
        pw_row = session.scalar(
            select(RadCheck).where(
                RadCheck.username == isp_a["username"],
                RadCheck.attribute == "Cleartext-Password",
            )
        )
        assert pw_row is not None
        pw_a = pw_row.value

    auth_a = evaluate_access_request(
        sf,
        nas_ip=isp_a["nas_ip"],
        nas_secret=isp_a["nas_secret"],
        username=isp_a["username"],
        presented_password=pw_a,
    )
    assert auth_a.accepted is True
    assert auth_a.reply_attributes.get("Mikrotik-Rate-Limit") == "5000k/10000k"

    # 5d. Dual-ISP isolation: ISP B cannot see ISP A's payments/subscriptions or auth on B's NAS
    assert client.get("/api/v1/payments", headers=isp_b["hdr"]).json() == []
    assert client.get("/api/v1/subscriptions", headers=isp_b["hdr"]).json() == []
    assert (
        evaluate_access_request(
            sf,
            nas_ip=isp_b["nas_ip"],
            nas_secret=isp_b["nas_secret"],
            username=isp_a["username"],
            presented_password=pw_a,
        ).accepted
        is False
    )
