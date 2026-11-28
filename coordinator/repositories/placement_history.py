import uuid
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from nexora_coordinator.domain.enums import PlacementOutcome, ScheduleTrigger
from nexora_coordinator.domain.models import PlacementHistory, Task

_LIST_COLUMNS = (
    PlacementHistory.id,
    PlacementHistory.task_id,
    PlacementHistory.node_id,
    PlacementHistory.node_hostname,
    PlacementHistory.attempt,
    PlacementHistory.outcome,
    PlacementHistory.trigger,
    PlacementHistory.score,
    PlacementHistory.strategy,
    PlacementHistory.reason,
    PlacementHistory.candidate_count,
    PlacementHistory.scheduler_version,
    PlacementHistory.decided_at,
)


class PlacementHistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(
        self,
        *,
        decision_id: uuid.UUID,
        task_id: uuid.UUID,
        node_id: uuid.UUID | None,
        node_hostname: str | None,
        attempt: int,
        outcome: PlacementOutcome,
        trigger: ScheduleTrigger,
        score: float | None,
        strategy: str,
        reason: str,
        candidate_count: int,
        explanation: dict[str, Any],
        scheduler_version: str,
        decided_at: datetime,
    ) -> None:
        self._session.add(
            PlacementHistory(
                id=decision_id,
                task_id=task_id,
                node_id=node_id,
                node_hostname=node_hostname,
                attempt=attempt,
                outcome=outcome,
                trigger=trigger,
                score=None if score is None else Decimal(str(round(score, 2))),
                strategy=strategy,
                reason=reason,
                candidate_count=candidate_count,
                explanation=explanation,
                scheduler_version=scheduler_version,
                decided_at=decided_at,
            )
        )
        await self._session.flush()

    async def latest_for_task(self, task_id: uuid.UUID) -> PlacementHistory | None:
        statement = (
            sa.select(PlacementHistory)
            .where(PlacementHistory.task_id == task_id)
            .order_by(PlacementHistory.decided_at.desc(), PlacementHistory.id.desc())
            .limit(1)
        )
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def list_page(
        self,
        *,
        scope: str,
        task_id: uuid.UUID | None,
        node_id: uuid.UUID | None,
        outcome: PlacementOutcome | None,
        cursor: tuple[datetime, uuid.UUID] | None,
        limit: int,
    ) -> Sequence[sa.Row[Any]]:
        """History rows without the (large) explanation document, newest first, within one scope."""
        statement = (
            sa.select(*_LIST_COLUMNS, Task.name.label("task_name"))
            .join(Task, Task.id == PlacementHistory.task_id)
            .where(Task.owner_scope == scope)
        )
        if task_id is not None:
            statement = statement.where(PlacementHistory.task_id == task_id)
        if node_id is not None:
            statement = statement.where(PlacementHistory.node_id == node_id)
        if outcome is not None:
            statement = statement.where(PlacementHistory.outcome == outcome)
        if cursor is not None:
            statement = statement.where(
                sa.tuple_(PlacementHistory.decided_at, PlacementHistory.id)
                < sa.tuple_(sa.literal(cursor[0]), sa.literal(cursor[1]))
            )
        statement = statement.order_by(
            PlacementHistory.decided_at.desc(), PlacementHistory.id.desc()
        ).limit(limit)
        return (await self._session.execute(statement)).all()
