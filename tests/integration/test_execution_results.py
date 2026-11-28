"""Execution-plane fields on results: failure classification, container metadata, placement association."""

from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from support import RegisteredNode, Stack

pytestmark = pytest.mark.integration

CONTAINER = {
    "runtime": "docker",
    "container_id": "c" * 64,
    "image": "python:3.12",
    "image_id": "sha256:" + "a" * 64,
    "oom_killed": True,
    "started_at": "2026-11-28T10:00:00Z",
    "finished_at": "2026-11-28T10:00:02Z",
    "pull_seconds": 1.25,
    "start_seconds": 0.4,
    "peak_memory_mib": 63.5,
    "limits": {"cpu_cores": 1.0, "memory_mib": 64, "network": "none", "read_only": True},
    "lifecycle": [
        {"state": "created", "at": "2026-11-28T10:00:00+00:00"},
        {"state": "running", "at": "2026-11-28T10:00:01+00:00"},
        {"state": "exited", "at": "2026-11-28T10:00:02+00:00", "detail": "exit code 137"},
    ],
}


async def running_task(stack: Stack, **task: Any) -> tuple[RegisteredNode, UUID]:
    node = await stack.register()
    await stack.heartbeat(node, sequence=1)
    task_id = await stack.submit_ok(**task)
    await stack.assign(task_id, node)
    assert (await stack.start(task_id, node)).status_code == 200
    return node, task_id


async def test_failure_classification_and_container_metadata_are_stored_and_returned(
    stack: Stack,
) -> None:
    node, task_id = await running_task(stack)

    response = await stack.finish(
        task_id,
        node,
        reason="oom_killed",
        exit_code=137,
        error_message="the container ran out of memory",
        failure_category="oom",
        retryable=False,
        recovery="raise required_resources.memory_mib",
        output_bytes=1234,
        container=CONTAINER,
    )

    assert response.status_code == 200, response.text
    result = (await stack.get_task(task_id))["result"]
    assert result["termination_reason"] == "oom_killed" and result["success"] is False
    assert result["failure_category"] == "oom" and result["retryable"] is False
    assert result["recovery"] == "raise required_resources.memory_mib"
    assert result["output_bytes"] == 1234
    assert result["container"]["image"] == "python:3.12"
    assert result["container"]["limits"]["memory_mib"] == 64
    assert [step["state"] for step in result["container"]["lifecycle"]] == [
        "created", "running", "exited",
    ]  # fmt: skip
    row = (
        await stack.rows(
            "SELECT failure_category, retryable, output_bytes, container_metadata->>'container_id' "
            "FROM execution_results WHERE task_id = :t",
            t=str(task_id),
        )
    )[0]
    assert tuple(row) == ("oom", False, 1234, "c" * 64)


async def test_results_from_older_agents_still_work_and_leave_the_new_fields_empty(
    stack: Stack,
) -> None:
    node, task_id = await running_task(stack)

    assert (await stack.finish(task_id, node)).status_code == 200

    result = (await stack.get_task(task_id))["result"]
    assert result["success"] is True
    for field in (
        "failure_category",
        "retryable",
        "recovery",
        "output_bytes",
        "container",
        "placement_id",
    ):
        assert result[field] is None


async def test_a_repeated_delivery_of_the_same_result_is_accepted(stack: Stack) -> None:
    node, task_id = await running_task(stack)
    body = {"failure_category": "execution", "retryable": False, "container": CONTAINER}

    first = await stack.finish(task_id, node, exit_code=3, **body)
    again = await stack.finish(task_id, node, exit_code=3, **body)

    assert first.status_code == 200 and again.status_code == 200
    assert await stack.scalar("SELECT count(*) FROM execution_results") == 1


@pytest.mark.parametrize(
    "extra",
    [
        {"failure_category": "exploded"},
        {"output_bytes": -1},
        {"recovery": "x" * 513},
        {"retryable": "yes"},
        {"container": {"unknown_field": 1}},
        {"container": {"limits": {f"k{i}": i for i in range(17)}}},
        {"container": {"lifecycle": [{"state": "created"}] * 33}},
        {"container": {"lifecycle": [{"a": "1", "b": "2", "c": "3", "d": "4"}]}},
        {"container": {"image": "x" * 256}},
        {"container": {"pull_seconds": -1}},
    ],
)
async def test_malformed_execution_fields_are_rejected(stack: Stack, extra: dict[str, Any]) -> None:
    node, task_id = await running_task(stack)

    response = await stack.finish(task_id, node, **extra)

    assert response.status_code == 422, response.text
    assert (await stack.get_task(task_id))["status"] == "running"  # nothing was recorded


async def test_the_database_refuses_an_unknown_failure_category(stack: Stack) -> None:
    node, task_id = await running_task(stack)
    assert (await stack.finish(task_id, node)).status_code == 200

    with pytest.raises(sa.exc.IntegrityError):
        await stack.run_sql(
            "UPDATE execution_results SET failure_category = 'bogus' WHERE task_id = :t",
            t=str(task_id),
        )
    with pytest.raises(sa.exc.IntegrityError):
        await stack.run_sql(
            "UPDATE execution_results SET output_bytes = -5 WHERE task_id = :t", t=str(task_id)
        )
    with pytest.raises(sa.exc.IntegrityError):
        await stack.run_sql(
            "UPDATE execution_results SET container_metadata = '[]'::jsonb WHERE task_id = :t",
            t=str(task_id),
        )


async def test_a_result_is_linked_to_the_placement_decision_that_sent_the_task_there(
    stack: Stack,
) -> None:
    node = await stack.register()
    await stack.heartbeat(node, sequence=1)
    task_id = await stack.submit_ok()
    assert (await stack.container.scheduler.run_once()).placed == 1
    assert (await stack.start(task_id, node)).status_code == 200

    assert (await stack.finish(task_id, node, container=CONTAINER)).status_code == 200

    placement = (
        await stack.rows("SELECT id FROM placement_history WHERE task_id = :t", t=str(task_id))
    )[0][0]
    result = (await stack.get_task(task_id))["result"]
    assert result["placement_id"] == str(placement)

    # deleting the history row must not delete the result
    await stack.run_sql("DELETE FROM placement_history WHERE id = :p", p=placement)
    assert (await stack.get_task(task_id))["result"]["placement_id"] is None


async def test_a_task_placed_without_a_history_record_has_no_association(stack: Stack) -> None:
    node, task_id = await running_task(stack)

    assert (await stack.finish(task_id, node)).status_code == 200

    assert (await stack.get_task(task_id))["result"]["placement_id"] is None
