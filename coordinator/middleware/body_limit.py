import re

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nexora_coordinator.core.exceptions import PayloadTooLarge
from nexora_coordinator.middleware.error_handling import domain_error_response

_LOG_BATCH_PATH = re.compile(r"^/tasks/[^/]+/logs$")
_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})


class _BodyTooLarge(BaseException):
    """Raised from `receive` once the streamed body exceeds the limit."""


class BodyLimitMiddleware:
    """Rejects oversized request bodies: 1 MiB by default, a smaller limit for log batches."""

    def __init__(self, app: ASGIApp, default_limit: int, log_batch_limit: int) -> None:
        self.app = app
        self._default_limit = default_limit
        self._log_batch_limit = log_batch_limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in _BODY_METHODS:
            await self.app(scope, receive, send)
            return
        limit = (
            self._log_batch_limit if _LOG_BATCH_PATH.match(scope["path"]) else self._default_limit
        )
        rejection = domain_error_response(
            PayloadTooLarge(f"The request body exceeds {limit} bytes")
        )
        declared = Headers(scope=scope).get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > limit:
            await rejection(scope, receive, send)
            return
        received = 0
        started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _BodyTooLarge
            return message

        async def track_start(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, track_start)
        except _BodyTooLarge:
            if started:
                raise
            await rejection(scope, receive, send)
