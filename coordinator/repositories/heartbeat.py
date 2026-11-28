import uuid
from collections.abc import Collection
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from nexora_coordinator.domain.models import Heartbeat


class HeartbeatRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, heartbeat: Heartbeat) -> None:
        self._session.add(heartbeat)
        await self._session.flush()

    async def latest_for_nodes(self, node_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Heartbeat]:
        if not node_ids:
            return {}
        statement = (
            sa.select(Heartbeat)
            .distinct(Heartbeat.node_id)
            .where(Heartbeat.node_id.in_(list(node_ids)))
            .order_by(Heartbeat.node_id, Heartbeat.recorded_at.desc())
        )
        rows = (await self._session.execute(statement)).scalars()
        return {row.node_id: row for row in rows}

    async def latest_recorded_at(self, node_id: uuid.UUID) -> datetime | None:
        statement = sa.select(sa.func.max(Heartbeat.recorded_at)).where(
            Heartbeat.node_id == node_id
        )
        return (await self._session.execute(statement)).scalar_one()

    async def delete_before(self, cutoff: datetime, limit: int) -> int:
        batch = (
            sa.select(Heartbeat.id)
            .where(Heartbeat.recorded_at < cutoff)
            .order_by(Heartbeat.recorded_at, Heartbeat.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        removed = await self._session.scalars(
            sa.delete(Heartbeat)
            .where(Heartbeat.id.in_(batch))
            .returning(Heartbeat.id)
            .execution_options(synchronize_session=False)
        )
        return len(removed.all())

    async def history(self, node_id: uuid.UUID, since: datetime, limit: int) -> list[Heartbeat]:
        statement = (
            sa.select(Heartbeat)
            .where(Heartbeat.node_id == node_id, Heartbeat.recorded_at >= since)
            .order_by(Heartbeat.recorded_at, Heartbeat.id)
            .limit(limit)
        )
        return list((await self._session.execute(statement)).scalars())
