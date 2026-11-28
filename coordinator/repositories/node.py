import uuid
from collections.abc import Collection
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from nexora_coordinator.domain.enums import NodeStatus, OsType
from nexora_coordinator.domain.models import Node

_UPSERT_PRESERVED = {
    "id",
    "owner_scope",
    "machine_id",
    "registered_at",
    "status",
    "status_changed_at",
}


class NodeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, node_id: uuid.UUID, *, for_update: bool = False) -> Node | None:
        statement = (
            sa.select(Node).where(Node.id == node_id).execution_options(populate_existing=True)
        )
        if for_update:
            statement = statement.with_for_update()
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def get_by_token_hash(self, token_hash: str) -> Node | None:
        statement = sa.select(Node).where(Node.token_hash == token_hash)
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def upsert_registration(self, values: dict[str, Any]) -> tuple[Node, bool]:
        """Insert a node, or refresh the existing node for the same machine; True when it was created."""
        insert = pg_insert(Node).values(**values)
        statement = insert.on_conflict_do_update(
            index_elements=["owner_scope", "machine_id"],
            set_={key: insert.excluded[key] for key in values if key not in _UPSERT_PRESERVED},
        ).returning(Node)
        node = (
            await self._session.scalars(statement, execution_options={"populate_existing": True})
        ).one()
        return node, node.id == values["id"]

    async def list_page(
        self,
        *,
        scope: str,
        statuses: Collection[NodeStatus] | None,
        os_type: OsType | None,
        gpu_present: bool | None,
        cursor: tuple[datetime, uuid.UUID] | None,
        limit: int,
    ) -> list[Node]:
        statement = sa.select(Node).where(Node.owner_scope == scope)
        if statuses:
            statement = statement.where(Node.status.in_(list(statuses)))
        if os_type is not None:
            statement = statement.where(Node.os_type == os_type)
        if gpu_present is not None:
            statement = statement.where(Node.gpu_present == gpu_present)
        if cursor is not None:
            statement = statement.where(
                sa.tuple_(Node.registered_at, Node.id)
                < sa.tuple_(sa.literal(cursor[0]), sa.literal(cursor[1]))
            )
        statement = statement.order_by(Node.registered_at.desc(), Node.id.desc()).limit(limit)
        return list((await self._session.execute(statement)).scalars())

    async def get_many(self, node_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Node]:
        if not node_ids:
            return {}
        statement = sa.select(Node).where(Node.id.in_(list(node_ids)))
        return {node.id: node for node in (await self._session.execute(statement)).scalars()}

    async def list_for_scope(self, scope: str) -> list[Node]:
        statement = (
            sa.select(Node).where(Node.owner_scope == scope).order_by(Node.registered_at, Node.id)
        )
        return list((await self._session.execute(statement)).scalars())

    async def compare_and_set_status(
        self,
        node_id: uuid.UUID,
        expected: Collection[NodeStatus],
        new_status: NodeStatus,
        now: datetime,
    ) -> bool:
        statement = (
            sa.update(Node)
            .where(Node.id == node_id, Node.status.in_(list(expected)))
            .values(status=new_status, status_changed_at=now, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        result = await self._session.execute(statement)
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def update_liveness(
        self, node_id: uuid.UUID, *, now: datetime, docker_available: bool | None
    ) -> None:
        values: dict[str, Any] = {"last_seen_at": now, "updated_at": now}
        if docker_available is not None:
            values["docker_available"] = docker_available
        await self._session.execute(
            sa.update(Node)
            .where(Node.id == node_id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )

    async def list_stale(self, cutoff: datetime, limit: int) -> list[Node]:
        statement = (
            sa.select(Node)
            .where(Node.status != NodeStatus.OFFLINE, Node.last_seen_at < cutoff)
            .order_by(Node.last_seen_at, Node.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self._session.execute(statement)).scalars())
