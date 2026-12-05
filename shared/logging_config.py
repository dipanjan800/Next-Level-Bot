"""Structured JSON/console logging configuration with secret redaction.

Routes both structlog loggers and standard library logging through a shared
structlog ProcessorFormatter pipeline per docs/RULES.md Section 5.
"""

from __future__ import annotations

import logging
import os
import re
import sys
from typing import TextIO

import structlog
from structlog.types import EventDict, Processor, WrappedLogger

__all__ = [
    "LOG_FORMAT_ENV_VAR",
    "REDACTED_VALUE",
    "SENSITIVE_KEY_TOKENS",
    "configure_logging",
    "get_logger",
    "redact_sensitive_fields",
]

LOG_FORMAT_ENV_VAR = "LOG_FORMAT"
_CONSOLE_FORMAT = "console"
REDACTED_VALUE = "[REDACTED]"

SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
    "api_key",
    "api_secret",
    "totp",
    "otp",
    "secret",
    "password",
    "passwd",
    "token",
    "jwt",
    "authorization",
    "service_role",
    "dsn",
    "supabase_db_url",
    "supabase_service_key",
)

_PG_URI_PATTERN = re.compile(r"postgresql(?:\+\w+)?://[^\s\"']+")
_SB_SECRET_PATTERN = re.compile(r"sb_secret_[A-Za-z0-9_-]+")
_BEARER_PATTERN = re.compile(r"Bearer\s+[A-Za-z0-9._-]+", re.IGNORECASE)


def _is_sensitive_key(key: str) -> bool:
    """Return True if a log field name contains a sensitive token."""
    lowered = key.lower()
    return any(token in lowered for token in SENSITIVE_KEY_TOKENS)


def _sanitize_value(value: object) -> object:
    """Recursively mask inline credential patterns and nested sensitive dicts."""
    if isinstance(value, str):
        masked = _PG_URI_PATTERN.sub(REDACTED_VALUE, value)
        masked = _SB_SECRET_PATTERN.sub(REDACTED_VALUE, masked)
        return _BEARER_PATTERN.sub(REDACTED_VALUE, masked)
    if isinstance(value, dict):
        return {
            str(k): REDACTED_VALUE if _is_sensitive_key(str(k)) else _sanitize_value(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_sanitize_value(item) for item in value]
    return value


def redact_sensitive_fields(
    _logger: WrappedLogger,
    _method_name: str,
    event_dict: EventDict,
) -> EventDict:
    """Structlog processor redacting sensitive keys and inline credential strings."""
    for key in list(event_dict.keys()):
        if key.startswith("_"):
            continue
        if _is_sensitive_key(key):
            event_dict[key] = REDACTED_VALUE
        else:
            event_dict[key] = _sanitize_value(event_dict[key])
    return event_dict


def _resolve_json_format(json_format: bool | None) -> bool:
    """Resolve JSON vs console rendering from explicit flag or LOG_FORMAT env."""
    if json_format is not None:
        return json_format
    return os.environ.get(LOG_FORMAT_ENV_VAR, "json").strip().lower() != _CONSOLE_FORMAT


def configure_logging(
    json_format: bool | None = None,
    *,
    level: int = logging.INFO,
    stream: TextIO | None = None,
) -> None:
    """Configure structlog and stdlib root logging idempotently."""
    use_json = _resolve_json_format(json_format)

    shared_processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        redact_sensitive_fields,
    ]

    renderer: Processor = (
        structlog.processors.JSONRenderer() if use_json else structlog.dev.ConsoleRenderer()
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )

    handler = logging.StreamHandler(stream if stream is not None else sys.stdout)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(level)

    structlog.reset_defaults()
    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=False,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Return a typed structlog stdlib BoundLogger for the given module name."""
    return structlog.stdlib.get_logger(name)
