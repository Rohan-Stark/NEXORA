import asyncio
from typing import Any

import sqlalchemy.exc
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nexora_coordinator.core.exceptions import DomainError, MalformedRequest, ServiceUnavailable
from nexora_coordinator.core.logger import get_correlation_id, get_logger

_log = get_logger(__name__)
_OUTAGE_ERRORS: tuple[type[BaseException], ...] = (
    sqlalchemy.exc.OperationalError,
    sqlalchemy.exc.InterfaceError,
    sqlalchemy.exc.TimeoutError,
    ConnectionError,
    OSError,
    asyncio.TimeoutError,
)


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    content: dict[str, Any] = {"code": code, "message": message}
    if details:
        content["details"] = details
    content["correlation_id"] = get_correlation_id()
    return JSONResponse({"error": content}, status_code=status_code, headers=headers)


def domain_error_response(exc: DomainError) -> JSONResponse:
    return error_response(exc.status_code, exc.code, exc.message, exc.details, exc.headers)


async def domain_error_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, DomainError):
        raise exc
    return domain_error_response(exc)


async def validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        raise exc
    errors = exc.errors()
    malformed = any(
        issue["type"] == "json_invalid"
        or (
            issue["type"] in {"model_attributes_type", "model_type"}
            and tuple(issue["loc"]) == ("body",)
        )
        for issue in errors
    )
    if malformed:
        return domain_error_response(
            MalformedRequest("The request body is not valid JSON or not a JSON object")
        )
    details = [
        {
            "field": ".".join(str(part) for part in error["loc"][1:]) or None,
            "problem": str(error["msg"]).removeprefix("Value error, "),
        }
        for error in errors
    ]
    return error_response(422, "VALIDATION_ERROR", "Request validation failed", details)


async def http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        raise exc
    codes = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}
    message = {404: "The requested resource was not found", 405: "Method not allowed"}.get(
        exc.status_code, "The request could not be processed"
    )
    headers = dict(exc.headers) if exc.headers else None
    return error_response(
        exc.status_code, codes.get(exc.status_code, "HTTP_ERROR"), message, None, headers
    )


def is_dependency_outage(exc: BaseException) -> bool:
    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(cause, _OUTAGE_ERRORS) or getattr(cause, "severity", None) == "FATAL":
            return True
        if isinstance(cause, sqlalchemy.exc.DBAPIError) and cause.connection_invalidated:
            return True
        cause = cause.__cause__
    return False


class ErrorHandlingMiddleware:
    """Last line of defence: turns anything uncaught into the standard error envelope.

    It sits inside the logging and request-id middleware so 500 and 503 responses are still
    logged and carry the correlation id.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def track_start(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, track_start)
        except DomainError as error:
            if started:
                raise
            await domain_error_response(error)(scope, receive, send)
        except Exception as error:
            if started:
                raise
            if is_dependency_outage(error):
                _log.error("http.dependency_unavailable", error_type=type(error).__name__)
                await domain_error_response(ServiceUnavailable())(scope, receive, send)
                return
            _log.exception("http.unhandled_error")
            await error_response(500, "INTERNAL_ERROR", "An unexpected error occurred")(
                scope, receive, send
            )
