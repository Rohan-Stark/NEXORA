import asyncio
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import psutil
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
    register_reply,
    scripted_coordinator,
)

from nexora_agent.app.application import AgentApplication
from nexora_agent.main import run_agent
from nexora_agent.state.local_store import LocalStore, PendingDelivery, RunningTaskRecord

pytestmark = pytest.mark.unit

DOWN = Reply(503, error_body("dependency_unavailable", "later"))


def py(code: str) -> list[str]:
    return ["python", "-c", code]


def requests_for(coordinator: ScriptedCoordinator, task_id: UUID, kind: str) -> list[dict]:  # type: ignore[type-arg]
    return [r.body for r in coordinator.requests_to(f"/tasks/{task_id}/{kind}")]


def logged_messages(coordinator: ScriptedCoordinator, task_id: UUID) -> list[str]:
    return [
        e["message"] for body in requests_for(coordinator, task_id, "logs") for e in body["entries"]
    ]


async def http_request(port: int, path: str, method: str = "GET") -> tuple[int, dict]:  # type: ignore[type-arg]
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"{method} {path} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
    await writer.drain()
    raw = await reader.read()
    writer.close()
    head, _, body = raw.partition(b"\r\n\r\n")
    return int(head.split()[1]), json.loads(body)


async def test_assigned_task_runs_streams_logs_and_reports_the_result(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(
            py("import time; print('hello-from-task'); time.sleep(0.5); print('bye')")
        )
        task_id = UUID(work["task_id"])
        coordinator.on(
            "/nodes/heartbeat", heartbeat_reply([work]), heartbeat_reply([work]), heartbeat_reply()
        )
        agent = AgentHarness(coordinator, tmp_path)
        agent.start()
        await agent.until(lambda: requests_for(coordinator, task_id, "result"), what="the result")
        await agent.until(lambda: agent.state == "idle", what="IDLE after the task")

        (started,) = requests_for(coordinator, task_id, "started")
        (result,) = requests_for(coordinator, task_id, "result")
        assert started["attempt"] == 1
        assert started["container_id"].startswith("local:")
        assert result["termination_reason"] == "exited"
        assert result["exit_code"] == 0
        assert result["duration_seconds"] >= 0.4
        assert "error_message" not in result
        order = [
            r.path.split("/")[-1]
            for r in coordinator.requests
            if r.path.startswith(f"/tasks/{task_id}")
        ]
        assert order.index("started") < order.index("result")
        assert order[-1] != "started"

        messages = logged_messages(coordinator, task_id)
        assert "hello-from-task" in messages
        assert "bye" in messages
        assert any(m.startswith("task finished: exited") for m in messages)
        seqs = [
            e["seq"] for body in requests_for(coordinator, task_id, "logs") for e in body["entries"]
        ]
        assert seqs == sorted(set(seqs))

        busy = [
            hb
            for hb in coordinator.requests_to("/nodes/heartbeat")
            if any(t["task_id"] == str(task_id) for t in hb.body["active_tasks"])
        ]
        assert busy, "the running task must be reported in heartbeats"
        assert busy[0].body["active_tasks"][0]["attempt"] == 1

        metrics = agent.container.metrics
        assert (metrics.task_execution_count, metrics.task_failure_count) == (1, 0)
        assert metrics.registration_count == 1
        assert metrics.heartbeat_success_count >= 3

        assert await agent.stop() == 0
        saved = json.loads(agent.container.store.path.read_text(encoding="utf-8"))
        assert saved["runtime_state"] == "offline"
        assert saved["running_tasks"] == []
        assert saved["node"]["node_name"] == "harness-node"
        assert not agent.container.store.lock_path.exists()
        assert not (agent.settings.state_dir / "work" / f"{task_id}-1").exists()
        history = [(c.source.value, c.target.value) for c in agent.container.state.history]
        assert history[:4] == [
            ("initializing", "registering"),
            ("registering", "online"),
            ("online", "idle"),
            ("idle", "busy"),
        ]


async def test_a_failing_command_is_reported_with_its_exit_code(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(py("import sys; print('oops', file=sys.stderr); sys.exit(3)"))
        task_id = UUID(work["task_id"])
        coordinator.on("/nodes/heartbeat", heartbeat_reply([work]), heartbeat_reply())
        agent = AgentHarness(coordinator, tmp_path)
        agent.start()
        await agent.until(lambda: requests_for(coordinator, task_id, "result"), what="the result")
        (result,) = requests_for(coordinator, task_id, "result")
        assert (result["termination_reason"], result["exit_code"]) == ("exited", 3)
        assert result["error_message"] == "the command exited with code 3"
        await agent.until(
            lambda: agent.container.metrics.task_failure_count == 1, what="failure metric"
        )
        entries = [e for b in requests_for(coordinator, task_id, "logs") for e in b["entries"]]
        assert ("warning", "stderr", "oops") in [
            (e["level"], e["stream"], e["message"]) for e in entries
        ]
        assert await agent.stop() == 0


async def test_a_task_that_cannot_start_reports_start_failed_without_a_started_report(
    tmp_path: Path,
) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(["definitely-not-a-binary-xyz", "--go"])
        task_id = UUID(work["task_id"])
        coordinator.on("/nodes/heartbeat", heartbeat_reply([work]), heartbeat_reply())
        agent = AgentHarness(coordinator, tmp_path)
        agent.start()
        await agent.until(lambda: requests_for(coordinator, task_id, "result"), what="the result")
        (result,) = requests_for(coordinator, task_id, "result")
        assert result["termination_reason"] == "start_failed"
        assert "command not found" in result["error_message"]
        assert "exit_code" not in result
        assert requests_for(coordinator, task_id, "started") == []
        await agent.until(lambda: agent.state == "idle", what="IDLE")
        assert await agent.stop() == 0


async def test_an_invalid_assignment_is_rejected_once_instead_of_running(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(None)
        task_id = UUID(work["task_id"])
        coordinator.on("/nodes/heartbeat", heartbeat_reply([work]), heartbeat_reply())
        agent = AgentHarness(coordinator, tmp_path)
        agent.start()
        await agent.until(lambda: requests_for(coordinator, task_id, "result"), what="the result")
        await asyncio.sleep(0.3)
        (result,) = requests_for(coordinator, task_id, "result")
        assert result["termination_reason"] == "start_failed"
        assert "command is required" in result["error_message"]
        assert agent.container.metrics.task_failure_count == 1
        assert await agent.stop() == 0


async def test_a_task_over_its_timeout_is_killed_and_reported(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(py("import time; time.sleep(60)"), timeout=1)
        task_id = UUID(work["task_id"])
        coordinator.on("/nodes/heartbeat", heartbeat_reply([work]), heartbeat_reply())
        agent = AgentHarness(coordinator, tmp_path)
        agent.start()
        await agent.until(
            lambda: requests_for(coordinator, task_id, "result"),
            timeout=20,
            what="the timeout result",
        )
        (result,) = requests_for(coordinator, task_id, "result")
        assert result["termination_reason"] == "timeout"
        assert result["duration_seconds"] >= 0.9
        assert "exit_code" not in result
        assert await agent.stop() == 0


async def test_a_stop_order_kills_the_task_and_nothing_is_reported(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(py("import time; time.sleep(60)"))
        task_id = UUID(work["task_id"])
        coordinator.on("/nodes/heartbeat", heartbeat_reply([work]))
        agent = AgentHarness(coordinator, tmp_path)
        agent.start()
        await agent.until(lambda: requests_for(coordinator, task_id, "started"), what="started")
        pid = int(requests_for(coordinator, task_id, "started")[0]["container_id"].split(":")[1])
        coordinator.on(
            "/nodes/heartbeat",
            heartbeat_reply(
                stops=[{"task_id": str(task_id), "attempt": 1, "reason": "stale_attempt"}]
            ),
        )
        await agent.until(
            lambda: agent.container.runtime.health()["tasks"]["active"] == [],
            what="the task to be gone",
        )
        await agent.until(lambda: not psutil.pid_exists(pid), what="the process to die")
        await asyncio.sleep(0.3)
        assert requests_for(coordinator, task_id, "result") == []
        await agent.until(lambda: agent.state == "idle", what="IDLE")
        assert await agent.stop() == 0


async def test_unknown_stop_orders_are_ignored(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        coordinator.on(
            "/nodes/heartbeat",
            heartbeat_reply(
                stops=[{"task_id": str(uuid4()), "attempt": 1, "reason": "unknown_task"}]
            ),
        )
        agent = AgentHarness(coordinator, tmp_path)
        agent.start()
        await agent.until(
            lambda: len(coordinator.requests_to("/nodes/heartbeat")) >= 3, what="beats"
        )
        assert agent.state == "idle"
        assert await agent.stop() == 0


async def test_results_and_logs_survive_a_coordinator_outage_and_the_node_recovers(
    tmp_path: Path,
) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(py("import time; print('before'); time.sleep(1.2); print('after')"))
        task_id = UUID(work["task_id"])
        coordinator.on("/nodes/heartbeat", heartbeat_reply([work]), heartbeat_reply())
        agent = AgentHarness(coordinator, tmp_path)
        agent.start()
        await agent.until(lambda: requests_for(coordinator, task_id, "started"), what="started")

        for route in ("/nodes/heartbeat", "/tasks/*/logs", "/tasks/*/result"):
            coordinator.on(route, DOWN)
        await agent.until(lambda: agent.state == "offline", what="OFFLINE during the outage")
        await agent.until(
            lambda: agent.container.runtime.health()["tasks"]["awaiting_report"] == 1,
            what="the finished task to await its report",
        )
        await agent.until(
            lambda: agent.container.reporter.pending_count == 1, what="a pending report"
        )
        await agent.until(
            lambda: bool(
                json.loads(agent.container.store.path.read_text(encoding="utf-8"))[
                    "pending_deliveries"
                ]
            ),
            what="the pending report to be persisted",
        )
        persisted = json.loads(agent.container.store.path.read_text(encoding="utf-8"))
        assert persisted["pending_deliveries"][0]["kind"] == "result"
        assert persisted["pending_deliveries"][0]["payload"]["exit_code"] == 0
        assert agent.container.metrics.heartbeat_failure_count >= 2
        assert agent.container.metrics.retry_count >= 1

        ok_route(coordinator)
        coordinator.on("/nodes/heartbeat", heartbeat_reply())
        await agent.until(lambda: agent.state == "idle", what="recovery to IDLE")
        await agent.until(
            lambda: agent.container.reporter.pending_count == 0, what="the result delivery"
        )
        await agent.until(
            lambda: (
                "after" in logged_messages(coordinator, task_id)
                and any(r.at for r in coordinator.requests_to(f"/tasks/{task_id}/result"))
            ),
            what="logs and result after recovery",
        )
        targets = [c.target.value for c in agent.container.state.history]
        assert "offline" in targets
        assert targets.index("offline") < len(targets) - 1
        assert await agent.stop() == 0
        saved = json.loads(agent.container.store.path.read_text(encoding="utf-8"))
        assert saved["pending_deliveries"] == []
        assert saved["pending_logs"] == []


async def test_rejected_credentials_trigger_reregistration_with_the_new_token(
    tmp_path: Path,
) -> None:
    with scripted_coordinator() as coordinator:
        node_id = uuid4()
        ok_route(coordinator, node_id)
        coordinator.on(
            "/nodes/register",
            register_reply(node_id, token="dmn_" + "1" * 40),
            register_reply(node_id, token="dmn_" + "2" * 40),
        )
        coordinator.on(
            "/nodes/heartbeat",
            heartbeat_reply(),
            heartbeat_reply(),
            Reply(401, error_body("invalid_token", "token rotated")),
            heartbeat_reply(),
        )
        agent = AgentHarness(coordinator, tmp_path)
        agent.start()
        await agent.until(
            lambda: len(coordinator.requests_to("/nodes/register")) == 2, what="re-registration"
        )
        await agent.until(
            lambda: any(
                r.headers.get("Authorization") == "Bearer dmn_" + "2" * 40
                for r in coordinator.requests_to("/nodes/heartbeat")
            ),
            what="a heartbeat with the rotated token",
        )
        await agent.until(lambda: agent.state == "idle", what="IDLE after re-registration")
        assert agent.container.metrics.registration_count == 2
        targets = [c.target.value for c in agent.container.state.history]
        assert targets.count("registering") == 2
        assert await agent.stop() == 0


async def test_a_paused_runtime_leaves_assignments_alone_until_resumed(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(py("print('resumed run')"))
        task_id = UUID(work["task_id"])
        agent = AgentHarness(coordinator, tmp_path)
        agent.start()
        await agent.until(lambda: agent.state == "idle", what="IDLE")
        agent.container.runtime.pause()
        assert agent.container.runtime.paused
        assert agent.container.runtime.health()["paused"] is True
        coordinator.on("/nodes/heartbeat", heartbeat_reply([work]))
        beats = len(coordinator.requests_to("/nodes/heartbeat"))
        await agent.until(
            lambda: len(coordinator.requests_to("/nodes/heartbeat")) >= beats + 4,
            what="paused beats",
        )
        assert requests_for(coordinator, task_id, "started") == []
        assert agent.state == "idle"
        agent.container.runtime.resume()
        await agent.until(
            lambda: requests_for(coordinator, task_id, "result"), what="the resumed task"
        )
        coordinator.on("/nodes/heartbeat", heartbeat_reply())
        assert await agent.stop() == 0


async def test_a_restarted_agent_delivers_old_results_and_kills_orphaned_processes(
    tmp_path: Path,
) -> None:
    orphan = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        ghost = uuid4()
        store = LocalStore(tmp_path / "state")
        store.load()
        store.state.pending_deliveries = [
            PendingDelivery(
                kind="result",
                task_id=ghost,
                attempt=1,
                payload={
                    "attempt": 1,
                    "termination_reason": "exited",
                    "exit_code": 0,
                    "duration_seconds": 1.0,
                },
                created_at=datetime.now(UTC),
            )
        ]
        store.state.running_tasks = [
            RunningTaskRecord(
                task_id=uuid4(),
                attempt=1,
                pid=orphan.pid,
                create_time=psutil.Process(orphan.pid).create_time(),
            )
        ]
        store.save()

        with scripted_coordinator() as coordinator:
            ok_route(coordinator)
            agent = AgentHarness(coordinator, tmp_path)
            agent.start()
            await agent.until(
                lambda: requests_for(coordinator, ghost, "result"), what="the old result"
            )
            await agent.until(lambda: orphan.poll() is not None, what="the orphan to be killed")
            (delivered,) = requests_for(coordinator, ghost, "result")
            assert delivered["exit_code"] == 0
            await agent.until(
                lambda: agent.container.reporter.pending_count == 0, what="empty queue"
            )
            assert await agent.stop() == 0
            saved = json.loads(agent.container.store.path.read_text(encoding="utf-8"))
            assert saved["pending_deliveries"] == []
            assert saved["running_tasks"] == []
    finally:
        if orphan.poll() is None:
            orphan.kill()
        orphan.wait()


async def test_shutdown_kills_unfinished_tasks_and_leaves_their_fate_to_the_coordinator(
    tmp_path: Path,
) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        work = assignment(py("import time; time.sleep(60)"))
        task_id = UUID(work["task_id"])
        coordinator.on("/nodes/heartbeat", heartbeat_reply([work]), heartbeat_reply())
        agent = AgentHarness(coordinator, tmp_path, shutdown_grace_seconds=0.3)
        agent.start()
        await agent.until(lambda: requests_for(coordinator, task_id, "started"), what="started")
        pid = int(requests_for(coordinator, task_id, "started")[0]["container_id"].split(":")[1])
        assert await agent.stop() == 0
        assert not psutil.pid_exists(pid)
        assert requests_for(coordinator, task_id, "result") == []
        saved = json.loads(agent.container.store.path.read_text(encoding="utf-8"))
        assert saved["runtime_state"] == "offline"
        assert saved["running_tasks"] == []


async def test_a_rejected_join_token_stops_the_agent_with_a_failure(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        coordinator.on("/nodes/register", Reply(401, error_body("invalid_token", "bad join token")))
        agent = AgentHarness(coordinator, tmp_path)
        agent.start()
        assert await agent.wait_exit() == 1
        assert agent.state in {"offline", "error"}
        assert not agent.container.store.lock_path.exists()
        assert coordinator.requests_to("/nodes/heartbeat") == []


async def test_a_second_agent_on_the_same_state_directory_is_refused(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        first = AgentHarness(coordinator, tmp_path)
        first.start()
        await first.until(lambda: first.state == "idle", what="IDLE")
        second = AgentHarness(coordinator, tmp_path)
        assert await run_agent(second.settings, asyncio.Event()) == 3
        assert first.state == "idle"
        assert await first.stop() == 0


async def test_run_agent_exits_cleanly_when_asked_to_stop(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        harness = AgentHarness(coordinator, tmp_path)
        stop = asyncio.Event()
        runner = asyncio.create_task(run_agent(harness.settings, stop))
        while not coordinator.requests_to("/nodes/heartbeat"):
            await asyncio.sleep(0.05)
        stop.set()
        assert await asyncio.wait_for(runner, 20) == 0


async def test_startup_waits_out_an_unavailable_coordinator(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        coordinator.on("/nodes/register", DOWN, DOWN, register_reply())
        agent = AgentHarness(coordinator, tmp_path)
        agent.start()
        await agent.until(lambda: agent.state == "idle", what="IDLE after a delayed registration")
        assert len(coordinator.requests_to("/nodes/register")) == 3
        assert agent.container.metrics.retry_count >= 2
        assert await agent.stop() == 0


async def test_shutdown_during_a_long_registration_outage_is_graceful(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        coordinator.on("/nodes/register", DOWN)
        agent = AgentHarness(coordinator, tmp_path, retry_base_delay=30, retry_max_delay=30)
        agent.start()
        await agent.until(
            lambda: coordinator.requests_to("/nodes/register"), what="the first attempt"
        )
        agent.stop_event.set()
        assert await agent.wait_exit() == 0
        assert not agent.container.store.lock_path.exists()


async def test_the_health_endpoint_reports_state_metrics_and_refuses_everything_else(
    tmp_path: Path,
) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        agent = AgentHarness(coordinator, tmp_path, node_tags="gpu,rack:a1", environment="test")
        agent.start()
        await agent.until(lambda: agent.state == "idle", what="IDLE")
        await agent.until(lambda: agent.health_port > 0, what="the health endpoint")
        await agent.until(
            lambda: agent.container.metrics.heartbeat_success_count >= 1, what="a heartbeat"
        )
        port = agent.health_port
        assert port > 0

        status, health = await http_request(port, "/health")
        assert status == 200
        assert health["status"] == "ok"
        assert health["state"] == "idle"
        assert health["node_id"] == str(agent.container.identity.node_id)
        assert health["node_name"] == "harness-node"
        assert health["tags"] == ["gpu", "rack:a1"]
        assert health["environment"] == "test"
        assert health["tasks"]["executing"] == 0
        assert health["heartbeat"]["sequence"] >= 1
        assert health["metrics"]["registration_count"] == 1
        assert [t["to"] for t in health["transitions"]][:2] == ["registering", "online"]
        assert JOIN_TOKEN not in json.dumps(health)

        status, metrics = await http_request(port, "/metrics?pretty=1")
        assert status == 200
        assert metrics["heartbeat_success_count"] >= 1
        assert {
            "heartbeat_failure_count",
            "task_execution_count",
            "task_failure_count",
            "retry_count",
        } <= set(metrics)

        status, root = await http_request(port, "/")
        assert status == 200
        assert root["status"] == "ok"
        assert root["endpoints"] == ["/health", "/metrics"]

        assert (await http_request(port, "/nope"))[0] == 404
        assert (await http_request(port, "/health", "POST"))[0] == 405

        coordinator.on("/nodes/heartbeat", DOWN)
        await agent.until(lambda: agent.state == "offline", what="OFFLINE")
        status, health = await http_request(port, "/health")
        assert (status, health["status"], health["state"]) == (503, "degraded", "offline")
        assert await agent.stop() == 0
        with pytest.raises(OSError):
            await asyncio.open_connection("127.0.0.1", port)


async def test_the_health_endpoint_can_be_disabled(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        agent = AgentHarness(coordinator, tmp_path, health_enabled=False)
        assert agent.container.health is None
        agent.start()
        await agent.until(lambda: agent.state == "idle", what="IDLE")
        assert await agent.stop() == 0


async def test_application_shutdown_is_idempotent(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        ok_route(coordinator)
        agent = AgentHarness(coordinator, tmp_path)
        application: AgentApplication = agent.application
        agent.start()
        await agent.until(lambda: agent.state == "idle", what="IDLE")
        assert await agent.stop() == 0
        await application.shutdown()
        assert application.container is agent.container


async def test_a_busy_health_port_does_not_stop_the_agent(tmp_path: Path) -> None:
    blocker = await asyncio.start_server(lambda _reader, _writer: None, "127.0.0.1", 0)
    port = blocker.sockets[0].getsockname()[1]
    try:
        with scripted_coordinator() as coordinator:
            ok_route(coordinator)
            agent = AgentHarness(coordinator, tmp_path, health_port=port)
            agent.start()
            await agent.until(lambda: agent.state == "idle", what="IDLE without a health endpoint")
            await agent.until(
                lambda: agent.container.metrics.heartbeat_success_count >= 1, what="a heartbeat"
            )
            assert await agent.stop() == 0
    finally:
        blocker.close()
        await blocker.wait_closed()
