from uuid import uuid4

import pytest
from support import Stack, bearer

pytestmark = pytest.mark.integration


async def heartbeat_rows(stack: Stack) -> int:
    return int(await stack.scalar("SELECT count(*) FROM heartbeats"))


async def test_heartbeat_updates_liveness_metrics_and_returns_the_node_state(stack: Stack) -> None:
    node = await stack.register()
    stack.clock.advance(7)
    response = await stack.heartbeat(node, cpu_usage_percent=33.25, ram_usage_percent=61.5)
    assert response.status_code == 200
    body = response.json()
    assert body["node_status"] == "online"
    assert body["assignments"] == []
    assert body["stop_tasks"] == []
    assert body["heartbeat_interval_seconds"] == 5
    assert body["server_time"].endswith("Z")

    detail = await stack.get_node(node.id)
    assert detail["latest_metrics"]["cpu_usage_percent"] == 33.25
    assert detail["latest_metrics"]["ram_usage_percent"] == 61.5
    assert detail["latest_metrics"]["gpu_usage_percent"] is None
    assert detail["latest_metrics"]["disk_usage_percent"] == 55.5
    assert detail["last_seen_at"].startswith(stack.clock.now().strftime("%Y-%m-%dT%H:%M:%S"))
    assert await heartbeat_rows(stack) == 1


async def test_samples_are_persisted_at_most_once_per_interval(stack: Stack) -> None:
    node = await stack.register()
    for sequence in range(6):
        assert (await stack.heartbeat(node, sequence=sequence)).status_code == 200
        stack.clock.advance(5)
    assert await heartbeat_rows(stack) == 1  # 25 seconds of heartbeats, one sample
    stack.clock.advance(10)
    await stack.heartbeat(node, sequence=6, cpu_usage_percent=77)
    assert await heartbeat_rows(stack) == 2
    # The live view always shows the newest sample, even between persisted ones.
    assert (await stack.get_node(node.id))["latest_metrics"]["cpu_usage_percent"] == 77


async def test_a_docker_state_change_is_persisted_immediately(stack: Stack) -> None:
    node = await stack.register()
    await stack.heartbeat(node, sequence=0)
    await stack.heartbeat(node, sequence=1, docker_available=False)
    assert await heartbeat_rows(stack) == 2
    assert (await stack.get_node(node.id))["docker_available"] is False
    await stack.heartbeat(node, sequence=2, docker_available=True)
    assert (await stack.get_node(node.id))["docker_available"] is True


async def test_duplicate_and_old_sequences_do_not_change_state(stack: Stack) -> None:
    node = await stack.register()
    await stack.heartbeat(node, sequence=5, cpu_usage_percent=10)
    for sequence in (5, 3):
        response = await stack.heartbeat(node, sequence=sequence, cpu_usage_percent=99)
        assert response.status_code == 200
    assert (await stack.get_node(node.id))["latest_metrics"]["cpu_usage_percent"] == 10
    assert await heartbeat_rows(stack) == 1
    await stack.heartbeat(node, sequence=6, cpu_usage_percent=20)
    assert (await stack.get_node(node.id))["latest_metrics"]["cpu_usage_percent"] == 20


async def test_a_new_session_may_restart_the_sequence(stack: Stack) -> None:
    node = await stack.register()
    await stack.heartbeat(node, sequence=120, cpu_usage_percent=10)
    await stack.heartbeat(node, sequence=0, session_id=uuid4(), cpu_usage_percent=45)
    assert (await stack.get_node(node.id))["latest_metrics"]["cpu_usage_percent"] == 45


async def test_heartbeat_for_another_node_is_forbidden(stack: Stack) -> None:
    first = await stack.register("machine-0001")
    second = await stack.register("machine-0002")
    response = await stack.client.post(
        "/nodes/heartbeat",
        json={
            "node_id": str(second.id),
            "session_id": str(uuid4()),
            "sequence": 0,
            "cpu_usage_percent": 1,
            "ram_usage_percent": 1,
            "disk_usage_percent": 1,
            "docker_available": True,
            "active_tasks": [],
        },
        headers=first.headers,
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"
    assert await heartbeat_rows(stack) == 0


async def test_heartbeat_from_an_unknown_node_is_rejected(stack: Stack) -> None:
    payload = {
        "node_id": str(uuid4()),
        "session_id": str(uuid4()),
        "sequence": 0,
        "cpu_usage_percent": 1,
        "ram_usage_percent": 1,
        "disk_usage_percent": 1,
        "docker_available": True,
        "active_tasks": [],
    }
    unknown = await stack.client.post(
        "/nodes/heartbeat", json=payload, headers=bearer("dmn_" + "z" * 43)
    )
    assert unknown.status_code == 401
    assert unknown.json()["error"]["code"] == "INVALID_TOKEN"
    anonymous = await stack.client.post("/nodes/heartbeat", json=payload)
    assert anonymous.status_code == 401
    assert anonymous.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"


@pytest.mark.parametrize(
    "override",
    [
        {"cpu_usage_percent": 101},
        {"ram_usage_percent": -0.5},
        {"disk_usage_percent": "full"},
        {"sequence": -1},
        {"docker_available": "yes"},
    ],
)
async def test_invalid_heartbeats_are_rejected(stack: Stack, override: dict[str, object]) -> None:
    node = await stack.register()
    response = await stack.heartbeat(node, **override)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert await heartbeat_rows(stack) == 0


async def test_gpu_usage_is_only_accepted_from_nodes_with_a_gpu(stack: Stack) -> None:
    plain = await stack.register("machine-0001")
    rejected = await stack.heartbeat(plain, gpu_usage_percent=10)
    assert rejected.status_code == 422
    assert rejected.json()["error"]["details"][0]["field"] == "gpu_usage_percent"

    gpu = await stack.register("machine-0002", gpu_present=True, gpu_model="RTX 4090")
    assert (await stack.heartbeat(gpu, gpu_usage_percent=42.5)).status_code == 200
    assert (await stack.get_node(gpu.id))["latest_metrics"]["gpu_usage_percent"] == 42.5


async def test_metric_history_is_returned_oldest_first(stack: Stack) -> None:
    node = await stack.register()
    for index, cpu in enumerate((10, 20, 30)):
        await stack.heartbeat(node, sequence=index, cpu_usage_percent=cpu)
        stack.clock.advance(31)
    detail = await stack.get_node(node.id, history_minutes=60)
    assert [sample["cpu_usage_percent"] for sample in detail["metrics_history"]] == [10, 20, 30]
    narrow = await stack.get_node(node.id, history_minutes=1)
    assert [s["cpu_usage_percent"] for s in narrow["metrics_history"]] == [30]


async def test_a_heartbeat_revives_an_offline_node(stack: Stack) -> None:
    node = await stack.register()
    await stack.run_sql("UPDATE nodes SET status = 'offline'")
    response = await stack.heartbeat(node)
    assert response.json()["node_status"] == "online"
    assert (await stack.get_node(node.id))["status"] == "online"
    assert await heartbeat_rows(stack) == 1


async def test_a_revived_node_with_active_tasks_comes_back_busy(stack: Stack) -> None:
    node = await stack.register()
    task_id = await stack.submit_ok()
    await stack.assign(task_id, node)
    await stack.start(task_id, node)
    await stack.run_sql("UPDATE nodes SET status = 'offline'")
    response = await stack.heartbeat(node, active_tasks=[{"task_id": str(task_id), "attempt": 1}])
    assert response.json()["node_status"] == "busy"


async def test_assignments_are_delivered_on_heartbeat_responses_until_started(stack: Stack) -> None:
    node = await stack.register()
    task_id = await stack.submit_ok(
        required_resources={"cpu_cores": 2.5, "memory_mib": 1024, "os_type": "linux"},
        environment={"MODE": "fast"},
    )
    await stack.assign(task_id, node)

    first = (await stack.heartbeat(node, sequence=0)).json()
    assert first["node_status"] == "busy"
    (assignment,) = first["assignments"]
    assert assignment["task_id"] == str(task_id)
    assert assignment["attempt"] == 1
    assert assignment["image"] == "python:3.12-alpine"
    assert assignment["command"] == ["python", "-c", "print('hello')"]
    assert assignment["environment"] == {"MODE": "fast"}
    assert assignment["timeout_seconds"] == 60
    assert assignment["required_resources"] == {
        "cpu_cores": 2.5,
        "memory_mib": 1024,
        "gpu": False,
        "gpu_model": None,
        "os_type": "linux",
    }
    # Not yet acknowledged, so it is repeated (the agent deduplicates on task id and attempt).
    again = (await stack.heartbeat(node, sequence=1)).json()
    assert [a["task_id"] for a in again["assignments"]] == [str(task_id)]

    assert (await stack.start(task_id, node)).status_code == 200
    after = (
        await stack.heartbeat(
            node, sequence=2, active_tasks=[{"task_id": str(task_id), "attempt": 1}]
        )
    ).json()
    assert after["assignments"] == []
    assert after["stop_tasks"] == []
    assert after["node_status"] == "busy"


async def test_stop_orders_for_unknown_finished_and_stale_tasks(stack: Stack) -> None:
    node = await stack.register()
    other = await stack.register("machine-0002")

    finished = await stack.submit_ok()
    await stack.assign(finished, node)
    await stack.start(finished, node)
    await stack.finish(finished, node)

    reassigned = await stack.submit_ok()
    await stack.assign(reassigned, other)

    running = await stack.submit_ok()
    await stack.assign(running, node)
    await stack.start(running, node)

    unknown = uuid4()
    response = await stack.heartbeat(
        node,
        active_tasks=[
            {"task_id": str(unknown), "attempt": 1},
            {"task_id": str(finished), "attempt": 1},
            {"task_id": str(reassigned), "attempt": 1},
            {"task_id": str(running), "attempt": 1},
            {"task_id": str(uuid4()), "attempt": 2},
        ],
    )
    reasons = {(o["task_id"], o["reason"]) for o in response.json()["stop_tasks"]}
    assert (str(unknown), "unknown_task") in reasons
    assert (str(finished), "finished") in reasons
    assert (str(reassigned), "stale_attempt") in reasons
    assert all(task_id != str(running) for task_id, _ in reasons)


async def test_a_running_task_reported_with_the_wrong_attempt_is_stopped(stack: Stack) -> None:
    node = await stack.register()
    task_id = await stack.submit_ok()
    await stack.assign(task_id, node)
    await stack.start(task_id, node)
    response = await stack.heartbeat(node, active_tasks=[{"task_id": str(task_id), "attempt": 2}])
    assert response.json()["stop_tasks"] == [
        {"task_id": str(task_id), "attempt": 2, "reason": "stale_attempt"}
    ]


async def test_degraded_mode_without_redis_still_accepts_heartbeats(stack_factory) -> None:  # type: ignore[no-untyped-def]
    healthy: Stack = await stack_factory()
    node = await healthy.register()

    degraded: Stack = await stack_factory(reset=False, redis_url="redis://127.0.0.1:1/0")
    first = await degraded.heartbeat(node, sequence=0, cpu_usage_percent=11)
    assert first.status_code == 200
    degraded.clock.advance(10)
    second = await degraded.heartbeat(node, sequence=1, cpu_usage_percent=22)
    assert second.status_code == 200
    # Without Redis, last_seen is written on every heartbeat and sample rows stay on the 30 s schedule.
    assert await heartbeat_rows(degraded) == 1
    detail = await degraded.get_node(node.id)
    assert detail["last_seen_at"].startswith(degraded.clock.now().strftime("%Y-%m-%dT%H:%M:%S"))
    assert detail["latest_metrics"]["cpu_usage_percent"] == 11  # newest persisted sample
    degraded.clock.advance(31)
    await degraded.heartbeat(node, sequence=2, cpu_usage_percent=33)
    assert await heartbeat_rows(degraded) == 2
