"""Milestone 11.7.4.4: Hardened webhook transport (DNS pinning + HMAC) and SMTP email adapter.

Strict security & delivery invariants:
- External delivery is AT-LEAST-ONCE (never claim exactly-once):
  - Webhooks carry stable `X-WiFlow-Delivery-Id` (notification ID) and `X-WiFlow-Idempotency-Key`
    unchanged across retries so receivers can deduplicate at-least-once deliveries.
  - SMTP email delivery explicitly documents at-least-once limitations (SMTP acceptance cannot
    be reversed if TX2 finalization or lease ownership fails afterward).
- Bounded shared DNS resolver: fixed 4-worker pool with `BoundedSemaphore(4)` admission control
  whose slot is released only when `getaddrinfo()` actually finishes, capping blocked OS DNS
  calls process-wide and failing fast with a transient error when saturated.
- Socket-level IP pinning: `PinnedSyncBackend` connects strictly to pre-validated IPv4/IPv6
  addresses (never re-resolving DNS or falling back to hostname), while `httpcore.ConnectionPool`
  preserves the original hostname for HTTP `Host`, TLS SNI, and certificate verification.
- `trust_env=False`, `proxy=None`, `follow_redirects=False`, mandatory HMAC-SHA256 in production,
  and byte-bounded response body reading.
"""

import hashlib
import hmac
import ipaddress
import json
import smtplib
import socket
import ssl
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from email.message import EmailMessage
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlparse

import httpcore
import httpx

if TYPE_CHECKING:
    from app.core.config import Settings
    from app.modules.monitoring.alerting_service import ClaimedNotification, DeliveryOutcome

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_MAX_CONNECT_IPS = 3

# Module-level bounded shared DNS resolver (strictly caps blocked OS getaddrinfo calls).
_DNS_RESOLVER_MAX_WORKERS = 4
_DNS_RESOLVER_SEMAPHORE = threading.BoundedSemaphore(_DNS_RESOLVER_MAX_WORKERS)
_DNS_RESOLVER_EXECUTOR = ThreadPoolExecutor(
    max_workers=_DNS_RESOLVER_MAX_WORKERS,
    thread_name_prefix="wiflow-dns",
)


class WebhookDeliveryError(RuntimeError):
    """Base error for webhook validation, DNS resolution, and transport."""


class WebhookSsrfBlockedError(WebhookDeliveryError):
    """Permanent SSRF/policy rejection (disallowed IP, scheme, credentials, or redirect)."""


class WebhookDnsTimeoutError(WebhookDeliveryError):
    """Transient DNS resolution timeout."""


class WebhookDnsSaturatedError(WebhookDeliveryError):
    """Transient DNS resolver pool saturation (all worker slots occupied)."""


class WebhookDnsResolutionError(WebhookDeliveryError):
    """Transient DNS lookup failure."""


def is_disallowed_ip_address(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    """Return True if an IPv4, IPv6, or IPv4-mapped IPv6 address is non-public/disallowed."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return is_disallowed_ip_address(ip_obj.ipv4_mapped)
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return True
    return isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_NET


def resolve_and_validate_webhook_ips(
    hostname: str,
    port: int,
    *,
    timeout_seconds: float,
    allow_private_ips: bool = False,
    resolver_fn: Callable[..., list[Any]] = socket.getaddrinfo,
    semaphore: threading.BoundedSemaphore | None = None,
    executor: ThreadPoolExecutor | None = None,
) -> list[str]:
    """Resolve hostname once through a bounded shared pool and validate EVERY returned IP.

    Returns up to 3 unique validated IPs ordered deterministically (IPv4 first, then IPv6).
    Raises `WebhookSsrfBlockedError` (permanent) if ANY resolved IP is disallowed, or
    `WebhookDnsTimeoutError` / `WebhookDnsSaturatedError` / `WebhookDnsResolutionError`
    (transient) on resolver issues.
    """
    clean_host = hostname.strip()
    if not clean_host:
        raise WebhookSsrfBlockedError("Webhook hostname cannot be empty.")

    # Literal IP address: validate directly without invoking DNS.
    try:
        literal = ipaddress.ip_address(clean_host)
    except ValueError:
        literal = None
    if literal is not None:
        if not allow_private_ips and is_disallowed_ip_address(literal):
            raise WebhookSsrfBlockedError("Webhook target IP address is disallowed by SSRF policy.")
        return [str(literal)]

    eff_sem = semaphore if semaphore is not None else _DNS_RESOLVER_SEMAPHORE
    eff_exec = executor if executor is not None else _DNS_RESOLVER_EXECUTOR

    if not eff_sem.acquire(blocking=False):
        raise WebhookDnsSaturatedError("DNS resolver pool saturated; retry scheduled.")

    def _run_resolve() -> list[Any]:
        try:
            return resolver_fn(clean_host, port, type=socket.SOCK_STREAM)
        finally:
            # Release slot ONLY when OS getaddrinfo actually returns.
            eff_sem.release()

    try:
        future = eff_exec.submit(_run_resolve)
    except Exception:
        eff_sem.release()
        raise

    try:
        addrinfos = future.result(timeout=max(0.05, timeout_seconds))
    except FuturesTimeoutError as exc:
        raise WebhookDnsTimeoutError("Webhook DNS resolution timed out.") from exc
    except OSError as exc:
        raise WebhookDnsResolutionError(f"Webhook DNS resolution failed: {exc}") from exc

    v4_ips: list[str] = []
    v6_ips: list[str] = []
    seen: set[str] = set()
    for info in addrinfos:
        sockaddr = info[4]
        raw_ip = str(sockaddr[0])
        # Strip IPv6 scope IDs if present (e.g. fe80::1%eth0)
        if "%" in raw_ip:
            raw_ip = raw_ip.split("%", 1)[0]
        try:
            ip_obj = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise WebhookSsrfBlockedError("Webhook DNS returned invalid IP address.") from exc
        if not allow_private_ips and is_disallowed_ip_address(ip_obj):
            raise WebhookSsrfBlockedError(
                "Webhook DNS resolved to a private, loopback, or reserved IP address."
            )
        canon = str(ip_obj)
        if canon in seen:
            continue
        seen.add(canon)
        if isinstance(ip_obj, ipaddress.IPv4Address):
            v4_ips.append(canon)
        else:
            v6_ips.append(canon)

    ordered = (v4_ips + v6_ips)[:_MAX_CONNECT_IPS]
    if not ordered:
        raise WebhookDnsResolutionError("Webhook DNS returned no usable IP addresses.")
    return ordered


class PinnedSyncBackend(httpcore.SyncBackend):
    """httpcore NetworkBackend that connects strictly to pre-validated pinned IPs.

    Never performs a fresh DNS lookup and never falls back to the unvalidated hostname.
    """

    def __init__(self, pinned_ips: Iterable[str]) -> None:
        super().__init__()
        ips = tuple(pinned_ips)
        if not ips:
            raise ValueError("PinnedSyncBackend requires at least one validated IP.")
        self._pinned_ips = ips
        self.last_connected_ip: str | None = None

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        _ = host  # Intentionally never used for TCP resolution; preserved by httpcore for TLS SNI.
        last_exc: Exception | None = None
        for ip in self._pinned_ips:
            try:
                stream = super().connect_tcp(
                    host=ip,
                    port=port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
                self.last_connected_ip = ip
                return stream
            except Exception as exc:
                last_exc = exc
        assert last_exc is not None
        raise last_exc


class PinnedHttpTransport(httpx.BaseTransport):
    """httpx transport backed by httpcore.ConnectionPool with PinnedSyncBackend & proxy=None."""

    def __init__(
        self,
        *,
        pinned_ips: Iterable[str],
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self.backend = PinnedSyncBackend(pinned_ips)
        eff_ssl = ssl_context if ssl_context is not None else ssl.create_default_context()
        self._pool = httpcore.ConnectionPool(
            ssl_context=eff_ssl,
            proxy=None,
            max_connections=2,
            max_keepalive_connections=0,
            http1=True,
            http2=False,
            network_backend=self.backend,
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        req_url = request.url
        core_req = httpcore.Request(
            method=request.method.encode("ascii"),
            url=httpcore.URL(
                scheme=req_url.raw_scheme,
                host=req_url.raw_host,
                port=req_url.port,
                target=req_url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        core_resp = self._pool.handle_request(core_req)

        class _SyncByteStream(httpx.SyncByteStream):
            def __iter__(self) -> Any:
                yield from core_resp.iter_stream()

            def close(self) -> None:
                core_resp.close()

        return httpx.Response(
            status_code=core_resp.status,
            headers=core_resp.headers,
            stream=_SyncByteStream(),
            extensions=core_resp.extensions,
        )

    def close(self) -> None:
        self._pool.close()


# ---------------------------------------------------------------------------
# Webhook HMAC-SHA256 Signing & Replay Verification
# ---------------------------------------------------------------------------
def sign_webhook_payload(secret: str, timestamp: int, raw_body: bytes) -> str:
    """Compute `sha256=<hex>` over `f'{timestamp}.'.encode('utf-8') + raw_body`."""
    signed_bytes = f"{timestamp}.".encode() + raw_body
    digest = hmac.new(secret.encode("utf-8"), signed_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(
    *,
    secret: str,
    timestamp: int,
    raw_body: bytes,
    signature_header: str,
    now: int | None = None,
    tolerance_seconds: int = 300,
) -> bool:
    """Verify webhook HMAC-SHA256 signature within a ±tolerance_seconds replay window."""
    if not secret or not signature_header:
        return False
    cur_ts = int(time.time()) if now is None else now
    if abs(cur_ts - timestamp) > max(0, tolerance_seconds):
        return False
    expected = sign_webhook_payload(secret, timestamp, raw_body)
    return hmac.compare_digest(expected, signature_header.strip())


def deliver_webhook_notification(
    claimed: "ClaimedNotification",
    settings: "Settings",
    *,
    ssl_context: ssl.SSLContext | None = None,
    allow_private_ips: bool = False,
    resolver_fn: Callable[..., list[Any]] = socket.getaddrinfo,
    now_unix: int | None = None,
) -> "DeliveryOutcome":
    """Deliver one claimed WEBHOOK notification using DNS pinning, TLS SNI, and HMAC signing.

    External delivery is AT-LEAST-ONCE. Sends stable `X-WiFlow-Delivery-Id` and
    `X-WiFlow-Idempotency-Key` unchanged across retries so receivers can deduplicate.
    """
    from app.modules.monitoring.alerting_service import DeliveryOutcome

    raw_url = claimed.config_json.get("url")
    if not isinstance(raw_url, str) or not raw_url.strip():
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=True,
            error="Webhook channel URL is missing.",
        )

    parsed = urlparse(raw_url.strip())
    scheme = parsed.scheme.lower()
    if scheme == "https":
        default_port = 443
    elif scheme == "http":
        if settings.is_production or not settings.alert_webhook_allow_http_in_dev:
            return DeliveryOutcome(
                succeeded=False,
                permanent_failure=True,
                error="Webhook URL must use https://.",
            )
        default_port = 80
    else:
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=True,
            error="Webhook URL scheme is not allowed.",
        )

    if parsed.username is not None or parsed.password is not None:
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=True,
            error="Webhook URL must not contain embedded credentials.",
        )

    hostname = (parsed.hostname or "").strip()
    if not hostname:
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=True,
            error="Webhook URL hostname is missing.",
        )
    port = parsed.port or default_port

    if not claimed.secret_plaintext and (
        settings.is_production or not settings.alert_webhook_allow_unsigned_in_dev
    ):
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=True,
            error="Production webhook channel requires a configured HMAC secret.",
        )

    try:
        pinned_ips = resolve_and_validate_webhook_ips(
            hostname,
            port,
            timeout_seconds=settings.alert_webhook_dns_timeout_seconds,
            allow_private_ips=allow_private_ips,
            resolver_fn=resolver_fn,
        )
    except WebhookSsrfBlockedError as exc:
        return DeliveryOutcome(succeeded=False, permanent_failure=True, error=str(exc))
    except WebhookDeliveryError as exc:
        return DeliveryOutcome(succeeded=False, permanent_failure=False, error=str(exc))

    body_bytes = json.dumps(
        claimed.payload_json, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    ts = int(time.time()) if now_unix is None else now_unix
    headers: dict[str, str] = {
        "Content-Type": "application/json; charset=utf-8",
        "X-WiFlow-Delivery-Id": str(claimed.notification_id),
        "X-WiFlow-Idempotency-Key": claimed.idempotency_key,
        "X-WiFlow-Timestamp": str(ts),
    }
    if claimed.secret_plaintext:
        headers["X-WiFlow-Signature-256"] = sign_webhook_payload(
            claimed.secret_plaintext, ts, body_bytes
        )

    timeout = httpx.Timeout(
        connect=settings.alert_webhook_connect_timeout_seconds,
        read=settings.alert_webhook_read_timeout_seconds,
        write=settings.alert_webhook_read_timeout_seconds,
        pool=settings.alert_webhook_connect_timeout_seconds,
    )
    max_resp_bytes = max(256, settings.alert_webhook_max_response_bytes)
    transport = PinnedHttpTransport(pinned_ips=pinned_ips, ssl_context=ssl_context)

    try:
        with (
            httpx.Client(
                transport=transport,
                trust_env=False,
                follow_redirects=False,
                timeout=timeout,
            ) as client,
            client.stream(
                "POST", raw_url.strip(), content=body_bytes, headers=headers
            ) as resp,
        ):
            status_code = resp.status_code
            # Read response stream with strict byte cap to bound memory usage.
            collected = bytearray()
            for chunk in resp.iter_bytes():
                remaining = max_resp_bytes - len(collected)
                if remaining <= 0:
                    break
                collected.extend(chunk[:remaining])
    except (httpx.TimeoutException, httpcore.TimeoutException):
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=False,
            error="Webhook request timed out.",
        )
    except (
        httpx.ConnectError,
        httpx.NetworkError,
        httpx.ProtocolError,
        httpcore.ConnectError,
        httpcore.NetworkError,
        httpcore.ProtocolError,
        OSError,
    ) as exc:
        if isinstance(exc.__cause__, ssl.SSLCertVerificationError):
            return DeliveryOutcome(
                succeeded=False,
                permanent_failure=True,
                error="Webhook TLS certificate verification failed.",
            )
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=False,
            error=f"Webhook transport error: {type(exc).__name__}",
        )

    if 200 <= status_code < 300:
        return DeliveryOutcome(succeeded=True, http_status=status_code)
    if 300 <= status_code < 400:
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=True,
            http_status=status_code,
            error=f"Webhook redirect ({status_code}) rejected.",
        )
    if status_code in (408, 429) or status_code >= 500:
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=False,
            http_status=status_code,
            error=f"Webhook transient HTTP {status_code}.",
        )
    return DeliveryOutcome(
        succeeded=False,
        permanent_failure=True,
        http_status=status_code,
        error=f"Webhook permanent HTTP {status_code}.",
    )


# ---------------------------------------------------------------------------
# SMTP Email Adapter (At-Least-Once Delivery Semantics)
# ---------------------------------------------------------------------------
def _default_smtp_factory(settings: "Settings") -> smtplib.SMTP:
    timeout = max(1.0, settings.alert_smtp_timeout_seconds)
    if settings.alert_smtp_use_ssl:
        return smtplib.SMTP_SSL(
            host=settings.alert_smtp_host,
            port=settings.alert_smtp_port,
            timeout=timeout,
            context=ssl.create_default_context(),
        )
    return smtplib.SMTP(
        host=settings.alert_smtp_host,
        port=settings.alert_smtp_port,
        timeout=timeout,
    )


def deliver_email_notification(
    claimed: "ClaimedNotification",
    settings: "Settings",
    *,
    smtp_factory: Callable[["Settings"], Any] | None = None,
) -> "DeliveryOutcome":
    """Deliver one claimed EMAIL notification via SMTP (at-least-once delivery semantics).

    NOTE: External email delivery is AT-LEAST-ONCE. Once the SMTP server accepts the message,
    a subsequent TX2 database or lease failure may cause a retry to send a duplicate email.
    """
    from app.modules.monitoring.alerting_service import DeliveryOutcome

    smtp_host = settings.alert_smtp_host.strip()
    if not smtp_host:
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=True,
            error="SMTP host is not configured.",
        )

    recipients = claimed.config_json.get("recipients")
    if not isinstance(recipients, list) or not recipients:
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=True,
            error="Email channel has no configured recipients.",
        )
    clean_recipients = [str(r).strip() for r in recipients if str(r).strip()]
    if not clean_recipients:
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=True,
            error="Email channel has no valid recipients.",
        )

    title = str(claimed.payload_json.get("title", "WiFiFlow Operational Alert"))
    severity = str(claimed.payload_json.get("severity", "MEDIUM"))
    summary = str(claimed.payload_json.get("summary", ""))
    event_type = str(claimed.payload_json.get("event_type", claimed.event_type))

    msg = EmailMessage()
    msg["Subject"] = f"[WiFiFlow][{severity}][{event_type}] {title}"
    msg["From"] = settings.alert_smtp_from_email
    msg["To"] = ", ".join(clean_recipients)
    msg["X-WiFlow-Delivery-Id"] = str(claimed.notification_id)
    msg["X-WiFlow-Idempotency-Key"] = claimed.idempotency_key
    msg.set_content(
        f"Incident: {claimed.incident_id}\n"
        f"Event: {event_type}\n"
        f"Severity: {severity}\n"
        f"Title: {title}\n"
        f"Summary: {summary}\n"
    )

    factory = smtp_factory or _default_smtp_factory
    try:
        with factory(settings) as client:
            if not settings.alert_smtp_use_ssl and settings.alert_smtp_use_tls:
                client.starttls(context=ssl.create_default_context())
            if settings.alert_smtp_username:
                client.login(settings.alert_smtp_username, settings.alert_smtp_password)
            refused = client.send_message(
                msg,
                from_addr=settings.alert_smtp_from_email,
                to_addrs=clean_recipients,
            )
        if refused:
            codes = [code for code, _reason in refused.values()]
            is_permanent = bool(codes) and all(500 <= c < 600 for c in codes)
            return DeliveryOutcome(
                succeeded=False,
                permanent_failure=is_permanent,
                error=(
                    f"SMTP partial recipient refusal "
                    f"({len(refused)}/{len(clean_recipients)} refused, codes={codes})."
                ),
            )
        return DeliveryOutcome(succeeded=True)
    except smtplib.SMTPAuthenticationError as exc:
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=True,
            error=f"SMTP authentication failed ({exc.smtp_code}).",
        )
    except smtplib.SMTPRecipientsRefused as exc:
        codes = [code for code, _reason in exc.recipients.values()]
        is_permanent = bool(codes) and all(500 <= c < 600 for c in codes)
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=is_permanent,
            error=f"SMTP recipients refused ({codes}).",
        )
    except smtplib.SMTPResponseException as exc:
        is_permanent = 500 <= exc.smtp_code < 600
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=is_permanent,
            error=f"SMTP response error ({exc.smtp_code}).",
        )
    except (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected, TimeoutError, OSError) as exc:
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=False,
            error=f"SMTP transient transport error: {type(exc).__name__}",
        )


# ---------------------------------------------------------------------------
# SMS Adapter Protocol & Unconfigured Stub (Never Reports SENT)
# ---------------------------------------------------------------------------
class SmsAlertAdapter(Protocol):
    """Interface for pluggable SMS alert providers."""

    def send_sms(
        self,
        *,
        recipients: list[str],
        message: str,
        delivery_id: str,
        idempotency_key: str,
    ) -> "DeliveryOutcome": ...


class StubSmsAlertAdapter:
    """Default unconfigured SMS stub; always returns a permanent failure (never SENT)."""

    def send_sms(
        self,
        *,
        recipients: list[str],
        message: str,
        delivery_id: str,
        idempotency_key: str,
    ) -> "DeliveryOutcome":
        from app.modules.monitoring.alerting_service import DeliveryOutcome

        _ = (recipients, message, delivery_id, idempotency_key)
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=True,
            error="SMS alert adapter is not configured in this deployment.",
        )


def deliver_sms_notification(
    claimed: "ClaimedNotification",
    settings: "Settings",
    *,
    sms_adapter: SmsAlertAdapter | None = None,
) -> "DeliveryOutcome":
    """Deliver one claimed SMS notification through the configured SmsAlertAdapter.

    With the default `StubSmsAlertAdapter`, always returns a permanent failure so the
    notification finalizes to DEAD_LETTER and is never falsely reported as SENT.
    """
    from app.modules.monitoring.alerting_service import DeliveryOutcome

    _ = settings
    recipients = claimed.config_json.get("recipients")
    if not isinstance(recipients, list) or not recipients:
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=True,
            error="SMS channel has no configured recipients.",
        )
    clean_recipients = [str(r).strip() for r in recipients if str(r).strip()]
    if not clean_recipients:
        return DeliveryOutcome(
            succeeded=False,
            permanent_failure=True,
            error="SMS channel has no valid recipients.",
        )

    severity = str(claimed.payload_json.get("severity", "MEDIUM"))
    title = str(claimed.payload_json.get("title", "WiFiFlow Alert"))
    message = f"[WiFiFlow][{severity}] {title}"[:160]
    adapter: SmsAlertAdapter = sms_adapter or StubSmsAlertAdapter()
    return adapter.send_sms(
        recipients=clean_recipients,
        message=message,
        delivery_id=str(claimed.notification_id),
        idempotency_key=claimed.idempotency_key,
    )
