"""Milestone 11.7.4.4 tests: webhook DNS pinning, TLS SNI, SSRF, HMAC, bounded DNS & SMTP."""

import datetime as dt
import http.server
import smtplib
import socket
import ssl
import tempfile
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.modules.monitoring.alert_adapters import (
    WebhookDnsSaturatedError,
    WebhookDnsTimeoutError,
    WebhookSsrfBlockedError,
    deliver_email_notification,
    deliver_webhook_notification,
    resolve_and_validate_webhook_ips,
    sign_webhook_payload,
    verify_webhook_signature,
)
from app.modules.monitoring.alerting_service import (
    ClaimedNotification,
    create_tenant_alert_channel,
    deliver_tenant_notifications,
)
from app.modules.monitoring.incident_service import (
    SignalDraft,
    upsert_incident_from_signal_in_tx,
)
from app.modules.monitoring.models import IncidentNotification
from app.modules.tenants.models import Tenant


def _make_settings(**overrides: Any) -> Settings:
    base = get_settings()
    kwargs: dict[str, Any] = {
        "database_url": base.database_url,
        "redis_url": base.redis_url,
        "app_secret_key": "test-secret-key-at-least-32-bytes-long-012345",
        "credential_encryption_key": "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE=",
        "alert_webhook_dns_timeout_seconds": 1.0,
        "alert_webhook_connect_timeout_seconds": 2.0,
        "alert_webhook_read_timeout_seconds": 2.0,
        "alert_webhook_max_response_bytes": 512,
    }
    kwargs.update(overrides)
    return Settings(**kwargs)


def _sample_claimed(
    *,
    channel_type: str = "WEBHOOK",
    config_json: dict[str, Any] | None = None,
    secret_plaintext: str | None = "whsec_test_signing_key_12345",
    idempotency_key: str = "incident:1:event:1",
) -> ClaimedNotification:
    return ClaimedNotification(
        notification_id=uuid4(),
        scope="TENANT",
        tenant_id=uuid4(),
        owner_scope_key=uuid4(),
        incident_id=uuid4(),
        channel_id=uuid4(),
        channel_type=channel_type,
        channel_name="Test Channel",
        config_json=config_json or {},
        secret_plaintext=secret_plaintext,
        event_type="DETECTED",
        idempotency_key=idempotency_key,
        payload_json={
            "incident_id": str(uuid4()),
            "event_type": "DETECTED",
            "severity": "HIGH",
            "title": "Router offline",
            "summary": "Router failed 2 checks.",
        },
        attempts=1,
        max_attempts=3,
        delivery_epoch=1,
        lease_token=uuid4(),
    )


def _generate_self_signed_cert(hostname: str, tmp_dir: Path) -> tuple[Path, Path]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_dir / f"{hostname}.crt"
    key_path = tmp_dir / f"{hostname}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


def test_m11_7_4_4_ssrf_ip_validation_dns_rebinding_and_bounded_resolver() -> None:
    """Verify IPv4/IPv6/IPv4-mapped SSRF blocking, deterministic order, timeout & saturation."""
    # Disallowed IPv4, IPv6, CGNAT, and IPv4-mapped IPv6 addresses MUST be rejected.
    disallowed_cases = [
        "127.0.0.1",
        "10.0.0.5",
        "172.16.0.1",
        "192.168.1.10",
        "169.254.169.254",
        "100.64.0.1",
        "::1",
        "fc00::1",
        "fe80::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
    ]
    for bad_ip in disallowed_cases:
        fam = socket.AF_INET6 if ":" in bad_ip else socket.AF_INET
        entry = (fam, socket.SOCK_STREAM, 6, "", (bad_ip, 443))
        with pytest.raises(WebhookSsrfBlockedError):
            resolve_and_validate_webhook_ips(
                "evil.example.test",
                443,
                timeout_seconds=1.0,
                resolver_fn=lambda _h, _p, _e=entry, **_k: [_e],
            )

    # Mixed public + private DNS response (rebinding / split-horizon) MUST reject entire target.
    with pytest.raises(WebhookSsrfBlockedError):
        resolve_and_validate_webhook_ips(
            "rebind.example.test",
            443,
            timeout_seconds=1.0,
            resolver_fn=lambda _h, _p, **_k: [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
            ],
        )

    # Multi-address public response returns deterministic IPv4-first then IPv6, capped at 3.
    v6_addr = "2606:2800:220:1:248:1893:25c8:1946"
    ordered = resolve_and_validate_webhook_ips(
        "multi.example.test",
        443,
        timeout_seconds=1.0,
        resolver_fn=lambda _h, _p, **_k: [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (v6_addr, 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.35", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.36", 443)),
        ],
    )
    assert ordered == ["93.184.216.34", "93.184.216.35", "93.184.216.36"]

    # Bounded shared resolver: timeout raises WebhookDnsTimeoutError AND slot stays occupied until
    # blocked call returns, so a second concurrent call fails fast with WebhookDnsSaturatedError!
    release_event = threading.Event()
    local_sem = threading.BoundedSemaphore(1)
    local_exec = ThreadPoolExecutor(max_workers=1)

    def _hung_resolver(_h: str, _p: int, **_k: Any) -> list[Any]:
        release_event.wait(timeout=5.0)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    try:
        with pytest.raises(WebhookDnsTimeoutError):
            resolve_and_validate_webhook_ips(
                "slow.example.test",
                443,
                timeout_seconds=0.1,
                resolver_fn=_hung_resolver,
                semaphore=local_sem,
                executor=local_exec,
            )
        # Pool is still occupied by the hung OS call -> immediate fail-fast saturation error!
        with pytest.raises(WebhookDnsSaturatedError):
            resolve_and_validate_webhook_ips(
                "other.example.test",
                443,
                timeout_seconds=0.1,
                resolver_fn=_hung_resolver,
                semaphore=local_sem,
                executor=local_exec,
            )
    finally:
        release_event.set()
        local_exec.shutdown(wait=True)


def test_m11_7_4_4_real_tls_sni_host_pinning_hmac_redirects_and_response_cap() -> None:
    """Verify real HTTPS socket pinning to 127.0.0.1 with SNI/Host for hooks.wiflow.test."""
    recorded: list[dict[str, Any]] = []
    mode: dict[str, Any] = {"status": 200, "location": None, "body": b"ok"}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length)
            recorded.append(
                {
                    "host": self.headers.get("Host"),
                    "delivery_id": self.headers.get("X-WiFlow-Delivery-Id"),
                    "idempotency_key": self.headers.get("X-WiFlow-Idempotency-Key"),
                    "timestamp": self.headers.get("X-WiFlow-Timestamp"),
                    "signature": self.headers.get("X-WiFlow-Signature-256"),
                    "legacy_signature": self.headers.get("X-WiFlow-Signature"),
                    "body": raw_body,
                }
            )
            self.send_response(int(mode["status"]))
            if mode["location"]:
                self.send_header("Location", str(mode["location"]))
            self.send_header("Content-Length", str(len(mode["body"])))
            self.end_headers()
            self.wfile.write(mode["body"])

        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

    with tempfile.TemporaryDirectory() as tmp:
        cert_path, key_path = _generate_self_signed_cert("hooks.wiflow.test", Path(tmp))
        server_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_ssl.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))

        httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        port = httpd.server_address[1]
        httpd.socket = server_ssl.wrap_socket(httpd.socket, server_side=True)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        try:
            client_ssl = ssl.create_default_context(cafile=str(cert_path))
            settings = _make_settings(app_env="production")

            # DNS resolves fake unresolvable hostname 'hooks.wiflow.test' -> 127.0.0.1 ONCE.
            resolve_calls = 0

            def _pinned_resolver(h: str, p: int, **_k: Any) -> list[Any]:
                nonlocal resolve_calls
                resolve_calls += 1
                assert h == "hooks.wiflow.test"
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", p))]

            claimed = _sample_claimed(
                config_json={"url": f"https://hooks.wiflow.test:{port}/alerts"},
                secret_plaintext="whsec_prod_tls_secret_999",
                idempotency_key="incident:abc:event:def",
            )
            now_ts = int(time.time())
            outcome = deliver_webhook_notification(
                claimed,
                settings,
                ssl_context=client_ssl,
                allow_private_ips=True,
                resolver_fn=_pinned_resolver,
                now_unix=now_ts,
            )
            assert outcome.succeeded is True and outcome.http_status == 200
            assert resolve_calls == 1
            assert len(recorded) == 1
            req = recorded[0]
            assert req["host"] == f"hooks.wiflow.test:{port}"
            assert req["delivery_id"] == str(claimed.notification_id)
            assert req["idempotency_key"] == "incident:abc:event:def"
            assert req["timestamp"] == str(now_ts)
            assert req["legacy_signature"] is None
            assert (
                verify_webhook_signature(
                    secret="whsec_prod_tls_secret_999",
                    timestamp=now_ts,
                    raw_body=req["body"],
                    signature_header=req["signature"],
                    now=now_ts + 10,
                    tolerance_seconds=300,
                )
                is True
            )
            # Replay outside ±300s tolerance MUST fail verification.
            assert (
                verify_webhook_signature(
                    secret="whsec_prod_tls_secret_999",
                    timestamp=now_ts,
                    raw_body=req["body"],
                    signature_header=req["signature"],
                    now=now_ts + 301,
                    tolerance_seconds=300,
                )
                is False
            )
            # Tampered body or wrong secret MUST fail verification.
            assert (
                verify_webhook_signature(
                    secret="whsec_wrong",
                    timestamp=now_ts,
                    raw_body=req["body"],
                    signature_header=req["signature"],
                    now=now_ts,
                )
                is False
            )
            assert sign_webhook_payload("whsec_prod_tls_secret_999", now_ts, req["body"]) == (
                req["signature"]
            )

            # Hostname mismatch in TLS cert MUST fail (proving real TLS hostname verification!).
            bad_host_claimed = _sample_claimed(
                config_json={"url": f"https://wrong-host.wiflow.test:{port}/alerts"},
                secret_plaintext="whsec_prod_tls_secret_999",
            )
            bad_tls = deliver_webhook_notification(
                bad_host_claimed,
                settings,
                ssl_context=client_ssl,
                allow_private_ips=True,
                resolver_fn=lambda _h, p, **_k: [
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", p))
                ],
            )
            assert bad_tls.succeeded is False

            # 302 redirect MUST be rejected as permanent failure (follow_redirects=False).
            mode["status"] = 302
            mode["location"] = "https://169.254.169.254/latest/meta-data/"
            redir = deliver_webhook_notification(
                claimed,
                settings,
                ssl_context=client_ssl,
                allow_private_ips=True,
                resolver_fn=_pinned_resolver,
            )
            assert redir.succeeded is False
            assert redir.permanent_failure is True
            assert redir.http_status == 302

            # Permanent 400 -> permanent failure; transient 503 -> retryable failure.
            mode["status"] = 400
            mode["location"] = None
            mode["body"] = b"bad request"
            resp_400 = deliver_webhook_notification(
                claimed,
                settings,
                ssl_context=client_ssl,
                allow_private_ips=True,
                resolver_fn=_pinned_resolver,
            )
            assert resp_400.succeeded is False
            assert resp_400.permanent_failure is True
            assert resp_400.http_status == 400

            mode["status"] = 503
            mode["body"] = b"unavailable"
            resp_503 = deliver_webhook_notification(
                claimed,
                settings,
                ssl_context=client_ssl,
                allow_private_ips=True,
                resolver_fn=_pinned_resolver,
            )
            assert resp_503.succeeded is False
            assert resp_503.permanent_failure is False
            assert resp_503.http_status == 503

            # Oversized response body still succeeds without unbounded buffering.
            mode["status"] = 200
            mode["location"] = None
            mode["body"] = b"X" * 65536
            big = deliver_webhook_notification(
                claimed,
                settings,
                ssl_context=client_ssl,
                allow_private_ips=True,
                resolver_fn=_pinned_resolver,
            )
            assert big.succeeded is True and big.http_status == 200

            # Unsigned production webhook MUST fail permanently without making any network call.
            unsigned_claimed = _sample_claimed(
                config_json={"url": f"https://hooks.wiflow.test:{port}/alerts"},
                secret_plaintext=None,
            )
            unsigned_res = deliver_webhook_notification(
                unsigned_claimed,
                settings,
                ssl_context=client_ssl,
                allow_private_ips=True,
                resolver_fn=_pinned_resolver,
            )
            assert unsigned_res.succeeded is False and unsigned_res.permanent_failure is True
        finally:
            httpd.shutdown()
            httpd.server_close()


def test_m11_7_4_4_smtp_transient_vs_permanent_classification() -> None:
    """Verify SMTP success, 535 auth / 550 permanent -> DEAD_LETTER, 421/450 -> RETRY."""
    claimed = _sample_claimed(
        channel_type="EMAIL",
        config_json={"recipients": ["noc@isp.test"]},
        secret_plaintext=None,
    )

    # Unconfigured SMTP host -> permanent failure.
    unconf = deliver_email_notification(claimed, _make_settings(alert_smtp_host=""))
    assert unconf.succeeded is False and unconf.permanent_failure is True

    class _FakeSmtp:
        def __init__(
            self,
            exc: Exception | None = None,
            refused: dict[str, tuple[int, bytes]] | None = None,
        ) -> None:
            self._exc = exc
            self._refused = refused or {}
            self.sent: list[Any] = []
            self.started_tls = False
            self.logged_in = False

        def __enter__(self) -> "_FakeSmtp":
            if isinstance(self._exc, smtplib.SMTPConnectError | TimeoutError):
                raise self._exc
            return self

        def __exit__(self, *_args: Any) -> None:
            return

        def starttls(self, context: Any = None) -> None:
            _ = context
            self.started_tls = True

        def login(self, _u: str, _p: str) -> None:
            if isinstance(self._exc, smtplib.SMTPAuthenticationError):
                raise self._exc
            self.logged_in = True

        def send_message(self, msg: Any, **_kwargs: Any) -> dict[str, tuple[int, bytes]]:
            if self._exc is not None:
                raise self._exc
            self.sent.append(msg)
            return self._refused

    smtp_settings = _make_settings(
        alert_smtp_host="smtp.example.test",
        alert_smtp_username="alerts",
        alert_smtp_password="secret",
        alert_smtp_use_tls=True,
    )

    # Success
    ok_client = _FakeSmtp()
    ok = deliver_email_notification(claimed, smtp_settings, smtp_factory=lambda _s: ok_client)
    assert ok.succeeded is True
    assert ok_client.started_tls is True and ok_client.logged_in is True
    assert len(ok_client.sent) == 1
    assert ok_client.sent[0]["X-WiFlow-Idempotency-Key"] == claimed.idempotency_key

    # 535 auth failure -> permanent
    auth_fail = deliver_email_notification(
        claimed,
        smtp_settings,
        smtp_factory=lambda _s: _FakeSmtp(smtplib.SMTPAuthenticationError(535, b"Invalid login")),
    )
    assert auth_fail.succeeded is False and auth_fail.permanent_failure is True

    # 550 mailbox unavailable -> permanent
    perm_550 = deliver_email_notification(
        claimed,
        smtp_settings,
        smtp_factory=lambda _s: _FakeSmtp(
            smtplib.SMTPRecipientsRefused({"noc@isp.test": (550, b"User unknown")})
        ),
    )
    assert perm_550.succeeded is False and perm_550.permanent_failure is True

    # 450 greylisted -> transient
    trans_450 = deliver_email_notification(
        claimed,
        smtp_settings,
        smtp_factory=lambda _s: _FakeSmtp(
            smtplib.SMTPRecipientsRefused({"noc@isp.test": (450, b"Try again later")})
        ),
    )
    assert trans_450.succeeded is False and trans_450.permanent_failure is False

    # 421 service temporarily unavailable -> transient
    trans_421 = deliver_email_notification(
        claimed,
        smtp_settings,
        smtp_factory=lambda _s: _FakeSmtp(smtplib.SMTPResponseException(421, b"Busy")),
    )
    assert trans_421.succeeded is False and trans_421.permanent_failure is False

    # Mixed recipient results (partial refusal dict from send_message) MUST NEVER report SENT:
    # - partial 550 refusal -> permanent failure
    # - partial 450 refusal (or mixed 550+450) -> transient failure
    multi_claimed = _sample_claimed(
        channel_type="EMAIL",
        config_json={"recipients": ["ok@isp.test", "bad@isp.test"]},
        secret_plaintext=None,
    )
    partial_550 = deliver_email_notification(
        multi_claimed,
        smtp_settings,
        smtp_factory=lambda _s: _FakeSmtp(refused={"bad@isp.test": (550, b"No such user")}),
    )
    assert partial_550.succeeded is False and partial_550.permanent_failure is True

    partial_mixed = deliver_email_notification(
        multi_claimed,
        smtp_settings,
        smtp_factory=lambda _s: _FakeSmtp(
            refused={"bad@isp.test": (550, b"No such user"), "temp@isp.test": (450, b"Try later")}
        ),
    )
    assert partial_mixed.succeeded is False and partial_mixed.permanent_failure is False

    # Connection and timeout failures -> transient
    conn_err = deliver_email_notification(
        claimed,
        smtp_settings,
        smtp_factory=lambda _s: _FakeSmtp(smtplib.SMTPConnectError(421, b"Connect refused")),
    )
    assert conn_err.succeeded is False and conn_err.permanent_failure is False

    timeout_err = deliver_email_notification(
        claimed,
        smtp_settings,
        smtp_factory=lambda _s: _FakeSmtp(TimeoutError("SMTP timed out")),
    )
    assert timeout_err.succeeded is False and timeout_err.permanent_failure is False


@pytest.fixture(scope="module")
def m11_7_4_4_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=6, max_overflow=6)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.7.4.4 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_7_4_4_session_factory(m11_7_4_4_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_7_4_4_engine)


def test_m11_7_4_4_e2e_worker_retry_preserves_stable_webhook_idempotency_key(
    m11_7_4_4_session_factory: sessionmaker[Session],
) -> None:
    """Verify end-to-end PG delivery worker sends identical X-WiFlow-Idempotency-Key on retry."""
    seen_keys: list[str] = []
    attempt_counter = {"n": 0}

    class _RetryHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            seen_keys.append(str(self.headers.get("X-WiFlow-Idempotency-Key")))
            attempt_counter["n"] += 1
            code = 503 if attempt_counter["n"] == 1 else 200
            self.send_response(code)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

    httpd = http.server.HTTPServer(("127.0.0.1", 0), _RetryHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()

    try:
        settings = _make_settings(
            app_env="development",
            alert_webhook_allow_http_in_dev=True,
            alert_delivery_retry_base_seconds=1,
        )
        suffix = uuid4().hex[:8]
        with m11_7_4_4_session_factory() as session, session.begin():
            session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
            tenant = Tenant(name=f"m11744-{suffix}", slug=f"m11744-{suffix}", status="ACTIVE")
            session.add(tenant)
            session.flush()
            tid = tenant.id

        ctx = VerifiedTenantContext(tenant_id=tid, user_id=UUID(int=0), membership_id=UUID(int=0))
        create_tenant_alert_channel(
            m11_7_4_4_session_factory,
            settings=settings,
            tenant_ctx=ctx,
            name="E2E Hook",
            channel_type="WEBHOOK",
            min_severity="MEDIUM",
            config_json={"url": f"http://hooks.dev.local:{port}/hook"},
            secret_plaintext="whsec_e2e_secret",
        )
        with tenant_scoped_transaction(m11_7_4_4_session_factory, ctx) as session:
            inc, _ = upsert_incident_from_signal_in_tx(
                session,
                draft=SignalDraft(
                    scope="TENANT",
                    tenant_id=tid,
                    dedup_key=f"e2e-wh-{suffix}",
                    source_subsystem="QUEUE",
                    category="outbox_processing_delayed",
                    resource_type="outbox_event",
                    resource_id="e2e-1",
                    severity="MEDIUM",
                    title="E2E webhook alert",
                    summary="Retry idempotency check.",
                    evidence_json={},
                ),
                settings=settings,
            )
            inc_id = inc.id

        def _local_pinned_dispatch(c: ClaimedNotification, s: Settings) -> Any:
            return deliver_webhook_notification(
                c,
                s,
                allow_private_ips=True,
                resolver_fn=lambda _h, p, **_k: [
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", p))
                ],
            )

        r1 = deliver_tenant_notifications(
            m11_7_4_4_session_factory,
            settings=settings,
            tenant_ctx=ctx,
            dispatcher=_local_pinned_dispatch,
        )
        assert r1["retry_scheduled"] == 1

        with tenant_scoped_transaction(m11_7_4_4_session_factory, ctx) as session:
            n = session.scalar(
                select(IncidentNotification).where(IncidentNotification.incident_id == inc_id)
            )
            assert n is not None and n.status == "RETRY_SCHEDULED"
            n.next_attempt_at = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=2)
            session.flush()

        r2 = deliver_tenant_notifications(
            m11_7_4_4_session_factory,
            settings=settings,
            tenant_ctx=ctx,
            dispatcher=_local_pinned_dispatch,
        )
        assert r2["sent"] == 1
        assert len(seen_keys) == 2
        assert seen_keys[0] == seen_keys[1]  # Stable idempotency key across retries!
    finally:
        httpd.shutdown()
        httpd.server_close()
