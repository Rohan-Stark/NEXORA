import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from nexora_coordinator.core.clock import Clock
from nexora_coordinator.core.config import Settings
from nexora_coordinator.core.exceptions import ValidationFailed
from nexora_coordinator.database.unit_of_work import UnitOfWorkFactory
from nexora_coordinator.domain.enums import (
    NodeStatus,
    OsType,
    PlacementOutcome,
    TaskStatus,
)
from nexora_coordinator.domain.models import Node, Task
from nexora_coordinator.services.heartbeat_service import HeartbeatService

ALLOWED_BUCKET_MINUTES = (5, 10, 15, 30, 60, 180, 360, 1440)
MAX_BUCKETS = 200
RECOVERY_WINDOW_MINUTES = 30
LIST_LIMIT = 20
LIVE_NODE_LIMIT = 1000


@dataclass(frozen=True, slots=True)
class NodeCounts:
    total: int
    online: int
    busy: int
    offline: int
    gpu: int
    stale: int


@dataclass(frozen=True, slots=True)
class TaskCounts:
    total: int
    created: int
    queued: int
    assigned: int
    running: int
    success: int
    failed: int


@dataclass(frozen=True, slots=True)
class Capacity:
    total: float
    online: float
    reserved: float
    available: float


@dataclass(frozen=True, slots=True)
class GpuCapacity:
    total: int
    online: int
    reserved: int


@dataclass(frozen=True, slots=True)
class ResourceTotals:
    cpu_cores: Capacity
    memory_mib: Capacity
    gpu_nodes: GpuCapacity


@dataclass(frozen=True, slots=True)
class Liveness:
    heartbeat_interval_seconds: int
    offline_after_seconds: int
    stale_after_seconds: int


@dataclass(frozen=True, slots=True)
class ActivityBucket:
    start: datetime
    created: int
    succeeded: int
    failed: int
    placed: int
    unschedulable: int


@dataclass(frozen=True, slots=True)
class NodeBrief:
    id: UUID
    hostname: str
    os_type: OsType
    status: NodeStatus
    registered_at: datetime
    last_seen_at: datetime
    status_changed_at: datetime


@dataclass(frozen=True, slots=True)
class FinishedTask:
    id: UUID
    name: str
    status: TaskStatus
    status_reason: str | None
    node_id: UUID | None
    node_hostname: str | None
    started_at: datetime | None
    completed_at: datetime
    duration_seconds: float | None


@dataclass(frozen=True, slots=True)
class PlacementBrief:
    id: UUID
    task_id: UUID
    task_name: str
    node_id: UUID | None
    node_hostname: str | None
    outcome: PlacementOutcome
    score: float | None
    reason: str
    decided_at: datetime


@dataclass(frozen=True, slots=True)
class RecentActivity:
    registrations: list[NodeBrief]
    executions: list[FinishedTask]
    failures: list[FinishedTask]
    placements: list[PlacementBrief]


@dataclass(frozen=True, slots=True)
class ClusterSummaryData:
    generated_at: datetime
    window_hours: int
    bucket_minutes: int
    nodes: NodeCounts
    tasks: TaskCounts
    resources: ResourceTotals
    liveness: Liveness
    activity: list[ActivityBucket]
    unresponsive_nodes: list[NodeBrief]
    stale_nodes: list[NodeBrief]
    recovered_nodes: list[NodeBrief]
    recent: RecentActivity


def _brief(node: Node, last_seen_at: datetime | None = None) -> NodeBrief:
    return NodeBrief(
        id=node.id,
        hostname=node.hostname,
        os_type=node.os_type,
        status=node.status,
        registered_at=node.registered_at,
        last_seen_at=last_seen_at or node.last_seen_at,
        status_changed_at=node.status_changed_at,
    )


def _finished(task: Task, hostname: str | None) -> FinishedTask:
    assert task.completed_at is not None  # noqa: S101 - the query selects finished tasks only
    duration = (task.completed_at - task.started_at).total_seconds() if task.started_at else None
    return FinishedTask(
        id=task.id,
        name=task.name,
        status=task.status,
        status_reason=task.status_reason,
        node_id=task.assigned_node_id,
        node_hostname=hostname,
        started_at=task.started_at,
        completed_at=task.completed_at,
        duration_seconds=None if duration is None else round(duration, 3),
    )


class ClusterSummaryService:
    """One aggregated read of the cluster for the operations console (counts, capacity, trends, recent events)."""

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        heartbeats: HeartbeatService,
        settings: Settings,
        clock: Clock,
    ) -> None:
        self._uow_factory = uow_factory
        self._heartbeats = heartbeats
        self._settings = settings
        self._clock = clock

    async def summary(
        self, scope: str, *, window_hours: int, bucket_minutes: int, recent: int
    ) -> ClusterSummaryData:
        if bucket_minutes not in ALLOWED_BUCKET_MINUTES:
            raise ValidationFailed(
                field="bucket_minutes",
                problem=f"must be one of {', '.join(str(v) for v in ALLOWED_BUCKET_MINUTES)}",
            )
        if math.ceil(window_hours * 60 / bucket_minutes) > MAX_BUCKETS:
            raise ValidationFailed(
                field="bucket_minutes",
                problem=f"window_hours / bucket_minutes would exceed {MAX_BUCKETS} buckets",
            )
        now = self._clock.now()
        interval = self._settings.agent_heartbeat_interval_seconds
        stale_after = 2 * interval
        bucket_seconds = bucket_minutes * 60
        count = math.ceil(window_hours * 3600 / bucket_seconds)
        last_start = math.floor(now.timestamp() / bucket_seconds) * bucket_seconds
        starts = [last_start - bucket_seconds * (count - 1 - index) for index in range(count)]
        since = datetime.fromtimestamp(starts[0], UTC)

        async with self._uow_factory() as uow:
            stats = uow.cluster_stats
            node_rows = await stats.node_stats(scope)
            task_counts = await stats.task_counts(scope)
            reserved_cpu, reserved_memory, reserved_gpu = await stats.reserved_on_live_nodes(scope)
            live = await stats.live_nodes(scope, LIVE_NODE_LIMIT)
            offline = await stats.offline_nodes(scope, LIST_LIMIT)
            recovered = await stats.recovered_nodes(
                scope, now - timedelta(minutes=RECOVERY_WINDOW_MINUTES), stale_after, LIST_LIMIT
            )
            registrations = await stats.recent_nodes(scope, recent)
            finished = await stats.recent_finished(scope, recent, failed_only=False)
            failures = await stats.recent_finished(scope, recent, failed_only=True)
            placements = await stats.recent_placements(scope, recent)
            created_rows = await stats.task_buckets(scope, Task.created_at, since, bucket_seconds)
            done_rows = await stats.task_buckets(scope, Task.completed_at, since, bucket_seconds)
            placed_rows = await stats.placement_buckets(scope, since, bucket_seconds)

        # Postgres only records last_seen_at every liveness_persist_interval; the live heartbeat time is fresher.
        latest = await self._heartbeats.latest_metrics(live)
        cutoff = now - timedelta(seconds=stale_after)
        last_seen = {
            node.id: max(node.last_seen_at, latest[node.id].recorded_at)
            if node.id in latest
            else node.last_seen_at
            for node in live
        }
        stale_all = sorted(
            (node for node in live if last_seen[node.id] < cutoff), key=lambda n: last_seen[n.id]
        )
        stale = stale_all[:LIST_LIMIT]
        stale_total = len(stale_all)

        return ClusterSummaryData(
            generated_at=now,
            window_hours=window_hours,
            bucket_minutes=bucket_minutes,
            nodes=self._nodes(node_rows, stale_total),
            tasks=self._tasks(task_counts),
            resources=self._resources(node_rows, reserved_cpu, reserved_memory, reserved_gpu),
            liveness=Liveness(
                heartbeat_interval_seconds=interval,
                offline_after_seconds=self._settings.liveness_offline_after_seconds,
                stale_after_seconds=stale_after,
            ),
            activity=self._activity(starts, created_rows, done_rows, placed_rows),
            unresponsive_nodes=[_brief(node) for node in offline],
            stale_nodes=[_brief(node, last_seen[node.id]) for node in stale],
            recovered_nodes=[_brief(node) for node in recovered],
            recent=RecentActivity(
                registrations=[_brief(node) for node in registrations],
                executions=[_finished(row[0], row[1]) for row in finished],
                failures=[_finished(row[0], row[1]) for row in failures],
                placements=[
                    PlacementBrief(
                        id=row[0],
                        task_id=row[1],
                        task_name=row[2],
                        node_id=row[3],
                        node_hostname=row[4],
                        outcome=row[5],
                        score=None if row[6] is None else float(row[6]),
                        reason=row[7],
                        decided_at=row[8],
                    )
                    for row in placements
                ],
            ),
        )

    @staticmethod
    def _nodes(rows: Any, stale: int) -> NodeCounts:
        by_status = {row[0]: row for row in rows}

        def count(status: NodeStatus) -> int:
            return int(by_status[status][1]) if status in by_status else 0

        return NodeCounts(
            total=sum(int(row[1]) for row in rows),
            online=count(NodeStatus.ONLINE),
            busy=count(NodeStatus.BUSY),
            offline=count(NodeStatus.OFFLINE),
            gpu=sum(int(row[4]) for row in rows),
            stale=stale,
        )

    @staticmethod
    def _tasks(counts: dict[TaskStatus, int]) -> TaskCounts:
        return TaskCounts(
            total=sum(counts.values()),
            created=counts.get(TaskStatus.CREATED, 0),
            queued=counts.get(TaskStatus.QUEUED, 0),
            assigned=counts.get(TaskStatus.ASSIGNED, 0),
            running=counts.get(TaskStatus.RUNNING, 0),
            success=counts.get(TaskStatus.SUCCESS, 0),
            failed=counts.get(TaskStatus.FAILED, 0),
        )

    @staticmethod
    def _resources(
        rows: Any, reserved_cpu: Decimal, reserved_memory: int, reserved_gpu: int
    ) -> ResourceTotals:
        total_cpu = sum(int(row[2]) for row in rows)
        total_memory = sum(int(row[3]) for row in rows)
        total_gpu = sum(int(row[4]) for row in rows)
        live = [row for row in rows if row[0] is not NodeStatus.OFFLINE]
        online_cpu = sum(int(row[2]) for row in live)
        online_memory = sum(int(row[3]) for row in live)
        online_gpu = sum(int(row[4]) for row in live)
        cpu_reserved = float(reserved_cpu)
        return ResourceTotals(
            cpu_cores=Capacity(
                total=float(total_cpu),
                online=float(online_cpu),
                reserved=cpu_reserved,
                available=max(0.0, online_cpu - cpu_reserved),
            ),
            memory_mib=Capacity(
                total=float(total_memory),
                online=float(online_memory),
                reserved=float(reserved_memory),
                available=max(0.0, online_memory - reserved_memory),
            ),
            gpu_nodes=GpuCapacity(total=total_gpu, online=online_gpu, reserved=reserved_gpu),
        )

    @staticmethod
    def _activity(starts: list[int], created: Any, done: Any, placed: Any) -> list[ActivityBucket]:
        table: dict[int, dict[str, int]] = {
            start: {"created": 0, "succeeded": 0, "failed": 0, "placed": 0, "unschedulable": 0}
            for start in starts
        }
        for bucket, _status, total in created:
            if int(bucket) in table:
                table[int(bucket)]["created"] += int(total)
        for bucket, status, total in done:
            if int(bucket) in table and status is TaskStatus.SUCCESS:
                table[int(bucket)]["succeeded"] += int(total)
            elif int(bucket) in table and status is TaskStatus.FAILED:
                table[int(bucket)]["failed"] += int(total)
        for bucket, outcome, total in placed:
            if int(bucket) in table:
                key = "placed" if outcome is PlacementOutcome.PLACED else "unschedulable"
                table[int(bucket)][key] += int(total)
        return [
            ActivityBucket(start=datetime.fromtimestamp(start, UTC), **table[start])
            for start in starts
        ]
