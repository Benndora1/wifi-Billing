import logging
import time
from collections import defaultdict

import redis

from app.core.config import Settings

logger = logging.getLogger(__name__)


class LoginThrottler:
    """Fixed-window login rate limiter backed by Redis with safe in-memory fallback."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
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

    def _check_and_increment_memory(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self._settings.login_window_seconds
        entries = [ts for ts in self._memory_windows[key] if ts > cutoff]
        if len(entries) >= self._settings.login_max_attempts_per_window:
            self._memory_windows[key] = entries
            return True
        entries.append(now)
        self._memory_windows[key] = entries
        return False

    def is_throttled(self, *, client_ip: str, email: str) -> bool:
        """Record a login attempt and return True if the IP or email exceeded the limit."""
        keys = [
            f"wiflow:auth:login:ip:{client_ip}",
            f"wiflow:auth:login:email:{email.strip().lower()}",
        ]
        client = self._redis_client()
        if client is None:
            return any(self._check_and_increment_memory(k) for k in keys)

        try:
            throttled = False
            for key in keys:
                count = int(client.incr(key))  # type: ignore[arg-type]
                if count == 1:
                    client.expire(key, self._settings.login_window_seconds)
                if count > self._settings.login_max_attempts_per_window:
                    throttled = True
            return throttled
        except redis.RedisError:
            logger.warning("Redis unavailable for login throttling; falling back to memory store.")
            return any(self._check_and_increment_memory(k) for k in keys)
        finally:
            client.close()  # type: ignore[no-untyped-call]

    def reset_for_email(self, email: str) -> None:
        key = f"wiflow:auth:login:email:{email.strip().lower()}"
        self._memory_windows.pop(key, None)
        client = self._redis_client()
        if client is None:
            return
        try:
            client.delete(key)
        except redis.RedisError:
            pass
        finally:
            client.close()  # type: ignore[no-untyped-call]
