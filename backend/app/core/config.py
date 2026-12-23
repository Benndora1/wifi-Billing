import base64
import binascii
import math
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"
PLACEHOLDER_CREDENTIAL_ENCRYPTION_KEY = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "WiFiFlow API"
    app_version: str = "0.1.0"
    app_env: str = "development"
    app_debug: bool = False
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"

    cors_origins: str = (
        "http://localhost:3000,http://127.0.0.1:3000,"
        "http://localhost:3001,http://127.0.0.1:3001"
    )

    database_url: str = "postgresql+psycopg://wiflow:change_me_in_local_env@localhost:5432/wiflow"
    redis_url: str = "redis://localhost:6379/0"
    healthcheck_timeout_seconds: float = 2.0

    # Authentication & Security
    app_secret_key: str = "dev-only-insecure-secret-key-change-me-32bytes"
    jwt_issuer: str = "wiflow-api"
    jwt_audience: str = "wiflow-clients"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7
    email_verify_token_expire_hours: int = 24
    password_reset_token_expire_minutes: int = 30
    invitation_token_expire_days: int = 7
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    cookie_domain: str | None = None
    login_max_attempts_per_window: int = 5
    login_window_seconds: int = 300
    account_lockout_minutes: int = 15
    auth_expose_dev_tokens: bool = False

    # Router / Integration Credential Encryption (AES-256-GCM)
    credential_encryption_key: str = PLACEHOLDER_CREDENTIAL_ENCRYPTION_KEY
    credential_key_version: int = 1
    router_healthcheck_timeout_seconds: float = 5.0

    # Milestone 10: CoA / Disconnect (UDP 3799) Security & Network Restrictions
    coa_allowed_management_cidrs: str = ""
    coa_timeout_seconds: float = 3.0
    coa_require_allowlist: bool = True

    # Milestone 11.3: Worker Heartbeat & Stuck Job Thresholds
    worker_heartbeat_stale_seconds: int = 60
    worker_long_running_grace_seconds: int = 300
    worker_max_consecutive_failures: int = 3
    stuck_job_threshold_seconds: int = 300
    outbox_delay_threshold_seconds: int = 120

    # Milestone 11.5: Network Infrastructure Monitoring & Bounded Polling Thresholds
    router_health_stale_seconds: int = 300
    router_cpu_warning_pct: int = 85
    router_memory_warning_pct: int = 85
    router_latency_warning_ms: int = 500
    network_session_interim_stale_seconds: int = 600
    coa_metrics_window_hours: int = 24
    router_poll_max_batch_size: int = 20
    router_poll_max_routers_per_invocation: int = 100
    router_poll_max_concurrency: int = 4
    router_poll_lock_ttl_seconds: int = 60

    # Milestone 11.6: Bounded Automated Recovery & Provisioning Fencing
    recovery_max_replay_generations: int = 2
    recovery_max_operations_per_sweep: int = 25
    recovery_default_max_attempts: int = 3
    recovery_target_cooldown_seconds: int = 300
    recovery_circuit_breaker_failure_threshold: int = 5
    recovery_circuit_breaker_window_seconds: int = 900
    recovery_operation_lease_ttl_seconds: int = 60
    recovery_outbox_dispatch_grace_seconds: int = 60

    # Milestone 11.7.4: Alert Channels & Durable Notification Controls
    alert_storm_window_seconds: int = 300
    alert_storm_max_notifications_per_channel: int = 20
    alert_notification_max_attempts: int = 5
    alert_webhook_allow_http_in_dev: bool = False
    alert_webhook_allow_unsigned_in_dev: bool = False
    alert_delivery_lease_ttl_seconds: int = 30
    alert_delivery_retry_base_seconds: int = 30
    alert_delivery_retry_max_seconds: int = 900
    alert_webhook_dns_timeout_seconds: float = 2.0
    alert_webhook_connect_timeout_seconds: float = 3.0
    alert_webhook_read_timeout_seconds: float = 5.0
    alert_webhook_max_response_bytes: int = 4096
    alert_webhook_signature_tolerance_seconds: int = 300
    alert_smtp_host: str = ""
    alert_smtp_port: int = 587
    alert_smtp_username: str = ""
    alert_smtp_password: str = ""
    alert_smtp_from_email: str = "alerts@wiflow.local"
    alert_smtp_use_tls: bool = True
    alert_smtp_use_ssl: bool = False
    alert_smtp_timeout_seconds: float = 10.0

    # Milestone 11.7.5: Escalation & Suppression Controls
    incident_max_suppression_hours: int = 168

    # Milestone 12.10.2-R1: Explicit opt-in Celery Beat schedules (empty by default;
    # M11.7.5 notification/SLA/suppression and M11.6 recovery remain strictly on-demand).
    celery_beat_enabled: bool = False
    celery_schedule_m10_outbox_enabled: bool = False
    celery_schedule_m10_subscriptions_enabled: bool = False
    # Milestone 13.3: Opt-in Pesapal verification-job sweeper (disabled by default).
    celery_schedule_m13_pesapal_verification_enabled: bool = False
    celery_schedule_m13_pesapal_verification_interval_seconds: int = 30
    # Milestone 19.2-B4: Opt-in FreeRADIUS radacct -> network_sessions bridge (disabled by default).
    celery_schedule_m19_radacct_bridge_enabled: bool = False
    celery_schedule_m19_radacct_bridge_interval_seconds: int = 30
    # Mandatory production-readiness gate: written Pesapal SaaS direct-merchant approval.
    pesapal_production_saas_approval_granted: bool = False
    # Milestone 13.5: Server-trusted portal base URL and allowed Pesapal return origins.
    portal_public_base_url: str = "http://localhost:3001"
    pesapal_allowed_return_origins: str = ""
    portal_allowed_hotspot_hosts: str = ""

    @field_validator("recovery_max_replay_generations")
    @classmethod
    def validate_recovery_max_replay_generations(cls, value: int) -> int:
        if value < 1 or value > 3:
            raise ValueError("recovery_max_replay_generations must be between 1 and 3 inclusive.")
        return value

    @property
    def provisioning_job_lease_ttl_seconds(self) -> int:
        return max(30, math.ceil(self.coa_timeout_seconds * 3) + 10)

    @property
    def coa_allowed_cidr_list(self) -> list[str]:
        return [c.strip() for c in self.coa_allowed_management_cidrs.split(",") if c.strip()]

    @field_validator("api_v1_prefix")
    @classmethod
    def validate_prefix(cls, value: str) -> str:
        if not value.startswith("/"):
            return f"/{value}"
        return value.rstrip("/")

    @field_validator("cookie_domain")
    @classmethod
    def empty_str_to_none(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            return None
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def trusted_pesapal_return_origins(self) -> list[str]:
        from urllib.parse import urlparse

        candidates = [self.portal_public_base_url] + [
            o.strip() for o in self.pesapal_allowed_return_origins.split(",") if o.strip()
        ]
        origins: list[str] = []
        for raw in candidates:
            parsed = urlparse(raw.strip())
            if (
                parsed.scheme in ("http", "https")
                and parsed.netloc
                and "@" not in parsed.netloc
                and not (parsed.username or parsed.password)
            ):
                norm = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
                if norm not in origins:
                    origins.append(norm)
        return origins

    @property
    def portal_allowed_hotspot_host_list(self) -> list[str]:
        return [
            host.strip().lower()
            for host in self.portal_allowed_hotspot_hosts.split(",")
            if host.strip()
        ]

    @model_validator(mode="after")
    def validate_credential_encryption_key(self) -> "Settings":
        """Validate AES-256-GCM key format and fail closed on placeholder keys in production."""
        raw_key = (self.credential_encryption_key or "").strip()
        if not raw_key:
            raise ValueError(
                "CREDENTIAL_ENCRYPTION_KEY must be a non-empty 32-byte URL-safe base64 string."
            )
        try:
            key_bytes = base64.urlsafe_b64decode(raw_key.encode("ascii"))
        except (ValueError, binascii.Error, UnicodeEncodeError) as exc:
            raise ValueError(
                "CREDENTIAL_ENCRYPTION_KEY must be valid URL-safe base64 encoding 32 bytes."
            ) from exc

        if len(key_bytes) != 32:
            raise ValueError(
                f"CREDENTIAL_ENCRYPTION_KEY must decode to exactly 32 bytes (AES-256), "
                f"got {len(key_bytes)} bytes."
            )

        if self.is_production and (
            raw_key == PLACEHOLDER_CREDENTIAL_ENCRYPTION_KEY or key_bytes == b"\x00" * 32
        ):
            raise ValueError(
                "CREDENTIAL_ENCRYPTION_KEY cannot use the all-zero placeholder key in production. "
                "Generate a unique 32-byte URL-safe base64 key via secret management."
            )
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
