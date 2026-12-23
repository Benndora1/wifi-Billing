import ipaddress
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from typing import Literal, Protocol

CoaOutcome = Literal["ACKED", "NAKED", "TIMED_OUT", "NETWORK_BLOCKED", "ERROR"]

ALLOWED_COA_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "Mikrotik-Rate-Limit",
        "Session-Timeout",
        "Idle-Timeout",
        "Framed-IP-Address",
    }
)


def _is_safe_radclient_value(value: str) -> bool:
    """Reject empty values, quotes, backslashes, or control characters in radclient stdin."""
    if not value or not value.strip():
        return False
    return not any(ord(ch) < 32 or ord(ch) == 127 or ch in ('"', "\\") for ch in value)


def _parse_canonical_ipv4(value: str) -> str | None:
    """Strictly parse an IPv4 address (prevents comma-separated attribute injection)."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return str(ipaddress.IPv4Address(value.strip()))
    except ValueError:
        return None


def _is_valid_radius_uint32(value: str) -> bool:
    """Validate an ASCII decimal integer within RFC 2865 uint32 bounds [0, 2^32 - 1]."""
    raw = str(value).strip()
    return raw.isascii() and raw.isdigit() and 0 <= int(raw) <= 0xFFFFFFFF


@dataclass(frozen=True, slots=True)
class CoaDisconnectRequest:
    """In-memory CoA/Disconnect request. Never log or serialize `coa_secret`."""

    nas_ip_address: str
    coa_port: int
    coa_secret: str
    acct_session_id: str
    username: str
    framed_ip_address: str | None = None
    timeout_seconds: float = 3.0


@dataclass(frozen=True, slots=True)
class CoaChangeRequest:
    """In-memory RFC 5176 CoA-Request (code 43) for live session attribute updates."""

    nas_ip_address: str
    coa_port: int
    coa_secret: str
    acct_session_id: str
    username: str
    attributes: dict[str, str]
    framed_ip_address: str | None = None
    timeout_seconds: float = 3.0


@dataclass(frozen=True, slots=True)
class CoaDisconnectResult:
    outcome: CoaOutcome
    latency_ms: int | None = None
    error_code: str | None = None


_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")


def validate_coa_target_ip(
    *,
    nas_ip_address: str | None,
    allowed_cidrs: list[str],
    require_allowlist: bool = True,
) -> tuple[bool, str | None]:
    """Fail-closed validation ensuring CoA target IP is in approved private management CIDRs."""
    if not nas_ip_address or not nas_ip_address.strip():
        return False, "missing_nas_ip_address"

    if require_allowlist and not allowed_cidrs:
        return False, "coa_allowlist_not_configured"

    try:
        ip = ipaddress.ip_address(nas_ip_address.strip())
    except ValueError:
        return False, "invalid_nas_ip_address"

    if ip.is_loopback or ip.is_multicast or ip.is_unspecified or ip.is_link_local:
        return False, "disallowed_nas_ip_scope"

    is_private_or_cgnat = ip.is_private or (
        isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET
    )
    if not is_private_or_cgnat:
        return False, "public_coa_target_forbidden"

    if allowed_cidrs:
        matched = False
        for raw_cidr in allowed_cidrs:
            try:
                net = ipaddress.ip_network(raw_cidr.strip(), strict=False)
            except ValueError:
                continue
            if ip in net:
                matched = True
                break
        if not matched:
            return False, "coa_target_outside_management_cidrs"

    return True, None


class SessionControlAdapter(Protocol):
    """Vendor-neutral RADIUS CoA / Disconnect (RFC 5176 UDP 3799) adapter."""

    def send_disconnect(self, request: CoaDisconnectRequest) -> CoaDisconnectResult: ...


class RadclientCoaAdapter:
    """Executes RFC 5176 Disconnect & CoA requests via `radclient` without exposing secrets.

    Security & reliability invariants:
    - Always passes `-r 1` (single attempt; never blindly retries ambiguous UDP outcomes).
    - Passes `coa_secret` via a mode-0600 temporary file (`-S`), never in process argv.
    - Classifies ACK, NAK, TIMED_OUT (including FreeRADIUS 3.2.x silent rc=1 no-reply), and
      invalid/unsupported attribute errors cleanly.
    """

    def _execute_radclient(
        self,
        *,
        command: Literal["disconnect", "coa"],
        nas_ip_address: str,
        coa_port: int,
        coa_secret: str,
        attrs: list[str],
        timeout_seconds: float,
    ) -> CoaDisconnectResult:
        radclient_bin = shutil.which("radclient")
        if not radclient_bin:
            return CoaDisconnectResult(
                outcome="ERROR",
                latency_ms=0,
                error_code="radclient_not_installed",
            )

        if not (1 <= coa_port <= 65535) or not coa_secret or timeout_seconds <= 0:
            return CoaDisconnectResult(
                outcome="ERROR",
                latency_ms=0,
                error_code="invalid_coa_request",
            )
        try:
            canonical_nas_ip = str(ipaddress.ip_address(nas_ip_address.strip()))
        except ValueError:
            return CoaDisconnectResult(
                outcome="ERROR",
                latency_ms=0,
                error_code="invalid_coa_request",
            )

        payload = ("\n".join(attrs) + "\n").encode("utf-8")
        started = time.monotonic()
        try:
            # Pass secret via a mode-0600 temp file (`-S`) so it never appears in `ps` argv.
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=True) as sf:
                sf.write(coa_secret)
                sf.flush()
                proc = subprocess.run(
                    [
                        radclient_bin,
                        "-r",
                        "1",
                        "-t",
                        str(max(1, int(timeout_seconds))),
                        "-S",
                        sf.name,
                        f"{canonical_nas_ip}:{coa_port}",
                        command,
                    ],
                    input=payload,
                    capture_output=True,
                    timeout=timeout_seconds + 2.0,
                    check=False,
                )
            elapsed_ms = int((time.monotonic() - started) * 1000)
            stdout = proc.stdout.decode("utf-8", errors="ignore").lower()
            stderr = proc.stderr.decode("utf-8", errors="ignore").lower()
            combined = f"{stdout}\n{stderr}"

            if proc.returncode == 0 and "nak" not in combined:
                return CoaDisconnectResult(outcome="ACKED", latency_ms=elapsed_ms)
            if "nak" in combined:
                nak_code = "coa_nak" if command == "coa" else "disconnect_nak"
                return CoaDisconnectResult(
                    outcome="NAKED", latency_ms=elapsed_ms, error_code=nak_code
                )
            if (
                "no reply" in combined
                or "no response" in combined
                or "timed out" in combined
                or ("sent " in stdout and "received " not in stdout and not stderr.strip())
            ):
                return CoaDisconnectResult(
                    outcome="TIMED_OUT", latency_ms=elapsed_ms, error_code="coa_timeout"
                )
            return CoaDisconnectResult(
                outcome="ERROR",
                latency_ms=elapsed_ms,
                error_code=f"radclient_rc_{proc.returncode}",
            )
        except subprocess.TimeoutExpired:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return CoaDisconnectResult(
                outcome="TIMED_OUT", latency_ms=elapsed_ms, error_code="coa_timeout"
            )
        except OSError:
            return CoaDisconnectResult(outcome="ERROR", latency_ms=0, error_code="coa_os_error")

    def send_disconnect(self, request: CoaDisconnectRequest) -> CoaDisconnectResult:
        if not _is_safe_radclient_value(request.username) or not _is_safe_radclient_value(
            request.acct_session_id
        ):
            return CoaDisconnectResult(
                outcome="ERROR",
                latency_ms=0,
                error_code="invalid_coa_request",
            )
        attrs = [
            f'User-Name = "{request.username}"',
            f'Acct-Session-Id = "{request.acct_session_id}"',
        ]
        if request.framed_ip_address:
            canonical_framed = _parse_canonical_ipv4(request.framed_ip_address)
            if canonical_framed is None:
                return CoaDisconnectResult(
                    outcome="ERROR",
                    latency_ms=0,
                    error_code="invalid_coa_request",
                )
            attrs.append(f"Framed-IP-Address = {canonical_framed}")

        return self._execute_radclient(
            command="disconnect",
            nas_ip_address=request.nas_ip_address,
            coa_port=request.coa_port,
            coa_secret=request.coa_secret,
            attrs=attrs,
            timeout_seconds=request.timeout_seconds,
        )

    def send_coa(self, request: CoaChangeRequest) -> CoaDisconnectResult:
        if (
            not _is_safe_radclient_value(request.username)
            or not _is_safe_radclient_value(request.acct_session_id)
            or not request.attributes
        ):
            return CoaDisconnectResult(
                outcome="ERROR",
                latency_ms=0,
                error_code="invalid_coa_request",
            )

        attrs = [
            f'User-Name = "{request.username}"',
            f'Acct-Session-Id = "{request.acct_session_id}"',
        ]
        if request.framed_ip_address:
            canonical_framed = _parse_canonical_ipv4(request.framed_ip_address)
            if canonical_framed is None:
                return CoaDisconnectResult(
                    outcome="ERROR",
                    latency_ms=0,
                    error_code="invalid_coa_request",
                )
            attrs.append(f"Framed-IP-Address = {canonical_framed}")

        for attr_name, attr_val in request.attributes.items():
            if attr_name not in ALLOWED_COA_ATTRIBUTES:
                return CoaDisconnectResult(
                    outcome="ERROR",
                    latency_ms=0,
                    error_code="unsupported_coa_attribute",
                )
            if not _is_safe_radclient_value(str(attr_val)):
                return CoaDisconnectResult(
                    outcome="ERROR",
                    latency_ms=0,
                    error_code="invalid_coa_request",
                )
            if attr_name in ("Session-Timeout", "Idle-Timeout"):
                if not _is_valid_radius_uint32(str(attr_val)):
                    return CoaDisconnectResult(
                        outcome="ERROR",
                        latency_ms=0,
                        error_code="invalid_coa_request",
                    )
                attrs.append(f"{attr_name} = {int(str(attr_val).strip())}")
            elif attr_name == "Framed-IP-Address":
                canonical_attr_ip = _parse_canonical_ipv4(str(attr_val))
                if canonical_attr_ip is None:
                    return CoaDisconnectResult(
                        outcome="ERROR",
                        latency_ms=0,
                        error_code="invalid_coa_request",
                    )
                attrs.append(f"{attr_name} = {canonical_attr_ip}")
            else:
                attrs.append(f'{attr_name} = "{attr_val}"')

        return self._execute_radclient(
            command="coa",
            nas_ip_address=request.nas_ip_address,
            coa_port=request.coa_port,
            coa_secret=request.coa_secret,
            attrs=attrs,
            timeout_seconds=request.timeout_seconds,
        )
