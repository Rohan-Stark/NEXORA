from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from nexora_coordinator.core.exceptions import DomainError
from nexora_coordinator.middleware.access_log import AccessLogMiddleware
from nexora_coordinator.middleware.body_limit import BodyLimitMiddleware
from nexora_coordinator.middleware.error_handling import (
    ErrorHandlingMiddleware,
    domain_error_handler,
    http_exception_handler,
    validation_error_handler,
)
from nexora_coordinator.middleware.performance import PerformanceMiddleware
from nexora_coordinator.middleware.request_id import RequestIdMiddleware
from nexora_coordinator.middleware.security_headers import SecurityHeadersMiddleware


def install_http_layer(
    app: FastAPI,
    *,
    api_version: str,
    slow_threshold_ms: int,
    default_body_limit: int,
    log_batch_body_limit: int,
) -> None:
    """Register the error handlers and the middleware stack.

    Middleware is added innermost first: the request id wraps everything, then access logging,
    timing and error handling, with the body limit closest to the application.
    """
    app.add_exception_handler(DomainError, domain_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)

    app.add_middleware(
        BodyLimitMiddleware,
        default_limit=default_body_limit,
        log_batch_limit=log_batch_body_limit,
    )
    app.add_middleware(ErrorHandlingMiddleware)
    app.add_middleware(PerformanceMiddleware, slow_threshold_ms=slow_threshold_ms)
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestIdMiddleware, api_version=api_version)
