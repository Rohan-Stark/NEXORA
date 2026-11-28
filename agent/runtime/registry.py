import asyncio
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from nexora_agent.communication.models import ActiveTaskRef
from nexora_agent.execution.engine import RunningExecution
from nexora_agent.runtime.task import TaskSpec


class TaskPhase(StrEnum):
    STARTING = "starting"
    RUNNING = "running"
    REPORTING = "reporting"


@dataclass(slots=True)
class RunningTask:
    spec: TaskSpec
    phase: TaskPhase = TaskPhase.STARTING
    execution: RunningExecution | None = None
    runner: asyncio.Task[None] | None = None
    started_at: datetime | None = None
    discarded: bool = False


class TaskRegistry:
    """Tasks this agent is responsible for, from acceptance until the coordinator has their result."""

    def __init__(self) -> None:
        self._tasks: dict[tuple[UUID, int], RunningTask] = {}

    def add(self, spec: TaskSpec) -> RunningTask | None:
        """Register a task; returns None when this attempt is already known (a redelivery)."""
        if spec.key in self._tasks:
            return None
        task = RunningTask(spec)
        self._tasks[spec.key] = task
        return task

    def get(self, task_id: UUID, attempt: int) -> RunningTask | None:
        return self._tasks.get((task_id, attempt))

    def remove(self, task_id: UUID, attempt: int) -> RunningTask | None:
        return self._tasks.pop((task_id, attempt), None)

    def all(self) -> list[RunningTask]:
        return list(self._tasks.values())

    def executing_count(self) -> int:
        return sum(1 for task in self._tasks.values() if task.phase is not TaskPhase.REPORTING)

    def active_refs(self) -> list[ActiveTaskRef]:
        """Everything the coordinator should still consider active on this node."""
        return [ActiveTaskRef(task_id=key[0], attempt=key[1]) for key in self._tasks]

    def __len__(self) -> int:
        return len(self._tasks)
