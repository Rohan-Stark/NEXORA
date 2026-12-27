"""The three agent scenarios, run as a real `python -m nexora_agent` process against a live coordinator.

Needs PostgreSQL and Redis (NEXORA_TEST_DATABASE_URL / NEXORA_TEST_REDIS_URL). The agent is a separate
operating-system process configured only through environment variables, exactly as an operator runs it.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from agent_process import AgentProcess
from live_coordinator import LiveCoordinator, node_ref

pytestmark = pytest.mark.e2e


@pytest_asyncio.fixture
async def agent_process(
    live_coordinator: LiveCoordinator, tmp_path: Path
) -> AsyncIterator[AgentProcess]:
    process = AgentProcess(live_coordinator.url, tmp_path)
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
        await asyncio.sleep(0.1)


async def find_node(live: LiveCoordinator, hostname: str) -> dict[str, Any] | None:
    stack = live.stack
    response = await stack.client.get("/nodes", headers=stack.operator)
    for node in response.json()["items"]:
        if node["hostname"] == hostname:
            return dict(node)
    return None


async def test_scenario_1_agent_registers_heartbeats_and_goes_online(
    live_coordinator: LiveCoordinator, agent_process: AgentProcess
) -> None:
    agent_process.start()
    node = await eventually(
        lambda: find_node(live_coordinator, agent_process.name),
        "the node to register",
        agent=agent_process,
    )
    node_id = UUID(node["id"])

    health = await eventually(
        lambda: _healthy_idle(agent_process), "the agent to report IDLE", agent=agent_process
    )
    assert health["node_id"] == str(node_id)
    assert health["tags"] == ["e2e", "test"]

    await eventually(
        lambda: _heartbeats_recorded(live_coordinator, node_id),
        "persisted heartbeats",
        agent=agent_process,
    )
    detail = await live_coordinator.stack.get_node(node_id, history_minutes=5)
    assert detail["status"] == "online"
    assert detail["latest_metrics"] is not None
    assert detail["os_type"] in ("windows", "linux", "macos")

    assert await asyncio.to_thread(agent_process.stop) == 0
    events = [e["event"] for e in agent_process.log_events()]
    for expected in ("agent.starting", "registration.succeeded", "agent.started", "agent.stopped"):
        assert expected in events


async def _healthy_idle(agent: AgentProcess) -> dict[str, Any] | None:
    health = await agent.health()
    return health if health and health["state"] == "idle" else None


async def _heartbeats_recorded(live: LiveCoordinator, node_id: UUID) -> bool:
    count = await live.stack.scalar(
        "SELECT count(*) FROM heartbeats WHERE node_id = :id", id=node_id
    )
    return bool(count >= 1)


async def test_scenario_2_task_is_polled_executed_and_its_result_returned(
    live_coordinator: LiveCoordinator, agent_process: AgentProcess
) -> None:
    stack = live_coordinator.stack
    agent_process.start()
    node = await eventually(
        lambda: find_node(live_coordinator, agent_process.name),
        "the node to register",
        agent=agent_process,
    )
    await eventually(lambda: _healthy_idle(agent_process), "IDLE", agent=agent_process)

    task_id = await stack.submit_ok(
        command=[
            "python",
            "-c",
            "print('e2e-result'); import sys; print('e2e-warn', file=sys.stderr)",
        ]
    )
    assert (await stack.get_task(task_id))["status"] == "queued"
    await stack.assign(task_id, node_ref(UUID(node["id"])))  # stands in for the Prompt 4 scheduler

    task = await eventually(
        lambda: _finished_task(live_coordinator, task_id), "the task to finish", agent=agent_process
    )
    assert task["status"] == "success"
    assert task["result"]["exit_code"] == 0
    assert task["assigned_node_id"] == node["id"]

    response = await stack.client.get(f"/tasks/{task_id}/logs", headers=stack.operator)
    entries = response.json()["entries"]
    assert [(e["stream"], e["message"]) for e in entries if e["stream"] != "system"] == [
        ("stdout", "e2e-result"),
        ("stderr", "e2e-warn"),
    ]
    await eventually(
        lambda: _node_online(live_coordinator, UUID(node["id"])), "the node to be online again"
    )
    # In a thread: a blocking stop would freeze the in-process coordinator the agent's last heartbeat needs.
    assert await asyncio.to_thread(agent_process.stop) == 0


async def _finished_task(live: LiveCoordinator, task_id: UUID) -> dict[str, Any] | None:
    task = await live.stack.get_task(task_id)
    return task if task["status"] in ("success", "failed") else None


async def _node_online(live: LiveCoordinator, node_id: UUID) -> bool:
    return bool((await live.stack.get_node(node_id))["status"] == "online")


async def test_scenario_3_coordinator_failure_is_retried_and_recovered(
    live_coordinator: LiveCoordinator, agent_process: AgentProcess
) -> None:
    stack = live_coordinator.stack
    agent_process.start()
    node = await eventually(
        lambda: find_node(live_coordinator, agent_process.name),
        "the node to register",
        agent=agent_process,
    )
    node_id = UUID(node["id"])
    await eventually(lambda: _healthy_idle(agent_process), "IDLE", agent=agent_process)

    code = "import time; print('before outage', flush=True); time.sleep(3); print('after outage', flush=True)"
    task_id = await stack.submit_ok(command=["python", "-c", code])
    await stack.assign(task_id, node_ref(node_id))
    await eventually(
        lambda: _task_status(live_coordinator, task_id, "running"),
        "the task to start",
        agent=agent_process,
    )

    # The coordinator disappears while the task runs; it finishes during the outage.
    await live_coordinator.stop()
    offline = await eventually(
        lambda: _offline_health(agent_process),
        "the agent to notice the outage",
        agent=agent_process,
    )
    assert offline["metrics"]["heartbeat_failure_count"] >= 1
    assert offline["metrics"]["retry_count"] >= 1
    assert agent_process.alive
    await eventually(
        lambda: _awaiting_report(agent_process),
        "the finished task to await its report",
        agent=agent_process,
    )
    state_file = json.loads((agent_process.state_dir / "state.json").read_text(encoding="utf-8"))
    assert state_file["pending_deliveries"], "the result must be persisted while undeliverable"

    # The coordinator returns: the agent recovers on its own and delivers everything.
    await live_coordinator.start()
    task = await eventually(
        lambda: _finished_task(live_coordinator, task_id),
        "the task result after recovery",
        agent=agent_process,
    )
    assert task["status"] == "success"
    assert task["result"]["exit_code"] == 0
    health = await eventually(
        lambda: _healthy_idle(agent_process), "IDLE after recovery", agent=agent_process
    )
    assert health["pending"]["reports"] == 0
    await eventually(lambda: _node_online(live_coordinator, node_id), "the node online again")

    response = await stack.client.get(f"/tasks/{task_id}/logs", headers=stack.operator)
    messages = [e["message"] for e in response.json()["entries"] if e["stream"] == "stdout"]
    assert messages == ["before outage", "after outage"]

    assert await asyncio.to_thread(agent_process.stop) == 0
    events = [e["event"] for e in agent_process.log_events()]
    assert "heartbeat.failed" in events
    assert "state.transition" in events
    assert (
        events.count("registration.succeeded") == 1
    )  # the same token kept working after the outage


async def _task_status(live: LiveCoordinator, task_id: UUID, status: str) -> bool:
    return bool((await live.stack.get_task(task_id))["status"] == status)


async def _offline_health(agent: AgentProcess) -> dict[str, Any] | None:
    health = await agent.health()
    return health if health and health["state"] == "offline" else None


async def _awaiting_report(agent: AgentProcess) -> bool:
    health = await agent.health()
    return bool(health and health["tasks"]["awaiting_report"] == 1)
