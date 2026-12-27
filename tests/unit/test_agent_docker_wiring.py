import asyncio
import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from agent_support import (
    JOIN_TOKEN,
    AgentHarness,
    Reply,
    ScriptedCoordinator,
    assignment,
    error_body,
    heartbeat_reply,
    ok_route,
    scripted_coordinator,
)
from docker_fake import FakeDockerClient, run_out_of_memory, run_until_stopped
from docker_support import CollectingSink, make_context
from pydantic import ValidationError

from nexora_agent.app.container import build_container, build_engine
from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.communication.models import AssignmentWire, HeartbeatResponse, ResultRequest
from nexora_agent.config.settings import AgentSettings, load_settings
from nexora_agent.exceptions import TaskValidationFailure
from nexora_agent.execution.execution_manager import ExecutionManager, owner_id
from nexora_agent.execution.local import LocalExecutionEngine
from nexora_agent.execution.result import ContainerMetadata, TerminationReason
from nexora_agent.services.polling import TaskPollingService, to_task_spec

pytestmark = pytest.mark.unit

DOWN = Reply(503, error_body("dependency_unavailable", "later"))
BASE = {"coordinator_url": "http://c.test", "join_token": JOIN_TOKEN}


def settings(tmp_path: Path, **overrides: object) -> AgentSettings:
    return AgentSettings(_env_file=None, state_dir=tmp_path / "state", **{**BASE, **overrides})  # type: ignore[arg-type]


# -- settings ---------------------------------------------------------------------------------


def test_the_defaults_are_docker_and_restrictive(tmp_path: Path) -> None:
    config = settings(tmp_path)

    assert config.execution_engine == "docker"
    assert config.container_network == "none" and config.container_read_only
    assert config.container_user == "65534:65534"
    assert config.allowed_images == ["python", "node", "ubuntu"]
    assert config.image_pull_policy == "if_not_present"
    assert (config.container_pids_limit, config.container_disk_limit_mib) == (256, 256)


def test_allowed_images_can_be_listed_with_commas_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEXORA_AGENT_COORDINATOR_URL", "http://c.test")
    monkeypatch.setenv("NEXORA_AGENT_JOIN_TOKEN", JOIN_TOKEN)
    monkeypatch.setenv("NEXORA_AGENT_ALLOWED_IMAGES", "python, ghcr.io/acme/*")
    monkeypatch.setenv("NEXORA_AGENT_EXECUTION_ENGINE", "local")

    config = load_settings()

    assert config.allowed_images == ["python", "ghcr.io/acme/*"]
    assert config.execution_engine == "local"


@pytest.mark.parametrize("user", ["root", "0", "root:root", "0:0"])
def test_containers_may_not_be_configured_to_run_as_root(tmp_path: Path, user: str) -> None:
    with pytest.raises(ValidationError, match="root"):
        settings(tmp_path, container_user=user)


def test_an_empty_user_means_the_image_default_and_other_users_are_checked(tmp_path: Path) -> None:
    assert settings(tmp_path, container_user="").container_user is None
    assert settings(tmp_path, container_user="1000:1000").container_user == "1000:1000"
    with pytest.raises(ValidationError):
        settings(tmp_path, container_user="a b")


@pytest.mark.parametrize(
    "overrides",
    [
        {"allowed_images": ""},
        {"allowed_images": "bad pattern!"},
        {"container_network": "host"},
        {"execution_engine": "podman"},
        {"image_pull_policy": "sometimes"},
        {"container_pids_limit": 1},
        {"container_disk_limit_mib": 0},
        {"image_pull_timeout": 0},
        {"container_max_memory_mib": 4},
    ],
)
def test_invalid_execution_settings_are_rejected_at_startup(
    tmp_path: Path, overrides: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        settings(tmp_path, **overrides)


# -- assignments ------------------------------------------------------------------------------


def wire(command: list[str] | None) -> AssignmentWire:
    return AssignmentWire.model_validate(assignment(command))


def test_resources_travel_from_the_assignment_to_the_spec() -> None:
    work = assignment(["python", "-c", "1"])
    work["required_resources"] = {"cpu_cores": 2.5, "memory_mib": 1024, "gpu": True}

    spec = to_task_spec(AssignmentWire.model_validate(work))

    assert (spec.cpu_cores, spec.memory_mib, spec.gpu) == (2.5, 1024, True)
    assert spec.image == "python:3.12-alpine"


def test_the_local_engine_still_requires_a_command_but_docker_does_not() -> None:
    with pytest.raises(TaskValidationFailure, match="command"):
        to_task_spec(wire(None))
    spec = to_task_spec(wire(None), require_command=False)
    assert spec.command == ()


async def test_the_polling_service_passes_commandless_tasks_to_a_docker_runtime() -> None:
    received: list[object] = []

    class Dispatcher:
        async def dispatch(self, specs: list[object]) -> None:
            received.extend(specs)

        async def reject(self, assignment: object, error: object) -> None:
            raise AssertionError("must not be rejected")

        async def stop_tasks(self, orders: object) -> None:
            return None

    polling = TaskPollingService(Dispatcher(), require_command=False)  # type: ignore[arg-type]
    polling.start()
    response = HeartbeatResponse.model_validate(
        {
            "server_time": "2026-01-01T00:00:00Z",
            "node_status": "online",
            "heartbeat_interval_seconds": 5,
            "assignments": [assignment(None)],
        }
    )

    await polling.handle_response(response)

    assert len(received) == 1


# -- the wire result --------------------------------------------------------------------------


def test_the_result_request_carries_failure_and_container_details() -> None:
    request = ResultRequest(
        attempt=1,
        termination_reason=TerminationReason.OOM_KILLED,
        exit_code=137,
        duration_seconds=2.5,
        error_message="the container ran out of memory",
        failure_category="oom",
        retryable=False,
        recovery="raise memory_mib",
        output_bytes=42,
        container=ContainerMetadata(
            container_id="c1", image="python:3.12", oom_killed=True, limits={"memory_mib": 64}
        ),
    )

    payload = request.to_payload()

    assert payload["termination_reason"] == "oom_killed"
    assert payload["failure_category"] == "oom" and payload["retryable"] is False
    assert payload["container"]["oom_killed"] is True and payload["container"]["limits"] == {
        "memory_mib": 64
    }
    assert "exit_code" in payload and json.dumps(payload)


def test_a_plain_result_request_omits_the_optional_fields() -> None:
    payload = ResultRequest(
        attempt=1, termination_reason=TerminationReason.EXITED, exit_code=0, duration_seconds=1.0
    ).to_payload()
    assert set(payload) == {"attempt", "termination_reason", "exit_code", "duration_seconds"}


# -- engine selection and the manager ---------------------------------------------------------


def test_the_engine_follows_the_configuration(tmp_path: Path) -> None:
    metrics = RuntimeMetrics()

    assert isinstance(
        build_engine(settings(tmp_path, execution_engine="local"), metrics), LocalExecutionEngine
    )
    assert isinstance(
        build_engine(settings(tmp_path), metrics, docker_client=FakeDockerClient()),
        ExecutionManager,
    )


def test_the_container_requires_commands_only_for_the_local_engine(tmp_path: Path) -> None:
    local = build_container(settings(tmp_path / "a", execution_engine="local"))
    docker = build_container(settings(tmp_path / "b"), docker_client=FakeDockerClient())

    assert local.polling._require_command is True  # type: ignore[attr-defined]
    assert docker.polling._require_command is False  # type: ignore[attr-defined]


def test_the_owner_id_is_stable_per_state_directory(tmp_path: Path) -> None:
    first, again, other = (
        settings(tmp_path / "a"),
        settings(tmp_path / "a"),
        settings(tmp_path / "b"),
    )
    assert owner_id(first) == owner_id(again) != owner_id(other)
    assert len(owner_id(first)) == 12


async def test_the_manager_runs_a_task_and_reports_its_health(tmp_path: Path) -> None:
    client = FakeDockerClient()
    metrics = RuntimeMetrics()
    manager = ExecutionManager.from_settings(
        settings(tmp_path, monitor_interval=0.05, watchdog_interval=0.05), metrics, client=client
    )
    await manager.open()
    try:
        sink = CollectingSink()
        result = await manager.execute(make_context(tmp_path, sink=sink))
        health = manager.health()["execution"]

        assert result.success and sink.lines
        assert health["engine"] == "docker"
        assert health["docker"] == {"available": True, "version": "fake-1.0", "detail": None}
        assert health["containers"] == []
        assert (
            health["images"][0]["image"] == "python:3.12-alpine"
            and health["images"][0]["uses"] == 1
        )
        assert (tmp_path / "state" / "executions").exists()
    finally:
        await manager.close()
    assert client.closed


async def test_opening_twice_is_harmless_and_an_unavailable_daemon_is_reported(
    tmp_path: Path,
) -> None:
    client = FakeDockerClient()
    client.unavailable = True
    manager = ExecutionManager.from_settings(settings(tmp_path), RuntimeMetrics(), client=client)

    await manager.open()
    await manager.open()

    health = manager.health()["execution"]["docker"]
    assert health["available"] is False and "down" in health["detail"]
    await manager.close()
    await manager.close()


async def test_recovery_removes_only_leftovers_with_this_agents_owner_label(tmp_path: Path) -> None:
    config = settings(tmp_path)
    client = FakeDockerClient()
    mine = client.add_orphan(owner_id(config))
    theirs = client.add_orphan("another-agent")
    manager = ExecutionManager.from_settings(config, RuntimeMetrics(), client=client)

    assert await manager.recover() == 1
    assert mine.id not in client.containers and theirs.id in client.containers


# -- the whole agent on the container engine --------------------------------------------------


def logged(coordinator: ScriptedCoordinator, task_id: UUID) -> list[tuple[str, str]]:
    return [
        (entry["stream"], entry["message"])
        for request in coordinator.requests_to(f"/tasks/{task_id}/logs")
        for entry in request.body["entries"]
    ]


def results(coordinator: ScriptedCoordinator, task_id: UUID) -> list[dict]:  # type: ignore[type-arg]
    return [r.body for r in coordinator.requests_to(f"/tasks/{task_id}/result")]


async def test_an_assigned_task_runs_in_a_container_and_the_result_carries_the_metadata(
    tmp_path: Path,
) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(["python", "-c", "print('hello-from-docker')"])
        task_id = UUID(work["task_id"])
        coordinator.on("/nodes/heartbeat", heartbeat_reply([work]), heartbeat_reply())
        client = FakeDockerClient()
        agent = AgentHarness(coordinator, tmp_path, docker_client=client, execution_engine="docker")
        agent.start()
        await agent.until(lambda: results(coordinator, task_id), what="the result")
        await agent.until(lambda: agent.state == "idle", what="idle")

        (started,) = [r.body for r in coordinator.requests_to(f"/tasks/{task_id}/started")]
        (result,) = results(coordinator, task_id)
        assert len(started["container_id"]) == 64
        assert (result["termination_reason"], result["exit_code"]) == ("exited", 0)
        assert result["output_bytes"] == len("hello-from-docker\n")
        assert "failure_category" not in result
        assert result["container"]["image"] == "python:3.12-alpine"
        assert result["container"]["limits"]["memory_mib"] == 256
        assert [s["state"] for s in result["container"]["lifecycle"]][-1] == "completed"

        messages = logged(coordinator, task_id)
        assert ("stdout", "hello-from-docker") in messages
        assert any(stream == "system" and "container running" in text for stream, text in messages)
        assert any(stream == "system" and "cleanup finished" in text for stream, text in messages)
        assert client.containers == {}
        metrics = agent.container.metrics
        assert (metrics.task_execution_total, metrics.task_execution_success) == (1, 1)
        assert metrics.cleanup_success_count == 1

        port = agent.health_port
        status, body = await _health(port)
        assert status == 200 and body["execution"]["engine"] == "docker"
        assert body["metrics"]["durations"]["container_start_time"]["count"] == 1
        assert await agent.stop() == 0


async def _health(port: int) -> tuple[int, dict]:  # type: ignore[type-arg]
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n")
    await writer.drain()
    raw = await reader.read()
    writer.close()
    head, _, body = raw.partition(b"\r\n\r\n")
    return int(head.split()[1]), json.loads(body)


async def test_an_out_of_memory_task_is_reported_with_its_category_and_advice(
    tmp_path: Path,
) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(["hog"])
        task_id = UUID(work["task_id"])
        coordinator.on("/nodes/heartbeat", heartbeat_reply([work]), heartbeat_reply())
        client = FakeDockerClient(behavior=run_out_of_memory)
        agent = AgentHarness(coordinator, tmp_path, docker_client=client, execution_engine="docker")
        agent.start()
        await agent.until(lambda: results(coordinator, task_id), what="the result")

        (result,) = results(coordinator, task_id)
        assert result["termination_reason"] == "oom_killed"
        assert result["failure_category"] == "oom" and result["retryable"] is False
        assert "memory_mib" in result["recovery"]
        assert result["container"]["oom_killed"] is True
        await agent.until(
            lambda: agent.container.metrics.task_execution_failure == 1, what="metric"
        )
        assert client.containers == {}
        await agent.stop()


async def test_an_image_that_cannot_be_pulled_is_a_start_failure_the_coordinator_understands(
    tmp_path: Path,
) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(["python", "-c", "1"])
        work["image"] = "python:0.0-missing"
        task_id = UUID(work["task_id"])
        coordinator.on("/nodes/heartbeat", heartbeat_reply([work]), heartbeat_reply())
        client = FakeDockerClient(images=())
        agent = AgentHarness(coordinator, tmp_path, docker_client=client, execution_engine="docker")
        agent.start()
        await agent.until(lambda: results(coordinator, task_id), what="the result")

        (result,) = results(coordinator, task_id)
        assert result["termination_reason"] == "image_pull_failed"
        assert "exit_code" not in result and "duration_seconds" not in result
        assert result["failure_category"] == "image_pull" and result["retryable"] is False
        assert not coordinator.requests_to(f"/tasks/{task_id}/started")
        await agent.stop()


async def test_a_timed_out_task_is_stopped_and_reported(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(["sleep"], timeout=1)
        task_id = UUID(work["task_id"])
        coordinator.on("/nodes/heartbeat", heartbeat_reply([work]), heartbeat_reply())
        client = FakeDockerClient(behavior=run_until_stopped)
        agent = AgentHarness(coordinator, tmp_path, docker_client=client, execution_engine="docker")
        agent.start()
        await agent.until(lambda: results(coordinator, task_id), what="the result")

        (result,) = results(coordinator, task_id)
        assert result["termination_reason"] == "timeout" and result["failure_category"] == "timeout"
        assert client.containers == {}
        assert agent.container.metrics.execution_timeout_count == 1
        await agent.stop()


async def test_a_stop_order_kills_the_container_and_nothing_is_reported(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(["sleep"], timeout=60)
        task_id = UUID(work["task_id"])
        stop = {"task_id": str(task_id), "attempt": 1, "reason": "finished"}
        coordinator.on(
            "/nodes/heartbeat",
            heartbeat_reply([work]),
            heartbeat_reply(),
            heartbeat_reply(stops=[stop]),
            heartbeat_reply(),
        )
        client = FakeDockerClient(behavior=run_until_stopped)
        agent = AgentHarness(coordinator, tmp_path, docker_client=client, execution_engine="docker")
        agent.start()
        await agent.until(
            lambda: coordinator.requests_to(f"/tasks/{task_id}/started"), what="started"
        )
        await agent.until(lambda: not client.containers, what="container removed")
        await asyncio.sleep(0.3)

        assert results(coordinator, task_id) == []
        await agent.stop()


async def test_logs_and_results_survive_a_coordinator_outage(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(["python", "-c", "print('kept')"])
        task_id = UUID(work["task_id"])
        coordinator.on("/nodes/heartbeat", heartbeat_reply([work]), heartbeat_reply())
        coordinator.on(
            f"/tasks/{task_id}/logs",
            DOWN,
            DOWN,
            DOWN,
            DOWN,
            DOWN,
            Reply(200, {"accepted": 1, "duplicates": 0, "dropped": 0, "truncated": False}),
        )
        coordinator.on(
            f"/tasks/{task_id}/result",
            DOWN,
            DOWN,
            DOWN,
            DOWN,
            DOWN,
            DOWN,
            Reply(200, {"task_id": str(task_id), "status": "success"}),
        )
        client = FakeDockerClient()
        agent = AgentHarness(coordinator, tmp_path, docker_client=client, execution_engine="docker")
        agent.start()

        await agent.until(
            lambda: agent.container.metrics.log_delivery_failures >= 1, what="a failed log delivery"
        )
        await agent.until(
            lambda: agent.container.metrics.result_delivery_failures >= 1,
            what="a failed result delivery",
        )
        saved = json.loads(agent.container.store.path.read_text(encoding="utf-8"))
        assert any(
            item["kind"] == "result" for item in saved["pending_deliveries"]
        )  # durable before the first success

        def delivered() -> bool:
            return len(coordinator.requests_to(f"/tasks/{task_id}/result")) >= 7

        await agent.until(delivered, timeout=30, what="the result eventually delivered")
        await agent.until(
            lambda: agent.container.streamer.pending_count == 0,
            timeout=15,
            what="pending logs drained",
        )
        assert ("stdout", "kept") in logged(coordinator, task_id)
        await agent.until(
            lambda: agent.container.reporter.pending_count == 0, what="the outbox empty"
        )
        assert client.containers == {}
        await agent.stop()


async def test_a_second_agent_start_removes_the_containers_the_first_one_left(
    tmp_path: Path,
) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        client = FakeDockerClient()
        agent = AgentHarness(coordinator, tmp_path, docker_client=client, execution_engine="docker")
        leftover = client.add_orphan(owner_id(agent.settings))
        agent.start()
        await agent.until(lambda: leftover.id not in client.containers, what="orphan removal")
        assert agent.container.metrics.orphan_containers_removed == 1
        await agent.stop()
        assert uuid4()
