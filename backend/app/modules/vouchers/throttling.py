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


class PortalRateLimiterUnavailableError(RuntimeError):
    """Raised in production when distributed Redis rate limiting is unavailable."""


class PortalPaymentThrottler:
    """Distributed rate limiter for unauthenticated captive-portal M-Pesa STK Push requests.

    Enforces independent windows on:
    - `(tenant_slug, client_ip)`: default 5 requests / 5 minutes
    - `(tenant_slug, normalized_phone_e164)`: default 3 requests / 5 minutes

    In production (`app_env == "production"`), Redis unavailability fails CLOSED by raising
    `PortalRateLimiterUnavailableError` (HTTP 503). Non-production environments log an explicit
    warning and fall back to per-process memory windows.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        ip_max_attempts: int = 5,
        phone_max_attempts: int = 3,
        window_seconds: int = 300,
    ) -> None:
        self._settings = settings
        self._ip_max_attempts = ip_max_attempts
        self._phone_max_attempts = phone_max_attempts
        self._window_seconds = window_seconds
        self._memory_windows: dict[str, list[float]] = defaultdict(list)

    def _redis_client(self) -> redis.Redis | None:
        try:
            client = redis.Redis.from_url(
                self._settings.redis_url,
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
            )
            client.ping()
            return client
        except redis.RedisError:
            return None

    def _is_production(self) -> bool:
        return self._settings.app_env.strip().lower() == "production"

    def _check_memory(self, key: str, max_attempts: int) -> bool:
        now = time.monotonic()
        cutoff = now - self._window_seconds
        entries = [ts for ts in self._memory_windows[key] if ts > cutoff]
        if len(entries) >= max_attempts:
            self._memory_windows[key] = entries
            return True
        entries.append(now)
        self._memory_windows[key] = entries
        return False

    def is_throttled(
        self,
        *,
        client_ip: str,
        tenant_slug: str,
        normalized_phone_e164: str,
    ) -> bool:
        slug = tenant_slug.strip().lower()
        ip_key = f"wiflow:portal:stk:ip:{slug}:{client_ip}"
        phone_key = f"wiflow:portal:stk:phone:{slug}:{normalized_phone_e164}"

        client = self._redis_client()
        if client is None:
            if self._is_production():
                logger.error(
                    "Redis unavailable for production portal STK rate limiting; failing closed."
                )
                raise PortalRateLimiterUnavailableError(
                    "Distributed payment rate limiter is currently unavailable."
                )
            logger.warning(
                "Redis unavailable for non-production portal STK throttling; using memory fallback."
            )
            ip_limited = self._check_memory(ip_key, self._ip_max_attempts)
            phone_limited = self._check_memory(phone_key, self._phone_max_attempts)
            return ip_limited or phone_limited

        try:
            pipe = client.pipeline(transaction=True)
            pipe.incr(ip_key)
            pipe.incr(phone_key)
            ip_count_raw, phone_count_raw = pipe.execute()  # type: ignore[no-untyped-call]
            ip_count = int(ip_count_raw)
            phone_count = int(phone_count_raw)
            if ip_count == 1:
                client.expire(ip_key, self._window_seconds)
            if phone_count == 1:
                client.expire(phone_key, self._window_seconds)
            return ip_count > self._ip_max_attempts or phone_count > self._phone_max_attempts
        except redis.RedisError as exc:
            if self._is_production():
                logger.error(
                    "Redis error during production portal STK rate limiting; failing closed."
                )
                raise PortalRateLimiterUnavailableError(
                    "Distributed payment rate limiter is currently unavailable."
                ) from exc
            logger.warning(
                "Redis error during non-production portal STK throttling; using memory fallback."
            )
            ip_limited = self._check_memory(ip_key, self._ip_max_attempts)
            phone_limited = self._check_memory(phone_key, self._phone_max_attempts)
            return ip_limited or phone_limited
        finally:
            client.close()  # type: ignore[no-untyped-call]
