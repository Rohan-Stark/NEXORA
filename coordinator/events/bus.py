from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable

from nexora_coordinator.core.logger import get_logger
from nexora_coordinator.events.types import DomainEvent

EventHandler = Callable[[DomainEvent], Awaitable[None]]

_log = get_logger(__name__)


class EventPublisher:
    """In-process publisher. A failing handler never affects the already committed transaction."""

    def __init__(self) -> None:
        self._handlers: dict[type[DomainEvent], list[EventHandler]] = defaultdict(list)
        self._global: list[EventHandler] = []

    def subscribe(self, event_type: type[DomainEvent], handler: EventHandler) -> None:
        self._handlers[event_type].append(handler)

    def subscribe_all(self, handler: EventHandler) -> None:
        self._global.append(handler)

    async def publish(self, events: Iterable[DomainEvent]) -> None:
        for event in events:
            for handler in [*self._global, *self._handlers.get(type(event), [])]:
                try:
                    await handler(event)
                except Exception:
                    _log.exception("event.handler_failed", event_name=event.name)


async def log_event(event: DomainEvent) -> None:
    _log.info(event.name, **event.payload())
