"""Structured Google Cloud Logging formatter with OTel trace correlation & PII scrubbing.

Emits single-line JSON payloads matching Cloud Logging's structured log schema
(`severity`, `logging.googleapis.com/trace`, `logging.googleapis.com/spanId`,
`logging.googleapis.com/trace_sampled`) so logs jump directly to traces in
Cloud Trace / Cloud Monitoring.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from opentelemetry import trace

_SECRET_AND_PII_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"AIza[0-9A-Za-z_-]{20,}"), "[REDACTED_GCP_API_KEY]"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._-]+"), "Bearer [REDACTED_TOKEN]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
    (re.compile(r"\+?\d[\d\s-]{8,15}\d"), "[REDACTED_PHONE]"),
)

_SENSITIVE_FIELD_NAMES = frozenset(
    {"api_key", "authorization", "token", "secret", "password", "contact_phone", "phone", "email"}
)

_RESERVED_LOG_RECORD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)


def redact_sensitive_data(value: Any) -> Any:
    """Recursively scrubs secrets, emails, and phone numbers from log/telemetry payloads."""
    if isinstance(value, str):
        redacted = value
        for pattern, replacement in _SECRET_AND_PII_PATTERNS:
            redacted = pattern.sub(replacement, redacted)
        return redacted
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if key_str.lower() in _SENSITIVE_FIELD_NAMES:
                cleaned[key_str] = "[REDACTED]"
            else:
                cleaned[key_str] = redact_sensitive_data(v)
        return cleaned
    if isinstance(value, list):
        return [redact_sensitive_data(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_sensitive_data(item) for item in value)
    return value


class CloudJsonFormatter(logging.Formatter):
    """Formats log records as Cloud Logging-compatible structured JSON."""

    def __init__(self, project_id: str | None = None) -> None:
        super().__init__()
        self._project_id = project_id or os.getenv("GOOGLE_CLOUD_PROJECT")

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "message": redact_sensitive_data(record.getMessage()),
        }

        span = trace.get_current_span()
        span_ctx = span.get_span_context() if span else None
        if span_ctx and span_ctx.is_valid:
            trace_hex = format(span_ctx.trace_id, "032x")
            span_hex = format(span_ctx.span_id, "016x")
            payload["logging.googleapis.com/trace"] = (
                f"projects/{self._project_id}/traces/{trace_hex}"
                if self._project_id
                else trace_hex
            )
            payload["logging.googleapis.com/spanId"] = span_hex
            payload["logging.googleapis.com/trace_sampled"] = bool(
                span_ctx.trace_flags.sampled
            )

        extras = {
            k: redact_sensitive_data(v)
            for k, v in record.__dict__.items()
            if k not in _RESERVED_LOG_RECORD_ATTRS and not k.startswith("_")
        }
        if extras:
            payload["context"] = extras

        if record.exc_info:
            payload["exception"] = redact_sensitive_data(
                self.formatException(record.exc_info)
            )

        return json.dumps(payload, default=str)


def configure_logging(
    *,
    level: str = "INFO",
    json_output: bool = True,
    project_id: str | None = None,
) -> None:
    """Configures root logger once for structured Cloud Logging or readable local output."""
    root_logger = logging.getLogger("ngo_supply_agent")
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    root_logger.propagate = False

    if root_logger.handlers:
        root_logger.handlers.clear()

    handler = logging.StreamHandler()
    if json_output:
        handler.setFormatter(CloudJsonFormatter(project_id=project_id))
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
    root_logger.addHandler(handler)
