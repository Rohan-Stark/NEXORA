from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
import pytest_asyncio
from agent_support import (
    JOIN_TOKEN,
    NODE_TOKEN,
    Reply,
    ScriptedCoordinator,
    error_body,
    heartbeat_reply,
    register_reply,
    scripted_coordinator,
    unused_port,
)
from pydantic import SecretStr

from nexora_agent.communication import ApiClient
from nexora_agent.communication.models import (
    HeartbeatRequest,
    LogBatchRequest,
    LogEntryWire,
    RegistrationRequest,
    ResultRequest,
    StartedRequest,
)
from nexora_agent.exceptions import ApiError, AuthenticationRejected, CoordinatorUnavailable
from nexora_agent.execution.result import TerminationReason
from nexora_agent.logging import LogLevel, LogStream

pytestmark = pytest.mark.unit


def registration() -> RegistrationRequest:
    return RegistrationRequest(
        machine_id="11111111-2222-3333-4444-555555555555",
        hostname="box",
        ip_address="10.0.0.2",
        os_type="linux",
        os_version="test",
        arch="x86_64",
        cpu_cores=4,
        ram_total_mib=8192,
        gpu_present=False,
        gpu_model=None,
        docker_available=False,
        agent_version="0.1.0.dev0",
    )


def heartbeat() -> HeartbeatRequest:
    return HeartbeatRequest(
        node_id=uuid4(),
        session_id=uuid4(),
        sequence=1,
        cpu_usage_percent=1.0,
        ram_usage_percent=2.0,
        gpu_usage_percent=None,
        disk_usage_percent=3.0,
        docker_available=False,
        active_tasks=[],
    )


@pytest.fixture
def coordinator() -> ScriptedCoordinator:
    with scripted_coordinator() as server:
        yield server


@pytest_asyncio.fixture
async def client(coordinator: ScriptedCoordinator) -> AsyncIterator[ApiClient]:
    api = ApiClient(coordinator.url, SecretStr(JOIN_TOKEN), connect_timeout=1.0, timeout=0.6)
    api.set_node_token(SecretStr(NODE_TOKEN))
    yield api
    await api.aclose()


async def test_register_sends_the_join_token_and_parses_the_response(
    coordinator: ScriptedCoordinator, client: ApiClient
) -> None:
    node_id = uuid4()
    coordinator.on("/nodes/register", register_reply(node_id, token="dmn_" + "z" * 40))
    response = await client.register(registration())
    assert response.node.id == node_id
    assert response.node_token.get_secret_value() == "dmn_" + "z" * 40
    assert response.config.heartbeat_interval_seconds == 5
    (request,) = coordinator.requests_to("/nodes/register")
    assert request.headers["Authorization"] == f"Bearer {JOIN_TOKEN}"
    assert request.headers["X-Correlation-Id"]
    assert request.headers["User-Agent"].startswith("nexora-agent/")
    assert request.body["machine_id"] == "11111111-2222-3333-4444-555555555555"


async def test_heartbeat_uses_the_node_token_and_returns_assignments(
    coordinator: ScriptedCoordinator, client: ApiClient
) -> None:
    task_id = uuid4()
    coordinator.on(
        "/nodes/heartbeat",
        heartbeat_reply(
            assignments=[
                {
                    "task_id": str(task_id),
                    "attempt": 1,
                    "name": "t",
                    "image": "python:3.12",
                    "command": ["echo hi"],
                    "environment": {"A": "1"},
                    "required_resources": {"cpu_cores": 1.0, "memory_mib": 256, "gpu": False},
                    "timeout_seconds": 60,
                }
            ],
            stops=[{"task_id": str(uuid4()), "attempt": 1, "reason": "finished"}],
        ),
    )
    response = await client.send_heartbeat(heartbeat())
    assert response.assignments[0].task_id == task_id
    assert response.assignments[0].command == ["echo hi"]
    assert response.stop_tasks[0].reason == "finished"
    assert coordinator.requests[0].headers["Authorization"] == f"Bearer {NODE_TOKEN}"


async def test_node_endpoints_refuse_to_run_unregistered(coordinator: ScriptedCoordinator) -> None:
    api = ApiClient(coordinator.url, SecretStr(JOIN_TOKEN))
    try:
        assert not api.has_node_token
        with pytest.raises(AuthenticationRejected) as caught:
            await api.send_heartbeat(heartbeat())
        assert caught.value.error_code == "not_registered"
        assert coordinator.requests == []
    finally:
        await api.aclose()


async def test_task_reports_hit_the_task_paths(
    coordinator: ScriptedCoordinator, client: ApiClient
) -> None:
    task_id = uuid4()
    coordinator.on(
        f"/tasks/{task_id}/started", Reply(200, {"task_id": str(task_id), "status": "running"})
    )
    coordinator.on(
        f"/tasks/{task_id}/result", Reply(200, {"task_id": str(task_id), "status": "success"})
    )
    coordinator.on(
        f"/tasks/{task_id}/logs",
        Reply(200, {"accepted": 1, "duplicates": 0, "dropped": 0, "truncated": False}),
    )
    await client.report_started(task_id, StartedRequest(attempt=1, container_id="local:1"))
    await client.report_result(
        task_id,
        ResultRequest(
            attempt=1,
            termination_reason=TerminationReason.EXITED,
            exit_code=0,
            duration_seconds=1.2,
        ),
    )
    outcome = await client.send_logs(
        task_id,
        LogBatchRequest(
            attempt=1,
            entries=[
                LogEntryWire(
                    seq=0,
                    level=LogLevel.INFO,
                    stream=LogStream.STDOUT,
                    message="hi",
                    timestamp=datetime.now(UTC),
                )
            ],
        ),
    )
    assert outcome.accepted == 1
    started, result, logs = (r.body for r in coordinator.requests)
    assert started == {"attempt": 1, "container_id": "local:1"}
    assert result == {
        "attempt": 1,
        "termination_reason": "exited",
        "exit_code": 0,
        "duration_seconds": 1.2,
    }
    assert logs["entries"][0]["message"] == "hi"
    assert logs["entries"][0]["timestamp"].endswith("Z")


async def test_empty_success_body_is_accepted_for_reports(
    coordinator: ScriptedCoordinator, client: ApiClient
) -> None:
    task_id = uuid4()
    coordinator.on(f"/tasks/{task_id}/started", Reply(204, raw=b""))
    await client.report_started(task_id, StartedRequest(attempt=1, container_id="local:1"))


@pytest.mark.parametrize("status", [408, 425, 429, 500, 502, 503, 504])
async def test_transient_statuses_are_retryable_unavailability(
    coordinator: ScriptedCoordinator, client: ApiClient, status: int
) -> None:
    coordinator.on("/nodes/heartbeat", Reply(status, error_body("dependency_unavailable", "later")))
    with pytest.raises(CoordinatorUnavailable) as caught:
        await client.send_heartbeat(heartbeat())
    assert caught.value.retryable
    assert caught.value.context["status_code"] == status
    assert caught.value.context["error_code"] == "dependency_unavailable"


async def test_unauthorised_is_a_distinct_non_retryable_error(
    coordinator: ScriptedCoordinator, client: ApiClient
) -> None:
    coordinator.on("/nodes/heartbeat", Reply(401, error_body("invalid_token", "bad token")))
    with pytest.raises(AuthenticationRejected) as caught:
        await client.send_heartbeat(heartbeat())
    assert not caught.value.retryable
    assert caught.value.status_code == 401
    assert caught.value.error_code == "invalid_token"
    assert caught.value.correlation_id == "test-correlation"


@pytest.mark.parametrize("status", [400, 403, 404, 409, 413, 422])
async def test_client_errors_are_non_retryable_api_errors(
    coordinator: ScriptedCoordinator, client: ApiClient, status: int
) -> None:
    coordinator.on("/nodes/heartbeat", Reply(status, error_body("some_code", "why")))
    with pytest.raises(ApiError) as caught:
        await client.send_heartbeat(heartbeat())
    assert not isinstance(caught.value, AuthenticationRejected)
    assert caught.value.status_code == status
    assert "some_code" not in caught.value.message or "why" in caught.value.message
    assert not caught.value.retryable


async def test_error_without_the_standard_envelope_still_maps(
    coordinator: ScriptedCoordinator, client: ApiClient
) -> None:
    coordinator.on("/nodes/heartbeat", Reply(409, "plain text"))
    with pytest.raises(ApiError) as caught:
        await client.send_heartbeat(heartbeat())
    assert caught.value.error_code is None
    assert "no detail" in caught.value.message


async def test_non_json_success_body_is_an_invalid_response(
    coordinator: ScriptedCoordinator, client: ApiClient
) -> None:
    coordinator.on("/nodes/heartbeat", Reply(200, raw=b"<html>proxy error</html>"))
    with pytest.raises(ApiError) as caught:
        await client.send_heartbeat(heartbeat())
    assert caught.value.error_code == "invalid_response"


async def test_contract_mismatch_in_a_success_body_is_an_invalid_response(
    coordinator: ScriptedCoordinator, client: ApiClient
) -> None:
    coordinator.on("/nodes/heartbeat", Reply(200, {"unexpected": True}))
    with pytest.raises(ApiError) as caught:
        await client.send_heartbeat(heartbeat())
    assert caught.value.error_code == "invalid_response"
    assert not caught.value.retryable


async def test_slow_responses_time_out_as_unavailability(
    coordinator: ScriptedCoordinator, client: ApiClient
) -> None:
    coordinator.on("/nodes/heartbeat", Reply(200, {}, delay=1.5))
    with pytest.raises(CoordinatorUnavailable) as caught:
        await client.send_heartbeat(heartbeat())
    assert caught.value.context["reason"] == "timeout"


async def test_dropped_connections_are_unavailability(
    coordinator: ScriptedCoordinator, client: ApiClient
) -> None:
    coordinator.on("/nodes/heartbeat", Reply(drop=True))
    with pytest.raises(CoordinatorUnavailable) as caught:
        await client.send_heartbeat(heartbeat())
    assert caught.value.context["reason"] == "unreachable"


async def test_connection_refused_is_unavailability() -> None:
    api = ApiClient(f"http://127.0.0.1:{unused_port()}", SecretStr(JOIN_TOKEN), connect_timeout=1.0)
    api.set_node_token(SecretStr(NODE_TOKEN))
    try:
        with pytest.raises(CoordinatorUnavailable) as caught:
            await api.send_heartbeat(heartbeat())
        assert caught.value.retryable
        assert caught.value.context["reason"] in ("unreachable", "timeout")  # Windows times out
    finally:
        await api.aclose()


async def test_each_request_carries_its_own_correlation_id(
    coordinator: ScriptedCoordinator, client: ApiClient
) -> None:
    coordinator.on("/nodes/heartbeat", heartbeat_reply())
    await client.send_heartbeat(heartbeat())
    await client.send_heartbeat(heartbeat())
    ids = {r.headers["X-Correlation-Id"] for r in coordinator.requests}
    assert len(ids) == 2
