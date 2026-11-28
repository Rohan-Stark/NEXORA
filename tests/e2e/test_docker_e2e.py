"""The execution plane on a real Docker daemon: a separate agent process, real containers, real images.

These tests need a reachable Docker daemon (and registry access for the first image pull); without one they
are skipped, so the offline suite never depends on them. They also need PostgreSQL and Redis like every
other end-to-end test. Run them on a machine with Docker, or in CI.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from agent_process import AgentProcess
from live_coordinator import LiveCoordinator
from support import Stack

from nexora_agent.collectors.docker import collect_docker
from nexora_agent.execution.docker.docker_client import SdkDockerClient

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.docker,
    pytest.mark.skipif(not collect_docker().available, reason="needs a reachable Docker daemon"),
]

PULL_PATIENCE_SECONDS = 600  # the first run may pull an image
SMALL = {"required_resources": {"cpu_cores": 0.5, "memory_mib": 128}}


@pytest_asyncio.fixture
async def docker_live(
    stack_factory: Callable[..., Awaitable[Stack]],
) -> AsyncIterator[LiveCoordinator]:
    # The container runtime requirement stays at its default (on): the agent must advertise Docker.
    stack = await stack_factory(
        scheduler_overload_threshold_percent=100, scheduler_require_container_runtime=True
    )
    live = LiveCoordinator(stack)
    await live.start()
    yield live
    await live.stop()


@pytest_asyncio.fixture
async def agent(docker_live: LiveCoordinator, tmp_path: Path) -> AsyncIterator[AgentProcess]:
    process = AgentProcess(
        docker_live.url,
        tmp_path,
        NEXORA_AGENT_EXECUTION_ENGINE="docker",
        NEXORA_AGENT_ALLOWED_IMAGES="python,node,ubuntu",
        NEXORA_AGENT_WATCHDOG_INTERVAL="1",
        NEXORA_AGENT_MONITOR_INTERVAL="1",
    )
    process.start()
    await eventually(lambda: _idle(process), "the agent to be idle", agent=process)
    yield process
    process.kill()


async def eventually(
    predicate: Callable[[], Any],
    what: str,
    timeout: float = 30.0,
    agent: AgentProcess | None = None,
) -> Any:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        value = predicate()
        if asyncio.iscoroutine(value):
            value = await value
        if value:
            return value
        if agent is not None and not agent.alive:
            raise AssertionError(f"the agent exited while waiting for {what}:\n{agent.output()}")
        if asyncio.get_running_loop().time() > deadline:
            tail = agent.output()[-3000:] if agent else ""
            raise AssertionError(f"timed out waiting for {what}\n{tail}")
        await asyncio.sleep(0.2)


async def _idle(agent: AgentProcess) -> bool:
    health = await agent.health()
    return bool(health and health["state"] == "idle")


async def run_task(
    live: LiveCoordinator, agent: AgentProcess, timeout: float = PULL_PATIENCE_SECONDS, **task: Any
) -> dict[str, Any]:
    stack = live.stack
    task_id = await stack.submit_ok(**{**SMALL, **task})
    report = await stack.container.scheduler.run_once()
    assert report.placed == 1, f"not placed: {report}\n{agent.output()[-2000:]}"

    async def done() -> dict[str, Any] | None:
        detail = await stack.get_task(task_id)
        return detail if detail["status"] in ("success", "failed") else None

    detail: dict[str, Any] = await eventually(done, "the task to finish", timeout, agent)
    return detail


async def logs(live: LiveCoordinator, task_id: str) -> list[str]:
    stack = live.stack
    response = await stack.client.get(
        f"/tasks/{task_id}/logs", headers=stack.operator, params={"limit": 500}
    )
    return [e["message"] for e in response.json()["entries"] if e["stream"] != "system"]


async def leftover_containers() -> list[str]:
    client = SdkDockerClient()
    try:
        found = await client.list_containers(["nexora.managed=true"])
    finally:
        await client.close()
    return [item.name for item in found]


async def test_scenario_1_a_python_task_runs_in_a_container_and_returns_its_output(
    docker_live: LiveCoordinator, agent: AgentProcess
) -> None:
    task = await run_task(
        docker_live,
        agent,
        image="python:3.12-alpine",
        command=["python", "-c", "print('hello')"],
    )

    assert task["status"] == "success"
    assert task["result"]["exit_code"] == 0 and task["result"]["container"]["runtime"] == "docker"
    assert await logs(docker_live, task["id"]) == ["hello"]
    assert await leftover_containers() == []


async def test_scenario_2_a_node_task_runs_and_succeeds(
    docker_live: LiveCoordinator, agent: AgentProcess
) -> None:
    task = await run_task(
        docker_live,
        agent,
        image="node:lts-alpine",
        command=["node", "-e", "console.log('hello')"],
    )

    assert task["status"] == "success"
    assert await logs(docker_live, task["id"]) == ["hello"]
    assert await leftover_containers() == []


async def test_scenario_3_a_long_running_task_is_stopped_at_its_timeout(
    docker_live: LiveCoordinator, agent: AgentProcess
) -> None:
    task = await run_task(
        docker_live,
        agent,
        image="python:3.12-alpine",
        command=["python", "-c", "import time; time.sleep(600)"],
        timeout_seconds=3,
    )

    result = task["result"]
    assert task["status"] == "failed" and result["termination_reason"] == "timeout"
    assert result["failure_category"] == "timeout"
    assert await leftover_containers() == []


async def test_scenario_4_a_crashing_container_is_recorded_and_cleaned_up(
    docker_live: LiveCoordinator, agent: AgentProcess
) -> None:
    task = await run_task(
        docker_live,
        agent,
        image="python:3.12-alpine",
        command=["python", "-c", "import sys; print('about to fail'); sys.exit(3)"],
    )

    result = task["result"]
    assert (result["termination_reason"], result["exit_code"]) == ("exited", 3)
    assert result["failure_category"] == "execution"
    assert await logs(docker_live, task["id"]) == ["about to fail"]
    assert await leftover_containers() == []


async def test_a_task_that_exceeds_its_memory_limit_is_oom_killed(
    docker_live: LiveCoordinator, agent: AgentProcess
) -> None:
    task = await run_task(
        docker_live,
        agent,
        image="python:3.12-alpine",
        command=["python", "-c", "b = bytearray(1024 * 1024 * 1024); print(len(b))"],
        required_resources={"cpu_cores": 0.5, "memory_mib": 64},
    )

    result = task["result"]
    assert result["termination_reason"] == "oom_killed"
    assert result["failure_category"] == "oom" and result["container"]["oom_killed"] is True
    assert await leftover_containers() == []


async def test_the_container_security_model_holds_inside_a_real_container(
    docker_live: LiveCoordinator, agent: AgentProcess
) -> None:
    probe = """
import os, socket
print('uid', os.getuid())
try:
    open('/etc/nexora-write-test', 'w')
    print('root-fs', 'writable')
except OSError:
    print('root-fs', 'read-only')
open('/workspace/ok', 'w').write('x')
print('workspace', 'writable')
try:
    socket.create_connection(('1.1.1.1', 53), 2)
    print('network', 'open')
except OSError:
    print('network', 'blocked')
"""
    task = await run_task(
        docker_live, agent, image="python:3.12-alpine", command=["python", "-c", probe]
    )

    assert task["status"] == "success", task["result"]
    assert await logs(docker_live, task["id"]) == [
        "uid 65534",
        "root-fs read-only",
        "workspace writable",
        "network blocked",
    ]


async def test_container_start_is_fast_once_the_image_is_cached_and_nothing_is_left_behind(
    docker_live: LiveCoordinator, agent: AgentProcess
) -> None:
    for _ in range(3):
        task = await run_task(
            docker_live, agent, image="python:3.12-alpine", command=["python", "-c", "print(1)"]
        )
        assert task["status"] == "success"

    health = await agent.health()
    assert health is not None
    start = health["metrics"]["durations"]["container_start_time"]
    assert start["count"] >= 3 and start["last_seconds"] < 5.0
    assert health["metrics"]["cleanup_success_count"] >= 3
    assert health["metrics"]["cleanup_failure_count"] == 0
    assert await leftover_containers() == []
    assert UUID(task["id"])
