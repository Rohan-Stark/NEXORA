"""Cluster summary, scheduler status and task priority against real PostgreSQL and Redis."""

from typing import Any
from uuid import UUID

import pytest
from support import RegisteredNode, Stack

pytestmark = pytest.mark.integration


async def beat(stack: Stack, node: RegisteredNode, sequence: int, **overrides: Any) -> None:
    response = await stack.heartbeat(node, sequence=sequence, **overrides)
    assert response.status_code == 200, response.text


async def summary(stack: Stack, **params: Any) -> dict[str, Any]:
    response = await stack.client.get("/cluster/summary", params=params, headers=stack.operator)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def test_an_empty_cluster_reports_zeros_and_a_full_activity_window(stack: Stack) -> None:
    body = await summary(stack)

    assert body["nodes"] == {"total": 0, "online": 0, "busy": 0, "offline": 0, "gpu": 0, "stale": 0}
    assert body["tasks"]["total"] == 0
    assert body["resources"]["cpu_cores"] == {
        "total": 0.0,
        "online": 0.0,
        "reserved": 0.0,
        "available": 0.0,
    }
    assert len(body["activity"]) == 24
    assert all(
        bucket[key] == 0
        for bucket in body["activity"]
        for key in ("created", "succeeded", "failed", "placed", "unschedulable")
    )
    assert body["recent"] == {
        "registrations": [],
        "executions": [],
        "failures": [],
        "placements": [],
    }
    assert (
        body["liveness"]["stale_after_seconds"]
        == 2 * body["liveness"]["heartbeat_interval_seconds"]
    )


async def test_the_summary_aggregates_nodes_tasks_capacity_and_recent_activity(
    stack: Stack,
) -> None:
    first = await stack.register("machine-a", hostname="alpha", cpu_cores=8, ram_total_mib=16384)
    second = await stack.register(
        "machine-b",
        hostname="beta",
        cpu_cores=4,
        ram_total_mib=8192,
        gpu_present=True,
        gpu_model="L4",
    )
    await beat(stack, first, 1, cpu_usage_percent=10.0)
    await beat(stack, second, 1, cpu_usage_percent=20.0)
    good = await stack.submit_ok(
        name="good", required_resources={"cpu_cores": 2.0, "memory_mib": 512}
    )
    bad = await stack.submit_ok(
        name="bad", required_resources={"cpu_cores": 2.0, "memory_mib": 512}
    )
    stuck = await stack.submit_ok(
        name="stuck", required_resources={"cpu_cores": 500.0, "memory_mib": 512}
    )
    report = await stack.container.scheduler.run_once()
    assert report.placed == 2 and report.unschedulable == 1

    for task_id, ok in ((good, True), (bad, False)):
        placed_on = UUID((await stack.get_task(task_id))["assigned_node_id"])
        node = first if placed_on == first.id else second
        assert (await stack.start(task_id, node)).status_code == 200
        stack.clock.advance(2)
        assert (await stack.finish(task_id, node, exit_code=0 if ok else 1)).status_code == 200

    body = await summary(stack, recent=5)

    assert body["nodes"]["total"] == 2 and body["nodes"]["gpu"] == 1
    assert body["tasks"]["success"] == 1 and body["tasks"]["failed"] == 1
    assert body["tasks"]["queued"] == 1 and body["tasks"]["total"] == 3
    cpu = body["resources"]["cpu_cores"]
    assert cpu["total"] == 12.0 and cpu["online"] == 12.0
    assert (
        cpu["reserved"] == 0.0 and cpu["available"] == 12.0
    )  # finished tasks release their reservation
    assert body["resources"]["memory_mib"]["total"] == 24576.0
    assert body["resources"]["gpu_nodes"]["total"] == 1

    activity = {
        key: sum(bucket[key] for bucket in body["activity"])
        for key in body["activity"][0]
        if key != "start"
    }
    assert activity == {"created": 3, "succeeded": 1, "failed": 1, "placed": 2, "unschedulable": 1}
    assert {item["hostname"] for item in body["recent"]["registrations"]} == {"alpha", "beta"}
    assert [item["name"] for item in body["recent"]["failures"]] == ["bad"]
    assert {item["name"] for item in body["recent"]["executions"]} == {"good", "bad"}
    assert all(item["node_hostname"] for item in body["recent"]["executions"])
    assert {item["task_name"] for item in body["recent"]["placements"]} == {"good", "bad", "stuck"}
    assert str(stuck) in {item["task_id"] for item in body["recent"]["placements"]}


async def test_reservations_reduce_available_capacity(stack: Stack) -> None:
    node = await stack.register("machine-a", cpu_cores=8, ram_total_mib=16384)
    await beat(stack, node, 1)
    await stack.submit_ok(name="reserve", required_resources={"cpu_cores": 3.0, "memory_mib": 1024})
    await stack.container.scheduler.run_once()

    body = await summary(stack)

    cpu = body["resources"]["cpu_cores"]
    assert cpu["reserved"] == 3.0 and cpu["available"] == 5.0
    assert body["resources"]["memory_mib"]["reserved"] == 1024.0


async def test_silent_nodes_are_reported_as_stale_then_offline(stack: Stack) -> None:
    node = await stack.register("machine-a", hostname="quiet")
    await beat(stack, node, 1)
    interval = stack.settings.agent_heartbeat_interval_seconds

    stack.clock.advance(3 * interval)
    stale = await summary(stack)
    assert stale["nodes"]["stale"] == 1
    assert [item["hostname"] for item in stale["stale_nodes"]] == ["quiet"]

    await stack.drop_live_state(node)
    stack.clock.advance(stack.settings.liveness_offline_after_seconds)
    assert await stack.container.sweeper.sweep_once() == [node.id]
    offline = await summary(stack)
    assert offline["nodes"]["offline"] == 1
    assert [item["hostname"] for item in offline["unresponsive_nodes"]] == ["quiet"]
    assert offline["resources"]["cpu_cores"]["online"] == 0.0


async def test_the_summary_validates_its_parameters_and_requires_the_operator(stack: Stack) -> None:
    for params in (
        {"bucket_minutes": 7},
        {"window_hours": 0},
        {"window_hours": 169},
        {"recent": 26},
        {"window_hours": 168, "bucket_minutes": 5},
    ):
        response = await stack.client.get("/cluster/summary", params=params, headers=stack.operator)
        assert response.status_code == 422, params
    assert (await stack.client.get("/cluster/summary")).status_code == 401
    node = await stack.register("machine-a")
    denied = await stack.client.get("/cluster/summary", headers=node.headers)
    assert denied.status_code in (401, 403)


async def test_a_higher_priority_task_is_placed_first(stack: Stack) -> None:
    node = await stack.register("machine-a", cpu_cores=8, ram_total_mib=8192)
    await beat(stack, node, 1)
    big = {"cpu_cores": 5.0, "memory_mib": 512}
    early = await stack.submit_ok(name="early", required_resources=big)
    stack.clock.advance(1)
    urgent = await stack.submit_ok(name="urgent", required_resources=big, priority=90)

    await stack.container.scheduler.run_once()

    assert (await stack.get_task(urgent))["status"] == "assigned"
    assert (await stack.get_task(urgent))["priority"] == 90
    waiting = await stack.get_task(early)
    assert waiting["status"] == "queued" and waiting["priority"] == 0


async def test_priority_is_validated(stack: Stack) -> None:
    for value in (-1, 101, "high"):
        response = await stack.submit(priority=value)
        assert response.status_code == 422, value
    accepted = await stack.submit(priority=100)
    assert accepted.status_code == 201
    assert accepted.json()["priority"] == 100


async def test_scheduler_status_reports_configuration_and_the_last_cycle(stack: Stack) -> None:
    before = await stack.client.get("/scheduler/status", headers=stack.operator)
    assert before.status_code == 200
    assert before.json()["last_cycle"] is None and before.json()["last_cycle_at"] is None
    assert before.json()["loop_running"] is False

    node = await stack.register("machine-a")
    await beat(stack, node, 1)
    await stack.submit_ok()
    await stack.container.scheduler.run_once()

    after = (await stack.client.get("/scheduler/status", headers=stack.operator)).json()
    assert after["last_cycle"]["placed"] == 1 and after["last_cycle"]["skipped"] is False
    assert after["last_cycle_at"] is not None
    assert after["strategy"] == "spread" and sum(after["weights"].values()) == pytest.approx(1.0)
    assert (await stack.client.get("/scheduler/status")).status_code == 401
