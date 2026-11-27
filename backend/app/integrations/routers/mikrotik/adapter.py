import contextlib
import socket
import ssl
import time

from app.integrations.routers.base import RouterConnectionConfig, RouterHealthResult


def _encode_word(word: str) -> bytes:
    data = word.encode("utf-8")
    length = len(data)
    if length < 0x80:
        prefix = bytes([length])
    elif length < 0x4000:
        prefix = (length | 0x8000).to_bytes(2, "big")
    elif length < 0x200000:
        prefix = (length | 0xC00000).to_bytes(3, "big")
    elif length < 0x10000000:
        prefix = (length | 0xE0000000).to_bytes(4, "big")
    else:
        prefix = b"\xf0" + length.to_bytes(4, "big")
    return prefix + data


def _encode_sentence(words: list[str]) -> bytes:
    return b"".join(_encode_word(w) for w in words) + b"\x00"


def _remaining_or_timeout(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Router health check exceeded total deadline.")
    return remaining


def _recv_exact(sock: socket.socket, n: int, *, deadline: float) -> bytes:
    chunks: list[bytes] = []
    remaining = n
    while remaining > 0:
        sock.settimeout(_remaining_or_timeout(deadline))
        chunk = sock.recv(remaining)
        if not chunk:
            raise ConnectionError("Router closed connection unexpectedly.")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _read_word(sock: socket.socket, *, deadline: float) -> str:
    first = _recv_exact(sock, 1, deadline=deadline)[0]
    if first == 0:
        return ""
    if (first & 0x80) == 0x00:
        length = first
    elif (first & 0xC0) == 0x80:
        second = _recv_exact(sock, 1, deadline=deadline)[0]
        length = ((first & ~0xC0) << 8) + second
    elif (first & 0xE0) == 0xC0:
        rest = _recv_exact(sock, 2, deadline=deadline)
        length = ((first & ~0xE0) << 16) + (rest[0] << 8) + rest[1]
    elif (first & 0xF0) == 0xE0:
        rest = _recv_exact(sock, 3, deadline=deadline)
        length = ((first & ~0xF0) << 24) + (rest[0] << 16) + (rest[1] << 8) + rest[2]
    else:
        length = int.from_bytes(_recv_exact(sock, 4, deadline=deadline), "big")
    return _recv_exact(sock, length, deadline=deadline).decode("utf-8", errors="replace")


def _read_sentence(sock: socket.socket, *, deadline: float) -> list[str]:
    words: list[str] = []
    while True:
        word = _read_word(sock, deadline=deadline)
        if word == "":
            return words
        words.append(word)


def _parse_attrs(words: list[str]) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for w in words:
        if w.startswith("=") and "=" in w[1:]:
            key, val = w[1:].split("=", 1)
            attrs[key] = val
    return attrs


class MikroTikRouterAdapter:
    """Read-only MikroTik RouterOS API / API-SSL health and identity adapter.

    Strictly bounded by connect/read timeouts; never logs or returns credentials,
    and never pushes configuration changes.
    """

    def check_health(self, config: RouterConnectionConfig) -> RouterHealthResult:
        started = time.monotonic()
        deadline = started + max(0.1, config.timeout_seconds)
        raw_sock: socket.socket | None = None
        sock: socket.socket | None = None
        try:
            raw_sock = socket.create_connection(
                (config.host, config.port),
                timeout=_remaining_or_timeout(deadline),
            )
            raw_sock.settimeout(_remaining_or_timeout(deadline))
            if config.use_tls:
                tls_ctx = ssl.create_default_context()
                sock = tls_ctx.wrap_socket(raw_sock, server_hostname=config.host)
            else:
                sock = raw_sock

            # RouterOS v6.43+ login
            sock.settimeout(_remaining_or_timeout(deadline))
            sock.sendall(
                _encode_sentence(
                    ["/login", f"=name={config.username}", f"=password={config.password}"]
                )
            )
            login_reply = _read_sentence(sock, deadline=deadline)
            if not login_reply or login_reply[0] != "!done":
                return RouterHealthResult(
                    reachable=True,
                    status="DEGRADED",
                    latency_ms=int((time.monotonic() - started) * 1000),
                    error_message="Router authentication failed.",
                )

            # Read-only /system/identity/print
            sock.settimeout(_remaining_or_timeout(deadline))
            sock.sendall(_encode_sentence(["/system/identity/print"]))
            reported_identity: str | None = None
            while True:
                sentence = _read_sentence(sock, deadline=deadline)
                if not sentence:
                    break
                if sentence[0] == "!re":
                    reported_identity = _parse_attrs(sentence[1:]).get("name")
                elif sentence[0] in ("!done", "!trap", "!fatal"):
                    break

            # Read-only /system/resource/print
            sock.settimeout(_remaining_or_timeout(deadline))
            sock.sendall(_encode_sentence(["/system/resource/print"]))
            reported_version: str | None = None
            cpu_load: int | None = None
            memory_pct: int | None = None
            while True:
                sentence = _read_sentence(sock, deadline=deadline)
                if not sentence:
                    break
                if sentence[0] == "!re":
                    attrs = _parse_attrs(sentence[1:])
                    reported_version = attrs.get("version")
                    if attrs.get("cpu-load", "").isdigit():
                        cpu_load = int(attrs["cpu-load"])
                    total_mem = attrs.get("total-memory", "")
                    free_mem = attrs.get("free-memory", "")
                    if total_mem.isdigit() and free_mem.isdigit() and int(total_mem) > 0:
                        used = int(total_mem) - int(free_mem)
                        memory_pct = int((used * 100) / int(total_mem))
                elif sentence[0] in ("!done", "!trap", "!fatal"):
                    break

            latency_ms = int((time.monotonic() - started) * 1000)
            identity_ok = True
            if config.expected_identity and reported_identity != config.expected_identity:
                identity_ok = False

            if not identity_ok:
                return RouterHealthResult(
                    reachable=True,
                    status="DEGRADED",
                    latency_ms=latency_ms,
                    cpu_load_pct=cpu_load,
                    memory_used_pct=memory_pct,
                    reported_identity=reported_identity,
                    reported_version=reported_version,
                    identity_verified=False,
                    error_message=(
                        f"Router identity mismatch: expected '{config.expected_identity}', "
                        f"got '{reported_identity}'."
                    ),
                )

            return RouterHealthResult(
                reachable=True,
                status="ONLINE",
                latency_ms=latency_ms,
                cpu_load_pct=cpu_load,
                memory_used_pct=memory_pct,
                reported_identity=reported_identity,
                reported_version=reported_version,
                identity_verified=True,
            )
        except TimeoutError:
            return RouterHealthResult(
                reachable=False,
                status="OFFLINE",
                latency_ms=int((time.monotonic() - started) * 1000),
                error_message="Router health check timed out.",
            )
        except (OSError, ssl.SSLError, ConnectionError) as exc:
            # Never include secrets in error_message
            return RouterHealthResult(
                reachable=False,
                status="OFFLINE",
                latency_ms=int((time.monotonic() - started) * 1000),
                error_message=f"Router unreachable: {type(exc).__name__}.",
            )
        finally:
            if sock is not None:
                with contextlib.suppress(OSError):
                    sock.close()
            elif raw_sock is not None:
                with contextlib.suppress(OSError):
                    raw_sock.close()
