"""The execution plane against the real coordinator (PostgreSQL and Redis required).

The agent runs on the container engine with a `FakeDockerClient` whose containers are real subprocesses, so
output, exit codes and timing are real; what is not exercised here is the Docker daemon itself (see
tests/e2e/test_docker_e2e.py for that). Placement is done by the real scheduler.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from agent_support import AgentHarness
from docker_fake import FakeContainer, FakeDockerClient, run_out_of_memory, run_until_stopped
from live_coordinator import LiveCoordinator
from support import Stack

pytestmark = pytest.mark.integration

# Small tasks and no overload filter: the host running the tests may itself be short of memory.
SMALL = {"required_resources": {"cpu_cores": 0.1, "memory_mib": 16}}


@pytest_asyncio.fixture
async def live(stack_factory: Callable[..., Awaitable[Stack]]) -> AsyncIterator[LiveCoordinator]:
    coordinator = LiveCoordinator(await stack_factory(scheduler_overload_threshold_percent=100))
    await coordinator.start()
    yield coordinator
    await coordinator.stop()


async def start_agent(
    live: LiveCoordinator, tmp_path: Path, client: FakeDockerClient, **overrides: object
) -> AgentHarness:
    agent = AgentHarness(
        live, tmp_path, docker_client=client, execution_engine="docker", **overrides
    )
    agent.start()
    await agent.until(lambda: agent.state == "idle", what="the agent to reach IDLE")
    return agent


async def submit_and_place(live: LiveCoordinator, **task: Any) -> UUID:
    stack = live.stack
    task_id = await stack.submit_ok(**{**SMALL, **task})
    report = await stack.container.scheduler.run_once()
    assert report.placed == 1, report
    return task_id


async def finished(live: LiveCoordinator, task_id: UUID, timeout: float = 30.0) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        task = await live.stack.get_task(task_id)
        if task["status"] in ("success", "failed"):
            return task
        assert asyncio.get_running_loop().time() < deadline, f"task still {task['status']}"
        await asyncio.sleep(0.1)


async def stored_logs(live: LiveCoordinator, task_id: UUID) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    after = -1
    while True:
        response = await live.stack.client.get(
            f"/tasks/{task_id}/logs",
            headers=live.stack.operator,
            params={"limit": 500, "after_seq": after},
        )
        assert response.status_code == 200, response.text
        page = response.json()
        if not page["entries"]:
            return entries
        entries += page["entries"]
        after = page["next_after_seq"]


def program(code: str) -> list[str]:
    return ["python", "-c", code]


async def test_a_task_flows_from_the_scheduler_through_a_container_to_the_database(
    live: LiveCoordinator, tmp_path: Path
) -> None:
    client = FakeDockerClient()
    agent = await start_agent(live, tmp_path, client)
    task_id = await submit_and_place(live, command=program("print('hello'); print('warn')"))

    task = await finished(live, task_id)

    assert task["status"] == "success"
    result = task["result"]
    assert (result["termination_reason"], result["exit_code"], result["success"]) == (
        "exited",
        0,
        True,
    )
    assert result["failure_category"] is None and result["retryable"] is None
    assert result["output_bytes"] == len("hello\nwarn\n")
    container = result["container"]
    assert container["runtime"] == "docker" and container["image"] == "python:3.12-alpine"
    assert len(container["container_id"]) == 64
    assert container["limits"]["memory_mib"] == 16 and container["limits"]["network"] == "none"
    assert [step["state"] for step in container["lifecycle"]] == [
        "created", "starting", "running", "exited", "cleaning", "completed",
    ]  # fmt: skip

    # the placement that sent the task to this node is linked to its result
    placement = await live.stack.rows(
        "SELECT id FROM placement_history WHERE task_id = :t AND outcome = 'placed'", t=str(task_id)
    )
    assert result["placement_id"] == str(placement[0][0])
    row = (
        await live.stack.rows(
            "SELECT container_metadata->>'image', output_bytes, placement_id FROM execution_results "
            "WHERE task_id = :t",
            t=str(task_id),
        )
    )[0]
    assert (row[0], row[1], str(row[2])) == ("python:3.12-alpine", 11, str(placement[0][0]))

    logs = await stored_logs(live, task_id)
    assert [(e["stream"], e["message"]) for e in logs if e["stream"] != "system"] == [
        ("stdout", "hello"),
        ("stdout", "warn"),
    ]
    assert any("container running" in e["message"] for e in logs if e["stream"] == "system")
    assert any("cleanup finished" in e["message"] for e in logs if e["stream"] == "system")
    assert [e["seq"] for e in logs] == sorted({e["seq"] for e in logs})

    assert client.containers == {} and client.running() == []
    await agent.until(lambda: agent.state == "idle", what="idle after the task")
    assert await agent.stop() == 0


async def test_a_large_output_reaches_the_coordinator_without_loss_or_reordering(
    live: LiveCoordinator, tmp_path: Path
) -> None:
    client = FakeDockerClient()
    agent = await start_agent(live, tmp_path, client)
    total = 6000
    task_id = await submit_and_place(
        live, command=program(f"for i in range({total}): print(f'row {{i}}')")
    )

    task = await finished(live, task_id, timeout=60)

    assert task["status"] == "success" and task["log_truncated"] is False
    logs = await stored_logs(live, task_id)
    output = [e["message"] for e in logs if e["stream"] == "stdout"]
    assert output == [f"row {i}" for i in range(total)]
    assert task["result"]["output_bytes"] == sum(len(f"row {i}\n") for i in range(total))
    assert agent.container.metrics.logs_dropped_count == 0
    assert await agent.stop() == 0


async def test_logs_and_the_result_are_buffered_through_a_coordinator_outage(
    live: LiveCoordinator, tmp_path: Path
) -> None:
    async def paced(container: FakeContainer) -> int:
        for index in range(40):
            container.write("stdout", f"tick {index}")
            await asyncio.sleep(0.05)
        return 0

    client = FakeDockerClient(behavior=paced)
    agent = await start_agent(live, tmp_path, client)
    task_id = await submit_and_place(live, command=["tick"])
    await agent.until(lambda: len(client.containers) == 1, what="the container to start")
    await agent.until(
        lambda: any(c.frames for c in client.containers.values()), what="first output"
    )

    await live.stop()  # the coordinator goes away while the task is running
    await agent.until(
        lambda: agent.container.metrics.log_delivery_failures >= 1, what="a failed log delivery"
    )
    await agent.until(lambda: client.containers == {}, timeout=30, what="the container to finish")
    await agent.until(
        lambda: agent.container.metrics.result_delivery_failures >= 1,
        what="a failed result delivery",
    )
    assert agent.container.reporter.pending_count >= 1  # the result is waiting, not lost

    await live.start()  # ...and comes back

    task = await finished(live, task_id, timeout=45)
    assert task["status"] == "success" and task["result"]["exit_code"] == 0
    logs = await stored_logs(live, task_id)
    assert [e["message"] for e in logs if e["stream"] == "stdout"] == [
        f"tick {i}" for i in range(40)
    ]
    await agent.until(
        lambda: agent.container.reporter.pending_count == 0, what="the outbox to drain"
    )
    assert agent.container.streamer.pending_count == 0
    assert await agent.stop() == 0


async def test_an_out_of_memory_task_is_stored_with_its_failure_classification(
    live: LiveCoordinator, tmp_path: Path
) -> None:
    client = FakeDockerClient(behavior=run_out_of_memory)
    agent = await start_agent(live, tmp_path, client)
    task_id = await submit_and_place(live, command=["hog"])

    task = await finished(live, task_id)

    assert task["status"] == "failed" and task["status_reason"] == "oom_killed"
    result = task["result"]
    assert result["termination_reason"] == "oom_killed" and result["success"] is False
    assert result["failure_category"] == "oom" and result["retryable"] is False
    assert "memory_mib" in result["recovery"]
    assert result["container"]["oom_killed"] is True
    assert client.containers == {}
    assert await agent.stop() == 0


async def test_a_task_over_its_timeout_is_stopped_and_stored_as_a_timeout(
    live: LiveCoordinator, tmp_path: Path
) -> None:
    client = FakeDockerClient(behavior=run_until_stopped)
    agent = await start_agent(live, tmp_path, client)
    task_id = await submit_and_place(live, command=["sleep"], timeout_seconds=1)

    task = await finished(live, task_id)

    result = task["result"]
    assert result["termination_reason"] == "timeout" and result["exit_code"] is None
    assert result["failure_category"] == "timeout" and result["retryable"] is False
    assert "timeout" in result["error_message"]
    assert client.containers == {} and client.running() == []
    assert agent.container.metrics.execution_timeout_count == 1
    assert await agent.stop() == 0


async def test_a_crashing_task_is_a_normal_failed_result_and_leaves_no_container(
    live: LiveCoordinator, tmp_path: Path
) -> None:
    client = FakeDockerClient()
    agent = await start_agent(live, tmp_path, client)
    task_id = await submit_and_place(live, command=program("raise SystemExit(7)"))

    task = await finished(live, task_id)

    result = task["result"]
    assert (result["termination_reason"], result["exit_code"]) == ("exited", 7)
    assert result["failure_category"] == "execution" and result["retryable"] is False
    assert client.containers == {}
    assert await agent.stop() == 0


async def test_an_image_that_cannot_be_pulled_fails_the_task_without_a_container(
    live: LiveCoordinator, tmp_path: Path
) -> None:
    client = FakeDockerClient(images=())
    agent = await start_agent(live, tmp_path, client)
    task_id = await submit_and_place(
        live, image="python:0.0-missing", command=["python", "-c", "1"]
    )

    task = await finished(live, task_id)

    result = task["result"]
    assert task["status"] == "failed" and result["termination_reason"] == "image_pull_failed"
    assert result["exit_code"] is None and result["duration_seconds"] is None
    assert result["failure_category"] == "image_pull" and result["retryable"] is False
    assert client.created == [] and client.containers == {}
    assert await agent.stop() == 0


async def test_a_task_without_a_command_runs_the_images_default(
    live: LiveCoordinator, tmp_path: Path
) -> None:
    client = FakeDockerClient()
    agent = await start_agent(live, tmp_path, client)
    stack = live.stack
    response = await stack.client.post(
        "/tasks",
        json={"name": "default-cmd", "image": "python:3.12-alpine", **SMALL},
        headers=stack.operator,
    )
    assert response.status_code == 201, response.text
    task_id = UUID(response.json()["id"])
    assert (await stack.container.scheduler.run_once()).placed == 1

    task = await finished(live, task_id)

    assert task["status"] == "success"
    assert client.created[0].command is None
    assert await agent.stop() == 0
