from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nexora_agent.execution.result import ExecutionResult


class AgentError(Exception):
    """Base of every error the agent raises on purpose; carries a stable code and structured context."""

    code = "agent_error"
    retryable = False

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        retryable: bool | None = None,
        **context: Any,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if retryable is not None:
            self.retryable = retryable
        self.context: dict[str, Any] = context

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "context": dict(self.context),
        }


class ConfigurationError(AgentError):
    code = "configuration_invalid"


class UnsupportedPlatform(AgentError):
    code = "platform_unsupported"


class LocalStoreError(AgentError):
    code = "local_store_error"


class AgentAlreadyRunning(LocalStoreError):
    code = "agent_already_running"


class StateTransitionError(AgentError):
    code = "illegal_state_transition"


class CoordinatorUnavailable(AgentError):
    """The coordinator could not be reached or answered with a transient server-side failure."""

    code = "coordinator_unavailable"
    retryable = True


class ApiError(AgentError):
    """The coordinator answered and refused the request; retrying the same request will not help."""

    code = "api_rejected"

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        error_code: str | None = None,
        correlation_id: str | None = None,
        **context: Any,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_code=error_code,
            correlation_id=correlation_id,
            **context,
        )
        self.status_code = status_code
        self.error_code = error_code
        self.correlation_id = correlation_id


class AuthenticationRejected(ApiError):
    """HTTP 401: the credentials in use are not (or no longer) valid."""

    code = "authentication_rejected"


class RegistrationFailure(AgentError):
    code = "registration_failed"


class HeartbeatFailure(AgentError):
    code = "heartbeat_failed"
    retryable = True


class TaskValidationFailure(AgentError):
    code = "task_invalid"


class ExecutionFailure(AgentError):
    """A command could not be started or supervised; maps to a `start_failed` result.

    An engine that already built the full result (failure category, container metadata) attaches it.
    """

    code = "execution_failed"

    def __init__(
        self,
        message: str,
        *,
        result: "ExecutionResult | None" = None,
        code: str | None = None,
        retryable: bool | None = None,
        **context: Any,
    ) -> None:
        super().__init__(message, code=code, retryable=retryable, **context)
        self.result = result
