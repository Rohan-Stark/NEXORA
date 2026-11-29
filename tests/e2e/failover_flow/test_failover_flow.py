"""E2E 5: a node crashes while running a task; the coordinator fails the task over to another node, no task is lost."""

from pathlib import Path

import pytest
from cluster_support import Cluster, eventually

pytestmark = pytest.mark.e2e


def resumable_program(marker: Path) -> str:
    """The first run sleeps (and gets killed with its node); a rerun on another node finishes at once."""
    return (
        "import pathlib, time; marker = pathlib.Path(r'"
        + str(marker)
        + "'); first = not marker.exists(); "
        "marker.write_text('started'); print('task started', flush=True); "
        "time.sleep(120 if first else 0.2); print('task finished', flush=True)"
    )


async def test_a_running_task_survives_the_crash_of_its_node(
    cluster: Cluster, tmp_path: Path
) -> None:
    victim, victim_node = await cluster.start_agent("victim-node")
    task_id = await cluster.submit(
        command=["python", "-c", resumable_program(tmp_path / "marker.txt")],
        name="survivor",
        max_attempts=3,
    )
    running = await cluster.wait_status(task_id, ("running",), agents=(victim,))
    assert running["assigned_node_id"] == victim_node["id"]

    standby, standby_node = await cluster.start_agent(
        "standby-node"
    )  # joins after the task is placed
    victim.kill()  # a crash: no signal handling, no final report

    task = await cluster.wait_status(task_id, ("success", "failed"), timeout=120, agents=(standby,))

    assert task["status"] == "success", "the task must not be lost"
    assert task["assigned_node_id"] == standby_node["id"], "it must finish on the surviving node"
    assert task["run_count"] >= 2
    assert task["result"]["exit_code"] == 0 and task["result"]["node_id"] == standby_node["id"]

    transitions = [(e["from_status"], e["to_status"]) for e in task["events"]]
    assert ("running", "queued") in transitions, "the move back to the queue must be recorded"

    # Failover left an audit trail: a scheduler event and a second placement that avoided the failed node.
    events = await cluster.stack.rows(
        "SELECT event_type FROM scheduler_events WHERE task_id = :id ORDER BY occurred_at",
        id=task_id,
    )
    assert "failover_triggered" in [row[0] for row in events]
    placements = await cluster.history(task_id=str(task_id))
    assert [item["node_hostname"] for item in reversed(placements)][-1] == "standby-node"
    assert {item["trigger"] for item in placements} == {"schedule", "reschedule"}

    # The victim is reported offline, and the late result of its first run (if it had come) is fenced by attempt.
    async def victim_offline() -> bool:
        return bool((await cluster.stack.get_node(victim_node["id"]))["status"] == "offline")

    await eventually(victim_offline, "the crashed node to be offline", timeout=60)


async def test_a_task_that_never_started_moves_immediately_when_its_node_goes_silent(
    cluster: Cluster,
) -> None:
    ghost = await cluster.add_virtual_node("machine-ghost", hostname="ghost-node")
    task_id = await cluster.submit(
        name="stranded", required_resources={"cpu_cores": 1.0, "memory_mib": 256}
    )
    assigned = await cluster.wait_status(task_id, ("assigned",))
    assert assigned["assigned_node_id"] == str(ghost.id)

    agent, node = await cluster.start_agent("rescuer-node")
    await ghost.stop()  # it stops heartbeating without ever starting the task

    task = await cluster.wait_status(task_id, ("success", "failed"), timeout=90, agents=(agent,))
    assert task["status"] == "success"
    assert task["assigned_node_id"] == node["id"]
