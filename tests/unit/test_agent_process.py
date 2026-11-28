"""The real `python -m nexora_agent` process: configuration, signals, JSON logs, exit codes."""

import asyncio
import json
from pathlib import Path
from uuid import UUID

import pytest
from agent_process import JOIN_TOKEN, AgentProcess
from agent_support import (
    Reply,
    ScriptedCoordinator,
    assignment,
    error_body,
    heartbeat_reply,
    ok_route,
    scripted_coordinator,
)

pytestmark = pytest.mark.unit


async def wait_for(
    predicate: object, process: AgentProcess, what: str, timeout: float = 30.0
) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():  # type: ignore[operator]
        if not process.alive:
            raise AssertionError(f"the agent exited while waiting for {what}:\n{process.output()}")
        if loop.time() > deadline:
            raise AssertionError(f"timed out waiting for {what}:\n{process.output()[-2000:]}")
        await asyncio.sleep(0.1)


def results(coordinator: ScriptedCoordinator, task_id: UUID) -> list[dict]:  # type: ignore[type-arg]
    return [r.body for r in coordinator.requests_to(f"/tasks/{task_id}/result")]


async def test_the_process_registers_runs_a_task_and_stops_gracefully(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(["python", "-c", "print('from the real process')"])
        task_id = UUID(work["task_id"])
        coordinator.on("/nodes/heartbeat", heartbeat_reply([work]), heartbeat_reply())
        agent = AgentProcess(coordinator.url, tmp_path, name="process-node")
        agent.start()
        try:
            await wait_for(lambda: results(coordinator, task_id), agent, "the task result")
            assert results(coordinator, task_id)[0]["exit_code"] == 0
            health = None
            for _ in range(50):
                health = await agent.health()
                if health and health["state"] == "idle":
                    break
                await asyncio.sleep(0.1)
            assert health is not None
            assert health["state"] == "idle"
            assert health["tags"] == ["e2e", "test"]
            assert health["metrics"]["task_execution_count"] == 1
            code = agent.stop()
        finally:
            agent.kill()

        assert code == 0
        output = agent.output()
        assert JOIN_TOKEN not in output
        events = agent.log_events()
        assert events, output
        for record in events:
            assert record["service_name"] == "nexora-agent"
            assert {"node_id", "node_name", "task_id", "request_id"} <= set(record)
            assert record["timestamp"].endswith("Z")
        names = [record["event"] for record in events]
        for expected in (
            "agent.starting",
            "registration.succeeded",
            "task.finished",
            "agent.stopped",
        ):
            assert expected in names
        assert names.index("agent.starting") < names.index("registration.succeeded")
        assert names[-1] == "agent.stopped"
        saved = json.loads((agent.state_dir / "state.json").read_text(encoding="utf-8"))
        assert saved["runtime_state"] == "offline"
        assert not (agent.state_dir / "agent.lock").exists()
        assert any(
            "from the real process" in str(body)
            for body in (r.body for r in coordinator.requests_to(f"/tasks/{task_id}/logs"))
        )


async def test_the_process_exits_with_code_2_on_invalid_configuration(tmp_path: Path) -> None:
    agent = AgentProcess("not-a-url", tmp_path)
    agent.start()
    try:
        code = agent.wait()
    finally:
        agent.kill()
    assert code == 2
    error = json.loads(agent.output().strip().splitlines()[-1])["error"]
    assert error["code"] == "configuration_invalid"
    assert JOIN_TOKEN not in agent.output()


async def test_the_process_exits_with_code_1_when_the_join_token_is_rejected(
    tmp_path: Path,
) -> None:
    with scripted_coordinator() as coordinator:
        coordinator.on("/nodes/register", Reply(401, error_body("invalid_token", "bad join token")))
        agent = AgentProcess(coordinator.url, tmp_path)
        agent.start()
        try:
            code = agent.wait()
        finally:
            agent.kill()
        assert code == 1
        assert any(e["event"] == "registration.rejected" for e in agent.log_events())
        assert JOIN_TOKEN not in agent.output()


async def test_a_second_process_on_the_same_state_directory_exits_with_code_3(
    tmp_path: Path,
) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        first = AgentProcess(coordinator.url, tmp_path, name="first")
        first.start()
        try:
            await wait_for(
                lambda: coordinator.requests_to("/nodes/heartbeat"), first, "the first agent"
            )
            second = AgentProcess(coordinator.url, tmp_path / "second-logs", name="second")
            second.log_path.parent.mkdir()
            second.state_dir = first.state_dir
            second.start()
            try:
                assert second.wait() == 3
            finally:
                second.kill()
            assert first.alive
            assert first.stop() == 0
        finally:
            first.kill()
