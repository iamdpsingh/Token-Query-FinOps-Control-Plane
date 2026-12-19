"""Structured JSON logging with mandatory correlation IDs and secret/prompt redaction."""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import MutableMapping
from enum import StrEnum
from typing import Any, TextIO

import structlog

_REDACTED = "[REDACTED]"

_SENSITIVE_FIELD_NAMES = frozenset(
    {
        "authorization",
        "api_key",
        "admin_api_key",
        "secret",
        "password",
        "token",
        "access_token",
        "messages",
        "prompt",
        "completion",
        "content",
        "raw_sql",
    }
)

_SECRET_PATTERN = re.compile(
    r"(Bearer\s+[A-Za-z0-9_\-\.]+|fcp_(?:live|admin)_[A-Za-z0-9_\-]+)",
    re.IGNORECASE,
)


class EntryPoint(StrEnum):
    HTTP_GATEWAY = "http_gateway"
    HTTP_SQL = "http_sql"
    HTTP_ADMIN = "http_admin"
    LEDGER_WORKER = "ledger_worker"
    CLI_EVAL = "cli_eval"
    CLI_BENCHMARK = "cli_benchmark"


def _scrub_value(value: Any) -> Any:
    if isinstance(value, str):
        return _SECRET_PATTERN.sub(_REDACTED, value)
    if isinstance(value, dict):
        return {
            k: (_REDACTED if str(k).lower() in _SENSITIVE_FIELD_NAMES else _scrub_value(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_scrub_value(item) for item in value]
    return value


def redact_sensitive_fields(
    _logger: Any,
    _method_name: str,
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    """Strip sensitive keys and embedded API tokens before JSON serialization."""
    for key in list(event_dict.keys()):
        if key.lower() in _SENSITIVE_FIELD_NAMES:
            event_dict[key] = _REDACTED
        else:
            event_dict[key] = _scrub_value(event_dict[key])
    return event_dict


def configure_logging(*, stream: TextIO | None = None, level: str = "INFO") -> None:
    """Configure single-line structured JSON logging for all entry points."""
    target_stream = stream if stream is not None else sys.stdout
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.add_log_level,
            redact_sensitive_fields,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        logger_factory=structlog.PrintLoggerFactory(file=target_stream),
        cache_logger_on_first_use=False,
    )


def bind_run_logger(
    *,
    entry_point: EntryPoint,
    request_id: str,
    tenant_id: str | None = None,
) -> structlog.typing.FilteringBoundLogger:
    """Return a bound logger carrying mandatory entry_point and request_id fields."""
    logger: structlog.typing.FilteringBoundLogger = structlog.get_logger()
    fields: dict[str, Any] = {
        "entry_point": entry_point.value,
        "request_id": request_id,
    }
    if tenant_id is not None:
        fields["tenant_id"] = tenant_id
    return logger.bind(**fields)
