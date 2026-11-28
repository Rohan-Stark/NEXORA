import hashlib
import json
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.exc import IntegrityError

from nexora_coordinator.core.clock import Clock
from nexora_coordinator.core.config import Settings
from nexora_coordinator.core.exceptions import (
    Forbidden,
    IdempotencyKeyReused,
    InvalidStateTransition,
    PlacementConflict,
    StaleAttempt,
    TaskNotFound,
)
from nexora_coordinator.core.pagination import decode_cursor, encode_cursor
from nexora_coordinator.database.unit_of_work import UnitOfWork, UnitOfWorkFactory
from nexora_coordinator.domain.capacity import (
    NodeFacts,
    Requirements,
    Reserved,
    placement_violations,
)
from nexora_coordinator.domain.enums import (
    START_FAILURE_REASONS,
    TERMINAL_TASK_STATUSES,
    NodeStatus,
    PlacementOutcome,
    SchedulerEventType,
    ScheduleTrigger,
    TaskEventReason,
    TaskStatus,
    TerminationReason,
)
from nexora_coordinator.domain.models import ExecutionResult, Node, Task, TaskEvent
from nexora_coordinator.domain.placement import PlacementDecision, PlacementRecord
from nexora_coordinator.domain.readmodels import (
    AllocationData,
    AssignmentData,
    Page,
    StopData,
    TaskView,
)
from nexora_coordinator.domain.state_machine import ensure_task_transition, recovery_decision
from nexora_coordinator.events.types import (
    FailoverTriggered,
    PlacementFailed,
    PlacementSelected,
    TaskCreated,
    TaskReassigned,
    TaskTransitioned,
)
from nexora_coordinator.schemas.nodes import ActiveTaskRef
from nexora_coordinator.schemas.tasks import (
    TaskCreateRequest,
    TaskResultRequest,
    TaskStartedRequest,
)
from nexora_coordinator.services.node_service import NodeService

_NO_RESERVATION = Reserved(Decimal(0), 0, False, 0)
REASSIGNING = "reassigning"
# Recovery reasons that put a task back in the queue, named as scheduler failover causes.
_FAILOVER_CAUSES = {
    "node_lost": "node_offline",
    "assignment_timeout": "assignment_timeout",
    "agent_lost_task": "agent_lost_task",
}


@dataclass(frozen=True, slots=True)
class Reconciliation:
    assignments: list[AssignmentData]
    stops: list[StopData]
    active_count: int
    misses: dict[str, int]


def request_fingerprint(request: TaskCreateRequest) -> str:
    body = request.model_dump(mode="json")
    if body["priority"] == 0:
        del body["priority"]  # keeps the fingerprint of requests stored before priority existed
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _assignment(task: Task) -> AssignmentData:
    return AssignmentData(
        task_id=task.id,
        attempt=task.attempt,
        name=task.name,
        image=task.image,
        command=task.command,
        environment=task.environment,
        cpu_cores=task.req_cpu_cores,
        memory_mib=task.req_memory_mib,
        gpu=task.req_gpu,
        gpu_model=task.req_gpu_model,
        os_type=task.req_os_type.value if task.req_os_type else None,
        timeout_seconds=task.timeout_seconds,
    )


class TaskService:
    """Task lifecycle: submission, the task state machine, agent reports, loss handling."""

    def __init__(
        self, uow_factory: UnitOfWorkFactory, nodes: NodeService, settings: Settings, clock: Clock
    ) -> None:
        self._uow_factory = uow_factory
        self._nodes = nodes
        self._settings = settings
        self._clock = clock

    # -- submission and queries ------------------------------------------------------------

    async def create(
        self, request: TaskCreateRequest, scope: str, idempotency_key: str | None
    ) -> tuple[TaskView, bool]:
        """Persist a task as queued; returns the view and False when an idempotent replay was served."""
        fingerprint = request_fingerprint(request)
        now = self._clock.now()
        now = now.replace(microsecond=now.microsecond // 1000 * 1000)
        resources = request.required_resources
        task = Task(
            id=uuid.uuid4(),
            owner_scope=scope,
            name=request.name,
            task_type=request.task_type,
            image=request.image,
            command=request.command,
            environment=request.environment,
            req_cpu_cores=Decimal(str(resources.cpu_cores)),
            req_memory_mib=resources.memory_mib,
            req_gpu=resources.gpu,
            req_gpu_model=resources.gpu_model,
            req_os_type=resources.os_type,
            timeout_seconds=request.timeout_seconds,
            max_attempts=request.max_attempts,
            priority=request.priority,
            attempt=0,
            run_count=0,
            status=TaskStatus.CREATED,
            idempotency_key=idempotency_key,
            idempotency_hash=fingerprint if idempotency_key else None,
            created_at=now,
            status_changed_at=now,
            updated_at=now,
        )
        async with self._uow_factory() as uow:
            if idempotency_key:
                replay = await self._replay(uow, scope, idempotency_key, fingerprint)
                if replay is not None:
                    return await self._view(uow, replay), False
            try:
                async with uow.session.begin_nested():
                    await uow.tasks.add(task)
            except IntegrityError:
                if not idempotency_key:
                    raise
                replay = await self._replay(uow, scope, idempotency_key, fingerprint)
                if replay is None:
                    raise
                return await self._view(uow, replay), False
            await self._record(
                uow,
                task.id,
                None,
                TaskStatus.CREATED,
                0,
                None,
                TaskEventReason.SUBMITTED.value,
                now,
            )
            uow.add_event(TaskCreated(task.id, task.name))
            queued = await self._transition(
                uow,
                task,
                TaskStatus.QUEUED,
                reason=TaskEventReason.ENQUEUED.value,
                values={},
                now=now,
            )
            await uow.commit()
            return await self._view(uow, queued), True

    async def get(self, task_id: uuid.UUID, scope: str) -> TaskView:
        async with self._uow_factory() as uow:
            task = await uow.tasks.get(task_id)
            if task is None or task.owner_scope != scope:
                raise TaskNotFound()
            return await self._view(uow, task)

    async def list_tasks(
        self,
        *,
        scope: str,
        statuses: Collection[TaskStatus] | None,
        node_id: uuid.UUID | None,
        name: str | None,
        created_after: datetime | None,
        created_before: datetime | None,
        cursor: str | None,
        limit: int,
    ) -> Page[Task]:
        key = self._settings.secret_key.get_secret_value()
        decoded = decode_cursor(cursor, key) if cursor is not None else None
        async with self._uow_factory() as uow:
            rows = await uow.tasks.list_page(
                scope=scope,
                statuses=statuses,
                node_id=node_id,
                name=name,
                created_after=created_after,
                created_before=created_before,
                cursor=decoded,
                limit=limit + 1,
            )
        page = rows[:limit]
        next_cursor = (
            encode_cursor(page[-1].created_at, page[-1].id, key) if len(rows) > limit else None
        )
        return Page(items=page, next_cursor=next_cursor)

    async def allocations_for_nodes(
        self, node_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, AllocationData]:
        async with self._uow_factory() as uow:
            reserved = await uow.tasks.reserved_for_nodes(node_ids)
        return {
            node_id: AllocationData(
                reserved_cpu_cores=reserved.get(node_id, _NO_RESERVATION).cpu_cores,
                reserved_memory_mib=reserved.get(node_id, _NO_RESERVATION).memory_mib,
                gpu_reserved=reserved.get(node_id, _NO_RESERVATION).gpu,
                active_tasks=reserved.get(node_id, _NO_RESERVATION).active_tasks,
            )
            for node_id in node_ids
        }

    async def active_task_ids(self, node_id: uuid.UUID) -> list[uuid.UUID]:
        async with self._uow_factory() as uow:
            return [task.id for task in await uow.tasks.list_active_for_node(node_id)]

    @staticmethod
    async def active_count(uow: UnitOfWork, node_id: uuid.UUID) -> int:
        return len(await uow.tasks.list_active_for_node(node_id))

    async def load(
        self,
        uow: UnitOfWork,
        task_id: uuid.UUID,
        *,
        scope: str | None = None,
        for_update: bool = False,
    ) -> Task:
        task = await uow.tasks.get(task_id, for_update=for_update)
        if task is None or (scope is not None and task.owner_scope != scope):
            raise TaskNotFound()
        return task

    async def add_log_tally(
        self, uow: UnitOfWork, task_id: uuid.UUID, *, entries: int, byte_count: int, truncated: bool
    ) -> None:
        await uow.tasks.add_log_tally(
            task_id, entries=entries, byte_count=byte_count, truncated=truncated
        )

    # -- scheduler integration -------------------------------------------------------------

    async def assign(
        self,
        task_id: uuid.UUID,
        node_id: uuid.UUID,
        decision: PlacementDecision,
        record: PlacementRecord | None = None,
    ) -> TaskView:
        """Commit a placement: re-validate hard constraints under a node lock, then queued to assigned.

        With a `record` the placement history and scheduler events join the same transaction.
        """
        now = self._clock.now()
        async with self._uow_factory() as uow:
            node = await self._nodes.lock(uow, node_id)
            task = await uow.tasks.get(task_id, for_update=True)
            if task is None or task.owner_scope != node.owner_scope:
                raise TaskNotFound()
            if task.status is not TaskStatus.QUEUED:
                raise InvalidStateTransition(task.status.value)
            if decision.outcome != "placed" or decision.node_id != node_id:
                raise PlacementConflict(["decision_node_mismatch"])
            reserved = (await uow.tasks.reserved_for_nodes([node_id])).get(node_id, _NO_RESERVATION)
            violations = placement_violations(
                NodeFacts(
                    node.status,
                    node.docker_available,
                    node.os_type,
                    node.cpu_cores,
                    node.ram_total_mib,
                    node.gpu_present,
                    node.gpu_model,
                ),
                reserved,
                Requirements(
                    task.req_cpu_cores,
                    task.req_memory_mib,
                    task.req_gpu,
                    task.req_gpu_model,
                    task.req_os_type,
                ),
                self._settings.scheduler_allocatable_fraction,
                require_docker=self._settings.scheduler_require_container_runtime,
            )
            if violations:
                raise PlacementConflict(violations)
            placement = decision.as_json()
            assigned = await self._transition(
                uow,
                task,
                TaskStatus.ASSIGNED,
                reason=TaskEventReason.PLACED.value,
                values={
                    "attempt": task.attempt + 1,
                    "assigned_node_id": node_id,
                    "placement": placement,
                    "status_reason": None,
                },
                now=now,
                node_id=node_id,
                detail=placement,
            )
            await self._nodes.set_activity(uow, node_id, reserved.active_tasks + 1)
            if record is not None:
                await self._record_placement(uow, assigned, node, decision, record, now)
            await uow.commit()
            return await self._view(uow, assigned)

    async def record_unschedulable(
        self,
        task_id: uuid.UUID,
        decision: PlacementDecision,
        record: PlacementRecord | None = None,
    ) -> bool:
        """Remember why a queued task could not be placed; the task stays queued."""
        reason = "no_feasible_node" if decision.candidates else "no_nodes_registered"
        now = self._clock.now()
        async with self._uow_factory() as uow:
            changed = await uow.tasks.compare_and_set(
                task_id,
                TaskStatus.QUEUED,
                {"status_reason": reason, "placement": decision.as_json(), "updated_at": now},
            )
            task = await uow.tasks.get(task_id)
            if changed and record is not None and task is not None:
                await uow.placement_history.add(
                    decision_id=record.decision_id,
                    task_id=task_id,
                    node_id=None,
                    node_hostname=None,
                    attempt=task.attempt,
                    outcome=PlacementOutcome.UNSCHEDULABLE,
                    trigger=ScheduleTrigger(record.trigger),
                    score=None,
                    strategy=decision.strategy,
                    reason=record.reason,
                    candidate_count=record.candidate_count,
                    explanation=record.explanation,
                    scheduler_version=record.scheduler_version,
                    decided_at=now,
                )
                await uow.scheduler_events.add(
                    SchedulerEventType.PLACEMENT_FAILED,
                    task_id=task_id,
                    node_id=None,
                    detail={"reason": record.reason, "decision_id": str(record.decision_id)},
                    occurred_at=now,
                )
                uow.add_event(PlacementFailed(task_id, record.reason, record.decision_id))
            await uow.commit()
        return changed

    async def find(self, task_id: uuid.UUID) -> Task | None:
        async with self._uow_factory() as uow:
            return await uow.tasks.get(task_id)

    async def active_tasks(self) -> list[Task]:
        """Every assigned or running task (the failover scan)."""
        async with self._uow_factory() as uow:
            return await uow.tasks.list_active()

    async def queued_tasks(self, limit: int) -> list[Task]:
        async with self._uow_factory() as uow:
            return await uow.tasks.list_queued(limit)

    async def pending_start_counts(self, node_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
        async with self._uow_factory() as uow:
            return await uow.tasks.pending_start_counts(node_ids)

    async def failover_task(
        self,
        task_id: uuid.UUID,
        *,
        cause: str,
        detail: dict[str, Any] | None = None,
        allow_running: bool = False,
    ) -> bool:
        """Put an assigned (or, with retry budget left, running) task back in the queue for another node.

        Returns False when the task is no longer eligible, so concurrent recovery is harmless.
        """
        now = self._clock.now()
        async with self._uow_factory() as uow:
            probe = await uow.tasks.get(task_id)
            if probe is None or probe.assigned_node_id is None:
                return False
            node = await self._nodes.lock(uow, probe.assigned_node_id)
            task = await uow.tasks.get(task_id, for_update=True)
            if task is None or task.assigned_node_id != node.id:
                return False
            if task.status is TaskStatus.RUNNING:
                if not allow_running or task.run_count >= task.max_attempts:
                    return False
            elif task.status is not TaskStatus.ASSIGNED:
                return False
            await self._requeue_for_failover(uow, task, node.id, cause, now, detail or {})
            await self._nodes.set_activity(uow, node.id, await self.active_count(uow, node.id))
            await uow.commit()
        return True

    # -- reports from agents ---------------------------------------------------------------

    def authorize_report(self, task: Task, node_id: uuid.UUID, attempt: int) -> None:
        """Fencing: only the node holding the task's current attempt may report on it."""
        if attempt != task.attempt or task.assigned_node_id is None:
            raise StaleAttempt()
        if task.assigned_node_id != node_id:
            raise Forbidden("The task is assigned to another node")

    async def started(
        self, task_id: uuid.UUID, node_id: uuid.UUID, request: TaskStartedRequest
    ) -> TaskStatus:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await self._nodes.lock(uow, node_id)
            task = await uow.tasks.get(task_id, for_update=True)
            if task is None:
                raise TaskNotFound()
            self.authorize_report(task, node_id, request.attempt)
            if task.status is TaskStatus.RUNNING:
                return TaskStatus.RUNNING
            if task.status is not TaskStatus.ASSIGNED:
                raise InvalidStateTransition(task.status.value)
            await self._transition(
                uow,
                task,
                TaskStatus.RUNNING,
                reason=TaskEventReason.STARTED.value,
                values={"run_count": task.run_count + 1, "started_at": now},
                now=now,
                node_id=node_id,
            )
            await uow.commit()
        return TaskStatus.RUNNING

    async def finish(
        self, task_id: uuid.UUID, node_id: uuid.UUID, request: TaskResultRequest
    ) -> TaskStatus:
        now = self._clock.now()
        reason = request.termination_reason
        async with self._uow_factory() as uow:
            await self._nodes.lock(uow, node_id)
            task = await uow.tasks.get(task_id, for_update=True)
            if task is None:
                raise TaskNotFound()
            self.authorize_report(task, node_id, request.attempt)
            if task.status in TERMINAL_TASK_STATUSES:
                stored = await uow.results.get_by_task(task_id)
                if (
                    stored is not None
                    and stored.termination_reason is reason
                    and stored.exit_code == request.exit_code
                    and stored.error_message == request.error_message
                    and stored.duration_seconds == request.duration_seconds_db
                ):
                    return task.status
                raise InvalidStateTransition(task.status.value)
            allowed = (
                {TaskStatus.ASSIGNED, TaskStatus.RUNNING}
                if reason in START_FAILURE_REASONS
                else {TaskStatus.RUNNING}
            )
            if task.status not in allowed:
                raise InvalidStateTransition(task.status.value)
            if (
                reason in START_FAILURE_REASONS
                and self._settings.failover_reschedule_start_failures
                and task.attempt < self._settings.failover_max_assignments
            ):
                await self._requeue_for_failover(
                    uow,
                    task,
                    node_id,
                    "execution_failure",
                    now,
                    {"termination_reason": reason.value, "error_message": request.error_message},
                )
                await self._nodes.set_activity(uow, node_id, await self.active_count(uow, node_id))
                await uow.commit()
                return TaskStatus.QUEUED
            success = reason is TerminationReason.EXITED and request.exit_code == 0
            target = TaskStatus.SUCCESS if success else TaskStatus.FAILED
            await self._transition(
                uow,
                task,
                target,
                reason=(TaskEventReason.COMPLETED if success else TaskEventReason.FAILED).value,
                values={
                    "completed_at": now,
                    "status_reason": None if success else reason.value,
                },
                now=now,
                node_id=node_id,
            )
            placement = await uow.placement_history.latest_for_task(task.id)
            await uow.results.add(
                ExecutionResult(
                    task_id=task.id,
                    node_id=node_id,
                    attempt=task.attempt,
                    termination_reason=reason,
                    exit_code=request.exit_code,
                    success=success,
                    duration_seconds=request.duration_seconds_db,
                    error_message=request.error_message,
                    output_location=f"/tasks/{task.id}/logs",
                    failure_category=request.failure_category,
                    retryable=request.retryable,
                    recovery=request.recovery,
                    output_bytes=request.output_bytes,
                    container_metadata=(
                        request.container.model_dump(mode="json", exclude_none=True)
                        if request.container is not None
                        else None
                    ),
                    placement_id=placement.id
                    if placement is not None and placement.node_id == node_id
                    else None,
                    created_at=now,
                )
            )
            remaining = len(await uow.tasks.list_active_for_node(node_id))
            await self._nodes.set_activity(uow, node_id, remaining)
            await uow.commit()
        return target

    # -- heartbeat reconciliation and node loss ----------------------------------------------

    async def reconcile(
        self,
        uow: UnitOfWork,
        node: Node,
        reported: Sequence[ActiveTaskRef],
        previous_misses: dict[str, int] | None,
    ) -> Reconciliation:
        """Compare what the agent runs with what the coordinator expects (system design, reconciliation)."""
        expected = {task.id: task for task in await uow.tasks.list_active_for_node(node.id)}
        reported_attempts = {(ref.task_id, ref.attempt) for ref in reported}
        others = await uow.tasks.get_many(
            {task_id for task_id, _ in reported_attempts if task_id not in expected}
        )
        stops: list[StopData] = []
        for task_id, attempt in sorted(reported_attempts):
            current = expected.get(task_id)
            if current is not None:
                if current.attempt != attempt:
                    stops.append(StopData(task_id, attempt, "stale_attempt"))
                continue
            other = others.get(task_id)
            if other is None or other.owner_scope != node.owner_scope:
                stops.append(StopData(task_id, attempt, "unknown_task"))
            elif other.status in TERMINAL_TASK_STATUSES:
                reason = "run_timeout" if other.status_reason == "run_timeout" else "finished"
                stops.append(StopData(task_id, attempt, reason))
            else:
                stops.append(StopData(task_id, attempt, "stale_attempt"))
        misses: dict[str, int] = {}
        now = self._clock.now()
        protected_since = now - timedelta(
            seconds=2 * self._settings.agent_heartbeat_interval_seconds
        )
        if previous_misses is not None and node.status is not NodeStatus.OFFLINE:
            for task in list(expected.values()):
                if (
                    task.status is not TaskStatus.RUNNING
                    or task.started_at is None
                    or task.started_at > protected_since
                    or (task.id, task.attempt) in reported_attempts
                ):
                    continue
                key = f"{task.id}:{task.attempt}"
                count = previous_misses.get(key, 0) + 1
                if count < self._settings.tasks_agent_lost_missed_heartbeats:
                    misses[key] = count
                elif await self._recover_task(uow, task, node, now, missing=True):
                    del expected[task.id]
        assignments = [
            _assignment(task) for task in expected.values() if task.status is TaskStatus.ASSIGNED
        ]
        return Reconciliation(assignments, stops, len(expected), misses)

    async def recover_once(self) -> int:
        recovered = 0
        after = None
        while True:
            async with self._uow_factory() as uow:
                if not await uow.try_advisory_xact_lock(0x44564D02):
                    return recovered
                page = await uow.tasks.active_nodes(after, limit=32)
                if not page:
                    return recovered
                now = self._clock.now()
                for node_id in page:
                    node = await self._nodes.lock(uow, node_id)
                    for task in await uow.tasks.list_active_for_node(node_id):
                        recovered += await self._recover_task(uow, task, node, now)
                    await self._nodes.set_activity(
                        uow, node_id, await self.active_count(uow, node_id)
                    )
                await uow.commit()
                after = page[-1]

    async def _recover_task(
        self, uow: UnitOfWork, task: Task, node: Node, now: datetime, *, missing: bool = False
    ) -> bool:
        decision = recovery_decision(
            task,
            node,
            now,
            assignment_timeout=self._settings.tasks_assignment_timeout_seconds,
            loss_grace=self._settings.tasks_node_lost_grace_seconds,
            timeout_grace=self._settings.tasks_run_timeout_grace_seconds,
            missing=missing,
        )
        if decision is None:
            return False
        target, reason, termination = decision
        values = (
            {"assigned_node_id": None, "started_at": None}
            if termination is None
            else {"completed_at": now}
        )
        await self._transition(
            uow,
            task,
            target,
            reason=reason,
            values={**values, "status_reason": reason},
            now=now,
            node_id=node.id,
        )
        if target is TaskStatus.QUEUED:
            await self._note_failover(uow, task, node.id, _FAILOVER_CAUSES.get(reason, reason), now)
        if termination is not None:
            await uow.results.add(
                ExecutionResult(
                    task_id=task.id,
                    node_id=node.id,
                    attempt=task.attempt,
                    termination_reason=termination,
                    exit_code=None,
                    success=False,
                    duration_seconds=None,
                    output_location=f"/tasks/{task.id}/logs",
                    created_at=now,
                )
            )
        return True

    async def requeue_assigned_for_node(self, uow: UnitOfWork, node_id: uuid.UUID) -> int:
        """Tasks that never started on a lost node go back to the queue without using retry budget."""
        now = self._clock.now()
        requeued = 0
        for task in await uow.tasks.list_active_for_node(node_id):
            if task.status is not TaskStatus.ASSIGNED:
                continue
            await self._transition(
                uow,
                task,
                TaskStatus.QUEUED,
                reason=TaskEventReason.NODE_LOST.value,
                values={"assigned_node_id": None},
                now=now,
                node_id=node_id,
            )
            await self._note_failover(uow, task, node_id, "node_offline", now)
            requeued += 1
        return requeued

    # -- internals -------------------------------------------------------------------------

    async def _note_failover(
        self,
        uow: UnitOfWork,
        task: Task,
        node_id: uuid.UUID,
        cause: str,
        now: datetime,
        detail: dict[str, Any] | None = None,
    ) -> None:
        await uow.scheduler_events.add(
            SchedulerEventType.FAILOVER_TRIGGERED,
            task_id=task.id,
            node_id=node_id,
            detail={"cause": cause, "attempt": task.attempt, **(detail or {})},
            occurred_at=now,
        )
        uow.add_event(FailoverTriggered(task.id, node_id, cause))

    async def _requeue_for_failover(
        self,
        uow: UnitOfWork,
        task: Task,
        node_id: uuid.UUID,
        cause: str,
        now: datetime,
        detail: dict[str, Any],
    ) -> None:
        """The `reassigning` step: back to queued without the failed node, ready for the scheduler."""
        await self._transition(
            uow,
            task,
            TaskStatus.QUEUED,
            reason=REASSIGNING,
            values={"assigned_node_id": None, "started_at": None, "status_reason": REASSIGNING},
            now=now,
            node_id=node_id,
            detail={"cause": cause, **detail},
        )
        await self._note_failover(uow, task, node_id, cause, now, detail)

    async def _record_placement(
        self,
        uow: UnitOfWork,
        task: Task,
        node: Node,
        decision: PlacementDecision,
        record: PlacementRecord,
        now: datetime,
    ) -> None:
        await uow.placement_history.add(
            decision_id=record.decision_id,
            task_id=task.id,
            node_id=node.id,
            node_hostname=node.hostname,
            attempt=task.attempt,
            outcome=PlacementOutcome.PLACED,
            trigger=ScheduleTrigger(record.trigger),
            score=decision.score,
            strategy=decision.strategy,
            reason=record.reason,
            candidate_count=record.candidate_count,
            explanation=record.explanation,
            scheduler_version=record.scheduler_version,
            decided_at=now,
        )
        detail = {"decision_id": str(record.decision_id), "score": decision.score}
        await uow.scheduler_events.add(
            SchedulerEventType.PLACEMENT_SELECTED,
            task_id=task.id,
            node_id=node.id,
            detail=detail,
            occurred_at=now,
        )
        uow.add_event(
            PlacementSelected(
                task.id,
                node.id,
                node.hostname,
                float(decision.score or 0.0),
                decision.strategy,
                record.trigger,
                record.decision_id,
            )
        )
        if record.trigger == ScheduleTrigger.RESCHEDULE.value:
            since = now - timedelta(seconds=self._settings.failover_failure_window_seconds)
            previous = (await uow.scheduler_events.failed_nodes_for_tasks([task.id], since)).get(
                task.id, set()
            )
            await uow.scheduler_events.add(
                SchedulerEventType.TASK_REASSIGNED,
                task_id=task.id,
                node_id=node.id,
                detail={**detail, "previous_node_ids": sorted(str(item) for item in previous)},
                occurred_at=now,
            )
            uow.add_event(
                TaskReassigned(
                    task.id, node.id, task.attempt, tuple(sorted(str(item) for item in previous))
                )
            )

    async def _replay(self, uow: UnitOfWork, scope: str, key: str, fingerprint: str) -> Task | None:
        existing = await uow.tasks.find_by_idempotency_key(scope, key)
        if existing is None:
            return None
        if existing.idempotency_hash != fingerprint:
            raise IdempotencyKeyReused()
        return existing

    async def _view(self, uow: UnitOfWork, task: Task) -> TaskView:
        return TaskView(
            task=task,
            result=await uow.results.get_by_task(task.id),
            events=list(await uow.task_events.list_for_task(task.id)),
        )

    async def _record(
        self,
        uow: UnitOfWork,
        task_id: uuid.UUID,
        from_status: TaskStatus | None,
        to_status: TaskStatus,
        attempt: int,
        node_id: uuid.UUID | None,
        reason: str,
        now: datetime,
        detail: dict[str, Any] | None = None,
    ) -> None:
        await uow.task_events.add(
            TaskEvent(
                task_id=task_id,
                node_id=node_id,
                from_status=from_status,
                to_status=to_status,
                attempt=attempt,
                reason=reason,
                detail=detail,
                occurred_at=now,
            )
        )

    async def _transition(
        self,
        uow: UnitOfWork,
        task: Task,
        target: TaskStatus,
        *,
        reason: str,
        values: dict[str, Any],
        now: datetime,
        node_id: uuid.UUID | None = None,
        detail: dict[str, Any] | None = None,
    ) -> Task:
        """One compare-and-set update plus its `task_events` row (state machine, DM-0016)."""
        ensure_task_transition(task.status, target)
        changed = await uow.tasks.compare_and_set(
            task.id,
            task.status,
            {**values, "status": target, "status_changed_at": now, "updated_at": now},
        )
        if not changed:
            current = await uow.tasks.get(task.id)
            raise InvalidStateTransition(current.status.value if current else "unknown")
        attempt = int(values.get("attempt", task.attempt))
        await self._record(uow, task.id, task.status, target, attempt, node_id, reason, now, detail)
        uow.add_event(
            TaskTransitioned(task.id, task.status.value, target.value, attempt, reason, node_id)
        )
        refreshed = await uow.tasks.get(task.id)
        if refreshed is None:
            raise RuntimeError("task disappeared during a transition")
        return refreshed
