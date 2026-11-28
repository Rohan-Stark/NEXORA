from datetime import datetime, timedelta

from nexora_coordinator.core.exceptions import InvalidStateTransition
from nexora_coordinator.domain.enums import NodeStatus, TaskStatus, TerminationReason
from nexora_coordinator.domain.models import Node, Task

NODE_TRANSITIONS: dict[NodeStatus, frozenset[NodeStatus]] = {
    NodeStatus.ONLINE: frozenset({NodeStatus.BUSY, NodeStatus.OFFLINE}),
    NodeStatus.BUSY: frozenset({NodeStatus.ONLINE, NodeStatus.OFFLINE}),
    NodeStatus.OFFLINE: frozenset({NodeStatus.ONLINE, NodeStatus.BUSY}),
}

TASK_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.CREATED: frozenset({TaskStatus.QUEUED}),
    TaskStatus.QUEUED: frozenset({TaskStatus.ASSIGNED}),
    TaskStatus.ASSIGNED: frozenset({TaskStatus.RUNNING, TaskStatus.QUEUED, TaskStatus.FAILED}),
    TaskStatus.RUNNING: frozenset({TaskStatus.SUCCESS, TaskStatus.FAILED, TaskStatus.QUEUED}),
    TaskStatus.SUCCESS: frozenset(),
    TaskStatus.FAILED: frozenset(),
}


def can_transition_node(current: NodeStatus, target: NodeStatus) -> bool:
    return target in NODE_TRANSITIONS[current]


def can_transition_task(current: TaskStatus, target: TaskStatus) -> bool:
    return target in TASK_TRANSITIONS[current]


def ensure_node_transition(current: NodeStatus, target: NodeStatus) -> None:
    if not can_transition_node(current, target):
        raise InvalidStateTransition(
            current.value, f"A node cannot move from '{current.value}' to '{target.value}'"
        )


def ensure_task_transition(current: TaskStatus, target: TaskStatus) -> None:
    if not can_transition_task(current, target):
        raise InvalidStateTransition(
            current.value, f"A task cannot move from '{current.value}' to '{target.value}'"
        )


def recovery_decision(
    task: Task,
    node: Node,
    now: datetime,
    *,
    assignment_timeout: int,
    loss_grace: int,
    timeout_grace: int,
    missing: bool = False,
) -> tuple[TaskStatus, str, TerminationReason | None] | None:
    offline = node.status is NodeStatus.OFFLINE
    if task.status is TaskStatus.ASSIGNED:
        return _unstarted_recovery(
            offline, now >= task.status_changed_at + timedelta(seconds=assignment_timeout)
        )
    if task.status is not TaskStatus.RUNNING:
        return None
    if offline:
        if now < node.status_changed_at + timedelta(seconds=loss_grace):
            return None
        reason = "node_lost"
    elif task.started_at is not None and now >= task.started_at + timedelta(
        seconds=task.timeout_seconds + timeout_grace
    ):
        return TaskStatus.FAILED, "run_timeout", TerminationReason.TIMEOUT
    elif missing:
        reason = "agent_lost_task"
    else:
        return None
    return (
        (TaskStatus.QUEUED, reason, None)
        if task.run_count < task.max_attempts
        else (TaskStatus.FAILED, reason, TerminationReason.LOST)
    )


def _unstarted_recovery(offline: bool, expired: bool) -> tuple[TaskStatus, str, None] | None:
    if offline:
        return TaskStatus.QUEUED, "node_lost", None
    return (TaskStatus.QUEUED, "assignment_timeout", None) if expired else None
