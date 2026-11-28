import asyncio

import pytest
from support import Stack

from nexora_coordinator.core.exceptions import PlacementConflict

pytestmark = pytest.mark.integration


async def test_offline_grace_fences_late_reports_and_preserves_retry_budget(stack: Stack) -> None:
    node = await stack.register()
    running = await stack.submit_ok(max_attempts=2)
    waiting = await stack.submit_ok()
    await stack.assign(running, node)
    assert (await stack.start(running, node)).status_code == 200
    await stack.assign(waiting, node)
    stack.clock.advance(46)
    assert await stack.container.sweeper.sweep_once() == [node.id]
    assert (await stack.get_task(waiting))["status"] == "queued"
    assert (await stack.get_task(running))["status"] == "running"
    stack.clock.advance(121)
    assert await stack.container.tasks.recover_once() == 1
    recovered = await stack.get_task(running)
    assert (recovered["status"], recovered["run_count"]) == ("queued", 1)
    assert (await stack.finish(running, node)).json()["error"]["code"] == "STALE_ATTEMPT"


async def test_duplicate_heartbeat_does_not_count_as_another_missing_report(stack: Stack) -> None:
    node = await stack.register()
    task = await stack.submit_ok()
    await stack.assign(task, node)
    await stack.start(task, node)
    stack.clock.advance(11)
    for sequence in (1, 1):
        assert (await stack.heartbeat(node, sequence=sequence)).status_code == 200
        assert (await stack.get_task(task))["status"] == "running"
    assert (await stack.heartbeat(node, sequence=2)).status_code == 200
    result = await stack.get_task(task)
    assert (result["status"], result["result"]["termination_reason"]) == ("failed", "lost")


async def test_retention_uses_receipt_time_and_keeps_nonterminal_tasks(stack: Stack) -> None:
    node = await stack.register()
    done = await stack.submit_ok()
    pending = await stack.submit_ok()
    await stack.assign(done, node)
    await stack.start(done, node)
    await stack.heartbeat(node)
    await stack.finish(done, node)
    stack.clock.advance(91 * 86400)
    assert await stack.container.sweeper.prune_once() == 2
    assert await stack.container.sweeper.prune_once() == 0
    assert (await stack.get_task(pending))["status"] == "queued"
    assert await stack.scalar("SELECT count(*) FROM execution_results") == 0


async def test_two_placements_cannot_reserve_the_same_capacity(stack: Stack) -> None:
    node = await stack.register(cpu_cores=2)
    tasks = [await stack.submit_ok(), await stack.submit_ok()]
    outcomes = await asyncio.gather(
        *(stack.assign(task, node) for task in tasks), return_exceptions=True
    )
    assert outcomes.count(None) == 1
    rejected = [item for item in outcomes if isinstance(item, PlacementConflict)]
    assert len(rejected) == 1
    assert "insufficient_cpu" in rejected[0].violations
    assert (await stack.get_node(node.id))["allocation"]["active_tasks"] == 1


async def test_deadlines_release_reservations_without_selecting_a_replacement(stack: Stack) -> None:
    node = await stack.register()
    waiting = await stack.submit_ok()
    running = await stack.submit_ok(timeout_seconds=10)
    for task in (waiting, running):
        await stack.assign(task, node)
    assert (await stack.start(running, node)).status_code == 200
    stack.clock.advance(601)
    assert await stack.container.tasks.recover_once() == 2
    assert (await stack.get_task(waiting))["status"] == "queued"
    assert (await stack.get_task(running))["result"]["termination_reason"] == "timeout"
    assert (await stack.get_node(node.id))["status"] == "online"


async def test_conflicting_duration_cannot_replace_the_committed_result(stack: Stack) -> None:
    node = await stack.register()
    task = await stack.submit_ok()
    await stack.assign(task, node)
    await stack.start(task, node)
    assert (await stack.finish(task, node, duration=2.125)).status_code == 200
    assert (await stack.finish(task, node, duration=4.250)).status_code == 409
    assert (await stack.get_task(task))["result"]["duration_seconds"] == 2.125
