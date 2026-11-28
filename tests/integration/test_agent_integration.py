"""Agent against the real coordinator over HTTP (PostgreSQL and Redis required, see tests/README.md).

The scheduler is not built yet (Prompt 4), so a test plays its role by committing the placement through the
coordinator's own task service, exactly as `Stack.assign` does elsewhere. Everything after the assignment is
the real protocol: heartbeat delivery, started, logs and result over HTTP.
"""

import asyncio
from pathlib import Path
from uuid import UUID

import pytest
from agent_support import AgentHarness
from live_coordinator import LiveCoordinator, node_ref

pytestmark = pytest.mark.integration


def py(code: str) -> list[str]:
    return ["python", "-c", code]


async def start_agent(live: LiveCoordinator, tmp_path: Path, **overrides: object) -> AgentHarness:
    agent = AgentHarness(live, tmp_path, **overrides)  # type: ignore[arg-type]
    agent.start()
    await agent.until(lambda: agent.state == "idle", what="the agent to reach IDLE")
    return agent


async def run_task(
    live: LiveCoordinator, agent: AgentHarness, command: list[str], **overrides: object
) -> tuple[UUID, dict[str, object]]:
    stack = live.stack
    task_id = await stack.submit_ok(command=command, **overrides)
    await stack.assign(task_id, node_ref(agent.container.identity.node_id))
    final: dict[str, object] = {}

    async def finished() -> bool:
        final.update(await stack.get_task(task_id))
        return final["status"] in ("success", "failed")

    deadline = asyncio.get_running_loop().time() + 30
    while not await finished():
        assert asyncio.get_running_loop().time() < deadline, f"task still {final['status']}"
        await asyncio.sleep(0.1)
    return task_id, final


async def test_registration_creates_the_node_with_measured_hardware(
    live_coordinator: LiveCoordinator, tmp_path: Path
) -> None:
    agent = await start_agent(live_coordinator, tmp_path)
    node_id = agent.container.identity.node_id
    assert node_id is not None
    node = await live_coordinator.stack.get_node(node_id)
    snapshot = agent.container.registration.snapshot
    assert snapshot is not None
    assert node["status"] in ("online", "busy")
    assert node["hostname"] == "harness-node"
    assert node["cpu_cores"] == snapshot.cpu.logical_count
    assert node["ram_total_mib"] == snapshot.memory.total_mib
    assert node["os_type"] == snapshot.system.os_type
    assert node["arch"] == snapshot.system.arch
    assert node["gpu_present"] == snapshot.gpu.present
    assert node["docker_available"] == snapshot.docker.available
    assert node["agent_version"] == "0.1.0.dev0"
    assert await agent.stop() == 0


async def test_reregistering_the_same_machine_keeps_the_node_identity(
    live_coordinator: LiveCoordinator, tmp_path: Path
) -> None:
    first = await start_agent(live_coordinator, tmp_path)
    node_id = first.container.identity.node_id
    assert await first.stop() == 0
    second = await start_agent(live_coordinator, tmp_path)
    assert second.container.identity.node_id == node_id
    assert second.container.store.state.node is not None
    assert await second.stop() == 0


async def test_heartbeats_keep_the_node_alive_and_report_metrics(
    live_coordinator: LiveCoordinator, tmp_path: Path
) -> None:
    agent = await start_agent(live_coordinator, tmp_path)
    await agent.until(
        lambda: agent.container.metrics.heartbeat_success_count >= 3, what="3 heartbeats"
    )
    node = await live_coordinator.stack.get_node(
        agent.container.identity.node_id, history_minutes=5
    )
    assert node["latest_metrics"] is not None
    assert 0 <= node["latest_metrics"]["cpu_usage_percent"] <= 100
    assert 0 < node["latest_metrics"]["ram_usage_percent"] <= 100
    assert node["status"] == "online"
    assert agent.container.heartbeat.last_sent_at is not None
    assert await agent.stop() == 0


async def test_assigned_task_is_fetched_executed_and_its_result_returned(
    live_coordinator: LiveCoordinator, tmp_path: Path
) -> None:
    agent = await start_agent(live_coordinator, tmp_path)
    _task_id, task = await run_task(
        live_coordinator, agent, py("import time; print('integration-ok'); time.sleep(0.3)")
    )
    assert task["status"] == "success"
    assert task["assigned_node_id"] == str(agent.container.identity.node_id)
    result = task["result"]
    assert result["termination_reason"] == "exited"  # type: ignore[index]
    assert result["exit_code"] == 0  # type: ignore[index]
    assert result["success"] is True  # type: ignore[index]
    assert result["duration_seconds"] >= 0.25  # type: ignore[index,operator]
    events = {event["to_status"] for event in task["events"]}  # type: ignore[union-attr]
    assert {"assigned", "running", "success"} <= events
    assert agent.container.metrics.task_execution_count == 1
    assert await agent.stop() == 0


async def test_failing_task_returns_its_exit_code_and_reason(
    live_coordinator: LiveCoordinator, tmp_path: Path
) -> None:
    agent = await start_agent(live_coordinator, tmp_path)
    _, task = await run_task(live_coordinator, agent, py("import sys; sys.exit(3)"))
    assert task["status"] == "failed"
    assert task["status_reason"] == "exited"
    assert task["result"]["exit_code"] == 3  # type: ignore[index]
    assert task["result"]["success"] is False  # type: ignore[index]
    assert agent.container.metrics.task_failure_count == 1
    assert await agent.stop() == 0


async def test_unstartable_task_is_reported_as_start_failed(
    live_coordinator: LiveCoordinator, tmp_path: Path
) -> None:
    agent = await start_agent(live_coordinator, tmp_path)
    _, task = await run_task(live_coordinator, agent, ["no-such-binary-xyz", "--flag"])
    assert task["status"] == "failed"
    assert task["status_reason"] == "start_failed"
    assert "command not found" in task["result"]["error_message"]  # type: ignore[index,operator]
    assert await agent.stop() == 0


async def test_task_over_its_timeout_is_killed_and_reported(
    live_coordinator: LiveCoordinator, tmp_path: Path
) -> None:
    agent = await start_agent(live_coordinator, tmp_path)
    _, task = await run_task(
        live_coordinator, agent, py("import time; time.sleep(60)"), timeout_seconds=1
    )
    assert task["status"] == "failed"
    assert task["result"]["termination_reason"] == "timeout"  # type: ignore[index]
    assert await agent.stop() == 0


async def test_logs_are_delivered_in_order_with_levels_and_streams(
    live_coordinator: LiveCoordinator, tmp_path: Path
) -> None:
    agent = await start_agent(live_coordinator, tmp_path)
    code = "import sys\nfor i in range(250): print(f'out-{i}')\nprint('problem', file=sys.stderr)\n"
    task_id, _ = await run_task(live_coordinator, agent, py(code))
    stack = live_coordinator.stack
    entries: list[dict[str, object]] = []
    after = -1
    for _ in range(10):
        response = await stack.client.get(
            f"/tasks/{task_id}/logs",
            headers=stack.operator,
            params={"attempt": 1, "after_seq": after, "limit": 500},
        )
        assert response.status_code == 200, response.text
        page = response.json()
        entries += page["entries"]
        after = page["next_after_seq"]
        if page["complete"] or not page["entries"]:
            break
    messages = [e["message"] for e in entries if e["stream"] == "stdout"]
    assert messages == [f"out-{i}" for i in range(250)]
    assert [e["seq"] for e in entries] == sorted(e["seq"] for e in entries)
    stderr = [e for e in entries if e["stream"] == "stderr"]
    assert [(e["level"], e["message"]) for e in stderr] == [("warning", "problem")]
    system = [e["message"] for e in entries if e["stream"] == "system"]
    assert any(m.startswith("task started") for m in system)
    assert any(m.startswith("task finished: exited") for m in system)
    assert await agent.stop() == 0


async def test_stale_attempt_stop_order_kills_the_running_process(
    live_coordinator: LiveCoordinator, tmp_path: Path
) -> None:
    agent = await start_agent(live_coordinator, tmp_path)
    stack = live_coordinator.stack
    task_id = await stack.submit_ok(command=py("import time; time.sleep(60)"))
    await stack.assign(task_id, node_ref(agent.container.identity.node_id))
    await agent.until(
        lambda: agent.container.runtime.health()["tasks"]["executing"] == 1, what="the task to run"
    )
    await asyncio.sleep(0.3)
    # The coordinator moves on (here: the task is failed from outside); the agent must stop the process.
    await stack.run_sql(
        "UPDATE tasks SET status = 'failed', status_reason = 'run_timeout', completed_at = now() "
        "WHERE id = :id",
        id=task_id,
    )
    await agent.until(
        lambda: agent.container.runtime.health()["tasks"]["active"] == [],
        what="the task to be stopped",
    )
    assert await agent.stop() == 0
