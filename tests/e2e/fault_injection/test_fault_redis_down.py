"""Fault injection: Redis is unreachable; the coordinator degrades gracefully instead of failing."""

import pytest
from cluster_support import ClusterFactory, python_task

pytestmark = pytest.mark.e2e

DEAD_REDIS = "redis://127.0.0.1:1/0"  # nothing listens on port 1: every Redis call fails at once


async def test_the_platform_keeps_working_without_redis(cluster_factory: ClusterFactory) -> None:
    cluster = await cluster_factory(redis_url=DEAD_REDIS)
    stack = cluster.stack

    health = (await stack.client.get("/health")).json()
    assert health["status"] == "degraded", "Redis loss is degraded service, not an outage"
    assert health["checks"] == {"postgres": "ok", "redis": "error"}

    # Registration, heartbeats (PostgreSQL only), scheduling, execution and results all still work.
    agent, node = await cluster.start_agent("no-redis-node")
    assert node["status"] == "online"
    task_id = await cluster.submit(**python_task("print('no redis needed')", name="degraded-run"))
    task = await cluster.wait_status(task_id, ("success", "failed"), agents=(agent,))
    assert task["status"] == "success"
    assert [e["message"] for e in await cluster.logs(task_id) if e["stream"] == "stdout"] == [
        "no redis needed"
    ]

    # The failure is visible, not hidden: readiness says what is down.
    ready = await stack.client.get("/health", params={"probe": "ready"})
    assert ready.status_code == 200 and ready.json()["checks"]["redis"] == "error"
    assert (await stack.client.get("/health", params={"probe": "live"})).json()["status"] == "ok"
