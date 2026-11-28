from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from nexora_coordinator.domain.models import ExecutionResult, Node, Task, TaskEvent


@dataclass(frozen=True, slots=True)
class MetricsData:
    cpu_usage_percent: float
    ram_usage_percent: float
    gpu_usage_percent: float | None
    disk_usage_percent: float
    recorded_at: datetime


@dataclass(frozen=True, slots=True)
class AllocationData:
    reserved_cpu_cores: Decimal
    reserved_memory_mib: int
    gpu_reserved: bool
    active_tasks: int


@dataclass(frozen=True, slots=True)
class NodeView:
    node: Node
    metrics: MetricsData | None
    allocation: AllocationData
    metrics_history: list[MetricsData]
    active_task_ids: list[UUID]


@dataclass(frozen=True, slots=True)
class TaskView:
    task: Task
    result: ExecutionResult | None
    events: list[TaskEvent]


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: list[T]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class AssignmentData:
    task_id: UUID
    attempt: int
    name: str
    image: str
    command: list[str] | None
    environment: dict[str, str]
    cpu_cores: Decimal
    memory_mib: int
    gpu: bool
    gpu_model: str | None
    os_type: str | None
    timeout_seconds: int


@dataclass(frozen=True, slots=True)
class StopData:
    task_id: UUID
    attempt: int
    reason: str


@dataclass(frozen=True, slots=True)
class LogEntryData:
    seq: int
    level: str
    stream: str
    message: str
    timestamp: datetime


@dataclass(frozen=True, slots=True)
class LogPageData:
    task_id: UUID
    attempt: int
    entries: list[LogEntryData]
    next_after_seq: int
    truncated: bool
    complete: bool


@dataclass(frozen=True, slots=True)
class LogIngestOutcome:
    accepted: int
    duplicates: int
    dropped: int
    truncated: bool


@dataclass(frozen=True, slots=True)
class HealthReport:
    status: str
    checks: dict[str, str] | None
    version: str
    time: datetime
    detail: dict[str, Any] | None = None
