"""Scheduler against real PostgreSQL and Redis: placement scenarios, explainability, history, failover."""

import asyncio
from decimal import Decimal
from itertools import count
from typing import Any
from uuid import UUID

import pytest
from support import RegisteredNode, Stack

from nexora_coordinator.core.exceptions import (
    InvalidStateTransition,
    TaskNotFound,
    ValidationFailed,
)
from nexora_coordinator.services.scheduler.models import TaskRequirement

pytestmark = pytest.mark.integration


class Beats:
    """Per-node heartbeat sequence numbers."""

    def __init__(self, stack: Stack) -> None:
        self._stack = stack
        self._sequence: dict[UUID, count[int]] = {}

    async def __call__(self, node: RegisteredNode, **overrides: Any) -> None:
        sequence = next(self._sequence.setdefault(node.id, count(1)))
        response = await self._stack.heartbeat(node, sequence=sequence, **overrides)
        assert response.status_code == 200, response.text


async def cycle(stack: Stack) -> Any:
    report = await stack.container.scheduler.run_once()
    assert not report.skipped
    return report


async def assigned_node(stack: Stack, task_id: UUID) -> UUID | None:
    value = (await stack.get_task(task_id))["assigned_node_id"]
    return UUID(value) if value else None


async def test_a_gpu_task_is_placed_on_the_gpu_node(stack: Stack) -> None:
    beat = Beats(stack)
    cpu_node = await stack.register("machine-cpu", hostname="cpu-node")
    gpu_node = await stack.register(
        "machine-gpu", hostname="gpu-node", gpu_present=True, gpu_model="RTX 4090"
    )
    await beat(cpu_node, cpu_usage_percent=2.0)
    await beat(gpu_node, cpu_usage_percent=35.0, gpu_usage_percent=5.0)

    task = await stack.submit_ok(
        name="train-model",
        required_resources={"cpu_cores": 2.0, "memory_mib": 2048, "gpu": True},
    )
    report = await cycle(stack)

    assert report.placed == 1
    detail = await stack.get_task(task)
    assert detail["status"] == "assigned"
    assert UUID(detail["assigned_node_id"]) == gpu_node.id
    assert detail["placement"]["outcome"] == "placed"
    assert detail["placement"]["strategy"] == "spread"


async def test_an_ios_build_is_placed_on_the_mac_node(stack: Stack) -> None:
    beat = Beats(stack)
    linux = await stack.register("machine-linux", hostname="linux-node")
    mac = await stack.register("machine-mac", hostname="mac-node", os_type="macos")
    await beat(linux, cpu_usage_percent=1.0)
    await beat(mac, cpu_usage_percent=55.0)

    task = await stack.submit_ok(
        name="ios-build",
        required_resources={"cpu_cores": 2.0, "memory_mib": 4096, "os_type": "macos"},
    )
    await cycle(stack)

    assert await assigned_node(stack, task) == mac.id


async def test_a_backend_build_goes_to_the_least_loaded_compatible_node(stack: Stack) -> None:
    beat = Beats(stack)
    busy = await stack.register("machine-busy", hostname="busy")
    light = await stack.register("machine-light", hostname="light")
    mac = await stack.register("machine-mac", hostname="mac", os_type="macos")
    await beat(busy, cpu_usage_percent=85.0, ram_usage_percent=70.0)
    await beat(light, cpu_usage_percent=10.0, ram_usage_percent=25.0)
    await beat(mac, cpu_usage_percent=0.0, ram_usage_percent=5.0)

    task = await stack.submit_ok(
        name="backend-build",
        required_resources={"cpu_cores": 2.0, "memory_mib": 2048, "os_type": "linux"},
    )
    await cycle(stack)

    assert await assigned_node(stack, task) == light.id


async def test_tasks_spread_across_nodes_as_reservations_accumulate(stack: Stack) -> None:
    beat = Beats(stack)
    nodes = [await stack.register(f"machine-{i}", hostname=f"n{i}") for i in range(3)]
    for node in nodes:
        await beat(node, cpu_usage_percent=10.0)
    tasks = [
        await stack.submit_ok(
            name=f"job-{i}", required_resources={"cpu_cores": 4.0, "memory_mib": 1024}
        )
        for i in range(3)
    ]

    report = await cycle(stack)

    assert report.placed == 3
    placed_on = {await assigned_node(stack, task) for task in tasks}
    assert placed_on == {node.id for node in nodes}


async def test_a_task_no_node_can_run_stays_queued_and_is_recorded_once(stack: Stack) -> None:
    beat = Beats(stack)
    node = await stack.register("machine-small", hostname="small", cpu_cores=2)
    await beat(node)
    task = await stack.submit_ok(
        name="huge", required_resources={"cpu_cores": 64.0, "memory_mib": 1024}
    )

    first = await cycle(stack)
    second = await cycle(stack)

    assert first.unschedulable == 1 and second.unschedulable == 1
    detail = await stack.get_task(task)
    assert detail["status"] == "queued"
    assert detail["placement"]["outcome"] == "unschedulable"
    assert "insufficient_cpu" in detail["placement"]["summary"]
    rows = await stack.rows("SELECT outcome FROM placement_history WHERE task_id = :id", id=task)
    assert [row[0] for row in rows] == ["unschedulable"]  # unchanged decisions are not repeated


async def test_a_queued_task_is_placed_when_a_suitable_node_joins(stack: Stack) -> None:
    task = await stack.submit_ok(
        name="needs-gpu", required_resources={"cpu_cores": 1.0, "memory_mib": 512, "gpu": True}
    )
    assert (await cycle(stack)).unschedulable == 1

    stack.clock.advance(1)  # decisions are ordered by time
    gpu = await stack.register("machine-gpu", gpu_present=True, gpu_model="L4")
    await Beats(stack)(gpu)
    assert (await cycle(stack)).placed == 1
    assert await assigned_node(stack, task) == gpu.id
    outcomes = await stack.rows(
        "SELECT outcome FROM placement_history WHERE task_id = :id ORDER BY decided_at, id", id=task
    )
    assert [row[0] for row in outcomes] == ["unschedulable", "placed"]


async def test_evaluate_is_a_dry_run_with_candidates_and_scores(stack: Stack) -> None:
    beat = Beats(stack)
    first = await stack.register("machine-a", hostname="alpha")
    second = await stack.register("machine-b", hostname="beta", os_type="macos")
    await beat(first, cpu_usage_percent=20.0)
    await beat(second, cpu_usage_percent=20.0)

    response = await stack.client.post(
        "/scheduler/evaluate",
        json={"cpu_cores": 2.0, "memory_mib": 1024, "os_type": "macos"},
        headers=stack.operator,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "placed"
    assert body["selected_node_id"] == str(second.id)
    assert body["evaluated_count"] == 2 and body["candidate_count"] == 1
    rejected = next(item for item in body["candidates"] if item["hostname"] == "alpha")
    assert rejected["rejections"] == ["os_mismatch"]
    chosen = next(item for item in body["candidates"] if item["hostname"] == "beta")
    assert {part["name"] for part in chosen["components"]} == {
        "cpu",
        "ram",
        "gpu",
        "health",
        "failures",
    }
    assert await stack.scalar("SELECT count(*) FROM placement_history") == 0
    assert await stack.scalar("SELECT count(*) FROM tasks WHERE assigned_node_id IS NOT NULL") == 0


async def test_evaluate_can_override_the_strategy_and_validates_input(stack: Stack) -> None:
    node = await stack.register("machine-a")
    await Beats(stack)(node)
    packed = await stack.client.post(
        "/scheduler/evaluate", json={"strategy": "pack"}, headers=stack.operator
    )
    assert packed.status_code == 200 and packed.json()["strategy"] == "pack"
    bad = await stack.client.post(
        "/scheduler/evaluate", json={"gpu_model": "A100"}, headers=stack.operator
    )
    assert bad.status_code == 422
    huge = await stack.client.post(
        "/scheduler/evaluate", json={"estimated_runtime_seconds": 0}, headers=stack.operator
    )
    assert huge.status_code == 422


async def test_scheduler_endpoints_require_the_operator_token(stack: Stack) -> None:
    assert (await stack.client.post("/scheduler/evaluate", json={})).status_code == 401
    assert (await stack.client.get("/scheduler/history")).status_code == 401
    node = await stack.register("machine-a")
    denied = await stack.client.get("/scheduler/history", headers=node.headers)
    assert denied.status_code in (401, 403)


async def test_the_explanation_endpoint_returns_the_latest_decision(stack: Stack) -> None:
    beat = Beats(stack)
    gpu = await stack.register(
        "machine-gpu", hostname="gpu-box", gpu_present=True, gpu_model="RTX 4090"
    )
    plain = await stack.register("machine-plain", hostname="plain-box")
    await beat(gpu, cpu_usage_percent=28.0, gpu_usage_percent=5.0)
    await beat(plain)
    task = await stack.submit_ok(
        name="render", required_resources={"cpu_cores": 2.0, "memory_mib": 2048, "gpu": True}
    )
    await cycle(stack)

    response = await stack.client.get(f"/scheduler/explanations/{task}", headers=stack.operator)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["task_id"] == str(task)
    assert body["selected_node_id"] == str(gpu.id)
    assert body["selected_hostname"] == "gpu-box"
    assert body["outcome"] == "placed" and body["trigger"] == "schedule"
    assert 0 <= body["score"] <= 100
    text = " ".join(body["explanation"]["reasons"])
    assert "GPU" in text and "CPU" in text and "RAM" in text
    rejected = next(item for item in body["filter_decisions"] if item["hostname"] == "plain-box")
    assert rejected["accepted"] is False and rejected["rejections"] == ["gpu_required"]
    assert [item["hostname"] for item in body["scores"]] == ["gpu-box"]


async def test_the_explanation_is_404_until_the_scheduler_has_decided(stack: Stack) -> None:
    task = await stack.submit_ok()
    response = await stack.client.get(f"/scheduler/explanations/{task}", headers=stack.operator)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "EXPLANATION_NOT_FOUND"
    missing = await stack.client.get(
        "/scheduler/explanations/00000000-0000-4000-8000-000000000000", headers=stack.operator
    )
    assert missing.status_code == 404


async def test_history_lists_decisions_newest_first_with_filters_and_pagination(
    stack: Stack,
) -> None:
    node = await stack.register("machine-a", hostname="alpha")
    await Beats(stack)(node)
    placed = [await stack.submit_ok(name=f"t{i}") for i in range(3)]
    await cycle(stack)
    stack.clock.advance(1)  # decisions are ordered by time
    stuck = await stack.submit_ok(
        name="impossible", required_resources={"cpu_cores": 500.0, "memory_mib": 1024}
    )
    await cycle(stack)

    everything = await stack.client.get("/scheduler/history", headers=stack.operator)
    assert everything.status_code == 200
    assert len(everything.json()["items"]) == 4
    assert everything.json()["items"][0]["task_id"] == str(stuck)

    only_stuck = await stack.client.get(
        "/scheduler/history", params={"outcome": "unschedulable"}, headers=stack.operator
    )
    assert [item["task_id"] for item in only_stuck.json()["items"]] == [str(stuck)]
    by_task = await stack.client.get(
        "/scheduler/history", params={"task_id": str(placed[0])}, headers=stack.operator
    )
    assert len(by_task.json()["items"]) == 1
    by_node = await stack.client.get(
        "/scheduler/history", params={"node_id": str(node.id)}, headers=stack.operator
    )
    assert len(by_node.json()["items"]) == 3

    seen: list[str] = []
    cursor: str | None = None
    for _ in range(4):
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = (
            await stack.client.get("/scheduler/history", params=params, headers=stack.operator)
        ).json()
        seen += [item["id"] for item in page["items"]]
        cursor = page.get("next_cursor")
        if not cursor:
            break
    assert len(seen) == len(set(seen)) == 4

    bad = await stack.client.get(
        "/scheduler/history", params={"cursor": "not-a-cursor"}, headers=stack.operator
    )
    assert bad.status_code == 422


async def test_metrics_reflect_scheduling_activity(stack: Stack) -> None:
    node = await stack.register("machine-a")
    await Beats(stack)(node)
    await stack.submit_ok()
    await stack.submit_ok(
        name="impossible", required_resources={"cpu_cores": 500.0, "memory_mib": 64}
    )
    await cycle(stack)

    response = await stack.client.get("/scheduler/metrics", headers=stack.operator)

    assert response.status_code == 200
    body = response.json()
    assert body["scheduler_success_total"] == 1
    assert body["scheduler_failure_total"] == 1
    assert body["node_filter_count"]["by_code"]["insufficient_cpu"] == 1
    assert body["placement_duration"]["count"] == 2


async def test_each_placement_writes_history_and_events(stack: Stack) -> None:
    node = await stack.register("machine-a")
    await Beats(stack)(node)
    task = await stack.submit_ok()
    await cycle(stack)

    history = await stack.rows(
        "SELECT outcome, trigger, attempt, candidate_count, node_id FROM placement_history WHERE task_id = :id",
        id=task,
    )
    assert [tuple(row) for row in history] == [("placed", "schedule", 1, 1, node.id)]
    events = await stack.rows(
        "SELECT event_type FROM scheduler_events WHERE task_id = :id", id=task
    )
    assert [row[0] for row in events] == ["placement_selected"]
    reasons = await stack.rows("SELECT reason FROM task_events WHERE task_id = :id", id=task)
    assert "placed" in [row[0] for row in reasons]


# -- failover ----------------------------------------------------------------------------


@pytest.fixture
def fast_failover() -> dict[str, Any]:
    return {"failover_interval_seconds": 0.001}


async def test_a_silent_node_loses_its_assigned_task_to_another_node(
    stack_factory: Any, fast_failover: dict[str, Any]
) -> None:
    stack: Stack = await stack_factory(**fast_failover)
    beat = Beats(stack)
    first = await stack.register("machine-a", hostname="alpha")
    second = await stack.register("machine-b", hostname="beta")
    await beat(first, cpu_usage_percent=1.0)
    await beat(second, cpu_usage_percent=60.0)
    task = await stack.submit_ok(name="build")
    await cycle(stack)
    assert await assigned_node(stack, task) == first.id

    stack.clock.advance(60)  # alpha stops reporting; beta keeps going
    await beat(second, cpu_usage_percent=60.0)
    report = await cycle(stack)

    assert report.failovers == 1
    detail = await stack.get_task(task)
    assert detail["status"] == "assigned"
    assert UUID(detail["assigned_node_id"]) == second.id
    assert await stack.scalar("SELECT count(*) FROM tasks") == 1  # nothing lost or duplicated
    types = {
        row[0]
        for row in await stack.rows(
            "SELECT event_type FROM scheduler_events WHERE task_id = :id", id=task
        )
    }
    assert {"placement_selected", "failover_triggered", "task_reassigned"} <= types
    triggers = [
        row[0]
        for row in await stack.rows(
            "SELECT trigger FROM placement_history WHERE task_id = :id ORDER BY decided_at, id",
            id=task,
        )
    ]
    assert triggers == ["schedule", "reschedule"]
    moves = await stack.rows(
        "SELECT reason FROM task_events WHERE task_id = :id AND reason = 'reassigning'", id=task
    )
    assert len(moves) >= 1


async def test_an_offline_node_is_failed_over_immediately(
    stack_factory: Any, fast_failover: dict[str, Any]
) -> None:
    stack: Stack = await stack_factory(**fast_failover)
    beat = Beats(stack)
    first = await stack.register("machine-a", hostname="alpha")
    second = await stack.register("machine-b", hostname="beta")
    await beat(first, cpu_usage_percent=1.0)
    await beat(second, cpu_usage_percent=60.0)
    task = await stack.submit_ok()
    await cycle(stack)
    assert await assigned_node(stack, task) == first.id

    await stack.run_sql("UPDATE nodes SET status = 'offline' WHERE id = :id", id=first.id)
    await cycle(stack)

    assert await assigned_node(stack, task) == second.id


async def test_the_failed_node_is_excluded_until_the_window_passes(
    stack_factory: Any, fast_failover: dict[str, Any]
) -> None:
    stack: Stack = await stack_factory(**fast_failover)
    beat = Beats(stack)
    only = await stack.register("machine-a", hostname="alpha")
    await beat(only)
    task = await stack.submit_ok()
    await cycle(stack)
    assert await assigned_node(stack, task) == only.id

    stack.clock.advance(60)
    await cycle(stack)
    detail = await stack.get_task(task)
    assert detail["status"] == "queued"  # no other node, and alpha is stale

    stack.clock.advance(1)  # decisions are ordered by time
    await beat(only)  # alpha is back, but the task just failed over from it
    assert (await cycle(stack)).unschedulable == 1
    assert (await stack.get_task(task))["status"] == "queued"
    explained = (
        await stack.client.get(f"/scheduler/explanations/{task}", headers=stack.operator)
    ).json()
    assert explained["filter_decisions"][0]["rejections"] == ["recently_failed"]

    stack.clock.advance(stack.settings.failover_exclusion_seconds + 1)
    await beat(only)
    await cycle(stack)
    assert await assigned_node(stack, task) == only.id


async def test_a_running_task_is_only_moved_after_the_grace_period(
    stack_factory: Any, fast_failover: dict[str, Any]
) -> None:
    stack: Stack = await stack_factory(**fast_failover)
    beat = Beats(stack)
    first = await stack.register("machine-a", hostname="alpha")
    second = await stack.register("machine-b", hostname="beta")
    await beat(first, cpu_usage_percent=1.0)
    await beat(second, cpu_usage_percent=60.0)
    task = await stack.submit_ok(max_attempts=3)
    await cycle(stack)
    started = await stack.start(task, first)
    assert started.status_code == 200, started.text

    stack.clock.advance(60)  # silent, but inside the 120 s running grace
    await beat(second, cpu_usage_percent=60.0)
    await cycle(stack)
    assert (await stack.get_task(task))["status"] == "running"

    stack.clock.advance(70)  # 130 s of silence
    await beat(second, cpu_usage_percent=60.0)
    await cycle(stack)
    detail = await stack.get_task(task)
    assert detail["status"] == "assigned"
    assert UUID(detail["assigned_node_id"]) == second.id
    assert detail["attempt"] == 2


async def test_failover_can_be_disabled(stack_factory: Any) -> None:
    stack: Stack = await stack_factory(failover_enabled=False, failover_interval_seconds=0.001)
    beat = Beats(stack)
    first = await stack.register("machine-a")
    second = await stack.register("machine-b")
    await beat(first, cpu_usage_percent=1.0)
    await beat(second, cpu_usage_percent=60.0)
    task = await stack.submit_ok()
    await cycle(stack)
    stack.clock.advance(300)
    await beat(second)
    await cycle(stack)
    assert await assigned_node(stack, task) == first.id


async def test_two_scheduler_cycles_do_not_double_place(stack: Stack) -> None:
    beat = Beats(stack)
    node = await stack.register("machine-a")
    await beat(node)
    task = await stack.submit_ok()

    reports = await asyncio.gather(
        stack.container.scheduler.run_once(), stack.container.scheduler.run_once()
    )

    assert sum(report.placed for report in reports) == 1
    assert (
        await stack.scalar("SELECT count(*) FROM placement_history WHERE task_id = :id", id=task)
        == 1
    )


# -- service contract ----------------------------------------------------------------------


async def test_schedule_task_places_one_queued_task_and_rejects_others(stack: Stack) -> None:
    node = await stack.register("machine-a", hostname="alpha")
    await Beats(stack)(node)
    task = await stack.submit_ok()

    result = await stack.container.scheduler.schedule_task(task)

    assert result.decision.outcome == "placed"
    assert await assigned_node(stack, task) == node.id
    with pytest.raises(InvalidStateTransition):
        await stack.container.scheduler.schedule_task(task)  # no longer queued
    with pytest.raises(TaskNotFound):
        await stack.container.scheduler.schedule_task(UUID(int=1))


async def test_reschedule_task_moves_an_assigned_task_to_another_node(stack: Stack) -> None:
    beat = Beats(stack)
    first = await stack.register("machine-a", hostname="alpha")
    second = await stack.register("machine-b", hostname="beta")
    await beat(first, cpu_usage_percent=1.0)
    await beat(second, cpu_usage_percent=60.0)
    task = await stack.submit_ok()
    await cycle(stack)
    assert await assigned_node(stack, task) == first.id

    result = await stack.container.scheduler.reschedule_task(task, "operator request")

    assert result.decision.outcome == "placed"
    assert await assigned_node(stack, task) == second.id
    snapshot = stack.container.scheduler.metrics.snapshot()
    assert snapshot["reschedule_count"] == 1
    assert snapshot["scheduler_requests_total"]["by_operation"]["reschedule"] == 1


async def test_reschedule_task_refuses_finished_and_unknown_tasks(stack: Stack) -> None:
    node = await stack.register("machine-a")
    await Beats(stack)(node)
    task = await stack.submit_ok()
    await cycle(stack)
    assert (await stack.start(task, node)).status_code == 200
    assert (await stack.finish(task, node)).status_code == 200
    with pytest.raises(InvalidStateTransition):
        await stack.container.scheduler.reschedule_task(task)
    with pytest.raises(TaskNotFound):
        await stack.container.scheduler.reschedule_task(UUID(int=2))


async def test_evaluate_candidates_validates_the_requirement(stack: Stack) -> None:
    scheduler = stack.container.scheduler
    assert scheduler.validate_requirements(TaskRequirement()) == []
    problems = scheduler.validate_requirements(
        TaskRequirement(
            cpu_cores=Decimal(0),
            memory_mib=1,
            gpu_model="A100",
            priority=500,
            estimated_runtime_seconds=0,
            tags=frozenset({"Bad Tag"}),
        )
    )
    assert len(problems) == 6
    with pytest.raises(ValidationFailed):
        await scheduler.evaluate_candidates(TaskRequirement(memory_mib=1), "default")


async def test_the_background_loop_places_tasks_until_stopped(stack: Stack) -> None:
    node = await stack.register("machine-a", hostname="alpha")
    await Beats(stack)(node)
    task = await stack.submit_ok()
    stop = asyncio.Event()
    runner = asyncio.create_task(stack.container.scheduler.run(stop))
    try:
        for _ in range(100):
            if await assigned_node(stack, task) is not None:
                break
            await asyncio.sleep(0.05)
        assert await assigned_node(stack, task) == node.id
    finally:
        stop.set()
        stack.container.scheduler.wake()
        await asyncio.wait_for(runner, timeout=10)


async def test_start_failure_reschedule_is_opt_in(stack_factory: Any) -> None:
    stack: Stack = await stack_factory(
        failover_reschedule_start_failures=True, failover_interval_seconds=0.001
    )
    beat = Beats(stack)
    first = await stack.register("machine-a", hostname="alpha")
    second = await stack.register("machine-b", hostname="beta")
    await beat(first, cpu_usage_percent=1.0)
    await beat(second, cpu_usage_percent=60.0)
    task = await stack.submit_ok(max_attempts=3)
    await cycle(stack)
    assert await assigned_node(stack, task) == first.id

    response = await stack.finish(task, first, reason="start_failed", exit_code=None, duration=None)
    assert response.status_code == 200, response.text
    await cycle(stack)

    detail = await stack.get_task(task)
    assert detail["status"] == "assigned"
    assert UUID(detail["assigned_node_id"]) == second.id
