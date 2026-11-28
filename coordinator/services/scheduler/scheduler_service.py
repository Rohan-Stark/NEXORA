import asyncio
import re
import time
import uuid
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from nexora_coordinator.core.clock import Clock
from nexora_coordinator.core.config import Settings
from nexora_coordinator.core.exceptions import (
    ExplanationNotFound,
    InvalidStateTransition,
    PlacementConflict,
    TaskNotFound,
    ValidationFailed,
)
from nexora_coordinator.core.logger import get_logger
from nexora_coordinator.core.pagination import decode_cursor, encode_cursor
from nexora_coordinator.database.unit_of_work import UnitOfWorkFactory
from nexora_coordinator.domain.capacity import NodeFacts, Reserved
from nexora_coordinator.domain.enums import TaskStatus
from nexora_coordinator.domain.models import Task
from nexora_coordinator.domain.placement import PlacementRecord
from nexora_coordinator.domain.readmodels import Page
from nexora_coordinator.services.heartbeat_service import HeartbeatService
from nexora_coordinator.services.node_service import NodeService
from nexora_coordinator.services.scheduler.contracts import (
    PlacementEngine,
)
from nexora_coordinator.services.scheduler.contracts import (
    SchedulerService as SchedulerServiceContract,
)
from nexora_coordinator.services.scheduler.enums import (
    PlacementOutcome,
    PlacementStrategy,
    ScheduleTrigger,
)
from nexora_coordinator.services.scheduler.failover_manager import FailoverManager
from nexora_coordinator.services.scheduler.metrics import SchedulerMetrics
from nexora_coordinator.services.scheduler.models import (
    SCHEDULER_VERSION,
    CycleReport,
    NodeLoadSnapshot,
    NodeSnapshot,
    PlacementRequest,
    PlacementResult,
    SchedulingPolicy,
    StoredPlacement,
    TaskRequirement,
)
from nexora_coordinator.services.scheduler.placement_engine import DefaultPlacementEngine
from nexora_coordinator.services.task_service import TaskService

_log = get_logger(__name__)
SCHEDULER_LOCK_KEY = 0x44564D04
_TAG = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,62}$")


def _signature(placement: dict[str, Any] | None) -> str:
    """Identity of an unschedulable decision: the same reasons on the same nodes."""
    if not placement:
        return ""
    parts = [str(placement.get("summary"))]
    for candidate in placement.get("candidates", []):
        parts.append(f"{candidate.get('node_id')}:{','.join(candidate.get('rejections', []))}")
    return "|".join(parts)


class SchedulerService(SchedulerServiceContract):
    """Decides where queued tasks run: reads cluster state, calls the placement engine, commits.

    The placement engine is pure; this class owns all I/O. Assignments are committed by
    `TaskService.assign`, which re-validates hard constraints under the node lock (DM-0019).
    """

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        tasks: TaskService,
        nodes: NodeService,
        heartbeats: HeartbeatService,
        failover: FailoverManager,
        settings: Settings,
        clock: Clock,
        metrics: SchedulerMetrics,
        engine: PlacementEngine | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._tasks = tasks
        self._nodes = nodes
        self._heartbeats = heartbeats
        self._failover = failover
        self._settings = settings
        self._clock = clock
        self.metrics = metrics
        self._engine = engine or DefaultPlacementEngine()
        self.policy = SchedulingPolicy.from_settings(settings)
        self._wake = asyncio.Event()
        self._last_failover = 0.0
        self.last_cycle: CycleReport | None = None
        self.last_cycle_at: datetime | None = None
        self.loop_running = False

    # -- public contract -----------------------------------------------------------------

    def validate_requirements(self, requirement: TaskRequirement) -> list[str]:
        problems: list[str] = []
        if not Decimal(0) < requirement.cpu_cores <= Decimal(4096):
            problems.append("cpu_cores must be greater than 0 and at most 4096")
        if not 16 <= requirement.memory_mib <= 16_777_216:
            problems.append("memory_mib must be between 16 and 16777216")
        if requirement.gpu_model is not None and not requirement.gpu:
            problems.append("gpu_model is only allowed when gpu is true")
        if not 0 <= requirement.priority <= 100:
            problems.append("priority must be between 0 and 100")
        runtime = requirement.estimated_runtime_seconds
        if runtime is not None and not 1 <= runtime <= 86_400:
            problems.append("estimated_runtime_seconds must be between 1 and 86400")
        if len(requirement.tags) > 32 or any(not _TAG.fullmatch(tag) for tag in requirement.tags):
            problems.append("tags must be at most 32 lowercase labels such as 'high-memory'")
        return problems

    async def evaluate_candidates(
        self, requirement: TaskRequirement, scope: str, *, strategy: str | None = None
    ) -> PlacementResult:
        problems = self.validate_requirements(requirement)
        if problems:
            raise ValidationFailed(field="requirement", problem="; ".join(problems))
        self.metrics.record_request("evaluate")
        policy = (
            replace(self.policy, strategy=PlacementStrategy(strategy)) if strategy else self.policy
        )
        snapshots = await self._snapshots(scope)
        request = PlacementRequest(None, None, requirement)
        result = self._engine.decide(request, list(snapshots.values()), policy)
        _log.info(
            "candidate_evaluation",
            evaluated=len(result.evaluations),
            feasible=len(result.feasible),
            outcome=result.decision.outcome,
            duration_ms=round(result.timings.total_seconds * 1000, 3),
        )
        return result

    async def schedule_task(self, task_id: uuid.UUID) -> PlacementResult:
        task = await self._require_queued(task_id)
        self.metrics.record_request("schedule")
        snapshots = await self._snapshots(task.owner_scope)
        excluded = await self._exclusions([task.id])
        result, _ = await self._place(task, snapshots, excluded.get(task.id, frozenset()), None)
        return result

    async def reschedule_task(self, task_id: uuid.UUID, reason: str = "manual") -> PlacementResult:
        task = await self._tasks.find(task_id)
        if task is None:
            raise TaskNotFound()
        if task.status is TaskStatus.ASSIGNED:
            moved = await self._tasks.failover_task(
                task_id, cause="manual", detail={"reason": reason}
            )
            if not moved:
                raise InvalidStateTransition(task.status.value)
        elif task.status is not TaskStatus.QUEUED:
            raise InvalidStateTransition(task.status.value)
        self.metrics.record_request("reschedule")
        queued = await self._require_queued(task_id)
        snapshots = await self._snapshots(queued.owner_scope)
        excluded = await self._exclusions([queued.id])
        result, _ = await self._place(
            queued, snapshots, excluded.get(queued.id, frozenset()), ScheduleTrigger.RESCHEDULE
        )
        return result

    async def explain_placement(self, task_id: uuid.UUID, scope: str) -> StoredPlacement:
        await self._tasks.get(task_id, scope)
        async with self._uow_factory() as uow:
            row = await uow.placement_history.latest_for_task(task_id)
            if row is None:
                raise ExplanationNotFound()
            return StoredPlacement(
                id=row.id,
                task_id=row.task_id,
                node_id=row.node_id,
                node_hostname=row.node_hostname,
                attempt=row.attempt,
                outcome=row.outcome.value,
                trigger=row.trigger.value,
                score=None if row.score is None else float(row.score),
                strategy=row.strategy,
                reason=row.reason,
                candidate_count=row.candidate_count,
                scheduler_version=row.scheduler_version,
                decided_at=row.decided_at,
                explanation=row.explanation,
            )

    async def list_history(
        self,
        *,
        scope: str,
        task_id: uuid.UUID | None,
        node_id: uuid.UUID | None,
        outcome: PlacementOutcome | None,
        cursor: str | None,
        limit: int,
    ) -> Page[StoredPlacement]:
        key = self._settings.secret_key.get_secret_value()
        decoded = decode_cursor(cursor, key) if cursor is not None else None
        async with self._uow_factory() as uow:
            rows = await uow.placement_history.list_page(
                scope=scope,
                task_id=task_id,
                node_id=node_id,
                outcome=outcome,
                cursor=decoded,
                limit=limit + 1,
            )
        page = rows[:limit]
        items = [
            StoredPlacement(
                id=row.id,
                task_id=row.task_id,
                node_id=row.node_id,
                node_hostname=row.node_hostname,
                attempt=row.attempt,
                outcome=row.outcome.value,
                trigger=row.trigger.value,
                score=None if row.score is None else float(row.score),
                strategy=row.strategy,
                reason=row.reason,
                candidate_count=row.candidate_count,
                scheduler_version=row.scheduler_version,
                decided_at=row.decided_at,
                task_name=row.task_name,
            )
            for row in page
        ]
        next_cursor = (
            encode_cursor(items[-1].decided_at, items[-1].id, key) if len(rows) > limit else None
        )
        return Page(items=items, next_cursor=next_cursor)

    # -- the scheduler loop ------------------------------------------------------------------

    def wake(self) -> None:
        """Run the next cycle now (a task was just queued)."""
        self._wake.set()

    async def run(self, stop: asyncio.Event) -> None:
        _log.info(
            "scheduler_started",
            version=SCHEDULER_VERSION,
            strategy=self.policy.strategy.value,
            weights=self.policy.weights.normalized(),
            interval_seconds=self._settings.scheduler_interval_seconds,
            failover_enabled=self._settings.failover_enabled,
            require_container_runtime=self.policy.require_container_runtime,
        )
        self.loop_running = True
        try:
            await self._loop(stop)
        finally:
            self.loop_running = False

    async def _loop(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.run_once()
            except Exception:
                _log.exception("scheduler_cycle_failed")
            waiter = asyncio.ensure_future(self._wake.wait())
            stopper = asyncio.ensure_future(stop.wait())
            await asyncio.wait(
                {waiter, stopper},
                timeout=self._settings.scheduler_interval_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for pending in (waiter, stopper):
                pending.cancel()
            self._wake.clear()

    async def run_once(self) -> CycleReport:
        started = time.perf_counter()
        async with self._uow_factory() as leader:
            if not await leader.try_advisory_xact_lock(SCHEDULER_LOCK_KEY):
                return CycleReport(skipped=True)
            failovers = await self._run_failover()
            tasks = await self._tasks.queued_tasks(self._settings.scheduler_batch_size)
            report = await self._place_queue(tasks)
        report = replace(
            report, failovers=failovers, duration_seconds=time.perf_counter() - started
        )
        self.last_cycle = report
        self.last_cycle_at = self._clock.now()
        return report

    # -- internals ---------------------------------------------------------------------------

    async def _run_failover(self) -> int:
        if not self._settings.failover_enabled:
            return 0
        now = time.monotonic()
        if now - self._last_failover < self._settings.failover_interval_seconds:
            return 0
        self._last_failover = now
        return len(await self._failover.run_once())

    async def _place_queue(self, tasks: list[Task]) -> CycleReport:
        by_scope: dict[str, list[Task]] = {}
        for task in tasks:
            by_scope.setdefault(task.owner_scope, []).append(task)
        placed = unschedulable = conflicts = 0
        for scope, scope_tasks in by_scope.items():
            snapshots = await self._snapshots(scope)
            excluded = await self._exclusions([task.id for task in scope_tasks])
            for task in scope_tasks:
                self.metrics.record_request("schedule")
                try:
                    result, committed = await self._place(
                        task, snapshots, excluded.get(task.id, frozenset()), None
                    )
                except PlacementConflict:
                    conflicts += 1
                    _log.warning("placement_conflict", task_id=str(task.id))
                    snapshots = await self._snapshots(scope)
                    continue
                except (InvalidStateTransition, TaskNotFound):
                    continue
                if committed:
                    placed += 1
                elif result.decision.outcome == "unschedulable":
                    unschedulable += 1
        return CycleReport(
            considered=len(tasks), placed=placed, unschedulable=unschedulable, conflicts=conflicts
        )

    async def _place(
        self,
        task: Task,
        snapshots: dict[uuid.UUID, NodeSnapshot],
        excluded: frozenset[uuid.UUID],
        trigger: ScheduleTrigger | None,
    ) -> tuple[PlacementResult, bool]:
        """Decide for one task and commit it; returns the result and whether it was committed."""
        trigger = trigger or (
            ScheduleTrigger.RESCHEDULE if task.attempt >= 1 else ScheduleTrigger.SCHEDULE
        )
        request = PlacementRequest(task.id, task.name, TaskRequirement.from_task(task), excluded)
        result = self._engine.decide(request, list(snapshots.values()), self.policy)
        decision = result.decision
        record = PlacementRecord(
            decision_id=uuid.uuid4(),
            trigger=trigger.value,
            scheduler_version=SCHEDULER_VERSION,
            explanation=result.explanation.to_json(),
            reason=decision.summary,
            candidate_count=len(result.feasible),
            node_hostname=result.selected.node.hostname if result.selected else None,
        )
        if result.selected is None or decision.node_id is None:
            self.metrics.record_decision(result, success=False)
            changed = _signature(decision.as_json()) != _signature(task.placement)
            self._log_decision(task, result, record, log_info=changed)
            if changed:
                await self._tasks.record_unschedulable(task.id, decision, record)
            return result, False
        self._log_decision(task, result, record, log_info=True)
        await self._tasks.assign(task.id, decision.node_id, decision, record)
        self.metrics.record_decision(result, success=True)
        if trigger is ScheduleTrigger.RESCHEDULE:
            self.metrics.record_reschedule()
        snapshots[decision.node_id] = self._reserve(snapshots[decision.node_id], task)
        return result, True

    def _log_decision(
        self, task: Task, result: PlacementResult, record: PlacementRecord, *, log_info: bool
    ) -> None:
        emit = _log.info if log_info else _log.debug
        rejected = Counter(code.value for item in result.evaluations for code in item.rejections)
        emit(
            "candidate_filtering",
            task_id=str(task.id),
            decision_id=str(record.decision_id),
            evaluated=len(result.evaluations),
            rejected=len(result.evaluations) - len(result.feasible),
            rejections=dict(rejected),
            duration_ms=round(result.timings.filter_seconds * 1000, 3),
        )
        ranked = sorted(
            (item for item in result.feasible if item.score is not None),
            key=lambda item: -(item.score.total if item.score else 0.0),
        )
        emit(
            "candidate_scoring",
            task_id=str(task.id),
            decision_id=str(record.decision_id),
            feasible=len(ranked),
            top=[
                {"hostname": item.node.hostname, "score": item.score.total if item.score else None}
                for item in ranked[:3]
            ],
            duration_ms=round(result.timings.score_seconds * 1000, 3),
        )

    @staticmethod
    def _reserve(node: NodeSnapshot, task: Task) -> NodeSnapshot:
        """The node's snapshot after the task is placed, so later tasks in the cycle see it."""
        reserved = node.reserved
        return replace(
            node,
            reserved=Reserved(
                reserved.cpu_cores + task.req_cpu_cores,
                reserved.memory_mib + task.req_memory_mib,
                reserved.gpu or task.req_gpu,
                reserved.active_tasks + 1,
            ),
            load=replace(
                node.load,
                running_tasks=node.load.running_tasks + 1,
                queue_depth=node.load.queue_depth + 1,
            ),
        )

    async def _require_queued(self, task_id: uuid.UUID) -> Task:
        task = await self._tasks.find(task_id)
        if task is None:
            raise TaskNotFound()
        if task.status is not TaskStatus.QUEUED:
            raise InvalidStateTransition(task.status.value)
        return task

    async def _exclusions(self, task_ids: list[uuid.UUID]) -> dict[uuid.UUID, frozenset[uuid.UUID]]:
        window = self._settings.failover_exclusion_seconds
        if window <= 0 or not task_ids:
            return {}
        since = self._clock.now() - timedelta(seconds=window)
        async with self._uow_factory() as uow:
            found = await uow.scheduler_events.failed_nodes_for_tasks(task_ids, since)
        return {task_id: frozenset(nodes) for task_id, nodes in found.items()}

    async def _snapshots(self, scope: str) -> dict[uuid.UUID, NodeSnapshot]:
        """Cluster state for one scope; the newest heartbeat is the source of truth for load."""
        nodes = await self._nodes.nodes_in_scope(scope)
        if not nodes:
            return {}
        now = self._clock.now()
        ids = [node.id for node in nodes]
        metrics = await self._heartbeats.latest_metrics(nodes)
        allocations = await self._tasks.allocations_for_nodes(ids)
        pending = await self._tasks.pending_start_counts(ids)
        since = now - timedelta(seconds=self._settings.failover_failure_window_seconds)
        async with self._uow_factory() as uow:
            failures = await uow.scheduler_events.failure_counts(ids, since)
        snapshots: dict[uuid.UUID, NodeSnapshot] = {}
        for node in nodes:
            metric = metrics.get(node.id)
            seen: datetime = node.last_seen_at
            if metric is not None and metric.recorded_at > seen:
                seen = metric.recorded_at
            allocation = allocations[node.id]
            snapshots[node.id] = NodeSnapshot(
                node_id=node.id,
                hostname=node.hostname,
                facts=NodeFacts(
                    node.status,
                    node.docker_available,
                    node.os_type,
                    node.cpu_cores,
                    node.ram_total_mib,
                    node.gpu_present,
                    node.gpu_model,
                ),
                reserved=Reserved(
                    allocation.reserved_cpu_cores,
                    allocation.reserved_memory_mib,
                    allocation.gpu_reserved,
                    allocation.active_tasks,
                ),
                load=NodeLoadSnapshot(
                    cpu_usage_percent=metric.cpu_usage_percent if metric else None,
                    ram_usage_percent=metric.ram_usage_percent if metric else None,
                    gpu_usage_percent=metric.gpu_usage_percent if metric else None,
                    running_tasks=allocation.active_tasks,
                    queue_depth=pending.get(node.id, 0),
                    health_state=node.status,
                    last_heartbeat_at=seen,
                    heartbeat_age_seconds=max(0.0, (now - seen).total_seconds()),
                ),
                registered_at=node.registered_at,
                recent_failures=failures.get(node.id, 0),
            )
        return snapshots
