import time

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nexora_coordinator.core.logger import get_logger

PROCESS_TIME_HEADER = "X-Process-Time-Ms"
_log = get_logger("nexora_coordinator.performance")


class PerformanceMiddleware:
    """Reports processing time on every response and flags requests slower than the threshold."""

    def __init__(self, app: ASGIApp, slow_threshold_ms: int) -> None:
        self.app = app
        self._slow_threshold_ms = slow_threshold_ms

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()

        async def send_with_timing(message: Message) -> None:
            if message["type"] == "http.response.start":
                elapsed_ms = (time.perf_counter() - started) * 1000
                MutableHeaders(scope=message)[PROCESS_TIME_HEADER] = f"{elapsed_ms:.2f}"
                if elapsed_ms >= self._slow_threshold_ms:
                    _log.warning(
                        "http.slow_request",
                        method=scope["method"],
                        path=scope["path"],
                        processing_time_ms=round(elapsed_ms, 2),
                    )
            await send(message)

        await self.app(scope, receive, send_with_timing)
