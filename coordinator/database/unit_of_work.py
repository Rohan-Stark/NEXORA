from types import TracebackType
from typing import Self

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from nexora_coordinator.database.session import SessionFactory
from nexora_coordinator.events.bus import EventPublisher
from nexora_coordinator.events.types import DomainEvent
from nexora_coordinator.repositories.cluster_stats import ClusterStatsRepository
from nexora_coordinator.repositories.execution_result import ExecutionResultRepository
from nexora_coordinator.repositories.heartbeat import HeartbeatRepository
from nexora_coordinator.repositories.invite import InviteRepository
from nexora_coordinator.repositories.node import NodeRepository
from nexora_coordinator.repositories.placement_history import PlacementHistoryRepository
from nexora_coordinator.repositories.scheduler_event import SchedulerEventRepository
from nexora_coordinator.repositories.task import TaskRepository
from nexora_coordinator.repositories.task_event import TaskEventRepository
from nexora_coordinator.repositories.task_log import TaskLogRepository


class UnitOfWork:
    """One database transaction. Services commit explicitly; leaving the block rolls back anything uncommitted.

    Domain events added during the transaction are published only after it commits.
    """

    session: AsyncSession
    nodes: NodeRepository
    heartbeats: HeartbeatRepository
    tasks: TaskRepository
    task_logs: TaskLogRepository
    results: ExecutionResultRepository
    task_events: TaskEventRepository
    placement_history: PlacementHistoryRepository
    scheduler_events: SchedulerEventRepository
    cluster_stats: ClusterStatsRepository
    invites: InviteRepository

    def __init__(self, session_factory: SessionFactory, publisher: EventPublisher) -> None:
        self._session_factory = session_factory
        self._publisher = publisher
        self._events: list[DomainEvent] = []

    async def __aenter__(self) -> Self:
        self.session = self._session_factory()
        self.nodes = NodeRepository(self.session)
        self.heartbeats = HeartbeatRepository(self.session)
        self.tasks = TaskRepository(self.session)
        self.task_logs = TaskLogRepository(self.session)
        self.results = ExecutionResultRepository(self.session)
        self.task_events = TaskEventRepository(self.session)
        self.placement_history = PlacementHistoryRepository(self.session)
        self.scheduler_events = SchedulerEventRepository(self.session)
        self.cluster_stats = ClusterStatsRepository(self.session)
        self.invites = InviteRepository(self.session)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        try:
            # Detach first: rollback would otherwise expire every loaded entity and make it unreadable.
            self.session.expunge_all()
            await self.session.rollback()
        finally:
            await self.session.close()

    def add_event(self, event: DomainEvent) -> None:
        self._events.append(event)

    async def commit(self) -> None:
        await self.session.commit()
        events, self._events = self._events, []
        await self._publisher.publish(events)

    async def try_advisory_xact_lock(self, key: int) -> bool:
        """Transaction-scoped advisory lock so a background worker runs on one instance at a time."""
        result = await self.session.execute(sa.select(sa.func.pg_try_advisory_xact_lock(key)))
        return bool(result.scalar_one())


class UnitOfWorkFactory:
    def __init__(self, session_factory: SessionFactory, publisher: EventPublisher) -> None:
        self._session_factory = session_factory
        self._publisher = publisher

    def __call__(self) -> UnitOfWork:
        return UnitOfWork(self._session_factory, self._publisher)
