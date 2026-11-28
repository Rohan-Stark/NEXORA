import asyncio
import contextlib
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta

from redis.exceptions import RedisError

from nexora_coordinator.core.clock import Clock
from nexora_coordinator.core.config import Settings
from nexora_coordinator.core.logger import get_logger
from nexora_coordinator.database.unit_of_work import UnitOfWorkFactory
from nexora_coordinator.repositories.live_state import LiveStateRepository
from nexora_coordinator.services.node_service import NodeService
from nexora_coordinator.services.task_service import TaskService

_log = get_logger(__name__)
LIVENESS_LOCK_KEY = 0x44564D01
SWEEP_BATCH = 100


class LivenessSweeper:
    """Marks nodes offline once both liveness sources are stale; single-active via an advisory lock."""

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        nodes: NodeService,
        tasks: TaskService,
        live: LiveStateRepository,
        settings: Settings,
        clock: Clock,
    ) -> None:
        self._uow_factory = uow_factory
        self._nodes = nodes
        self._tasks = tasks
        self._live = live
        self._settings = settings
        self._clock = clock

    async def sweep_once(self) -> list[uuid.UUID]:
        cutoff = self._clock.now() - timedelta(
            seconds=self._settings.liveness_offline_after_seconds
        )
        marked: list[uuid.UUID] = []
        async with self._uow_factory() as uow:
            if not await uow.try_advisory_xact_lock(LIVENESS_LOCK_KEY):
                return marked
            for node in await uow.nodes.list_stale(cutoff, SWEEP_BATCH):
                if await self._has_live_state(node.id):
                    continue
                if await self._nodes.mark_stale_offline(uow, node):
                    await self._tasks.requeue_assigned_for_node(uow, node.id)
                    marked.append(node.id)
            await uow.commit()
        return marked

    async def prune_once(self) -> int:
        removed = 0
        batch = 500
        now = self._clock.now()
        while True:
            async with self._uow_factory() as uow:
                if not await uow.try_advisory_xact_lock(0x44564D03):
                    return removed
                beats = await uow.heartbeats.delete_before(
                    now - timedelta(days=self._settings.retention_heartbeats_days), batch
                )
                logs = await uow.task_logs.delete_received_before(
                    now - timedelta(days=self._settings.retention_logs_days), batch
                )
                tasks = await uow.tasks.delete_completed_before(
                    now - timedelta(days=self._settings.retention_tasks_days), batch
                )
                events = await uow.scheduler_events.delete_before(
                    now - timedelta(days=self._settings.retention_tasks_days), batch
                )
                await uow.commit()
            removed += beats + logs + tasks + events
            if max(beats, logs, tasks, events) < batch:
                return removed

    async def run(self, stop: asyncio.Event) -> None:
        async with asyncio.TaskGroup() as group:
            for name, interval, operation in (
                ("liveness", self._settings.liveness_sweep_interval_seconds, self.sweep_once),
                ("recovery", 10, self._tasks.recover_once),
                ("retention", 3600, self.prune_once),
            ):
                group.create_task(self._periodic(stop, name, interval, operation))

    @staticmethod
    async def _periodic(
        stop: asyncio.Event, name: str, interval: float, operation: Callable[[], Awaitable[object]]
    ) -> None:
        while not stop.is_set():
            try:
                await operation()
            except Exception:
                _log.exception("maintenance.failed", worker=name)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=interval)

    async def _has_live_state(self, node_id: uuid.UUID) -> bool:
        try:
            return await self._live.exists(node_id)
        except RedisError:
            return False
