"""E2E 7: three real agent processes form a cluster; work spreads across them and the aggregate views agree."""

import pytest
from cluster_support import Cluster, python_task

pytestmark = pytest.mark.e2e

JOBS = 6


async def test_work_spreads_across_a_three_node_cluster(cluster: Cluster) -> None:
    agents = []
    for name in ("cluster-a", "cluster-b", "cluster-c"):
        agent, _ = await cluster.start_agent(name)
        agents.append(agent)

    task_ids = [
        await cluster.submit(
            **python_task(
                "import time; print('working', flush=True); time.sleep(2)", name=f"job-{i}"
            ),
            required_resources={"cpu_cores": 1.0, "memory_mib": 16},
        )
        for i in range(JOBS)
    ]
    finished = [
        await cluster.wait_status(task_id, ("success", "failed"), timeout=120, agents=tuple(agents))
        for task_id in task_ids
    ]

    assert [task["status"] for task in finished] == ["success"] * JOBS
    nodes_used = {task["assigned_node_id"] for task in finished}
    assert len(nodes_used) >= 2, "six concurrent jobs must not all land on one of three idle nodes"
    for task_id in task_ids:
        assert [e["message"] for e in await cluster.logs(task_id) if e["stream"] == "stdout"] == [
            "working"
        ]

    placed = [item for item in await cluster.history() if item["outcome"] == "placed"]
    assert len(placed) == JOBS

    response = await cluster.stack.client.get("/cluster/summary", headers=cluster.stack.operator)
    summary = response.json()
    assert summary["nodes"]["total"] == 3 and summary["nodes"]["offline"] == 0
    assert summary["tasks"]["success"] == JOBS and summary["tasks"]["total"] == JOBS
    assert sum(bucket["placed"] for bucket in summary["activity"]) == JOBS
    assert sum(bucket["succeeded"] for bucket in summary["activity"]) == JOBS
    reserved = summary["resources"]["cpu_cores"]["reserved"]
    assert reserved == 0, "finished tasks must release their reservations"
