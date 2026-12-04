import asyncio
import contextlib
import json
from collections.abc import Callable
from typing import Any

from nexora_agent.logging.logger import get_logger

_log = get_logger(__name__)
_REASONS = {200: "OK", 404: "Not Found", 405: "Method Not Allowed", 503: "Service Unavailable"}
_MAX_HEADER_LINES = 64
_READ_TIMEOUT_SECONDS = 5.0


class HealthServer:
    """Read-only runtime health on a loopback port (DM-0027). It accepts no commands.

    `GET /health` answers 200 while the node is operating and 503 otherwise; `GET /metrics` returns
    the runtime counters.
    """

    def __init__(
        self,
        host: str,
        port: int,
        health: Callable[[], dict[str, Any]],
        metrics: Callable[[], dict[str, int]],
    ) -> None:
        self._host = host
        self._requested_port = port
        self._health = health
        self._metrics = metrics
        self._server: asyncio.Server | None = None

    @property
    def port(self) -> int:
        if self._server is None or not self._server.sockets:
            return self._requested_port
        return int(self._server.sockets[0].getsockname()[1])

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle, self._host, self._requested_port)
        _log.info("health.listening", host=self._host, port=self.port)
        return self.port

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            status, body = await asyncio.wait_for(self._respond(reader), _READ_TIMEOUT_SECONDS)
            payload = json.dumps(body, default=str).encode()
            head = (
                f"HTTP/1.1 {status} {_REASONS[status]}\r\n"
                "Content-Type: application/json\r\n"
                f"Content-Length: {len(payload)}\r\n"
                "Cache-Control: no-store\r\n"
                "Connection: close\r\n\r\n"
            ).encode()
            writer.write(head + payload)
            await writer.drain()
        except (TimeoutError, ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await writer.wait_closed()

    async def _respond(self, reader: asyncio.StreamReader) -> tuple[int, dict[str, Any]]:
        request_line = (await reader.readline()).decode("latin-1").strip()
        for _ in range(_MAX_HEADER_LINES):
            if (await reader.readline()).strip() == b"":
                break
        parts = request_line.split(" ")
        if len(parts) != 3:
            return 404, {"error": "not_found"}
        method, target, _ = parts
        if method != "GET":
            return 405, {"error": "method_not_allowed"}
        path = target.split("?", 1)[0]
        if path in ("/", "/health"):
            report = self._health()
            status = 200 if report["status"] == "ok" else 503
            if path == "/":
                return status, {**report, "endpoints": ["/health", "/metrics"]}
            return status, report
        if path == "/metrics":
            return 200, self._metrics()
        return 404, {"error": "not_found"}
