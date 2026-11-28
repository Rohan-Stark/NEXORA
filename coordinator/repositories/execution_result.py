import uuid

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from nexora_coordinator.domain.models import ExecutionResult


class ExecutionResultRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, result: ExecutionResult) -> None:
        self._session.add(result)
        await self._session.flush()

    async def get_by_task(self, task_id: uuid.UUID) -> ExecutionResult | None:
        statement = sa.select(ExecutionResult).where(ExecutionResult.task_id == task_id)
        return (await self._session.execute(statement)).scalar_one_or_none()
