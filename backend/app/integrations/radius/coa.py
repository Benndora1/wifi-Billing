import ipaddress
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from typing import Literal, Protocol

CoaOutcome = Literal["ACKED", "NAKED", "TIMED_OUT", "NETWORK_BLOCKED", "ERROR"]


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
    """Executes RFC 5176 Disconnect-Request via `radclient` without exposing secrets in argv."""

    def send_disconnect(self, request: CoaDisconnectRequest) -> CoaDisconnectResult:
        radclient_bin = shutil.which("radclient")
        if not radclient_bin:
            return CoaDisconnectResult(
                outcome="ERROR",
                latency_ms=0,
                error_code="radclient_not_installed",
            )

        attrs = [
            f'User-Name = "{request.username}"',
            f'Acct-Session-Id = "{request.acct_session_id}"',
        ]
        if request.framed_ip_address:
            attrs.append(f"Framed-IP-Address = {request.framed_ip_address}")
        payload = ("\n".join(attrs) + "\n").encode("utf-8")

        started = time.monotonic()
        try:
            # Pass secret via a mode-0600 temp file (`-S`) so it never appears in `ps` argv.
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=True) as sf:
                sf.write(request.coa_secret)
                sf.flush()
                proc = subprocess.run(
                    [
                        radclient_bin,
                        "-r",
                        "1",
                        "-t",
                        str(max(1, int(request.timeout_seconds))),
                        "-S",
                        sf.name,
                        f"{request.nas_ip_address}:{request.coa_port}",
                        "disconnect",
                    ],
                    input=payload,
                    capture_output=True,
                    timeout=request.timeout_seconds + 2.0,
                    check=False,
                )
            elapsed_ms = int((time.monotonic() - started) * 1000)
            if proc.returncode == 0:
                return CoaDisconnectResult(outcome="ACKED", latency_ms=elapsed_ms)
            stderr = proc.stderr.decode("utf-8", errors="ignore").lower()
            if "nak" in stderr:
                return CoaDisconnectResult(
                    outcome="NAKED", latency_ms=elapsed_ms, error_code="disconnect_nak"
                )
            if "no reply" in stderr or "timed out" in stderr:
                return CoaDisconnectResult(
                    outcome="TIMED_OUT", latency_ms=elapsed_ms, error_code="coa_timeout"
                )
            return CoaDisconnectResult(
                outcome="ERROR", latency_ms=elapsed_ms, error_code=f"radclient_rc_{proc.returncode}"
            )
        except subprocess.TimeoutExpired:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return CoaDisconnectResult(
                outcome="TIMED_OUT", latency_ms=elapsed_ms, error_code="coa_timeout"
            )
        except OSError:
            return CoaDisconnectResult(outcome="ERROR", latency_ms=0, error_code="coa_os_error")
