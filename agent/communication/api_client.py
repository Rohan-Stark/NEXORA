from typing import Any
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from nexora_agent import __version__
from nexora_agent.communication.models import (
    HeartbeatRequest,
    HeartbeatResponse,
    LogBatchRequest,
    LogBatchResult,
    RegistrationRequest,
    RegistrationResponse,
    ResultRequest,
    StartedRequest,
)
from nexora_agent.exceptions import (
    ApiError,
    AuthenticationRejected,
    CoordinatorUnavailable,
)
from nexora_agent.logging import bind_request_id, get_logger

CORRELATION_HEADER = "X-Correlation-Id"
_TRANSIENT_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})
_log = get_logger(__name__)


class ApiClient:
    """Single-attempt HTTP client for the coordinator; callers decide how to retry (`retry_async`)."""

    def __init__(
        self,
        base_url: str,
        join_token: SecretStr,
        *,
        connect_timeout: float = 5.0,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._join_token = join_token
        self._node_token: SecretStr | None = None
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(timeout, connect=connect_timeout),
            headers={"User-Agent": f"nexora-agent/{__version__}", "Accept": "application/json"},
            transport=transport,
        )

    def set_node_token(self, token: SecretStr | None) -> None:
        self._node_token = token

    @property
    def has_node_token(self) -> bool:
        return self._node_token is not None

    async def aclose(self) -> None:
        await self._client.aclose()

    async def register(self, request: RegistrationRequest) -> RegistrationResponse:
        body = await self._request(
            "register", "POST", "/nodes/register", self._join_token, request.model_dump(mode="json")
        )
        return self._parse("register", RegistrationResponse, body)

    async def send_heartbeat(self, request: HeartbeatRequest) -> HeartbeatResponse:
        """Heartbeat and task poll in one exchange: assignments ride the response (DM-0013)."""
        body = await self._request(
            "heartbeat", "POST", "/nodes/heartbeat", self._node(), request.model_dump(mode="json")
        )
        return self._parse("heartbeat", HeartbeatResponse, body)

    async def send_logs(self, task_id: UUID, batch: LogBatchRequest) -> LogBatchResult:
        body = await self._request(
            "logs", "POST", f"/tasks/{task_id}/logs", self._node(), batch.model_dump(mode="json")
        )
        return self._parse("logs", LogBatchResult, body)

    async def report_started(self, task_id: UUID, request: StartedRequest) -> None:
        await self._request(
            "started",
            "POST",
            f"/tasks/{task_id}/started",
            self._node(),
            request.model_dump(mode="json"),
        )

    async def report_result(self, task_id: UUID, request: ResultRequest) -> None:
        await self._request(
            "result", "POST", f"/tasks/{task_id}/result", self._node(), request.to_payload()
        )

    def _node(self) -> SecretStr:
        if self._node_token is None:
            raise AuthenticationRejected(
                "the node is not registered", status_code=401, error_code="not_registered"
            )
        return self._node_token

    @staticmethod
    def _parse[M: BaseModel](operation: str, model: type[M], body: Any) -> M:
        try:
            return model.model_validate(body)
        except ValidationError as error:
            raise ApiError(
                f"the coordinator's {operation} response does not match the contract",
                status_code=200,
                error_code="invalid_response",
                problems=[item["loc"] for item in error.errors(include_input=False)],
            ) from error

    async def _request(
        self, operation: str, method: str, path: str, token: SecretStr, payload: dict[str, Any]
    ) -> Any:
        request_id = str(uuid4())
        headers = {
            "Authorization": f"Bearer {token.get_secret_value()}",
            CORRELATION_HEADER: request_id,
        }
        with bind_request_id(request_id):
            try:
                response = await self._client.request(method, path, json=payload, headers=headers)
            except httpx.TimeoutException as error:
                _log.warning("api.timeout", operation=operation, path=path)
                raise CoordinatorUnavailable(
                    f"{operation} request timed out", reason="timeout", operation=operation
                ) from error
            except httpx.TransportError as error:
                _log.warning("api.unreachable", operation=operation, error=type(error).__name__)
                raise CoordinatorUnavailable(
                    f"the coordinator is unreachable ({type(error).__name__})",
                    reason="unreachable",
                    operation=operation,
                ) from error
            return self._handle(operation, response)

    @staticmethod
    def _handle(operation: str, response: httpx.Response) -> Any:
        status = response.status_code
        if 200 <= status < 300:
            if not response.content:
                return None
            try:
                return response.json()
            except ValueError as error:
                raise ApiError(
                    f"the coordinator's {operation} response is not JSON",
                    status_code=status,
                    error_code="invalid_response",
                ) from error
        code, message, correlation = _error_fields(response)
        if status in _TRANSIENT_STATUSES:
            raise CoordinatorUnavailable(
                f"the coordinator answered {status} to {operation}",
                reason="server_error",
                status_code=status,
                error_code=code,
                operation=operation,
            )
        detail = f"{operation} was rejected with {status}: {message or code or 'no detail'}"
        error_type = AuthenticationRejected if status == 401 else ApiError
        raise error_type(detail, status_code=status, error_code=code, correlation_id=correlation)


def _error_fields(response: httpx.Response) -> tuple[str | None, str | None, str | None]:
    try:
        error = response.json()["error"]
        return (
            str(error.get("code")) if error.get("code") else None,
            str(error.get("message")) if error.get("message") else None,
            str(error["correlation_id"]) if error.get("correlation_id") else None,
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return None, None, response.headers.get(CORRELATION_HEADER)
