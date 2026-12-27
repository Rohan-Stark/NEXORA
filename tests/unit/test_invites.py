import json
import socket
import uuid
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError
from scheduler_support import POLICY, request, snapshot
from sqlalchemy.exc import IntegrityError
from support import JOIN_TOKEN, OPERATOR_TOKEN, ManualClock, bearer, make_settings, register_payload

from nexora_coordinator.core.discovery import INVITE_MAGIC, broadcast_invite
from nexora_coordinator.core.exceptions import (
    InvalidStateTransition,
    InvalidToken,
    InviteExpired,
    InviteNotFound,
)
from nexora_coordinator.core.security import (
    INVITE_TOKEN_PREFIX,
    generate_invite_code,
    generate_invite_token,
    hash_token,
)
from nexora_coordinator.dependencies.auth import require_join_token, require_node, require_operator
from nexora_coordinator.domain.enums import InviteStatus, OsType
from nexora_coordinator.domain.models import ConnectInvite
from nexora_coordinator.main import build_container, create_app
from nexora_coordinator.schemas.invites import DevicePresenceRequest, InviteCreateRequest
from nexora_coordinator.services.invite_service import (
    PRESENCE_TTL_SECONDS,
    InviteService,
    _matches_invite,
    primary_local_ip,
)
from nexora_coordinator.services.scheduler.placement_engine import DefaultPlacementEngine

pytestmark = pytest.mark.unit


def _invite(
    *,
    code: str = "NXR-AB23",
    scope: str = "default",
    target_name: str | None = None,
    target_ip: str | None = None,
    status: InviteStatus = InviteStatus.PENDING,
    expires_at: datetime | None = None,
    claim_token_hash: str | None = None,
    token_consumed: bool = False,
) -> ConnectInvite:
    now = ManualClock().now()
    return ConnectInvite(
        id=uuid.uuid4(),
        owner_scope=scope,
        code=code,
        claim_token_hash=claim_token_hash,
        target_name=target_name,
        target_ip=target_ip,
        message="Join us",
        status=status,
        token_consumed=token_consumed,
        created_at=now,
        expires_at=expires_at or (now + timedelta(minutes=15)),
        updated_at=now,
    )


class _FakeInviteRepo:
    def __init__(self, *, fail_add_times: int = 0) -> None:
        self.rows: dict[uuid.UUID, ConnectInvite] = {}
        self.fail_add_times = fail_add_times
        self.expired_calls = 0

    async def add(self, invite: ConnectInvite) -> None:
        if self.fail_add_times > 0:
            self.fail_add_times -= 1
            raise IntegrityError("INSERT", {}, Exception("duplicate code"))
        self.rows[invite.id] = invite

    async def get(self, invite_id: uuid.UUID, *, for_update: bool = False) -> ConnectInvite | None:
        return self.rows.get(invite_id)

    async def get_by_code(self, code: str, *, for_update: bool = False) -> ConnectInvite | None:
        for row in self.rows.values():
            if row.code.upper() == code.upper():
                return row
        return None

    async def get_by_claim_hash(
        self, claim_hash: str, *, for_update: bool = False
    ) -> ConnectInvite | None:
        for row in self.rows.values():
            if row.claim_token_hash == claim_hash:
                return row
        return None

    async def expire_overdue(self, now: datetime) -> int:
        self.expired_calls += 1
        count = 0
        for row in self.rows.values():
            if row.status is InviteStatus.PENDING and row.expires_at <= now:
                row.status = InviteStatus.EXPIRED
                row.updated_at = now
                count += 1
        return count

    async def list_for_scope(
        self, *, scope: str, status: InviteStatus | None = None, limit: int = 50
    ) -> list[ConnectInvite]:
        items = [r for r in self.rows.values() if r.owner_scope == scope]
        if status is not None:
            items = [r for r in items if r.status is status]
        items.sort(key=lambda r: r.created_at, reverse=True)
        return items[:limit]

    async def list_pending(self, now: datetime, *, limit: int = 50) -> list[ConnectInvite]:
        items = [
            r
            for r in self.rows.values()
            if r.status is InviteStatus.PENDING and r.expires_at > now
        ]
        items.sort(key=lambda r: r.created_at, reverse=True)
        return items[:limit]

    async def consume_claim(
        self, invite_id: uuid.UUID, node_id: uuid.UUID, now: datetime
    ) -> bool:
        row = self.rows.get(invite_id)
        if (
            row is None
            or row.status is not InviteStatus.ACCEPTED
            or row.token_consumed
            or row.expires_at <= now
        ):
            return False
        row.token_consumed = True
        row.accepted_node_id = node_id
        row.updated_at = now
        return True


class _FakeUoW:
    def __init__(self, invites: _FakeInviteRepo) -> None:
        self.invites = invites
        self.events: list[Any] = []
        self.committed = False

    async def __aenter__(self) -> "_FakeUoW":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    def add_event(self, event: Any) -> None:
        self.events.append(event)

    async def commit(self) -> None:
        self.committed = True


class _FakeUoWFactory:
    def __init__(self, repo: _FakeInviteRepo) -> None:
        self.repo = repo
        self.uows: list[_FakeUoW] = []

    def __call__(self) -> _FakeUoW:
        uow = _FakeUoW(self.repo)
        self.uows.append(uow)
        return uow


def _make_service(
    repo: _FakeInviteRepo | None = None,
    clock: ManualClock | None = None,
    **overrides: Any,
) -> tuple[InviteService, _FakeInviteRepo, _FakeUoWFactory, ManualClock]:
    repo = repo or _FakeInviteRepo()
    clock = clock or ManualClock()
    settings = make_settings(
        "postgresql+asyncpg://offline.invalid/nexora",
        "redis://offline.invalid",
        "test:",
        discovery_enabled=overrides.pop("discovery_enabled", False),
        **overrides,
    )
    factory = _FakeUoWFactory(repo)
    return InviteService(factory, settings, clock), repo, factory, clock  # type: ignore[arg-type]


def test_invite_code_and_ticket_format() -> None:
    code = generate_invite_code()
    assert code.startswith("NXR-")
    assert len(code) == 8
    token = generate_invite_token()
    assert token.startswith(INVITE_TOKEN_PREFIX)
    assert len(token) > 32


def test_invite_create_request_validation() -> None:
    req = InviteCreateRequest(target_name="  Alice  ", target_ip=" 192.168.1.5 ", message="  hi  ")
    assert req.target_name == "Alice"
    assert req.target_ip == "192.168.1.5"
    assert req.message == "hi"

    blank = InviteCreateRequest(target_name="   ", target_ip="   ", message="   ")
    assert blank.target_name is None
    assert blank.target_ip is None
    assert blank.message is None

    ipv6 = InviteCreateRequest(target_ip="2001:db8::1")
    assert ipv6.target_ip == "2001:db8::1"

    with pytest.raises(ValidationError):
        InviteCreateRequest(target_ip="not-an-ip")
    with pytest.raises(ValidationError):
        InviteCreateRequest(ttl_minutes=0)
    with pytest.raises(ValidationError):
        InviteCreateRequest(ttl_minutes=1441)


def test_invite_matching_supports_broadcast_ip_name_and_code() -> None:
    open_invite = _invite()
    assert _matches_invite(open_invite, ip="192.168.1.99", hostname="any-laptop")

    ip_invite = _invite(target_ip="192.168.1.42")
    assert _matches_invite(ip_invite, ip="192.168.1.42")
    assert not _matches_invite(ip_invite, ip="192.168.1.99")

    name_invite = _invite(target_name="Rahul-Laptop")
    assert _matches_invite(name_invite, display_name="rahul-laptop")
    assert _matches_invite(name_invite, hostname="Rahul")
    assert not _matches_invite(name_invite, hostname="Other-PC")

    assert _matches_invite(name_invite, code="nxr-ab23")
    assert not _matches_invite(name_invite, code="NXR-9999")


def test_presence_records_waiting_devices_and_prunes_stale_entries() -> None:
    service, _, _, clock = _make_service()
    req = DevicePresenceRequest(
        device_id="friend-1",
        hostname="friend-mbp",
        display_name="Friend MacBook",
        source="listener",
        os_type=OsType.MACOS,
        cpu_cores=10,
        ram_total_mib=16384,
        docker_available=True,
    )
    recorded = service.record_presence(req, "192.168.1.50")
    assert recorded.ip_address == "192.168.1.50"
    assert len(service.list_devices()) == 1
    assert service.list_devices()[0].display_name == "Friend MacBook"

    clock.advance(PRESENCE_TTL_SECONDS + 1)
    assert service.list_devices() == []


def test_coordinator_url_and_primary_local_ip() -> None:
    service, _, _, _ = _make_service(http_port=8123)
    assert service.server_hostname
    assert service.coordinator_url("10.0.0.5") == "http://10.0.0.5:8123"
    assert service.coordinator_url("2001:db8::1") == "http://[2001:db8::1]:8123"
    assert service.coordinator_url().endswith(":8123")
    assert primary_local_ip()


async def test_invite_service_create_retries_collisions_and_broadcasts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "nexora_coordinator.services.invite_service.broadcast_invite",
        lambda **kwargs: sent.append(kwargs),
    )
    repo = _FakeInviteRepo(fail_add_times=2)
    service, _, factory, _ = _make_service(repo, discovery_enabled=True)
    created = await service.create(
        InviteCreateRequest(target_name="Laptop", target_ip="192.168.1.20", ttl_minutes=10),
        "default",
    )
    assert created.status is InviteStatus.PENDING
    assert created.code.startswith("NXR-")
    assert len(sent) == 1
    assert sent[0]["code"] == created.code
    assert sent[0]["target_ip"] == "192.168.1.20"
    assert factory.uows[-1].committed

    exhausted_repo = _FakeInviteRepo(fail_add_times=10)
    exhausted_service, _, _, _ = _make_service(exhausted_repo, discovery_enabled=False)
    with pytest.raises(RuntimeError, match="unique invite code"):
        await exhausted_service.create(InviteCreateRequest(), "default")


async def test_invite_service_list_revoke_respond_and_ticket_lifecycle() -> None:
    service, repo, _, clock = _make_service()
    created = await service.create(
        InviteCreateRequest(target_name="Friend-PC", message="Welcome", ttl_minutes=5),
        "default",
        notify_lan=False,
    )
    other = await service.create(InviteCreateRequest(), "other", notify_lan=False)

    listed = await service.list_invites("default")
    assert [row.id for row in listed] == [created.id]
    assert repo.expired_calls == 1

    pending = await service.list_pending(hostname="friend-pc")
    assert [row.id for row in pending] == [created.id, other.id]

    accepted = await service.respond(
        created.code.lower(),
        action="accept",
        caller_ip="192.168.1.88",
        hostname="friend-pc",
    )
    assert accepted.invite.status is InviteStatus.ACCEPTED
    assert accepted.registration_token is not None
    assert accepted.registration_token.startswith(INVITE_TOKEN_PREFIX)
    assert accepted.invite.claim_token_hash == hash_token(accepted.registration_token)

    # Re-responding or revoking a non-pending invite fails with InvalidStateTransition
    with pytest.raises(InvalidStateTransition):
        await service.respond(created.code, action="decline", caller_ip=None, hostname=None)
    with pytest.raises(InvalidStateTransition):
        await service.revoke(created.id, "default")

    # Wrong scope / unknown ID / unknown code
    with pytest.raises(InviteNotFound):
        await service.revoke(other.id, "default")
    with pytest.raises(InviteNotFound):
        await service.revoke(uuid.uuid4(), "default")
    with pytest.raises(InviteNotFound):
        await service.respond("NXR-ZZZZ", action="accept", caller_ip=None, hostname=None)

    # Single-use claim verification & consumption
    verified = await service.verify_claim_token(accepted.registration_token)
    assert verified is not None and verified.id == created.id
    assert await service.verify_claim_token(INVITE_TOKEN_PREFIX + "missing") is None
    node_id = uuid.uuid4()
    assert await service.consume_claim_token(created.id, node_id) is True
    assert await service.consume_claim_token(created.id, node_id) is False
    assert await service.verify_claim_token(accepted.registration_token) is None

    # Declined invite issues no token
    declined_src = await service.create(InviteCreateRequest(), "default", notify_lan=False)
    declined = await service.respond(
        declined_src.code, action="decline", caller_ip="192.168.1.90", hostname="no-thanks"
    )
    assert declined.invite.status is InviteStatus.DECLINED
    assert declined.registration_token is None

    # Revoke pending invite
    revoked_src = await service.create(InviteCreateRequest(), "default", notify_lan=False)
    revoked = await service.revoke(revoked_src.id, "default")
    assert revoked.status is InviteStatus.REVOKED

    # Expired invite transitions to EXPIRED and raises InviteExpired
    expiring = await service.create(
        InviteCreateRequest(ttl_minutes=1), "default", notify_lan=False
    )
    clock.advance(61)
    with pytest.raises(InviteExpired):
        await service.respond(expiring.code, action="accept", caller_ip=None, hostname=None)
    assert expiring.status is InviteStatus.EXPIRED


def test_broadcast_invite_sends_udp_payloads_and_deduplicates() -> None:
    listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    listener.bind(("127.0.0.1", 0))
    listener.settimeout(1.0)
    port = int(listener.getsockname()[1])
    try:
        broadcast_invite(
            code="NXR-TEST",
            http_port=8000,
            target_name="Friend",
            target_ip="127.0.0.1",
            message="Join cluster",
            expires_at="2026-12-27T09:00:00Z",
            port=port,
        )
        raw, _ = listener.recvfrom(4096)
        assert raw.startswith(INVITE_MAGIC + b"\n")
        payload = json.loads(raw.split(b"\n", 1)[1].decode("utf-8"))
        assert payload["type"] == "connect_invite"
        assert payload["code"] == "NXR-TEST"
        assert payload["target_name"] == "Friend"
        assert payload["target_ip"] == "127.0.0.1"
        assert payload["message"] == "Join cluster"
        assert payload["coordinator_url"].endswith(":8000")
    finally:
        listener.close()


def test_broadcast_invite_handles_socket_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    class _BrokenSocket:
        def setsockopt(self, *args: Any) -> None:
            raise OSError("no broadcast")

        def close(self) -> None:
            return None

    monkeypatch.setattr(socket, "socket", lambda *args, **kwargs: _BrokenSocket())
    # Must be best-effort and never raise
    broadcast_invite(
        code="NXR-ERR1",
        http_port=8000,
        target_name=None,
        target_ip="2001:db8::1",
        message=None,
        expires_at="2026-12-27T09:00:00Z",
    )


async def test_auth_dependencies_isolate_join_invite_operator_and_node_tokens() -> None:
    settings = make_settings(
        "postgresql+asyncpg://offline.invalid/nexora", "redis://offline.invalid", "test:"
    )
    clock = ManualClock()
    service, _, _, _ = _make_service(clock=clock)
    created = await service.create(InviteCreateRequest(), "tenant-a", notify_lan=False)
    accepted = await service.respond(
        created.code, action="accept", caller_ip="10.0.0.2", hostname="peer"
    )
    assert accepted.registration_token is not None
    invite_token = accepted.registration_token

    container = build_container(settings, clock)
    object.__setattr__(container, "invites", service)
    try:
        join_cred = HTTPAuthorizationCredentials(scheme="Bearer", credentials=JOIN_TOKEN)
        op_cred = HTTPAuthorizationCredentials(scheme="Bearer", credentials=OPERATOR_TOKEN)
        inv_cred = HTTPAuthorizationCredentials(scheme="Bearer", credentials=invite_token)

        principal = await require_join_token(join_cred, container)
        assert principal.scope == "default" and principal.invite_id is None

        inv_principal = await require_join_token(inv_cred, container)
        assert inv_principal.scope == "tenant-a" and inv_principal.invite_id == created.id

        # Consuming ticket causes immediate rejection
        await service.consume_claim_token(created.id, uuid.uuid4())
        with pytest.raises(InvalidToken):
            await require_join_token(inv_cred, container)

        # Operator rejects join & invite tokens
        assert (await require_operator(op_cred, container)).scope == "default"
        for wrong in (join_cred, inv_cred):
            with pytest.raises(InvalidToken):
                await require_operator(wrong, container)

        # Node rejects join, invite, and operator tokens
        for wrong in (join_cred, inv_cred, op_cred):
            with pytest.raises(InvalidToken):
                await require_node(wrong, container)
    finally:
        await container.redis.aclose()
        await container.engine.dispose()


async def test_invites_http_routes_end_to_end_offline() -> None:
    settings = make_settings(
        "postgresql+asyncpg://offline.invalid/nexora", "redis://offline.invalid", "test:"
    )
    clock = ManualClock()
    service, _, _, _ = _make_service(clock=clock)
    app = create_app(settings, clock)
    container = build_container(settings, clock)
    object.__setattr__(container, "invites", service)
    app.state.container = container
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://192.168.1.10:8000"
        ) as client:
            # Operator creates invite
            created_resp = await client.post(
                "/invites",
                headers=bearer(OPERATOR_TOKEN),
                json={"target_name": "Friend-Laptop", "message": "Join!"},
            )
            assert created_resp.status_code == 201
            invite_body = created_resp.json()
            assert invite_body["coordinator_url"] == "http://192.168.1.10:8000"
            code = invite_body["code"]
            invite_id = invite_body["id"]

            # Public presence registers device and returns matching pending invite
            presence = await client.post(
                "/invites/presence",
                json={
                    "device_id": "dev-friend-1",
                    "hostname": "friend-laptop",
                    "source": "browser",
                },
            )
            assert presence.status_code == 200
            assert len(presence.json()["invites"]) == 1

            # Operator lists waiting devices and invites
            devices = await client.get("/invites/devices", headers=bearer(OPERATOR_TOKEN))
            assert devices.status_code == 200
            assert devices.json()["items"][0]["device_id"] == "dev-friend-1"

            listed = await client.get("/invites", headers=bearer(OPERATOR_TOKEN))
            assert listed.status_code == 200
            assert listed.json()["items"][0]["id"] == invite_id

            # Public pending endpoint
            pending = await client.get("/invites/pending", params={"code": code})
            assert pending.status_code == 200
            assert pending.json()["items"][0]["code"] == code

            # Public respond accepts invite and returns dmi_ ticket
            responded = await client.post(
                f"/invites/{code}/respond",
                json={"action": "accept", "hostname": "friend-laptop"},
            )
            assert responded.status_code == 200
            ticket = responded.json()["registration_token"]
            assert ticket.startswith(INVITE_TOKEN_PREFIX)

            # Re-responding returns 409; revoking returns 409
            assert (
                await client.post(f"/invites/{code}/respond", json={"action": "decline"})
            ).status_code == 409
            assert (
                await client.delete(f"/invites/{invite_id}", headers=bearer(OPERATOR_TOKEN))
            ).status_code == 409

            # Operator-only routes reject anonymous and bogus tokens
            assert (await client.get("/invites")).status_code == 401
            assert (
                await client.get("/invites/devices", headers=bearer(JOIN_TOKEN))
            ).status_code == 401

            # Revoke a fresh pending invite via DELETE
            second = (
                await client.post("/invites", headers=bearer(OPERATOR_TOKEN), json={})
            ).json()
            revoked = await client.delete(
                f"/invites/{second['id']}", headers=bearer(OPERATOR_TOKEN)
            )
            assert revoked.status_code == 200
            assert revoked.json()["status"] == "revoked"

            # Registering with an invalid dmi_ ticket fails 401
            bad_reg = await client.post(
                "/nodes/register",
                headers=bearer(INVITE_TOKEN_PREFIX + "invalid-ticket"),
                json=register_payload(),
            )
            assert bad_reg.status_code == 401
    finally:
        await container.redis.aclose()
        await container.engine.dispose()


def test_explanation_includes_active_and_pending_task_counts() -> None:
    busy = snapshot("busy", active=3, queue_depth=2, cpu_usage=50.0)
    idle = snapshot("idle", active=0, queue_depth=0, cpu_usage=10.0)
    result = DefaultPlacementEngine().decide(request(), [busy, idle], POLICY)
    assert result.selected is not None
    assert result.selected.node.hostname == "idle"
    reasons = " ".join(result.explanation.reasons)
    assert "Active/pending tasks on node: 0 (0 awaiting start)" in reasons
