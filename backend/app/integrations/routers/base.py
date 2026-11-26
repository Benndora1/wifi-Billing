from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True, slots=True)
class RouterConnectionConfig:
    """In-memory connection config passed to a vendor adapter.

    Must never be logged or serialized into API responses.
    """

    host: str
    port: int
    use_tls: bool
    username: str
    password: str
    timeout_seconds: float = 5.0
    expected_identity: str | None = None


@dataclass(frozen=True, slots=True)
class RouterHealthResult:
    reachable: bool
    status: Literal["ONLINE", "DEGRADED", "OFFLINE"]
    latency_ms: int | None = None
    cpu_load_pct: int | None = None
    memory_used_pct: int | None = None
    uptime_seconds: int | None = None
    reported_identity: str | None = None
    reported_version: str | None = None
    identity_verified: bool = False
    error_message: str | None = None


class RouterAdapter(Protocol):
    """Vendor-neutral read-only router inspection & health-check boundary.

    Production configuration mutations are explicitly excluded from Milestone 6.
    """

    def check_health(self, config: RouterConnectionConfig) -> RouterHealthResult: ...
