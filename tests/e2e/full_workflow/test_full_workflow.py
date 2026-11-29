"""Full workflow: register, heartbeat, submit, schedule, execute, stream logs, store results, fail over, observe.

One narrative on a real coordinator with real agent processes, checking at each step what an operator (and so
the dashboard) would see.
"""

from pathlib import Path
from typing import Any

import pytest
from cluster_support import Cluster, eventually

pytestmark = pytest.mark.e2e


async def test_the_complete_platform_workflow(
    cluster: Cluster, tmp_path: Path, coordinator_events: list[dict[str, Any]]
) -> None:
    stack = cluster.stack
    health = await stack.client.get("/health")
    assert health.json()["status"] == "ok" and health.json()["checks"] == {
        "postgres": "ok",
        "redis": "ok",
    }

    # 1. Two agents register and report resources.
    first, first_node = await cluster.start_agent("flow-a")
    second, second_node = await cluster.start_agent("flow-b")
    assert {n["hostname"] for n in await cluster.nodes()} == {"flow-a", "flow-b"}

    # 2. A quick task completes; the operator sees its placement, logs and result.
    quick = await cluster.submit(
        command=["python", "-c", "print('quick job')"], name="quick", priority=10
    )
    done = await cluster.wait_status(quick, ("success", "failed"), agents=(first, second))
    assert done["status"] == "success" and done["priority"] == 10
    assert [e["message"] for e in await cluster.logs(quick) if e["stream"] == "stdout"] == [
        "quick job"
    ]
    explanation = await stack.client.get(f"/scheduler/explanations/{quick}", headers=stack.operator)
    assert explanation.json()["outcome"] == "placed"

    # 3. A long task streams its output while it runs.
    marker = tmp_path / "workflow-marker"
    program = (
        "import pathlib, time; m = pathlib.Path(r'" + str(marker) + "'); first = not m.exists(); "
        "m.write_text('x'); [print(f'tick {i}', flush=True) or time.sleep(0.5) for i in range(240 if first else 2)]; "
        "print('done', flush=True)"
    )
    long_id = await cluster.submit(command=["python", "-c", program], name="long", max_attempts=3)
    running = await cluster.wait_status(long_id, ("running",), agents=(first, second))
    victim_name = "flow-a" if running["assigned_node_id"] == first_node["id"] else "flow-b"
    victim, survivor_node = (
        (first, second_node) if victim_name == "flow-a" else (second, first_node)
    )

    async def streaming() -> bool:
        return any(e["message"].startswith("tick") for e in await cluster.logs(long_id))

    await eventually(streaming, "log lines to stream while the task runs", agents=(first, second))
    assert (await cluster.task(long_id))["status"] == "running", "output arrives before completion"

    summary = (await stack.client.get("/cluster/summary", headers=stack.operator)).json()
    assert summary["tasks"]["running"] == 1 and summary["tasks"]["success"] == 1
    assert summary["resources"]["cpu_cores"]["reserved"] > 0

    # 4. The node running it crashes; the task finishes on the other node.
    victim.kill()
    survivor = second if victim is first else first
    final = await cluster.wait_status(
        long_id, ("success", "failed"), timeout=150, agents=(survivor,)
    )
    assert final["status"] == "success"
    assert final["assigned_node_id"] == survivor_node["id"]
    assert final["run_count"] >= 2

    # 5. Everything an operator reads afterwards is consistent.
    history = await cluster.history(task_id=str(long_id))
    assert {item["trigger"] for item in history} == {"schedule", "reschedule"}
    messages = [e["message"] for e in await cluster.logs(long_id) if e["stream"] == "stdout"]
    assert messages[-1] == "done"

    summary = (await stack.client.get("/cluster/summary", headers=stack.operator)).json()
    assert summary["tasks"]["success"] == 2 and summary["tasks"]["failed"] == 0
    assert summary["tasks"]["total"] == 2
    assert next(t["name"] for t in summary["recent"]["executions"]) in {"quick", "long"}
    status = (await stack.client.get("/scheduler/status", headers=stack.operator)).json()
    assert status["loop_running"] is True and status["last_cycle"] is not None
    metrics = (await stack.client.get("/scheduler/metrics", headers=stack.operator)).json()
    assert metrics["scheduler_success_total"] >= 3

    # 6. The workflow told its story: every stage left a structured event (see docs/observability/checklist.md).
    seen = {e["event"] for e in coordinator_events}
    assert {"node.registered", "task.transitioned", "failover_triggered"} <= seen
    transitions = {
        (e.get("from_status"), e["to_status"])
        for e in coordinator_events
        if e["event"] == "task.transitioned"
    }
    assert ("queued", "assigned") in transitions and (
        "assigned",
        "running",
    ) in transitions  # started
    assert ("running", "success") in transitions  # completed
    assert ("running", "queued") in transitions  # recovered after the crash
    agent_events = {e["event"] for agent in cluster.agents for e in agent.log_events()}
    assert {
        "agent.started",
        "registration.succeeded",
        "task.accepted",
        "task.finished",
    } <= agent_events
