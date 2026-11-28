import time

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nexora_coordinator.core.logger import get_correlation_id, get_logger

_log = get_logger("nexora_coordinator.http")


class AccessLogMiddleware:
    """One structured line per request with request_id, method, path, status and processing time."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        status = 500

        async def capture_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, capture_status)
        finally:
            log = _log.error if status >= 500 else _log.info
            log(
                "http.request",
                request_id=get_correlation_id(),
                method=scope["method"],
                path=scope["path"],
                status=status,
                processing_time_ms=round((time.perf_counter() - started) * 1000, 2),
            )
