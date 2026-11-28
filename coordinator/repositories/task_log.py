import uuid
from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from nexora_coordinator.domain.enums import LogLevel, LogStream
from nexora_coordinator.domain.models import TaskLog


class TaskLogRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def existing_seqs(
        self, task_id: uuid.UUID, attempt: int, seqs: Collection[int]
    ) -> set[int]:
        statement = sa.select(TaskLog.seq).where(
            TaskLog.task_id == task_id, TaskLog.attempt == attempt, TaskLog.seq.in_(list(seqs))
        )
        return set((await self._session.execute(statement)).scalars())

    async def insert_new(self, rows: list[dict[str, Any]]) -> set[int]:
        """Insert rows, skipping any (task, attempt, seq) already stored; returns the seqs inserted."""
        if not rows:
            return set()
        statement = (
            pg_insert(TaskLog)
            .values(rows)
            .on_conflict_do_nothing(index_elements=["task_id", "attempt", "seq"])
            .returning(TaskLog.seq)
        )
        return set((await self._session.execute(statement)).scalars())

    async def max_seq(self, task_id: uuid.UUID, attempt: int) -> int | None:
        statement = sa.select(sa.func.max(TaskLog.seq)).where(
            TaskLog.task_id == task_id, TaskLog.attempt == attempt
        )
        return (await self._session.execute(statement)).scalar_one()

    async def latest_attempt(self, task_id: uuid.UUID) -> int | None:
        statement = sa.select(sa.func.max(TaskLog.attempt)).where(TaskLog.task_id == task_id)
        return (await self._session.execute(statement)).scalar_one()

    async def page(
        self,
        task_id: uuid.UUID,
        attempt: int,
        *,
        after_seq: int,
        limit: int,
        levels: Collection[LogLevel],
        stream: LogStream | None,
    ) -> Sequence[TaskLog]:
        statement = sa.select(TaskLog).where(
            TaskLog.task_id == task_id,
            TaskLog.attempt == attempt,
            TaskLog.seq > after_seq,
            TaskLog.level.in_(list(levels)),
        )
        if stream is not None:
            statement = statement.where(TaskLog.stream == stream)
        statement = statement.order_by(TaskLog.seq).limit(limit)
        return (await self._session.execute(statement)).scalars().all()

    async def delete_received_before(self, cutoff: datetime, limit: int) -> int:
        batch = (
            sa.select(TaskLog.id)
            .where(TaskLog.received_at < cutoff)
            .order_by(TaskLog.received_at, TaskLog.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        removed = await self._session.scalars(
            sa.delete(TaskLog)
            .where(TaskLog.id.in_(batch))
            .returning(TaskLog.id)
            .execution_options(synchronize_session=False)
        )
        return len(removed.all())
