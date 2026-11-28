import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from nexora_coordinator.domain.models import TaskEvent


class TaskEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, event: TaskEvent) -> None:
        self._session.add(event)
        await self._session.flush()

    async def list_for_task(self, task_id: uuid.UUID) -> Sequence[TaskEvent]:
        statement = (
            sa.select(TaskEvent)
            .where(TaskEvent.task_id == task_id)
            .order_by(TaskEvent.occurred_at, TaskEvent.id)
        )
        return (await self._session.execute(statement)).scalars().all()
