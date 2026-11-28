import uuid
from collections.abc import Collection
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from nexora_coordinator.domain.enums import SchedulerEventType
from nexora_coordinator.domain.models import SchedulerEvent

_FAILOVER = SchedulerEventType.FAILOVER_TRIGGERED


class SchedulerEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(
        self,
        event_type: SchedulerEventType,
        *,
        task_id: uuid.UUID | None,
        node_id: uuid.UUID | None,
        detail: dict[str, Any] | None,
        occurred_at: datetime,
    ) -> None:
        self._session.add(
            SchedulerEvent(
                event_type=event_type,
                task_id=task_id,
                node_id=node_id,
                detail=detail,
                occurred_at=occurred_at,
            )
        )
        await self._session.flush()

    async def failed_nodes_for_tasks(
        self, task_ids: Collection[uuid.UUID], since: datetime
    ) -> dict[uuid.UUID, set[uuid.UUID]]:
        """Nodes a failover moved each task away from since `since` (the nodes to avoid)."""
        if not task_ids:
            return {}
        statement = (
            sa.select(SchedulerEvent.task_id, SchedulerEvent.node_id)
            .where(
                SchedulerEvent.task_id.in_(list(task_ids)),
                SchedulerEvent.event_type == _FAILOVER,
                SchedulerEvent.node_id.is_not(None),
                SchedulerEvent.occurred_at >= since,
            )
            .distinct()
        )
        found: dict[uuid.UUID, set[uuid.UUID]] = {}
        for task_id, node_id in (await self._session.execute(statement)).all():
            if task_id is not None and node_id is not None:
                found.setdefault(task_id, set()).add(node_id)
        return found

    async def failure_counts(
        self, node_ids: Collection[uuid.UUID], since: datetime
    ) -> dict[uuid.UUID, int]:
        """Failovers per node since `since` (the recent-failures score term)."""
        if not node_ids:
            return {}
        statement = (
            sa.select(SchedulerEvent.node_id, sa.func.count())
            .where(
                SchedulerEvent.node_id.in_(list(node_ids)),
                SchedulerEvent.event_type == _FAILOVER,
                SchedulerEvent.occurred_at >= since,
            )
            .group_by(SchedulerEvent.node_id)
        )
        return {
            node_id: int(count)
            for node_id, count in (await self._session.execute(statement)).all()
            if node_id is not None
        }

    async def delete_before(self, cutoff: datetime, limit: int) -> int:
        victims = (
            sa.select(SchedulerEvent.id)
            .where(SchedulerEvent.occurred_at < cutoff)
            .limit(limit)
            .scalar_subquery()
        )
        result = await self._session.execute(
            sa.delete(SchedulerEvent)
            .where(SchedulerEvent.id.in_(victims))
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount or 0)  # type: ignore[attr-defined]
