import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

# Redact bearer callback secrets embedded in M-Pesa and Pesapal webhook paths across log streams.
_PAYMENT_CALLBACK_SECRET_RE = re.compile(
    r"(/payments/callbacks/(?:mpesa|pesapal)/[0-9a-fA-F-]+/)([^\s\"'?#]+)"
)
_MPESA_CALLBACK_SECRET_RE = _PAYMENT_CALLBACK_SECRET_RE


def redact_sensitive_urls(message: str) -> str:
    """Mask bearer secrets in payment callback URLs before log emission."""
    return _PAYMENT_CALLBACK_SECRET_RE.sub(r"\1[REDACTED]", message)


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
        if record.exc_info and not record.exc_text:
            record.exc_text = redact_sensitive_urls(
                logging.Formatter().formatException(record.exc_info)
            )
        elif isinstance(record.exc_text, str):
            record.exc_text = redact_sensitive_urls(record.exc_text)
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
        if record.exc_info:
            payload["exception"] = redact_sensitive_urls(self.formatException(record.exc_info))
        elif record.exc_text:
            payload["exception"] = redact_sensitive_urls(record.exc_text)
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

    for logger_name in (
        "uvicorn.access",
        "uvicorn.error",
        "httpx",
        "httpcore",
        "fastapi",
        "starlette",
    ):
        target_logger = logging.getLogger(logger_name)
        target_logger.addFilter(redaction_filter)
