"""E2E 2: heartbeats from a real agent update liveness and record metrics in Redis and PostgreSQL."""

from uuid import UUID

import pytest
from cluster_support import Cluster, eventually

pytestmark = pytest.mark.e2e


async def test_heartbeats_update_last_seen_and_record_metrics(cluster: Cluster) -> None:
    agent, node = await cluster.start_agent("beat-node")
    node_id = UUID(node["id"])
    stack = cluster.stack

    first_seen = await stack.scalar("SELECT last_seen_at FROM nodes WHERE id = :id", id=node_id)
    first = await eventually(
        lambda: _latest_metric(cluster, node_id), "the first metric sample", agents=(agent,)
    )
    first_metric = first["recorded_at"]

    # The database copy advances (it is persisted every liveness_persist_interval_seconds).
    await eventually(
        lambda: _seen_after(cluster, node_id, first_seen),
        "last_seen_at to advance",
        agents=(agent,),
    )
    # The live metric sample advances much faster than the database does.
    await eventually(
        lambda: _metric_after(cluster, node_id, first_metric),
        "a newer metric sample",
        agents=(agent,),
    )

    detail = await stack.get_node(node_id, history_minutes=5)
    sample = detail["latest_metrics"]
    for key in ("cpu_usage_percent", "ram_usage_percent", "disk_usage_percent"):
        assert 0 <= sample[key] <= 100, key
    assert len(detail["metrics_history"]) >= 1

    assert await eventually(
        lambda: _heartbeat_rows(cluster, node_id), "persisted heartbeat rows", agents=(agent,)
    )
    live_key = f"{stack.settings.redis_key_prefix}node:{node_id}:live"
    assert await stack.container.redis.exists(live_key), "the live state must exist in Redis"
    assert detail["status"] == "online"


async def test_a_silent_node_goes_offline_and_a_returning_one_recovers(cluster: Cluster) -> None:
    agent, node = await cluster.start_agent("silent-node")
    node_id = UUID(node["id"])

    agent.kill()  # a crash: no goodbye
    await eventually(
        lambda: _status(cluster, node_id, "offline"), "the silent node to go offline", timeout=60
    )

    again = cluster.new_agent("silent-node")
    again.state_dir = agent.state_dir
    again.start()
    await eventually(
        lambda: _status(cluster, node_id, "online"),
        "the returning node to be online again",
        agents=(again,),
        timeout=60,
    )


async def _latest_metric(cluster: Cluster, node_id: UUID) -> dict[str, str] | None:
    sample = (await cluster.stack.get_node(node_id))["latest_metrics"]
    return dict(sample) if sample else None


async def _seen_after(cluster: Cluster, node_id: UUID, since: object) -> bool:
    now = await cluster.stack.scalar("SELECT last_seen_at FROM nodes WHERE id = :id", id=node_id)
    return bool(now > since)  # type: ignore[operator]


async def _metric_after(cluster: Cluster, node_id: UUID, since: str) -> bool:
    latest = (await cluster.stack.get_node(node_id))["latest_metrics"]
    return bool(latest and latest["recorded_at"] > since)


async def _heartbeat_rows(cluster: Cluster, node_id: UUID) -> bool:
    count = await cluster.stack.scalar(
        "SELECT count(*) FROM heartbeats WHERE node_id = :id", id=node_id
    )
    return bool(count >= 2)


async def _status(cluster: Cluster, node_id: UUID, status: str) -> bool:
    return bool((await cluster.stack.get_node(node_id))["status"] == status)
