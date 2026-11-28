from typing import Any

from nexora_coordinator.schemas.common import ErrorResponse

_ERRORS: dict[int, str] = {
    400: "Malformed request body",
    401: "Missing or invalid token",
    403: "Token valid but not permitted for this resource",
    404: "Resource not found",
    409: "Conflict with the current state",
    413: "Payload too large",
    422: "Validation error",
    503: "A required dependency is unavailable",
}


def error_responses(*codes: int) -> dict[int | str, dict[str, Any]]:
    """OpenAPI documentation of the standard error envelope for the given status codes."""
    return {code: {"model": ErrorResponse, "description": _ERRORS[code]} for code in codes}
