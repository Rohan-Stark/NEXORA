"""E2E 4: a submitted task is scheduled, executed by a real agent, logged, and its result stored."""

import pytest
from cluster_support import Cluster, eventually, python_task

pytestmark = pytest.mark.e2e

PRINT_ENV = (
    "import os, sys; print('hello from the task'); print('GREETING=' + os.environ['GREETING']); "
    "print('a warning', file=sys.stderr)"
)


async def test_a_task_runs_end_to_end_with_logs_and_a_stored_result(cluster: Cluster) -> None:
    agent, node = await cluster.start_agent("exec-node")

    task_id = await cluster.submit(
        **python_task(PRINT_ENV, name="hello", environment={"GREETING": "nexora"})
    )
    task = await cluster.wait_status(task_id, ("success", "failed"), agents=(agent,))

    assert task["status"] == "success"
    assert task["assigned_node_id"] == node["id"]
    assert task["placement"]["outcome"] == "placed"
    result = task["result"]
    assert result["success"] is True and result["exit_code"] == 0
    assert result["termination_reason"] == "exited"
    assert result["duration_seconds"] is not None and result["duration_seconds"] >= 0
    assert [e["to_status"] for e in task["events"]] == [
        "created",
        "queued",
        "assigned",
        "running",
        "success",
    ]

    entries = await cluster.logs(task_id)
    streams = [(e["stream"], e["message"]) for e in entries if e["stream"] != "system"]
    assert streams == [
        ("stdout", "hello from the task"),
        ("stdout", "GREETING=nexora"),
        ("stderr", "a warning"),
    ]
    assert [e["seq"] for e in entries] == sorted(e["seq"] for e in entries)

    # The node is released and idle again.
    async def idle() -> bool:
        detail = await cluster.stack.get_node(node["id"])
        return bool(detail["allocation"]["active_tasks"] == 0 and detail["status"] == "online")

    await eventually(idle, "the node to be idle", agents=(agent,))


async def test_a_failing_and_a_timed_out_task_are_recorded_with_their_reasons(
    cluster: Cluster,
) -> None:
    agent, _ = await cluster.start_agent("exec-fail-node")

    failing = await cluster.submit(
        **python_task("import sys; print('about to fail'); sys.exit(3)", name="fails")
    )
    slow = await cluster.submit(
        **python_task("import time; print('sleeping', flush=True); time.sleep(60)", name="slow"),
        timeout_seconds=2,
    )

    failed = await cluster.wait_status(failing, ("success", "failed"), agents=(agent,))
    assert failed["status"] == "failed"
    assert failed["result"]["exit_code"] == 3
    assert failed["result"]["success"] is False

    timed_out = await cluster.wait_status(slow, ("success", "failed"), timeout=60, agents=(agent,))
    assert timed_out["status"] == "failed"
    assert timed_out["result"]["termination_reason"] == "timeout"
    messages = [e["message"] for e in await cluster.logs(slow) if e["stream"] == "stdout"]
    assert messages == ["sleeping"], "output produced before the timeout must still be delivered"
