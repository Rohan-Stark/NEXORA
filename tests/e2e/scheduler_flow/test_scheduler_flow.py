"""E2E 3: a task that needs a GPU is placed on the GPU node, and the decision is stored with its explanation."""

import pytest
from cluster_support import Cluster, eventually

pytestmark = pytest.mark.e2e


async def test_a_gpu_task_goes_to_the_gpu_node_with_a_stored_explanation(cluster: Cluster) -> None:
    # The CPU node is a real agent process. The development machine has no GPU, so the GPU node registers and
    # heartbeats through the same public API an agent uses; it never executes, so the task stays `assigned`.
    cpu_agent, cpu_node = await cluster.start_agent("cpu-node")
    gpu = await cluster.add_virtual_node(
        "machine-gpu", hostname="gpu-node", gpu_present=True, gpu_model="RTX 4090"
    )

    task_id = await cluster.submit(
        name="train-model",
        required_resources={"cpu_cores": 1.0, "memory_mib": 512, "gpu": True},
    )
    task = await cluster.wait_status(task_id, ("assigned",), agents=(cpu_agent,))

    assert task["assigned_node_id"] == str(gpu.id)
    assert task["assigned_node_id"] != cpu_node["id"]
    assert task["placement"]["outcome"] == "placed"

    response = await cluster.stack.client.get(
        f"/scheduler/explanations/{task_id}", headers=cluster.stack.operator
    )
    assert response.status_code == 200
    explanation = response.json()
    assert explanation["outcome"] == "placed"
    assert explanation["selected_hostname"] == "gpu-node"
    verdicts = {item["hostname"]: item for item in explanation["filter_decisions"]}
    assert verdicts["gpu-node"]["accepted"] is True
    assert verdicts["cpu-node"]["accepted"] is False
    assert "gpu_required" in verdicts["cpu-node"]["rejections"]
    assert [score["hostname"] for score in explanation["scores"]] == ["gpu-node"]

    history = await cluster.history(task_id=str(task_id))
    assert [(item["outcome"], item["node_hostname"]) for item in history] == [
        ("placed", "gpu-node")
    ]


async def test_a_task_no_node_can_run_is_recorded_as_unschedulable_with_the_reason(
    cluster: Cluster,
) -> None:
    agent, node = await cluster.start_agent("small-node")
    missing_os = next(name for name in ("macos", "windows", "linux") if name != node["os_type"])
    task_id = await cluster.submit(
        name="needs-another-os",
        required_resources={"cpu_cores": 1.0, "memory_mib": 256, "os_type": missing_os},
    )

    async def decided() -> dict[str, object] | None:
        items = await cluster.history(task_id=str(task_id))
        return items[0] if items else None

    decision = await eventually(decided, "an unschedulable decision", agents=(agent,))
    assert decision["outcome"] == "unschedulable"
    assert (await cluster.task(task_id))["status"] == "queued"
    explanation = await cluster.stack.client.get(
        f"/scheduler/explanations/{task_id}", headers=cluster.stack.operator
    )
    (candidate,) = explanation.json()["filter_decisions"]
    assert candidate["hostname"] == "small-node"
    assert candidate["accepted"] is False and candidate["rejections"]


async def test_priority_decides_who_gets_the_only_free_slot(cluster: Cluster) -> None:
    node = await cluster.add_virtual_node("machine-one", hostname="only-node", cpu_cores=4)
    big = {"cpu_cores": 3.0, "memory_mib": 512}
    first = await cluster.submit(name="first", required_resources=big)
    await cluster.wait_status(first, ("assigned",))  # it takes the capacity

    # Both wait; when the capacity frees up the higher priority must win, not the older task.
    old = await cluster.submit(name="old", required_resources=big)
    urgent = await cluster.submit(name="urgent", required_resources=big, priority=90)
    await cluster.wait_status(old, ("queued",))
    await cluster.wait_status(urgent, ("queued",))

    # The node finishes the first task through the same calls an agent makes.
    assert (await cluster.stack.start(first, node.node)).status_code == 200
    assert (await cluster.stack.finish(first, node.node)).status_code == 200

    placed = await cluster.wait_status(urgent, ("assigned",), timeout=30)
    assert placed["assigned_node_id"] == str(node.id)
    assert (await cluster.task(old))["status"] == "queued"
