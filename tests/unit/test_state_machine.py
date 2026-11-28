import itertools
from datetime import UTC, datetime, timedelta

import pytest

from nexora_coordinator.core.exceptions import InvalidStateTransition
from nexora_coordinator.domain.enums import NodeStatus, TaskStatus
from nexora_coordinator.domain.models import Node, Task
from nexora_coordinator.domain.state_machine import (
    NODE_TRANSITIONS,
    TASK_TRANSITIONS,
    can_transition_node,
    can_transition_task,
    ensure_node_transition,
    ensure_task_transition,
    recovery_decision,
)

pytestmark = pytest.mark.unit

ALLOWED_NODE = {
    (NodeStatus.ONLINE, NodeStatus.BUSY),
    (NodeStatus.BUSY, NodeStatus.ONLINE),
    (NodeStatus.ONLINE, NodeStatus.OFFLINE),
    (NodeStatus.BUSY, NodeStatus.OFFLINE),
    (NodeStatus.OFFLINE, NodeStatus.ONLINE),
    (NodeStatus.OFFLINE, NodeStatus.BUSY),
}

ALLOWED_TASK = {
    (TaskStatus.CREATED, TaskStatus.QUEUED),
    (TaskStatus.QUEUED, TaskStatus.ASSIGNED),
    (TaskStatus.ASSIGNED, TaskStatus.RUNNING),
    (TaskStatus.ASSIGNED, TaskStatus.QUEUED),
    (TaskStatus.ASSIGNED, TaskStatus.FAILED),
    (TaskStatus.RUNNING, TaskStatus.SUCCESS),
    (TaskStatus.RUNNING, TaskStatus.FAILED),
    (TaskStatus.RUNNING, TaskStatus.QUEUED),
}


@pytest.mark.parametrize(("current", "target"), list(itertools.product(NodeStatus, NodeStatus)))
def test_node_transition_table_is_exactly_the_documented_one(
    current: NodeStatus, target: NodeStatus
) -> None:
    expected = (current, target) in ALLOWED_NODE
    assert can_transition_node(current, target) is expected
    if expected:
        ensure_node_transition(current, target)
    else:
        with pytest.raises(InvalidStateTransition) as raised:
            ensure_node_transition(current, target)
        assert raised.value.current_status == current.value


@pytest.mark.parametrize(("current", "target"), list(itertools.product(TaskStatus, TaskStatus)))
def test_task_transition_table_is_exactly_the_documented_one(
    current: TaskStatus, target: TaskStatus
) -> None:
    expected = (current, target) in ALLOWED_TASK
    assert can_transition_task(current, target) is expected
    if expected:
        ensure_task_transition(current, target)
    else:
        with pytest.raises(InvalidStateTransition):
            ensure_task_transition(current, target)


def test_terminal_task_states_have_no_exits() -> None:
    assert TASK_TRANSITIONS[TaskStatus.SUCCESS] == frozenset()
    assert TASK_TRANSITIONS[TaskStatus.FAILED] == frozenset()


def test_every_state_is_covered_by_the_tables() -> None:
    assert set(NODE_TRANSITIONS) == set(NodeStatus)
    assert set(TASK_TRANSITIONS) == set(TaskStatus)


@pytest.mark.parametrize(
    ("state", "offline", "age", "budget", "missing", "expected"),
    [
        (TaskStatus.ASSIGNED, False, 599, 1, False, None),
        (TaskStatus.ASSIGNED, False, 600, 1, False, ("queued", "assignment_timeout", None)),
        (TaskStatus.ASSIGNED, True, 1, 1, False, ("queued", "node_lost", None)),
        (TaskStatus.RUNNING, True, 119, 1, False, None),
        (TaskStatus.RUNNING, True, 120, 1, False, ("failed", "node_lost", "lost")),
        (TaskStatus.RUNNING, True, 120, 2, False, ("queued", "node_lost", None)),
        (TaskStatus.RUNNING, False, 179, 2, False, None),
        (TaskStatus.RUNNING, False, 180, 2, False, ("failed", "run_timeout", "timeout")),
        (TaskStatus.RUNNING, False, 12, 1, True, ("failed", "agent_lost_task", "lost")),
        (TaskStatus.SUCCESS, True, 200, 1, True, None),
    ],
)
def test_recovery_policy(
    state: TaskStatus,
    offline: bool,
    age: int,
    budget: int,
    missing: bool,
    expected: tuple[str, str, str | None] | None,
) -> None:
    now = datetime(2026, 11, 28, tzinfo=UTC)
    previous = now - timedelta(seconds=age)
    task = Task(
        status=state,
        status_changed_at=previous,
        started_at=previous,
        run_count=1,
        max_attempts=budget,
        timeout_seconds=60,
    )
    node = Node(
        status=NodeStatus.OFFLINE if offline else NodeStatus.BUSY, status_changed_at=previous
    )
    assert (
        recovery_decision(
            task,
            node,
            now,
            assignment_timeout=600,
            loss_grace=120,
            timeout_grace=120,
            missing=missing,
        )
        == expected
    )
