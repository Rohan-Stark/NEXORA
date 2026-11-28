import logging
import re
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any, TextIO

import structlog
from structlog.contextvars import bind_contextvars, bound_contextvars, clear_contextvars
from structlog.typing import EventDict, Processor, WrappedLogger

SERVICE_NAME = "nexora-agent"
REDACTED = "[redacted]"
CONTEXT_FIELDS = ("node_id", "node_name", "task_id", "request_id")
_SENSITIVE_KEY = re.compile(
    r"token|secret|password|passwd|authorization|api[_-]?key|credential", re.IGNORECASE
)


def _timestamp(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    event_dict["timestamp"] = (
        datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    )
    return event_dict


def _context_fields(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    """Every record carries the same context keys so log queries do not depend on call sites."""
    event_dict["service_name"] = SERVICE_NAME
    for field in CONTEXT_FIELDS:
        event_dict.setdefault(field, None)
    return event_dict


def _redact_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: REDACTED if _SENSITIVE_KEY.search(str(key)) else _redact_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [_redact_value(item) for item in value]
    return value


def _redact(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    # Safety net: secrets are masked even when a caller logs them by mistake.
    for key in list(event_dict):
        if key != "event" and _SENSITIVE_KEY.search(key):
            event_dict[key] = REDACTED
        else:
            event_dict[key] = _redact_value(event_dict[key])
    return event_dict


def configure_logging(level: str, stream: TextIO | None = None) -> None:
    """Route structlog and stdlib logging to one JSON line per record."""
    shared: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        _timestamp,
        _context_fields,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        _redact,
    ]
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.JSONRenderer(),
        ],
    )
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(formatter)
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    # Per-request transport chatter is reported by the agent's own request logging.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.stdlib.get_logger(name)


def bind_log_context(**fields: Any) -> None:
    bind_contextvars(**fields)


def clear_log_context() -> None:
    clear_contextvars()


def bind_task(task_id: str, attempt: int) -> None:
    bind_contextvars(task_id=task_id, attempt=attempt)


@contextmanager
def bind_request_id(request_id: str) -> Iterator[None]:
    with bound_contextvars(request_id=request_id):
        yield
