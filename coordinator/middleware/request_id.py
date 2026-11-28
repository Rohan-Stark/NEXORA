import re
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nexora_coordinator.core.logger import bind_correlation_id

CORRELATION_HEADER = "X-Correlation-Id"
API_VERSION_HEADER = "X-Nexora-API-Version"
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class RequestIdMiddleware:
    """Accepts or generates the correlation id, binds it to the log context and echoes it."""

    def __init__(self, app: ASGIApp, api_version: str) -> None:
        self.app = app
        self._api_version = api_version

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = Headers(scope=scope).get(CORRELATION_HEADER)
        correlation_id = incoming if incoming and _VALID_ID.match(incoming) else str(uuid4())
        bind_correlation_id(correlation_id)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers[CORRELATION_HEADER] = correlation_id
                headers[API_VERSION_HEADER] = self._api_version
            await send(message)

        await self.app(scope, receive, send_with_headers)
