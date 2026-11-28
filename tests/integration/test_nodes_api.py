import asyncio
from uuid import UUID, uuid4

import pytest
from support import JOIN_TOKEN, OPERATOR_TOKEN, Stack, bearer, register_payload

pytestmark = pytest.mark.integration


async def test_registration_creates_an_online_node_and_returns_a_token_once(stack: Stack) -> None:
    response = await stack.client.post(
        "/nodes/register", json=register_payload(), headers=bearer(JOIN_TOKEN)
    )
    assert response.status_code == 201
    body = response.json()
    node = body["node"]
    assert node["status"] == "online"
    assert node["hostname"] == "worker-1"
    assert node["ip_address"] == "100.64.0.10"
    assert node["cpu_cores"] == 8
    assert node["ram_total_mib"] == 16384
    assert node["gpu_present"] is False
    assert node["gpu_model"] is None
    assert node["arch"] == "x86_64"
    assert node["docker_available"] is True
    assert node["latest_metrics"] is None
    assert node["allocation"] == {
        "reserved_cpu_cores": 0.0,
        "reserved_memory_mib": 0,
        "gpu_reserved": False,
        "active_tasks": 0,
    }
    assert body["node_token"].startswith("dmn_")
    assert body["config"] == {
        "heartbeat_interval_seconds": 5,
        "offline_after_seconds": 45,
        "log_batch_max_entries": 500,
        "log_batch_max_bytes": 262144,
        "log_message_max_bytes": 8192,
    }
    assert body["server_time"].endswith("Z")
    assert "node_token" not in node

    (row,) = await stack.rows("SELECT status, token_hash, machine_id FROM nodes")
    assert row.status == "online"
    assert row.token_hash != body["node_token"]
    assert len(row.token_hash) == 64
    assert row.machine_id == "machine-0001"
    assert response.headers["X-Correlation-Id"]


async def test_registering_the_same_machine_again_returns_the_same_node_with_a_new_token(
    stack: Stack,
) -> None:
    first = await stack.register(hostname="old-name")
    second_response = await stack.client.post(
        "/nodes/register",
        json=register_payload(hostname="new-name", cpu_cores=16),
        headers=bearer(JOIN_TOKEN),
    )
    assert second_response.status_code == 200
    second = second_response.json()
    assert UUID(second["node"]["id"]) == first.id
    assert second["node"]["hostname"] == "new-name"
    assert second["node"]["cpu_cores"] == 16
    assert second["node_token"] != first.token

    assert await stack.scalar("SELECT count(*) FROM nodes") == 1
    old = await stack.heartbeat(first)
    assert old.status_code == 401
    assert old.json()["error"]["code"] == "INVALID_TOKEN"
    fresh = await stack.client.post(
        "/nodes/heartbeat",
        json={
            "node_id": str(first.id),
            "session_id": str(uuid4()),
            "sequence": 0,
            "cpu_usage_percent": 1,
            "ram_usage_percent": 1,
            "disk_usage_percent": 1,
            "docker_available": True,
            "active_tasks": [],
        },
        headers=bearer(second["node_token"]),
    )
    assert fresh.status_code == 200


async def test_the_same_machine_in_the_same_scope_never_creates_a_second_row_under_concurrency(
    stack: Stack,
) -> None:
    responses = await asyncio.gather(
        *(
            stack.client.post(
                "/nodes/register", json=register_payload(), headers=bearer(JOIN_TOKEN)
            )
            for _ in range(6)
        )
    )
    assert {r.status_code for r in responses} <= {200, 201}
    assert sum(r.status_code == 201 for r in responses) == 1
    assert await stack.scalar("SELECT count(*) FROM nodes") == 1


async def test_reregistration_brings_an_offline_node_back_online(stack: Stack) -> None:
    node = await stack.register()
    await stack.run_sql("UPDATE nodes SET status = 'offline'")
    response = await stack.client.post(
        "/nodes/register", json=register_payload(), headers=bearer(JOIN_TOKEN)
    )
    assert response.status_code == 200
    assert response.json()["node"]["status"] == "online"
    assert (await stack.get_node(node.id))["status"] == "online"


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"machine_id": "short"}, "machine_id"),
        ({"ip_address": "not-an-ip"}, "ip_address"),
        ({"os_type": "beos"}, "os_type"),
        ({"cpu_cores": 0}, "cpu_cores"),
        ({"ram_total_mib": 1}, "ram_total_mib"),
        ({"gpu_present": True, "gpu_model": None}, ""),
        ({"unexpected": "field"}, "unexpected"),
    ],
)
async def test_invalid_registration_payloads_are_rejected_without_creating_a_node(
    stack: Stack, override: dict[str, object], field: str
) -> None:
    response = await stack.client.post(
        "/nodes/register", json=register_payload(**override), headers=bearer(JOIN_TOKEN)
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert error["correlation_id"]
    if field:
        assert field in {d["field"] for d in error["details"]}
    assert await stack.scalar("SELECT count(*) FROM nodes") == 0


async def test_malformed_registration_body_is_a_400(stack: Stack) -> None:
    response = await stack.client.post(
        "/nodes/register",
        content=b"{broken",
        headers={**bearer(JOIN_TOKEN), "Content-Type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "MALFORMED_REQUEST"


async def test_registration_requires_the_join_token(stack: Stack) -> None:
    missing = await stack.client.post("/nodes/register", json=register_payload())
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"
    assert missing.headers["WWW-Authenticate"] == "Bearer"
    for token in ("dmj_" + "x" * 40, OPERATOR_TOKEN, "garbage"):
        wrong = await stack.client.post(
            "/nodes/register", json=register_payload(), headers=bearer(token)
        )
        assert wrong.status_code == 401
        assert wrong.json()["error"]["code"] == "INVALID_TOKEN"
    assert await stack.scalar("SELECT count(*) FROM nodes") == 0


async def test_operator_endpoints_reject_node_and_join_tokens(stack: Stack) -> None:
    node = await stack.register()
    for path in ("/nodes", f"/nodes/{node.id}", "/tasks"):
        for token in (node.token, JOIN_TOKEN):
            response = await stack.client.get(path, headers=bearer(token))
            assert response.status_code == 401, path
    created = await stack.client.post(
        "/tasks", json={"name": "x", "image": "alpine"}, headers=node.headers
    )
    assert created.status_code == 401
    anonymous = await stack.client.get("/nodes")
    assert anonymous.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"


async def test_node_detail_and_unknown_nodes(stack: Stack) -> None:
    node = await stack.register()
    detail = await stack.get_node(node.id)
    assert detail["id"] == str(node.id)
    assert detail["metrics_history"] == []
    assert detail["active_task_ids"] == []
    assert detail["status_changed_at"].endswith("Z")

    missing = await stack.client.get(f"/nodes/{uuid4()}", headers=stack.operator)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NODE_NOT_FOUND"
    assert (await stack.client.get("/nodes/not-a-uuid", headers=stack.operator)).status_code == 422
    for minutes in (-1, 1441):
        bad = await stack.client.get(
            f"/nodes/{node.id}", headers=stack.operator, params={"history_minutes": minutes}
        )
        assert bad.status_code == 422


async def test_node_listing_filters(stack: Stack) -> None:
    await stack.register("machine-0001", os_type="linux", hostname="a")
    await stack.register("machine-0002", os_type="windows", hostname="b")
    await stack.register(
        "machine-0003", os_type="macos", hostname="c", gpu_present=True, gpu_model="Apple M2"
    )
    offline = await stack.register("machine-0004", os_type="linux", hostname="d")
    await stack.run_sql("UPDATE nodes SET status = 'offline' WHERE id = :i", i=str(offline.id))

    async def hostnames(**params: object) -> set[str]:
        response = await stack.client.get("/nodes", headers=stack.operator, params=params)
        assert response.status_code == 200, response.text
        return {item["hostname"] for item in response.json()["items"]}

    assert await hostnames() == {"a", "b", "c", "d"}
    assert await hostnames(os_type="linux") == {"a", "d"}
    assert await hostnames(gpu_present="true") == {"c"}
    assert await hostnames(status="offline") == {"d"}
    assert await hostnames(status=["online", "busy"]) == {"a", "b", "c"}
    assert (
        await stack.client.get("/nodes", headers=stack.operator, params={"status": "asleep"})
    ).status_code == 422
    assert (
        await stack.client.get("/nodes", headers=stack.operator, params={"os_type": "beos"})
    ).status_code == 422


async def test_node_listing_is_paginated_newest_first_without_repeats(stack: Stack) -> None:
    for index in range(5):
        await stack.register(f"machine-{index:04d}", hostname=f"h{index}")
        stack.clock.advance(1)
    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        params: dict[str, object] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        response = await stack.client.get("/nodes", headers=stack.operator, params=params)
        assert response.status_code == 200
        body = response.json()
        seen += [item["hostname"] for item in body["items"]]
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert pages == 3
    assert seen == ["h4", "h3", "h2", "h1", "h0"]


async def test_listing_parameter_validation(stack: Stack) -> None:
    for params in ({"limit": 0}, {"limit": 201}, {"cursor": "garbage"}):
        response = await stack.client.get("/nodes", headers=stack.operator, params=params)
        assert response.status_code == 422, params
    bad_cursor = await stack.client.get("/nodes", headers=stack.operator, params={"cursor": "x"})
    assert bad_cursor.json()["error"]["details"][0]["field"] == "cursor"
