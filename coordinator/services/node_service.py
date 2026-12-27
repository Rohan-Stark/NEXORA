import uuid
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass

from nexora_coordinator.core.clock import Clock
from nexora_coordinator.core.config import Settings
from nexora_coordinator.core.exceptions import InvalidToken, NodeNotFound
from nexora_coordinator.core.pagination import decode_cursor, encode_cursor
from nexora_coordinator.core.security import generate_node_token, hash_token
from nexora_coordinator.database.unit_of_work import UnitOfWork, UnitOfWorkFactory
from nexora_coordinator.domain.enums import InviteStatus, NodeStatus, OsType
from nexora_coordinator.domain.models import Node
from nexora_coordinator.domain.readmodels import Page
from nexora_coordinator.domain.state_machine import ensure_node_transition
from nexora_coordinator.events.types import NodeRegistered, NodeReregistered, NodeStatusChanged
from nexora_coordinator.schemas.nodes import NodeRegisterRequest


@dataclass(frozen=True, slots=True)
class RegistrationResult:
    node: Node
    token: str
    created: bool


class NodeService:
    """Node identity, registration, authentication and the node state machine."""

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        settings: Settings,
        clock: Clock,
        active_count: Callable[[UnitOfWork, uuid.UUID], Awaitable[int]],
    ) -> None:
        self._uow_factory = uow_factory
        self._settings = settings
        self._clock = clock
        self._active_count = active_count

    async def register(
        self,
        request: NodeRegisterRequest,
        scope: str,
        *,
        invite_id: uuid.UUID | None = None,
    ) -> RegistrationResult:
        """Create the node, or re-register the same machine with a rotated token (DM-0014).

        When ``invite_id`` is supplied, validating and consuming the single-use ``dmi_`` ticket
        runs in the same transaction as the node upsert so a concurrent replay cannot create a
        node or rotate an existing node's token.
        """
        now = self._clock.now()
        token = generate_node_token()
        values = {
            "id": uuid.uuid4(),
            "owner_scope": scope,
            "machine_id": request.machine_id,
            "hostname": request.hostname,
            "ip_address": request.ip_address,
            "os_type": request.os_type,
            "os_version": request.os_version,
            "arch": request.arch,
            "cpu_cores": request.cpu_cores,
            "ram_total_mib": request.ram_total_mib,
            "gpu_present": request.gpu_present,
            "gpu_model": request.gpu_model,
            "docker_available": request.docker_available,
            "agent_version": request.agent_version,
            "token_hash": hash_token(token),
            "status": NodeStatus.ONLINE,
            "registered_at": now,
            "last_seen_at": now,
            "status_changed_at": now,
            "updated_at": now,
        }
        async with self._uow_factory() as uow:
            if invite_id is not None:
                invite = await uow.invites.get(invite_id, for_update=True)
                if (
                    invite is None
                    or invite.owner_scope != scope
                    or invite.status is not InviteStatus.ACCEPTED
                    or invite.token_consumed
                    or invite.expires_at <= now
                ):
                    raise InvalidToken("This connect invite ticket has already been used")
            node, created = await uow.nodes.upsert_registration(values)
            if invite_id is not None:
                consumed = await uow.invites.consume_claim(invite_id, node.id, now)
                if not consumed:
                    raise InvalidToken("This connect invite ticket has already been used")
            if created:
                uow.add_event(NodeRegistered(node.id, node.hostname, node.os_type.value))
            else:
                uow.add_event(NodeReregistered(node.id, node.hostname))
                if node.status is NodeStatus.OFFLINE:
                    busy = await self._active_count(uow, node.id)
                    node = await self._change_status(
                        uow,
                        node,
                        NodeStatus.BUSY if busy else NodeStatus.ONLINE,
                        reason="reregistered",
                    )
            await uow.commit()
        return RegistrationResult(node=node, token=token, created=created)

    async def authenticate(self, token: str) -> Node:
        async with self._uow_factory() as uow:
            node = await uow.nodes.get_by_token_hash(hash_token(token))
        if node is None:
            raise InvalidToken()
        return node

    async def get_node(self, node_id: uuid.UUID, scope: str) -> Node:
        async with self._uow_factory() as uow:
            node = await uow.nodes.get(node_id)
        if node is None or node.owner_scope != scope:
            raise NodeNotFound()
        return node

    async def list_nodes(
        self,
        *,
        scope: str,
        statuses: Collection[NodeStatus] | None,
        os_type: OsType | None,
        gpu_present: bool | None,
        cursor: str | None,
        limit: int,
    ) -> Page[Node]:
        key = self._settings.secret_key.get_secret_value()
        decoded = decode_cursor(cursor, key) if cursor is not None else None
        async with self._uow_factory() as uow:
            rows = await uow.nodes.list_page(
                scope=scope,
                statuses=statuses,
                os_type=os_type,
                gpu_present=gpu_present,
                cursor=decoded,
                limit=limit + 1,
            )
        page = rows[:limit]
        next_cursor = (
            encode_cursor(page[-1].registered_at, page[-1].id, key) if len(rows) > limit else None
        )
        return Page(items=page, next_cursor=next_cursor)

    async def nodes_by_ids(self, node_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Node]:
        async with self._uow_factory() as uow:
            return await uow.nodes.get_many(node_ids)

    async def nodes_in_scope(self, scope: str) -> list[Node]:
        """Every node of a scope, oldest first (the scheduler's candidate pool)."""
        async with self._uow_factory() as uow:
            return await uow.nodes.list_for_scope(scope)

    async def lock(self, uow: UnitOfWork, node_id: uuid.UUID) -> Node:
        node = await uow.nodes.get(node_id, for_update=True)
        if node is None:
            raise NodeNotFound()
        return node

    async def record_liveness(
        self,
        uow: UnitOfWork,
        node: Node,
        *,
        persist: bool,
        docker_available: bool,
        active_task_count: int,
    ) -> NodeStatus:
        """Refresh liveness in the caller's transaction and revive an offline node; returns its status."""
        now = self._clock.now()
        if persist:
            await uow.nodes.update_liveness(node.id, now=now, docker_available=docker_available)
        if node.status is NodeStatus.OFFLINE:
            target = NodeStatus.BUSY if active_task_count > 0 else NodeStatus.ONLINE
            node = await self._change_status(uow, node, target, reason="heartbeat")
        return node.status

    async def set_activity(self, uow: UnitOfWork, node_id: uuid.UUID, active_tasks: int) -> None:
        """Keep `busy` equal to 'has at least one assigned or running task' for non-offline nodes."""
        node = await uow.nodes.get(node_id)
        if node is None or node.status is NodeStatus.OFFLINE:
            return
        target = NodeStatus.BUSY if active_tasks > 0 else NodeStatus.ONLINE
        if target is node.status:
            return
        await self._change_status(uow, node, target, reason="activity")

    async def mark_stale_offline(self, uow: UnitOfWork, node: Node) -> bool:
        """Move a node to offline if it is still online or busy; False if another actor changed it first."""
        ensure_node_transition(node.status, NodeStatus.OFFLINE)
        changed = await uow.nodes.compare_and_set_status(
            node.id, [NodeStatus.ONLINE, NodeStatus.BUSY], NodeStatus.OFFLINE, self._clock.now()
        )
        if changed:
            uow.add_event(
                NodeStatusChanged(
                    node.id, node.status.value, NodeStatus.OFFLINE.value, "liveness_lapsed"
                )
            )
        return changed

    async def _change_status(
        self, uow: UnitOfWork, node: Node, target: NodeStatus, *, reason: str
    ) -> Node:
        ensure_node_transition(node.status, target)
        changed = await uow.nodes.compare_and_set_status(
            node.id, [node.status], target, self._clock.now()
        )
        if changed:
            uow.add_event(NodeStatusChanged(node.id, node.status.value, target.value, reason))
        refreshed = await uow.nodes.get(node.id)
        if refreshed is None:
            raise RuntimeError("node disappeared during a status change")
        return refreshed
