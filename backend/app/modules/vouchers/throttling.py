import logging
import time
from collections import defaultdict

import redis

from app.core.config import Settings

logger = logging.getLogger(__name__)


class PortalRedeemThrottler:
    """Rate limiter for unauthenticated captive-portal voucher redemptions."""

    def __init__(
        self,
        settings: Settings,
        *,
        max_attempts: int = 10,
        window_seconds: int = 300,
    ) -> None:
        self._settings = settings
        self._max_attempts = max_attempts
        self._window_seconds = window_seconds
        self._memory_windows: dict[str, list[float]] = defaultdict(list)

    def _redis_client(self) -> redis.Redis | None:
        try:
            return redis.Redis.from_url(
                self._settings.redis_url,
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
            )
        except redis.RedisError:
            return None

    def _check_memory(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self._window_seconds
        entries = [ts for ts in self._memory_windows[key] if ts > cutoff]
        if len(entries) >= self._max_attempts:
            self._memory_windows[key] = entries
            return True
        entries.append(now)
        self._memory_windows[key] = entries
        return False

    def is_throttled(self, *, client_ip: str, tenant_slug: str) -> bool:
        key = f"wiflow:portal:redeem:{tenant_slug.strip().lower()}:{client_ip}"
        client = self._redis_client()
        if client is None:
            return self._check_memory(key)
        try:
            count = int(client.incr(key))  # type: ignore[arg-type]
            if count == 1:
                client.expire(key, self._window_seconds)
            return count > self._max_attempts
        except redis.RedisError:
            logger.warning("Redis unavailable for portal throttling; using memory fallback.")
            return self._check_memory(key)
        finally:
            client.close()  # type: ignore[no-untyped-call]
