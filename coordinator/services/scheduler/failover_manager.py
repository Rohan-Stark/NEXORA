import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from nexora_coordinator.core.clock import Clock
from nexora_coordinator.core.config import Settings
from nexora_coordinator.core.logger import get_logger
from nexora_coordinator.domain.enums import NodeStatus, TaskStatus
from nexora_coordinator.domain.models import Node
from nexora_coordinator.services.heartbeat_service import HeartbeatService
from nexora_coordinator.services.node_service import NodeService
from nexora_coordinator.services.scheduler.enums import FailoverCause
from nexora_coordinator.services.task_service import TaskService

_log = get_logger(__name__)
_SILENCE_CAUSES = frozenset({FailoverCause.NODE_OFFLINE, FailoverCause.HEARTBEAT_TIMEOUT})


@dataclass(frozen=True, slots=True)
class FailoverFinding:
    """A task that should move off its node, and why."""

    task_id: uuid.UUID
    node_id: uuid.UUID
    task_status: TaskStatus
    cause: FailoverCause
    allow_running: bool
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FailoverThresholds:
    heartbeat_timeout_seconds: float
    running_grace_seconds: float
    require_container_runtime: bool

    @classmethod
    def from_settings(cls, settings: Settings) -> "FailoverThresholds":
        return cls(
            heartbeat_timeout_seconds=float(settings.failover_heartbeat_timeout_seconds),
            running_grace_seconds=float(settings.failover_running_grace_seconds),
            require_container_runtime=settings.scheduler_require_container_runtime,
        )


def classify_node(
    status: NodeStatus,
    heartbeat_age_seconds: float | None,
    docker_available: bool,
    thresholds: FailoverThresholds,
) -> FailoverCause | None:
    """Why a node can no longer be trusted with tasks, or None when it is healthy."""
    if status is NodeStatus.OFFLINE:
        return FailoverCause.NODE_OFFLINE
    if (
        heartbeat_age_seconds is not None
        and heartbeat_age_seconds > thresholds.heartbeat_timeout_seconds
    ):
        return FailoverCause.HEARTBEAT_TIMEOUT
    if thresholds.require_container_runtime and not docker_available:
        return FailoverCause.NODE_UNHEALTHY
    return None


def failover_decision(
    task_status: TaskStatus,
    cause: FailoverCause,
    heartbeat_age_seconds: float | None,
    thresholds: FailoverThresholds,
) -> tuple[bool, bool]:
    """(move the task now, the task may be running).

    A task that has not started moves at once for any cause. A running task is only moved when the node
    has been silent for the grace period; the retry budget is checked when the move is committed.
    """
    if task_status is TaskStatus.ASSIGNED:
        return True, False
    if task_status is TaskStatus.RUNNING and cause in _SILENCE_CAUSES:
        silent = heartbeat_age_seconds if heartbeat_age_seconds is not None else float("inf")
        return silent >= thresholds.running_grace_seconds, True
    return False, False


class FailoverManager:
    """Detects unhealthy nodes and moves their tasks back to the queue for the next-best node.

    The move itself is a state transition (`assigned`/`running` to `queued`, reason `reassigning`)
    plus a `failover_triggered` scheduler event; the scheduler then places the task, avoiding the
    node it came from (DM-0036).
    """

    def __init__(
        self,
        tasks: TaskService,
        nodes: NodeService,
        heartbeats: HeartbeatService,
        settings: Settings,
        clock: Clock,
    ) -> None:
        self._tasks = tasks
        self._nodes = nodes
        self._heartbeats = heartbeats
        self._clock = clock
        self._thresholds = FailoverThresholds.from_settings(settings)

    async def detect(self) -> list[FailoverFinding]:
        """Read-only scan of every active task against the health of its node."""
        active = await self._tasks.active_tasks()
        if not active:
            return []
        by_node: dict[uuid.UUID, list[Any]] = defaultdict(list)
        for task in active:
            if task.assigned_node_id is not None:
                by_node[task.assigned_node_id].append(task)
        nodes = await self._nodes.nodes_by_ids(list(by_node))
        metrics = await self._heartbeats.latest_metrics(list(nodes.values()))
        now = self._clock.now()
        findings: list[FailoverFinding] = []
        for node_id, tasks in by_node.items():
            node = nodes.get(node_id)
            if node is None:
                continue
            age = self._heartbeat_age(node, metrics.get(node_id), now)
            cause = classify_node(node.status, age, node.docker_available, self._thresholds)
            if cause is None:
                continue
            for task in tasks:
                move, allow_running = failover_decision(task.status, cause, age, self._thresholds)
                if move:
                    findings.append(
                        FailoverFinding(
                            task_id=task.id,
                            node_id=node_id,
                            task_status=task.status,
                            cause=cause,
                            allow_running=allow_running,
                            detail={
                                "node_status": node.status.value,
                                "heartbeat_age_seconds": None if age is None else round(age, 1),
                                "hostname": node.hostname,
                            },
                        )
                    )
        return findings

    async def run_once(self) -> list[uuid.UUID]:
        """Apply every finding; returns the tasks that were moved back to the queue."""
        moved: list[uuid.UUID] = []
        for finding in await self.detect():
            changed = await self._tasks.failover_task(
                finding.task_id,
                cause=finding.cause.value,
                detail=finding.detail,
                allow_running=finding.allow_running,
            )
            if changed:
                moved.append(finding.task_id)
                _log.warning(
                    "failover_triggered",
                    task_id=str(finding.task_id),
                    node_id=str(finding.node_id),
                    cause=finding.cause.value,
                    task_status=finding.task_status.value,
                )
        return moved

    @staticmethod
    def _heartbeat_age(node: Node, metrics: Any, now: datetime) -> float | None:
        seen = node.last_seen_at
        if metrics is not None and metrics.recorded_at > seen:
            seen = metrics.recorded_at
        return max(0.0, (now - seen).total_seconds())
