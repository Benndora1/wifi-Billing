import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

# Redact bearer callback secrets embedded in M-Pesa webhook paths across all log streams.
_MPESA_CALLBACK_SECRET_RE = re.compile(r"(/payments/callbacks/mpesa/[0-9a-fA-F-]+/)([^\s\"'?#]+)")


def redact_sensitive_urls(message: str) -> str:
    """Mask bearer secrets in payment callback URLs before log emission."""
    return _MPESA_CALLBACK_SECRET_RE.sub(r"\1[REDACTED]", message)


class CallbackSecretRedactionFilter(logging.Filter):
    """Logging filter that scrubs embedded callback secrets from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_sensitive_urls(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_sensitive_urls(a) if isinstance(a, str) else a for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_sensitive_urls(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


class JsonLogFormatter(logging.Formatter):
    """Structured JSON formatter that avoids leaking internal secrets."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive_urls(record.getMessage()),
        }
        request_id = getattr(record, "request_id", None)
        if request_id is not None:
            payload["request_id"] = request_id
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    redaction_filter = CallbackSecretRedactionFilter()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    handler.addFilter(redaction_filter)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(level.upper())

    for access_logger_name in ("uvicorn.access", "httpx"):
        access_logger = logging.getLogger(access_logger_name)
        access_logger.addFilter(redaction_filter)
