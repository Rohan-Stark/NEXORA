"""Execution events: what the execution plane did for one task, in order."""

import contextlib
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from nexora_agent.logging.records import LogLevel

MAX_EVENTS = 64


class EventKind(StrEnum):
    STATE = "state"
    IMAGE = "image"
    CONTAINER = "container"
    LOGS = "logs"
    LIMIT = "limit"
    WATCHDOG = "watchdog"
    CLEANUP = "cleanup"
    FAILURE = "failure"


@dataclass(frozen=True, slots=True)
class ExecutionEvent:
    at: datetime
    kind: EventKind
    message: str
    level: LogLevel = LogLevel.INFO
    data: Mapping[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "at": self.at.isoformat(),
            "kind": self.kind.value,
            "level": self.level.value,
            "message": self.message,
            **({"data": dict(self.data)} if self.data else {}),
        }


class ExecutionEventLog:
    """Bounded event history for one execution; listeners receive each event as it happens.

    The runtime forwards events to the task's log stream so an operator sees the platform's side of
    the story next to the task's own output.
    """

    def __init__(self, listener: Callable[[ExecutionEvent], None] | None = None) -> None:
        self._events: deque[ExecutionEvent] = deque(maxlen=MAX_EVENTS)
        self._listeners: list[Callable[[ExecutionEvent], None]] = [listener] if listener else []
        self.dropped = 0

    def add_listener(self, listener: Callable[[ExecutionEvent], None]) -> None:
        self._listeners.append(listener)

    def emit(
        self,
        kind: EventKind,
        message: str,
        level: LogLevel = LogLevel.INFO,
        **data: Any,
    ) -> ExecutionEvent:
        event = ExecutionEvent(datetime.now(UTC), kind, message, level, data)
        if len(self._events) == self._events.maxlen:
            self.dropped += 1
        self._events.append(event)
        for listener in self._listeners:
            with contextlib.suppress(Exception):  # an observer must never break an execution
                listener(event)
        return event

    def snapshot(self) -> list[ExecutionEvent]:
        return list(self._events)

    def to_json(self) -> list[dict[str, Any]]:
        return [event.to_json() for event in self._events]
