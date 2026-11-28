import asyncio
from uuid import UUID, uuid4

import pytest
from support import Stack, task_payload

pytestmark = pytest.mark.integration


async def test_task_creation_persists_a_queued_task_with_its_history(stack: Stack) -> None:
    response = await stack.submit(
        name="prime-count",
        environment={"LIMIT": "1000"},
        required_resources={"cpu_cores": 2, "memory_mib": 1024, "os_type": "linux"},
        max_attempts=3,
    )
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "queued"
    assert body["name"] == "prime-count"
    assert body["task_type"] == "container"
    assert body["image"] == "python:3.12-alpine"
    assert body["command"] == ["python", "-c", "print('hello')"]
    assert body["environment"] == {"LIMIT": "1000"}
    assert body["required_resources"] == {
        "cpu_cores": 2.0,
        "memory_mib": 1024,
        "gpu": False,
        "gpu_model": None,
        "os_type": "linux",
    }
    assert body["timeout_seconds"] == 60
    assert body["max_attempts"] == 3
    assert body["attempt"] == 0
    assert body["run_count"] == 0
    assert body["assigned_node_id"] is None
    assert body["placement"] is None
    assert body["result"] is None
    assert body["started_at"] is None
    assert body["completed_at"] is None
    assert body["created_at"].endswith("Z")
    transitions = [(e["from_status"], e["to_status"], e["reason"]) for e in body["events"]]
    assert transitions == [(None, "created", "submitted"), ("created", "queued", "enqueued")]

    (row,) = await stack.rows("SELECT status, req_cpu_cores, req_os_type, owner_scope FROM tasks")
    assert row.status == "queued"
    assert float(row.req_cpu_cores) == 2.0
    assert row.req_os_type == "linux"
    assert row.owner_scope == "default"
    assert await stack.scalar("SELECT count(*) FROM task_events") == 2

    fetched = await stack.get_task(UUID(body["id"]))
    assert fetched["id"] == body["id"]
    assert fetched["events"] == body["events"]


async def test_task_defaults_are_applied(stack: Stack) -> None:
    response = await stack.client.post(
        "/tasks", json={"name": "minimal", "image": "alpine"}, headers=stack.operator
    )
    assert response.status_code == 201
    body = response.json()
    assert body["command"] is None
    assert body["timeout_seconds"] == 3600
    assert body["max_attempts"] == 1
    assert body["required_resources"]["cpu_cores"] == 1.0
    assert body["required_resources"]["memory_mib"] == 512


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"name": ""}, "name"),
        ({"image": "Not A Valid Image"}, "image"),
        ({"command": []}, "command"),
        ({"required_resources": {"cpu_cores": 0}}, "required_resources.cpu_cores"),
        ({"required_resources": {"memory_mib": 1}}, "required_resources.memory_mib"),
        ({"required_resources": {"gpu_model": "RTX"}}, "required_resources"),
        ({"environment": {"NEXORA_X": "1"}}, "environment"),
        ({"timeout_seconds": 0}, "timeout_seconds"),
        ({"max_attempts": 9}, "max_attempts"),
        ({"surprise": 1}, "surprise"),
    ],
)
async def test_invalid_tasks_are_rejected_without_persisting(
    stack: Stack, override: dict[str, object], field: str
) -> None:
    response = await stack.submit(**override)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert any(d["field"].startswith(field) for d in error["details"]), error["details"]
    assert await stack.scalar("SELECT count(*) FROM tasks") == 0


async def test_task_endpoints_require_the_operator_token(stack: Stack) -> None:
    anonymous = await stack.client.post("/tasks", json=task_payload())
    assert anonymous.status_code == 401
    assert (await stack.client.get("/tasks")).status_code == 401


async def test_idempotent_submission_returns_the_original_task(stack: Stack) -> None:
    first = await stack.submit(key="submit-1")
    replay = await stack.submit(key="submit-1")
    assert first.status_code == 201
    assert replay.status_code == 200
    assert replay.json()["id"] == first.json()["id"]
    assert await stack.scalar("SELECT count(*) FROM tasks") == 1
    assert await stack.scalar("SELECT count(*) FROM task_events") == 2

    different = await stack.submit(key="submit-1", name="another")
    assert different.status_code == 409
    assert different.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"

    one = await stack.submit()
    two = await stack.submit()
    assert one.json()["id"] != two.json()["id"]


async def test_idempotency_key_is_validated(stack: Stack) -> None:
    response = await stack.client.post(
        "/tasks",
        json=task_payload(),
        headers={**stack.operator, "Idempotency-Key": "k" * 129},
    )
    assert response.status_code == 422


async def test_concurrent_submissions_with_one_key_create_a_single_task(stack: Stack) -> None:
    responses = await asyncio.gather(*(stack.submit(key="race") for _ in range(6)))
    assert {r.status_code for r in responses} <= {200, 201}
    assert {r.json()["id"] for r in responses if r.status_code in (200, 201)} == {
        responses[0].json()["id"]
    }
    assert await stack.scalar("SELECT count(*) FROM tasks") == 1


async def test_task_listing_filters(stack: Stack) -> None:
    node = await stack.register()
    queued = await stack.submit_ok(name="queued-one")
    running = await stack.submit_ok(name="running-one")
    done = await stack.submit_ok(name="done-one")
    await stack.assign(running, node)
    await stack.start(running, node)
    await stack.assign(done, node)
    await stack.start(done, node)
    await stack.finish(done, node)

    async def ids(**params: object) -> set[str]:
        response = await stack.client.get("/tasks", headers=stack.operator, params=params)
        assert response.status_code == 200, response.text
        return {item["id"] for item in response.json()["items"]}

    assert await ids() == {str(queued), str(running), str(done)}
    assert await ids(status="queued") == {str(queued)}
    assert await ids(status=["running", "success"]) == {str(running), str(done)}
    assert await ids(node_id=str(node.id)) == {str(running), str(done)}
    assert await ids(name="done-one") == {str(done)}
    assert await ids(status="failed") == set()
    assert (
        await stack.client.get("/tasks", headers=stack.operator, params={"status": "paused"})
    ).status_code == 422
    assert (
        await stack.client.get("/tasks", headers=stack.operator, params={"node_id": "nope"})
    ).status_code == 422


async def test_task_listing_time_filters_and_pagination(stack: Stack) -> None:
    created: list[str] = []
    for index in range(7):
        created.append(str(await stack.submit_ok(name=f"task-{index}")))
        stack.clock.advance(60)
    items = (await stack.client.get("/tasks", headers=stack.operator)).json()["items"]
    assert [i["id"] for i in items] == list(reversed(created))
    assert all(set(i) >= {"id", "name", "status", "created_at", "assigned_node_id"} for i in items)

    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, object] = {"limit": 3}
        if cursor:
            params["cursor"] = cursor
        body = (await stack.client.get("/tasks", headers=stack.operator, params=params)).json()
        seen += [i["id"] for i in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == list(reversed(created))

    boundary = items[3]["created_at"]
    newer = (
        await stack.client.get("/tasks", headers=stack.operator, params={"created_after": boundary})
    ).json()["items"]
    older = (
        await stack.client.get(
            "/tasks", headers=stack.operator, params={"created_before": boundary}
        )
    ).json()["items"]
    assert len(newer) == 3
    assert len(older) == 3


async def test_listing_parameter_validation(stack: Stack) -> None:
    for params in (
        {"limit": 0},
        {"limit": 201},
        {"cursor": "garbage"},
        {"created_after": "yesterday"},
    ):
        response = await stack.client.get("/tasks", headers=stack.operator, params=params)
        assert response.status_code == 422, params


async def test_unknown_and_malformed_task_ids(stack: Stack) -> None:
    missing = await stack.client.get(f"/tasks/{uuid4()}", headers=stack.operator)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "TASK_NOT_FOUND"
    assert (await stack.client.get("/tasks/abc", headers=stack.operator)).status_code == 422


async def test_full_task_lifecycle_updates_status_result_node_and_history(stack: Stack) -> None:
    node = await stack.register()
    task_id = await stack.submit_ok(required_resources={"cpu_cores": 2, "memory_mib": 2048})
    await stack.assign(task_id, node)

    assigned = await stack.get_task(task_id)
    assert assigned["status"] == "assigned"
    assert assigned["attempt"] == 1
    assert assigned["assigned_node_id"] == str(node.id)
    assert assigned["placement"]["outcome"] == "placed"
    assert assigned["placement"]["strategy"] == "spread"
    detail = await stack.get_node(node.id)
    assert detail["status"] == "busy"
    assert detail["allocation"] == {
        "reserved_cpu_cores": 2.0,
        "reserved_memory_mib": 2048,
        "gpu_reserved": False,
        "active_tasks": 1,
    }
    assert detail["active_task_ids"] == [str(task_id)]

    started = await stack.start(task_id, node)
    assert started.status_code == 200
    assert started.json() == {"task_id": str(task_id), "status": "running"}
    running = await stack.get_task(task_id)
    assert running["status"] == "running"
    assert running["run_count"] == 1
    assert running["started_at"].endswith("Z")

    finished = await stack.finish(task_id, node, exit_code=0, duration=12.345)
    assert finished.status_code == 200
    assert finished.json() == {"task_id": str(task_id), "status": "success"}

    done = await stack.get_task(task_id)
    assert done["status"] == "success"
    assert done["status_reason"] is None
    assert done["completed_at"].endswith("Z")
    assert done["result"]["success"] is True
    assert done["result"]["exit_code"] == 0
    assert done["result"]["termination_reason"] == "exited"
    assert done["result"]["duration_seconds"] == 12.345
    assert done["result"]["output_location"] == f"/tasks/{task_id}/logs"
    assert done["result"]["node_id"] == str(node.id)
    assert [(e["from_status"], e["to_status"]) for e in done["events"]] == [
        (None, "created"),
        ("created", "queued"),
        ("queued", "assigned"),
        ("assigned", "running"),
        ("running", "success"),
    ]
    assert (await stack.get_node(node.id))["status"] == "online"
    assert (await stack.get_node(node.id))["allocation"]["active_tasks"] == 0


async def test_node_stays_busy_until_its_last_task_ends(stack: Stack) -> None:
    node = await stack.register()
    first = await stack.submit_ok()
    second = await stack.submit_ok()
    for task_id in (first, second):
        await stack.assign(task_id, node)
        await stack.start(task_id, node)
    await stack.finish(first, node)
    assert (await stack.get_node(node.id))["status"] == "busy"
    await stack.finish(second, node)
    assert (await stack.get_node(node.id))["status"] == "online"


@pytest.mark.parametrize(
    ("reason", "exit_code", "expected_reason"),
    [
        ("exited", 3, "exited"),
        ("oom_killed", 137, "oom_killed"),
        ("timeout", None, "timeout"),
    ],
)
async def test_failed_runs_record_their_cause(
    stack: Stack, reason: str, exit_code: int | None, expected_reason: str
) -> None:
    node = await stack.register()
    task_id = await stack.submit_ok()
    await stack.assign(task_id, node)
    await stack.start(task_id, node)
    response = await stack.finish(
        task_id, node, reason=reason, exit_code=exit_code, error_message="details"
    )
    assert response.json()["status"] == "failed"
    done = await stack.get_task(task_id)
    assert done["status"] == "failed"
    assert done["status_reason"] == expected_reason
    assert done["result"]["success"] is False
    assert done["result"]["termination_reason"] == expected_reason
    assert done["result"]["exit_code"] == exit_code
    assert done["result"]["error_message"] == "details"
    assert done["events"][-1]["reason"] == "failed"
    assert (await stack.get_node(node.id))["status"] == "online"


async def test_a_start_failure_ends_the_task_straight_from_assigned(stack: Stack) -> None:
    node = await stack.register()
    task_id = await stack.submit_ok()
    await stack.assign(task_id, node)
    response = await stack.finish(
        task_id,
        node,
        reason="image_pull_failed",
        exit_code=None,
        duration=None,
        error_message="manifest unknown",
    )
    assert response.status_code == 200
    done = await stack.get_task(task_id)
    assert done["status"] == "failed"
    assert done["started_at"] is None
    assert done["run_count"] == 0
    assert done["result"]["exit_code"] is None
    assert done["result"]["duration_seconds"] is None
    assert done["result"]["termination_reason"] == "image_pull_failed"
    assert (await stack.get_node(node.id))["status"] == "online"


async def test_reports_are_idempotent_for_the_current_attempt(stack: Stack) -> None:
    node = await stack.register()
    task_id = await stack.submit_ok()
    await stack.assign(task_id, node)
    assert (await stack.start(task_id, node)).status_code == 200
    assert (await stack.start(task_id, node)).status_code == 200
    assert (await stack.get_task(task_id))["run_count"] == 1
    assert (await stack.finish(task_id, node, exit_code=0)).status_code == 200
    assert (await stack.finish(task_id, node, exit_code=0)).status_code == 200
    assert await stack.scalar("SELECT count(*) FROM execution_results") == 1

    conflicting = await stack.finish(task_id, node, exit_code=1)
    assert conflicting.status_code == 409
    error = conflicting.json()["error"]
    assert error["code"] == "INVALID_STATE_TRANSITION"
    assert error["details"] == [{"current_status": "success"}]
    late_start = await stack.start(task_id, node)
    assert late_start.status_code == 409


async def test_results_are_only_legal_from_running_except_start_failures(stack: Stack) -> None:
    node = await stack.register()
    task_id = await stack.submit_ok()
    await stack.assign(task_id, node)
    premature = await stack.finish(task_id, node, exit_code=0)
    assert premature.status_code == 409
    assert premature.json()["error"]["details"] == [{"current_status": "assigned"}]
    assert (await stack.get_task(task_id))["status"] == "assigned"
    unlisted = await stack.finish(task_id, node, reason="timeout", exit_code=None)
    assert unlisted.status_code == 409


async def test_start_start_failure_from_running_is_allowed(stack: Stack) -> None:
    node = await stack.register()
    task_id = await stack.submit_ok()
    await stack.assign(task_id, node)
    await stack.start(task_id, node)
    response = await stack.finish(
        task_id, node, reason="start_failed", exit_code=None, duration=None
    )
    assert response.json()["status"] == "failed"


async def test_a_task_that_was_never_assigned_cannot_be_reported_on(stack: Stack) -> None:
    node = await stack.register()
    task_id = await stack.submit_ok()
    for response in (await stack.start(task_id, node), await stack.finish(task_id, node)):
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "STALE_ATTEMPT"


async def test_reports_for_the_wrong_attempt_are_fenced(stack: Stack) -> None:
    node = await stack.register()
    task_id = await stack.submit_ok()
    await stack.assign(task_id, node)
    response = await stack.start(task_id, node, attempt=2)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "STALE_ATTEMPT"
    assert (await stack.get_task(task_id))["status"] == "assigned"


async def test_another_node_cannot_report_on_a_task(stack: Stack) -> None:
    owner = await stack.register("machine-0001")
    intruder = await stack.register("machine-0002")
    task_id = await stack.submit_ok()
    await stack.assign(task_id, owner)
    await stack.start(task_id, owner)
    for response in (await stack.start(task_id, intruder), await stack.finish(task_id, intruder)):
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "FORBIDDEN"
    assert (await stack.get_task(task_id))["status"] == "running"


async def test_reports_for_unknown_tasks_and_without_node_tokens(stack: Stack) -> None:
    node = await stack.register()
    assert (await stack.start(uuid4(), node)).status_code == 404
    assert (await stack.finish(uuid4(), node)).status_code == 404
    task_id = await stack.submit_ok()
    operator_started = await stack.client.post(
        f"/tasks/{task_id}/started",
        json={"attempt": 1, "container_id": "c"},
        headers=stack.operator,
    )
    assert operator_started.status_code == 401


async def test_invalid_result_payloads_are_rejected(stack: Stack) -> None:
    node = await stack.register()
    task_id = await stack.submit_ok()
    await stack.assign(task_id, node)
    await stack.start(task_id, node)
    cases = [
        {"attempt": 1, "termination_reason": "exited", "duration_seconds": 1},
        {"attempt": 1, "termination_reason": "lost", "duration_seconds": 1},
        {"attempt": 1, "termination_reason": "exited", "exit_code": 0},
        {"attempt": 0, "termination_reason": "exited", "exit_code": 0, "duration_seconds": 1},
    ]
    for body in cases:
        response = await stack.client.post(
            f"/tasks/{task_id}/result", json=body, headers=node.headers
        )
        assert response.status_code == 422, body
    assert (await stack.get_task(task_id))["status"] == "running"
