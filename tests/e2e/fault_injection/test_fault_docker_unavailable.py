"""Fault injection: Docker is unavailable on a node; the failure is recorded and visible, and nothing hangs."""

import pytest
from cluster_support import Cluster, ClusterFactory, eventually

pytestmark = pytest.mark.e2e

# Port 9 (discard) refuses connections: the Docker SDK cannot reach a daemon, on any machine and any OS.
NO_DOCKER = {"NEXORA_AGENT_EXECUTION_ENGINE": "docker", "DOCKER_HOST": "tcp://127.0.0.1:9"}


async def test_a_task_that_cannot_reach_docker_fails_with_a_recorded_reason(
    cluster: Cluster,
) -> None:
    agent, node = await cluster.start_agent("no-docker-node", **NO_DOCKER)
    assert node["status"] == "online", "an agent without Docker still joins and reports"

    # Bypass the scheduler's container-runtime filter (off in this cluster) so the node attempts execution.
    task_id = await cluster.submit(name="needs-docker")
    task = await cluster.wait_status(task_id, ("success", "failed"), timeout=90, agents=(agent,))

    assert task["status"] == "failed"
    result = task["result"]
    assert result["success"] is False
    assert result["termination_reason"] in ("start_failed", "image_pull_failed")
    assert result["failure_category"] in ("node", "container_startup", "image_pull")
    assert result["error_message"], "the operator must be told why"
    assert result["node_id"] == node["id"]

    detail = await cluster.stack.get_node(node["id"])
    assert detail["status"] == "online" and detail["allocation"]["active_tasks"] == 0


async def test_a_scheduler_that_requires_docker_will_not_use_a_node_without_it(
    cluster_factory: ClusterFactory,
) -> None:
    cluster = await cluster_factory(scheduler_require_container_runtime=True)
    agent, _ = await cluster.start_agent("no-docker-picky", **NO_DOCKER)
    task_id = await cluster.submit(name="stays-queued")

    async def decided() -> bool:
        return bool(await cluster.history(task_id=str(task_id)))

    await eventually(decided, "a scheduling decision", agents=(agent,))
    decision = (await cluster.history(task_id=str(task_id)))[0]
    assert decision["outcome"] == "unschedulable"
    explanation = (
        await cluster.stack.client.get(
            f"/scheduler/explanations/{task_id}", headers=cluster.stack.operator
        )
    ).json()
    (candidate,) = explanation["filter_decisions"]
    assert candidate["accepted"] is False
    assert (await cluster.task(task_id))["status"] == "queued"
