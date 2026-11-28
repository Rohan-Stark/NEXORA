from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from support import RegisteredNode, Stack

from nexora_coordinator.services.log_service import LIMIT_MESSAGE, TRUNCATION_MARKER

pytestmark = pytest.mark.integration

STAMP = datetime(2026, 11, 27, 12, 0, 0, tzinfo=UTC).isoformat()


def entry(seq: int, message: str | None = None, **overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "seq": seq,
        "level": "info",
        "stream": "stdout",
        "message": message if message is not None else f"line {seq}",
        "timestamp": STAMP,
    }
    value.update(overrides)
    return value


async def post(
    stack: Stack,
    task_id: UUID,
    node: RegisteredNode,
    entries: list[dict[str, Any]],
    attempt: int = 1,
):  # type: ignore[no-untyped-def]
    return await stack.client.post(
        f"/tasks/{task_id}/logs",
        json={"attempt": attempt, "entries": entries},
        headers=node.headers,
    )


async def fetch(stack: Stack, task_id: UUID, **params: Any) -> dict[str, Any]:
    response = await stack.client.get(
        f"/tasks/{task_id}/logs", headers=stack.operator, params=params
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


async def running(stack: Stack) -> tuple[RegisteredNode, UUID]:
    node = await stack.register()
    task_id = await stack.submit_ok()
    await stack.assign(task_id, node)
    await stack.start(task_id, node)
    return node, task_id


async def test_logs_are_stored_idempotently_and_read_back_in_seq_order(stack: Stack) -> None:
    node, task_id = await running(stack)
    first = await post(stack, task_id, node, [entry(2), entry(0), entry(1)])
    assert first.status_code == 200
    assert first.json() == {"accepted": 3, "duplicates": 0, "dropped": 0, "truncated": False}
    again = await post(stack, task_id, node, [entry(1), entry(2), entry(3)])
    assert again.json() == {"accepted": 1, "duplicates": 2, "dropped": 0, "truncated": False}
    in_batch = await post(stack, task_id, node, [entry(4), entry(4)])
    assert in_batch.json()["accepted"] == 1
    assert in_batch.json()["duplicates"] == 1

    page = await fetch(stack, task_id)
    assert page["task_id"] == str(task_id)
    assert page["attempt"] == 1
    assert page["truncated"] is False
    assert page["complete"] is False
    assert [row["seq"] for row in page["entries"]] == [0, 1, 2, 3, 4]
    assert [row["message"] for row in page["entries"]] == [f"line {i}" for i in range(5)]
    assert page["next_after_seq"] == 4
    assert all(row["timestamp"].endswith("Z") for row in page["entries"])
    assert await stack.scalar("SELECT count(*) FROM task_logs") == 5
    assert (
        await stack.scalar("SELECT log_entry_count FROM tasks WHERE id = :i", i=str(task_id)) == 5
    )
    assert await stack.scalar(
        "SELECT log_byte_count FROM tasks WHERE id = :i", i=str(task_id)
    ) == sum(len(f"line {i}") for i in range(5))


async def test_paging_and_filtering_logs(stack: Stack) -> None:
    node, task_id = await running(stack)
    levels = ["debug", "info", "warning", "error"]
    entries = [
        entry(i, level=levels[i % 4], stream="stderr" if i % 2 else "stdout") for i in range(25)
    ]
    await post(stack, task_id, node, entries)
    pages = []
    after = -1
    for _ in range(3):
        page = await fetch(stack, task_id, limit=10, after_seq=after)
        pages.append(page["entries"])
        after = page["next_after_seq"]
    assert [len(p) for p in pages] == [10, 10, 5]
    assert [row["seq"] for p in pages for row in p] == list(range(25))
    empty = await fetch(stack, task_id, after_seq=after)
    assert empty["entries"] == []
    assert empty["next_after_seq"] == after

    warnings = await fetch(stack, task_id, min_level="warning")
    assert {row["level"] for row in warnings["entries"]} == {"warning", "error"}
    errors = await fetch(stack, task_id, min_level="error", stream="stderr")
    assert all(r["level"] == "error" and r["stream"] == "stderr" for r in errors["entries"])
    assert len(errors["entries"]) == 6
    wrong_attempt = await fetch(stack, task_id, attempt=3)
    assert wrong_attempt["attempt"] == 3
    assert wrong_attempt["entries"] == []


async def test_long_lines_are_cut_to_the_byte_limit(stack: Stack) -> None:
    node, task_id = await running(stack)
    response = await post(stack, task_id, node, [entry(0, "é" * 10_000)])
    assert response.json()["accepted"] == 1
    (stored,) = (await fetch(stack, task_id))["entries"]
    assert len(stored["message"].encode()) <= 8192
    assert stored["message"].endswith(TRUNCATION_MARKER)


async def test_entry_cap_drops_excess_and_writes_one_system_marker(stack_factory) -> None:  # type: ignore[no-untyped-def]
    stack: Stack = await stack_factory(logs_entries_per_task_max=3)
    node, task_id = await running(stack)
    first = await post(stack, task_id, node, [entry(i) for i in range(5)])
    assert first.json() == {"accepted": 3, "duplicates": 0, "dropped": 2, "truncated": True}
    later = await post(stack, task_id, node, [entry(5), entry(6)])
    assert later.json() == {"accepted": 0, "duplicates": 0, "dropped": 2, "truncated": True}
    page = await fetch(stack, task_id)
    assert page["truncated"] is True
    assert len(page["entries"]) == 4
    marker = page["entries"][-1]
    assert marker["stream"] == "system"
    assert marker["level"] == "warning"
    assert marker["message"] == LIMIT_MESSAGE
    assert (await stack.get_task(task_id))["log_truncated"] is True
    assert await stack.scalar("SELECT log_entry_count FROM tasks") == 4


async def test_exactly_reaching_the_cap_marks_truncation(stack_factory) -> None:  # type: ignore[no-untyped-def]
    stack: Stack = await stack_factory(logs_entries_per_task_max=2)
    node, task_id = await running(stack)
    assert (await post(stack, task_id, node, [entry(0)])).json()["truncated"] is False
    assert (await post(stack, task_id, node, [entry(1)])).json()["truncated"] is True


async def test_byte_cap_is_enforced(stack_factory) -> None:  # type: ignore[no-untyped-def]
    stack: Stack = await stack_factory(logs_bytes_per_task_max=1024)
    node, task_id = await running(stack)
    response = await post(stack, task_id, node, [entry(0, "x" * 800), entry(1, "y" * 400)])
    assert response.json() == {"accepted": 1, "duplicates": 0, "dropped": 1, "truncated": True}


async def test_batches_for_assigned_but_not_started_tasks_are_accepted(stack: Stack) -> None:
    node = await stack.register()
    task_id = await stack.submit_ok()
    await stack.assign(task_id, node)
    assert (
        await post(stack, task_id, node, [entry(0, "pulling image", stream="system")])
    ).status_code == 200


async def test_late_logs_have_a_bounded_grace_and_complete_flag(stack: Stack) -> None:
    node, task_id = await running(stack)
    await stack.finish(task_id, node)
    stack.clock.advance(599)
    assert (await post(stack, task_id, node, [entry(0)])).status_code == 200
    assert (await fetch(stack, task_id))["complete"] is False
    stack.clock.advance(2)
    late = await post(stack, task_id, node, [entry(1)])
    assert late.status_code == 409
    assert late.json()["error"]["code"] == "INVALID_STATE_TRANSITION"
    assert (await fetch(stack, task_id))["complete"] is True


async def test_log_writes_are_fenced_and_scoped_to_the_assigned_node(stack: Stack) -> None:
    owner, task_id = await running(stack)
    other = await stack.register("machine-0002")
    forbidden = await post(stack, task_id, other, [entry(0)])
    assert forbidden.status_code == 403
    stale = await post(stack, task_id, owner, [entry(0)], attempt=2)
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STALE_ATTEMPT"
    assert await stack.scalar("SELECT count(*) FROM task_logs") == 0


async def test_log_endpoints_validate_and_authorize_requests(stack: Stack) -> None:
    node, task_id = await running(stack)
    cases = [
        {"attempt": 1, "entries": []},
        {"attempt": 1, "entries": [entry(-1)]},
        {"attempt": 1, "entries": [entry(0, level="fatal")]},
        {"attempt": 1, "entries": [entry(0, stream="stdin")]},
        {"attempt": 1, "entries": [entry(i) for i in range(501)]},
    ]
    for body in cases:
        response = await stack.client.post(
            f"/tasks/{task_id}/logs", json=body, headers=node.headers
        )
        assert response.status_code == 422
    huge = await stack.client.post(
        f"/tasks/{task_id}/logs", content=b"x" * 270_000, headers=node.headers
    )
    assert huge.status_code == 413
    assert (
        await stack.client.get(f"/tasks/{task_id}/logs", headers=node.headers)
    ).status_code == 401
    assert (
        await stack.client.post(
            f"/tasks/{task_id}/logs",
            json={"attempt": 1, "entries": [entry(0)]},
            headers=stack.operator,
        )
    ).status_code == 401
    assert (await post(stack, uuid4(), node, [entry(0)])).status_code == 404
    assert (
        await stack.client.get(f"/tasks/{uuid4()}/logs", headers=stack.operator)
    ).status_code == 404
    for params in ({"attempt": 0}, {"after_seq": -2}, {"limit": 0}, {"min_level": "fatal"}):
        response = await stack.client.get(
            f"/tasks/{task_id}/logs", headers=stack.operator, params=params
        )
        assert response.status_code == 422


async def test_log_batch_limit_can_be_lowered_by_configuration(stack_factory) -> None:  # type: ignore[no-untyped-def]
    stack: Stack = await stack_factory(logs_batch_max_entries=2)
    node, task_id = await running(stack)
    response = await post(stack, task_id, node, [entry(0), entry(1), entry(2)])
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["field"] == "entries"


async def test_empty_log_page_defaults_to_attempt_one(stack: Stack) -> None:
    task_id = await stack.submit_ok()
    page = await fetch(stack, task_id)
    assert page["attempt"] == 1
    assert page["entries"] == []
    assert page["next_after_seq"] == -1
