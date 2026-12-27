from typing import Any


class DomainError(Exception):
    """Base for every error that maps to a documented API error code."""

    status_code = 500
    code = "INTERNAL_ERROR"

    def __init__(
        self,
        message: str,
        *,
        details: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details
        self.headers = headers


class MalformedRequest(DomainError):
    status_code = 400
    code = "MALFORMED_REQUEST"


class AuthenticationRequired(DomainError):
    status_code = 401
    code = "AUTHENTICATION_REQUIRED"

    def __init__(self, message: str = "Authentication is required") -> None:
        super().__init__(message, headers={"WWW-Authenticate": "Bearer"})


class InvalidToken(DomainError):
    status_code = 401
    code = "INVALID_TOKEN"

    def __init__(self, message: str = "The token is not valid for this endpoint") -> None:
        super().__init__(message, headers={"WWW-Authenticate": "Bearer"})


class Forbidden(DomainError):
    status_code = 403
    code = "FORBIDDEN"


class NotFoundError(DomainError):
    status_code = 404
    code = "NOT_FOUND"


class NodeNotFound(NotFoundError):
    code = "NODE_NOT_FOUND"

    def __init__(self) -> None:
        super().__init__("Node not found")


class TaskNotFound(NotFoundError):
    code = "TASK_NOT_FOUND"

    def __init__(self) -> None:
        super().__init__("Task not found")


class ExplanationNotFound(NotFoundError):
    code = "EXPLANATION_NOT_FOUND"

    def __init__(self) -> None:
        super().__init__("No placement decision has been recorded for this task")


class InviteNotFound(NotFoundError):
    code = "INVITE_NOT_FOUND"

    def __init__(self) -> None:
        super().__init__("Connect invite not found")


class ConflictError(DomainError):
    status_code = 409
    code = "CONFLICT"


class InviteExpired(ConflictError):
    code = "INVITE_EXPIRED"

    def __init__(self) -> None:
        super().__init__("This connect invite has expired")


class InvalidStateTransition(ConflictError):
    code = "INVALID_STATE_TRANSITION"

    def __init__(self, current_status: str, message: str | None = None) -> None:
        super().__init__(
            message or f"The operation is not valid while the status is '{current_status}'",
            details=[{"current_status": current_status}],
        )
        self.current_status = current_status


class StaleAttempt(ConflictError):
    code = "STALE_ATTEMPT"

    def __init__(self) -> None:
        super().__init__("The attempt is not the task's current attempt")


class IdempotencyKeyReused(ConflictError):
    code = "IDEMPOTENCY_KEY_REUSED"

    def __init__(self) -> None:
        super().__init__("The idempotency key was already used with a different request")


class PlacementConflict(ConflictError):
    """The node no longer satisfies the placement at commit time (scheduler retries next tick)."""

    code = "PLACEMENT_CONFLICT"

    def __init__(self, violations: list[str]) -> None:
        super().__init__(
            "The node cannot accept the task: " + ", ".join(violations),
            details=[{"violations": violations}],
        )
        self.violations = violations


class PayloadTooLarge(DomainError):
    status_code = 413
    code = "PAYLOAD_TOO_LARGE"


class ValidationFailed(DomainError):
    status_code = 422
    code = "VALIDATION_ERROR"

    def __init__(
        self, message: str = "Request validation failed", *, field: str, problem: str
    ) -> None:
        super().__init__(message, details=[{"field": field, "problem": problem}])


class ServiceUnavailable(DomainError):
    status_code = 503
    code = "SERVICE_UNAVAILABLE"

    def __init__(self, message: str = "A required dependency is unavailable") -> None:
        super().__init__(message)
