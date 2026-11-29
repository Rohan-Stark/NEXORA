"""E2E 1: a real agent process registers with a real coordinator; the node is persisted, visible and online."""

import asyncio
from uuid import UUID

import pytest
from cluster_support import Cluster, eventually

pytestmark = pytest.mark.e2e


async def test_a_started_agent_is_persisted_visible_and_online(cluster: Cluster) -> None:
    agent, node = await cluster.start_agent("reg-node")
    node_id = UUID(node["id"])

    rows = await cluster.stack.rows(
        "SELECT hostname, status, os_type, cpu_cores, ram_total_mib, agent_version FROM nodes WHERE id = :id",
        id=node_id,
    )
    assert len(rows) == 1, "the node must be persisted exactly once"
    hostname, status, os_type, cores, ram, version = rows[0]
    assert (hostname, status) == ("reg-node", "online")
    assert os_type in ("windows", "linux", "macos")
    assert cores >= 1 and ram >= 64 and version

    detail = await cluster.stack.get_node(node_id)
    assert detail["status"] == "online"
    assert detail["cpu_cores"] == cores
    listed = await cluster.stack.client.get(
        "/nodes", params={"status": "online"}, headers=cluster.stack.operator
    )
    assert node_id in {UUID(item["id"]) for item in listed.json()["items"]}

    events = [e["event"] for e in agent.log_events()]
    assert "registration.succeeded" in events


async def test_a_restarted_agent_keeps_its_identity(cluster: Cluster) -> None:
    agent, node = await cluster.start_agent("restart-node")
    assert await asyncio.to_thread(agent.stop) == 0

    again = cluster.new_agent("restart-node")
    again.state_dir = agent.state_dir  # the same machine: the same state directory
    again.start()
    await eventually(
        lambda: _status(cluster, UUID(node["id"]), "online"),
        "the node to be online",
        agents=(again,),
    )

    count = await cluster.stack.scalar("SELECT count(*) FROM nodes WHERE hostname = 'restart-node'")
    assert count == 1, "a restart must not create a second node"


async def test_an_agent_with_a_wrong_join_token_is_refused(cluster: Cluster) -> None:
    agent = cluster.new_agent("intruder", NEXORA_AGENT_JOIN_TOKEN="dmj_" + "x" * 40)
    agent.start()
    code = await asyncio.to_thread(
        agent.wait, 60
    )  # the coordinator shares this loop; never block it
    assert code != 0, agent.output()
    count = await cluster.stack.scalar("SELECT count(*) FROM nodes")
    assert count == 0, "an unauthenticated agent must never become a node"


async def _status(cluster: Cluster, node_id: UUID, status: str) -> bool:
    return bool((await cluster.stack.get_node(node_id))["status"] == status)
