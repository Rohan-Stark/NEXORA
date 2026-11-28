import uuid
from collections.abc import Collection, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from nexora_coordinator.domain.capacity import Reserved
from nexora_coordinator.domain.enums import ACTIVE_TASK_STATUSES, TaskStatus
from nexora_coordinator.domain.models import Task

_ACTIVE = list(ACTIVE_TASK_STATUSES)


class TaskRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, task: Task) -> None:
        self._session.add(task)
        await self._session.flush()

    async def get(self, task_id: uuid.UUID, *, for_update: bool = False) -> Task | None:
        statement = (
            sa.select(Task).where(Task.id == task_id).execution_options(populate_existing=True)
        )
        if for_update:
            statement = statement.with_for_update()
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def get_many(self, task_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Task]:
        if not task_ids:
            return {}
        statement = sa.select(Task).where(Task.id.in_(list(task_ids)))
        return {task.id: task for task in (await self._session.execute(statement)).scalars()}

    async def find_by_idempotency_key(self, scope: str, key: str) -> Task | None:
        statement = sa.select(Task).where(Task.owner_scope == scope, Task.idempotency_key == key)
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def compare_and_set(
        self, task_id: uuid.UUID, expected: TaskStatus, values: dict[str, Any]
    ) -> bool:
        statement = (
            sa.update(Task)
            .where(Task.id == task_id, Task.status == expected)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        result = await self._session.execute(statement)
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def list_page(
        self,
        *,
        scope: str,
        statuses: Collection[TaskStatus] | None,
        node_id: uuid.UUID | None,
        name: str | None,
        created_after: datetime | None,
        created_before: datetime | None,
        cursor: tuple[datetime, uuid.UUID] | None,
        limit: int,
    ) -> list[Task]:
        statement = sa.select(Task).where(Task.owner_scope == scope)
        if statuses:
            statement = statement.where(Task.status.in_(list(statuses)))
        if node_id is not None:
            statement = statement.where(Task.assigned_node_id == node_id)
        if name is not None:
            statement = statement.where(Task.name == name)
        if created_after is not None:
            statement = statement.where(Task.created_at > created_after)
        if created_before is not None:
            statement = statement.where(Task.created_at < created_before)
        if cursor is not None:
            statement = statement.where(
                sa.tuple_(Task.created_at, Task.id)
                < sa.tuple_(sa.literal(cursor[0]), sa.literal(cursor[1]))
            )
        statement = statement.order_by(Task.created_at.desc(), Task.id.desc()).limit(limit)
        return list((await self._session.execute(statement)).scalars())

    async def list_queued(self, limit: int) -> list[Task]:
        """Queued tasks: highest priority first, then oldest first (served by ix_tasks_queue)."""
        statement = (
            sa.select(Task)
            .where(Task.status == TaskStatus.QUEUED)
            .order_by(Task.priority.desc(), Task.created_at, Task.id)
            .limit(limit)
        )
        return list((await self._session.execute(statement)).scalars())

    async def list_active(self) -> list[Task]:
        statement = sa.select(Task).where(
            Task.status.in_(_ACTIVE), Task.assigned_node_id.is_not(None)
        )
        return list((await self._session.execute(statement)).scalars())

    async def pending_start_counts(self, node_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
        """Assigned tasks that have not started yet, per node (the node's start queue depth)."""
        if not node_ids:
            return {}
        statement = (
            sa.select(Task.assigned_node_id, sa.func.count())
            .where(Task.assigned_node_id.in_(list(node_ids)), Task.status == TaskStatus.ASSIGNED)
            .group_by(Task.assigned_node_id)
        )
        return {
            node_id: int(count)
            for node_id, count in (await self._session.execute(statement)).all()
            if node_id is not None
        }

    async def list_active_for_node(self, node_id: uuid.UUID) -> Sequence[Task]:
        statement = sa.select(Task).where(
            Task.assigned_node_id == node_id, Task.status.in_(_ACTIVE)
        )
        return (await self._session.execute(statement)).scalars().all()

    async def active_nodes(self, after: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
        statement = (
            sa.select(Task.assigned_node_id)
            .distinct()
            .where(Task.status.in_(_ACTIVE), Task.assigned_node_id.is_not(None))
            .order_by(Task.assigned_node_id)
            .limit(limit)
        )
        if after is not None:
            statement = statement.where(Task.assigned_node_id > after)
        return [
            node_id for node_id in await self._session.scalars(statement) if node_id is not None
        ]

    async def reserved_for_nodes(
        self, node_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, Reserved]:
        if not node_ids:
            return {}
        statement = (
            sa.select(
                Task.assigned_node_id,
                sa.func.coalesce(sa.func.sum(Task.req_cpu_cores), 0),
                sa.func.coalesce(sa.func.sum(Task.req_memory_mib), 0),
                sa.func.bool_or(Task.req_gpu),
                sa.func.count(),
            )
            .where(Task.assigned_node_id.in_(list(node_ids)), Task.status.in_(_ACTIVE))
            .group_by(Task.assigned_node_id)
        )
        rows = (await self._session.execute(statement)).all()
        return {
            row[0]: Reserved(Decimal(row[1]), int(row[2]), bool(row[3]), int(row[4]))
            for row in rows
        }

    async def add_log_tally(
        self, task_id: uuid.UUID, *, entries: int, byte_count: int, truncated: bool
    ) -> None:
        values: dict[str, Any] = {
            "log_entry_count": Task.log_entry_count + entries,
            "log_byte_count": Task.log_byte_count + byte_count,
        }
        if truncated:
            values["log_truncated"] = True
        await self._session.execute(
            sa.update(Task)
            .where(Task.id == task_id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )

    async def delete_completed_before(self, cutoff: datetime, limit: int) -> int:
        batch = (
            sa.select(Task.id)
            .where(Task.completed_at < cutoff)
            .order_by(Task.completed_at, Task.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        removed = await self._session.scalars(
            sa.delete(Task)
            .where(Task.id.in_(batch))
            .returning(Task.id)
            .execution_options(synchronize_session=False)
        )
        return len(removed.all())
