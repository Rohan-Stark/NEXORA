import asyncio
from uuid import UUID, uuid4

import pytest
from support import JOIN_TOKEN, OPERATOR_TOKEN, Stack, bearer, register_payload

from nexora_coordinator.core.security import INVITE_TOKEN_PREFIX

pytestmark = pytest.mark.integration


async def test_invite_accept_registers_node_once_and_rejects_replay(stack: Stack) -> None:
    created = await stack.client.post(
        "/invites",
        headers=stack.operator,
        json={"target_name": "friend-laptop", "message": "Welcome", "ttl_minutes": 10},
    )
    assert created.status_code == 201, created.text
    invite = created.json()
    code = invite["code"]
    assert invite["status"] == "pending"
    assert invite["token_consumed"] is False
    assert "claim_token_hash" not in invite

    # Waiting device sees pending invite via presence & pending poll
    presence = await stack.client.post(
        "/invites/presence",
        json={"device_id": "friend-dev-1", "hostname": "friend-laptop", "source": "listener"},
    )
    assert presence.status_code == 200
    assert [row["code"] for row in presence.json()["invites"]] == [code]

    pending = await stack.client.get("/invites/pending", params={"code": code.lower()})
    assert pending.status_code == 200
    assert [row["code"] for row in pending.json()["items"]] == [code]

    # Accepting yields a single-use dmi_ ticket (never the master dmj_ token)
    responded = await stack.client.post(
        f"/invites/{code}/respond",
        json={"action": "accept", "hostname": "friend-laptop"},
    )
    assert responded.status_code == 200, responded.text
    ticket = responded.json()["registration_token"]
    assert ticket.startswith(INVITE_TOKEN_PREFIX)
    assert ticket != JOIN_TOKEN
    assert responded.json()["invite"]["status"] == "accepted"

    # Ticket cannot access operator or node endpoints
    assert (await stack.client.get("/nodes", headers=bearer(ticket))).status_code == 401
    assert (await stack.client.get("/invites", headers=bearer(ticket))).status_code == 401
    assert (
        await stack.client.post("/nodes/heartbeat", json={}, headers=bearer(ticket))
    ).status_code == 401

    # First registration with ticket succeeds and consumes it
    registered = await stack.client.post(
        "/nodes/register",
        headers=bearer(ticket),
        json=register_payload("machine-invite-1", hostname="friend-laptop"),
    )
    assert registered.status_code == 201, registered.text
    node_id = UUID(registered.json()["node"]["id"])
    node_token = registered.json()["node_token"]

    # Replay with the same dmi_ ticket is rejected and does NOT rotate the node token
    replay = await stack.client.post(
        "/nodes/register",
        headers=bearer(ticket),
        json=register_payload("machine-invite-1", hostname="hijack-attempt"),
    )
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "INVALID_TOKEN"
    assert await stack.scalar("SELECT count(*) FROM nodes") == 1
    assert (await stack.get_node(node_id))["hostname"] == "friend-laptop"

    # Node token still works after rejected replay
    hb = await stack.client.post(
        "/nodes/heartbeat",
        headers=bearer(node_token),
        json={
            "node_id": str(node_id),
            "session_id": str(uuid4()),
            "sequence": 0,
            "cpu_usage_percent": 5.0,
            "ram_usage_percent": 10.0,
            "disk_usage_percent": 20.0,
            "docker_available": True,
            "active_tasks": [],
        },
    )
    assert hb.status_code == 200

    # DB row reflects consumed ticket + linked node
    (row,) = await stack.rows(
        "SELECT status, token_consumed, accepted_node_id FROM connect_invites WHERE id = :id",
        id=invite["id"],
    )
    assert row.status == "accepted"
    assert row.token_consumed is True
    assert row.accepted_node_id == node_id


async def test_concurrent_registration_with_single_use_invite_ticket_is_atomic(
    stack: Stack,
) -> None:
    invite = (
        await stack.client.post("/invites", headers=stack.operator, json={"ttl_minutes": 10})
    ).json()
    responded = (
        await stack.client.post(
            f"/invites/{invite['code']}/respond",
            json={"action": "accept", "hostname": "race-node"},
        )
    ).json()
    ticket = responded["registration_token"]

    responses = await asyncio.gather(
        *(
            stack.client.post(
                "/nodes/register",
                headers=bearer(ticket),
                json=register_payload(f"machine-race-{i:02d}", hostname=f"race-{i}"),
            )
            for i in range(5)
        )
    )
    statuses = [r.status_code for r in responses]
    assert statuses.count(201) == 1
    assert statuses.count(401) == 4
    # Crucially, losing concurrent requests must NOT have committed extra nodes
    assert await stack.scalar("SELECT count(*) FROM nodes") == 1


async def test_invite_decline_revoke_expiry_and_auth_isolation(stack: Stack) -> None:
    # Auth isolation on operator-only invite endpoints
    for path in ("/invites", "/invites/devices"):
        assert (await stack.client.get(path)).status_code == 401
        assert (await stack.client.get(path, headers=bearer(JOIN_TOKEN))).status_code == 401
    assert (
        await stack.client.post("/invites", headers=bearer(JOIN_TOKEN), json={})
    ).status_code == 401

    # Decline flow
    to_decline = (
        await stack.client.post("/invites", headers=stack.operator, json={})
    ).json()
    declined = await stack.client.post(
        f"/invites/{to_decline['code']}/respond",
        json={"action": "decline", "hostname": "decliner"},
    )
    assert declined.status_code == 200
    assert declined.json()["invite"]["status"] == "declined"
    assert declined.json()["registration_token"] is None
    assert (
        await stack.client.delete(f"/invites/{to_decline['id']}", headers=stack.operator)
    ).status_code == 409

    # Revoke flow
    to_revoke = (
        await stack.client.post("/invites", headers=stack.operator, json={})
    ).json()
    revoked = await stack.client.delete(f"/invites/{to_revoke['id']}", headers=stack.operator)
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"
    assert (
        await stack.client.post(
            f"/invites/{to_revoke['code']}/respond", json={"action": "accept"}
        )
    ).status_code == 409

    # Expiry flow
    expiring = (
        await stack.client.post("/invites", headers=stack.operator, json={"ttl_minutes": 1})
    ).json()
    stack.clock.advance(61)
    expired = await stack.client.post(
        f"/invites/{expiring['code']}/respond", json={"action": "accept"}
    )
    assert expired.status_code == 409
    assert expired.json()["error"]["code"] == "INVITE_EXPIRED"

    # Filtered list + unknown invite
    listed = await stack.client.get(
        "/invites", headers=stack.operator, params={"status": "expired"}
    )
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [expiring["id"]]

    missing = await stack.client.delete(f"/invites/{uuid4()}", headers=stack.operator)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "INVITE_NOT_FOUND"
    assert (
        await stack.client.get("/invites", headers=bearer(OPERATOR_TOKEN))
    ).status_code == 200
