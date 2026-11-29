"""Fault injection: the coordinator disappears and returns; the agent retries and recovers by itself."""

import asyncio
from uuid import UUID

import pytest
from cluster_support import Cluster, eventually

pytestmark = pytest.mark.e2e


async def test_an_idle_agent_rides_out_a_coordinator_outage(cluster: Cluster) -> None:
    agent, node = await cluster.start_agent("outage-node")
    node_id = UUID(node["id"])

    await cluster.live.stop()
    health = await eventually(
        lambda: _state(agent, "offline"), "the agent to notice the outage", agents=(agent,)
    )
    assert health["metrics"]["heartbeat_failure_count"] >= 1
    assert health["metrics"]["retry_count"] >= 1
    assert agent.alive, "an outage must never kill the agent"

    await asyncio.sleep(1.5)  # a real gap with nothing listening
    await cluster.live.start()
    await eventually(lambda: _state(agent, "idle"), "the agent to recover", agents=(agent,))
    detail = await eventually(
        lambda: _online(cluster, node_id),
        "the node to be online again",
        agents=(agent,),
        timeout=60,
    )
    assert detail["status"] == "online"

    events = [e["event"] for e in agent.log_events()]
    assert "heartbeat.failed" in events
    assert events.count("registration.succeeded") == 1, "recovery must reuse the node's identity"
    count = await cluster.stack.scalar("SELECT count(*) FROM nodes")
    assert count == 1


async def _state(agent, state: str):  # type: ignore[no-untyped-def]
    health = await agent.health()
    return health if health and health["state"] == state else None


async def _online(cluster: Cluster, node_id: UUID):  # type: ignore[no-untyped-def]
    detail = await cluster.stack.get_node(node_id)
    return detail if detail["status"] == "online" else None
