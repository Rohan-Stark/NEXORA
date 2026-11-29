"""Fault injection: the network between agent and coordinator hangs or resets; the agent retries and recovers."""

import asyncio
from uuid import UUID

import pytest
from cluster_support import Cluster, FaultProxy, eventually, python_task

pytestmark = pytest.mark.e2e

FAST_TIMEOUTS = {"NEXORA_AGENT_HTTP_TIMEOUT": "1", "NEXORA_AGENT_HTTP_CONNECT_TIMEOUT": "1"}


async def _health(agent, state: str):  # type: ignore[no-untyped-def]
    health = await agent.health()
    return health if health and health["state"] == state else None


@pytest.mark.parametrize("fault", ["blackhole", "reset"])
async def test_a_network_fault_triggers_retries_and_the_agent_recovers(
    cluster: Cluster, fault: str
) -> None:
    proxy = FaultProxy(cluster.live.port)
    await proxy.start()
    try:
        agent, node = await cluster.start_agent("flaky-net-node", url=proxy.url, **FAST_TIMEOUTS)
        node_id = UUID(node["id"])
        baseline = (await agent.health())["metrics"]["retry_count"]  # type: ignore[index]

        proxy.set_mode(
            fault
        )  # blackhole: requests hang until the client times out; reset: refused at once
        health = await eventually(
            lambda: _health(agent, "offline"), "the agent to give up on the link", agents=(agent,)
        )
        assert health["metrics"]["retry_count"] > baseline, "the retry mechanism must have run"
        assert health["metrics"]["heartbeat_failure_count"] >= 1
        assert agent.alive

        proxy.set_mode("pass")
        await eventually(lambda: _health(agent, "idle"), "the agent to recover", agents=(agent,))

        task_id = await cluster.submit(**python_task("print('after the fault')", name="post-fault"))
        task = await cluster.wait_status(task_id, ("success", "failed"), agents=(agent,))
        assert task["status"] == "success" and task["assigned_node_id"] == str(node_id)
        assert await cluster.stack.scalar("SELECT count(*) FROM nodes") == 1
    finally:
        await proxy.stop()


async def test_a_result_finished_during_a_network_fault_is_delivered_afterwards(
    cluster: Cluster,
) -> None:
    proxy = FaultProxy(cluster.live.port)
    await proxy.start()
    try:
        agent, _ = await cluster.start_agent("late-report-node", url=proxy.url, **FAST_TIMEOUTS)
        task_id = await cluster.submit(
            **python_task(
                "import time; print('begin', flush=True); time.sleep(3); print('end', flush=True)"
            ),
            name="finishes-offline",
        )
        await cluster.wait_status(task_id, ("running",), agents=(agent,))

        proxy.set_mode(
            "blackhole"
        )  # the task finishes while the agent cannot reach the coordinator
        await asyncio.sleep(5)
        assert (await cluster.task(task_id))["status"] == "running", (
            "no result can have arrived yet"
        )
        proxy.set_mode("pass")

        task = await cluster.wait_status(
            task_id, ("success", "failed"), timeout=60, agents=(agent,)
        )
        assert task["status"] == "success"

        async def stdout() -> list[str]:
            return [e["message"] for e in await cluster.logs(task_id) if e["stream"] == "stdout"]

        # Output travels on the durable per-task queue and may land just after the result does.
        async def delivered() -> bool:
            return len(await stdout()) >= 2

        await eventually(
            delivered, "the buffered output to be delivered", timeout=30, agents=(agent,)
        )
        assert await stdout() == ["begin", "end"], (
            "no output may be lost or duplicated by the retries"
        )
    finally:
        await proxy.stop()
