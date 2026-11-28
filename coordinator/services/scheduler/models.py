from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from nexora_coordinator.core.config import Settings
from nexora_coordinator.domain.capacity import NodeFacts, Requirements, Reserved
from nexora_coordinator.domain.enums import NodeStatus, OsType
from nexora_coordinator.domain.models import Task
from nexora_coordinator.domain.placement import PlacementDecision
from nexora_coordinator.services.scheduler.enums import PlacementStrategy, RejectionCode

SCHEDULER_VERSION = "1.0.0"
EXPLANATION_FORMAT = 1
MAX_EXPLAINED_CANDIDATES = 50


@dataclass(frozen=True, slots=True)
class TaskRequirement:
    """Everything the scheduler needs to know about a task; new constraints are added as fields.

    `estimated_runtime_seconds` is carried and explained but does not influence placement; `priority`
    orders the queue (higher first) and never preempts a running task.
    """

    cpu_cores: Decimal = Decimal(1)
    memory_mib: int = 512
    gpu: bool = False
    gpu_model: str | None = None
    os_type: OsType | None = None
    tags: frozenset[str] = frozenset()
    priority: int = 0
    estimated_runtime_seconds: int | None = None

    @classmethod
    def from_task(cls, task: Task) -> "TaskRequirement":
        return cls(
            cpu_cores=task.req_cpu_cores,
            memory_mib=task.req_memory_mib,
            gpu=task.req_gpu,
            gpu_model=task.req_gpu_model,
            os_type=task.req_os_type,
            priority=task.priority,
            estimated_runtime_seconds=task.timeout_seconds,
        )

    def capacity(self) -> Requirements:
        return Requirements(self.cpu_cores, self.memory_mib, self.gpu, self.gpu_model, self.os_type)

    def to_json(self) -> dict[str, Any]:
        return {
            "cpu_cores": float(self.cpu_cores),
            "memory_mib": self.memory_mib,
            "gpu": self.gpu,
            "gpu_model": self.gpu_model,
            "os_type": self.os_type.value if self.os_type else None,
            "tags": sorted(self.tags),
            "priority": self.priority,
            "estimated_runtime_seconds": self.estimated_runtime_seconds,
        }


@dataclass(frozen=True, slots=True)
class NodeLoadSnapshot:
    """Latest known load of a node; the newest heartbeat is the source of truth for measured values."""

    cpu_usage_percent: float | None
    ram_usage_percent: float | None
    gpu_usage_percent: float | None
    running_tasks: int
    queue_depth: int
    health_state: NodeStatus
    last_heartbeat_at: datetime | None
    heartbeat_age_seconds: float | None


@dataclass(frozen=True, slots=True)
class NodeSnapshot:
    """What the placement engine knows about one node when it decides."""

    node_id: UUID
    hostname: str
    facts: NodeFacts
    reserved: Reserved
    load: NodeLoadSnapshot
    registered_at: datetime
    tags: frozenset[str] = frozenset()
    recent_failures: int = 0


@dataclass(frozen=True, slots=True)
class ScoreWeights:
    """Relative weight of each score component; only the proportions matter."""

    cpu: float = 0.30
    ram: float = 0.30
    gpu: float = 0.25
    health: float = 0.10
    failures: float = 0.05

    def __post_init__(self) -> None:
        values = self.as_dict().values()
        if any(value < 0 for value in values) or sum(values) <= 0:
            raise ValueError("weights must be non-negative and not all zero")

    def as_dict(self) -> dict[str, float]:
        return {
            "cpu": self.cpu,
            "ram": self.ram,
            "gpu": self.gpu,
            "health": self.health,
            "failures": self.failures,
        }

    def normalized(self) -> dict[str, float]:
        total = sum(self.as_dict().values())
        return {name: value / total for name, value in self.as_dict().items()}


@dataclass(frozen=True, slots=True)
class SchedulingPolicy:
    strategy: PlacementStrategy = PlacementStrategy.SPREAD
    allocatable_fraction: float = 0.9
    overload_threshold_percent: float = 95.0
    weights: ScoreWeights = field(default_factory=ScoreWeights)
    gpu_idle_penalty: float = 60.0
    heartbeat_fresh_seconds: float = 10.0
    heartbeat_stale_seconds: float = 40.0
    require_container_runtime: bool = False

    @classmethod
    def from_settings(cls, settings: Settings) -> "SchedulingPolicy":
        return cls(
            strategy=PlacementStrategy(settings.scheduler_strategy),
            allocatable_fraction=settings.scheduler_allocatable_fraction,
            overload_threshold_percent=settings.scheduler_overload_threshold_percent,
            weights=ScoreWeights(
                cpu=settings.scheduler_weight_cpu,
                ram=settings.scheduler_weight_ram,
                gpu=settings.scheduler_weight_gpu,
                health=settings.scheduler_weight_health,
                failures=settings.scheduler_weight_failures,
            ),
            gpu_idle_penalty=settings.scheduler_gpu_idle_penalty,
            heartbeat_fresh_seconds=float(2 * settings.agent_heartbeat_interval_seconds),
            heartbeat_stale_seconds=float(settings.failover_heartbeat_timeout_seconds),
            require_container_runtime=settings.scheduler_require_container_runtime,
        )


@dataclass(frozen=True, slots=True)
class PlacementRequest:
    task_id: UUID | None
    task_name: str | None
    requirement: TaskRequirement
    excluded_node_ids: frozenset[UUID] = frozenset()


@dataclass(frozen=True, slots=True)
class FilterResult:
    name: str
    passed: bool
    codes: tuple[RejectionCode, ...] = ()
    detail: str = ""


@dataclass(frozen=True, slots=True)
class ScoreComponent:
    name: str
    value: float
    weight: float
    detail: str

    @property
    def weighted(self) -> float:
        return self.value * self.weight


@dataclass(frozen=True, slots=True)
class ScoreBreakdown:
    total: float
    components: tuple[ScoreComponent, ...]

    def component(self, name: str) -> ScoreComponent:
        return next(item for item in self.components if item.name == name)


@dataclass(frozen=True, slots=True)
class NodeEvaluation:
    node: NodeSnapshot
    filters: tuple[FilterResult, ...]
    score: ScoreBreakdown | None = None

    @property
    def accepted(self) -> bool:
        return all(result.passed for result in self.filters)

    @property
    def rejections(self) -> tuple[RejectionCode, ...]:
        codes: list[RejectionCode] = []
        for result in self.filters:
            for code in result.codes:
                if code not in codes:
                    codes.append(code)
        return tuple(codes)


@dataclass(frozen=True, slots=True)
class PlacementTimings:
    filter_seconds: float
    score_seconds: float
    total_seconds: float


@dataclass(frozen=True, slots=True)
class CandidateExplanation:
    node_id: UUID
    hostname: str
    accepted: bool
    score: float | None
    rejections: tuple[str, ...]
    filters: tuple[dict[str, Any], ...]
    components: tuple[dict[str, Any], ...]

    def to_json(self) -> dict[str, Any]:
        return {
            "node_id": str(self.node_id),
            "hostname": self.hostname,
            "accepted": self.accepted,
            "score": self.score,
            "rejections": list(self.rejections),
            "filters": list(self.filters),
            "components": list(self.components),
        }


@dataclass(frozen=True, slots=True)
class PlacementExplanation:
    """Human- and machine-readable account of one decision; stored with the placement history."""

    task_id: UUID | None
    task_name: str | None
    requirement: dict[str, Any]
    outcome: str
    strategy: str
    scheduler_version: str
    selected_node_id: UUID | None
    selected_hostname: str | None
    score: float | None
    summary: str
    reasons: tuple[str, ...]
    weights: dict[str, float]
    evaluated: int
    feasible: int
    candidates: tuple[CandidateExplanation, ...]
    truncated: bool

    def to_json(self) -> dict[str, Any]:
        return {
            "format": EXPLANATION_FORMAT,
            "scheduler_version": self.scheduler_version,
            "task": {"id": str(self.task_id) if self.task_id else None, "name": self.task_name},
            "requirement": self.requirement,
            "outcome": self.outcome,
            "strategy": self.strategy,
            "selected": (
                {
                    "node_id": str(self.selected_node_id),
                    "hostname": self.selected_hostname,
                    "score": self.score,
                }
                if self.selected_node_id
                else None
            ),
            "summary": self.summary,
            "reasons": list(self.reasons),
            "weights": self.weights,
            "evaluated": self.evaluated,
            "feasible": self.feasible,
            "candidates": [candidate.to_json() for candidate in self.candidates],
            "truncated": self.truncated,
        }

    def render(self) -> str:
        """Plain-text form, for logs and the command line."""
        lines = [f"Task: {self.task_name or self.task_id or '(evaluation)'}"]
        if self.selected_hostname:
            lines.append(f"Selected node: {self.selected_hostname}")
        lines.append("Reason:")
        lines.extend(f"  {reason}" for reason in self.reasons)
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class PlacementResult:
    request: PlacementRequest
    decision: PlacementDecision
    evaluations: tuple[NodeEvaluation, ...]
    selected: NodeEvaluation | None
    explanation: PlacementExplanation
    timings: PlacementTimings

    @property
    def feasible(self) -> tuple[NodeEvaluation, ...]:
        return tuple(item for item in self.evaluations if item.accepted)


@dataclass(frozen=True, slots=True)
class StoredPlacement:
    """A recorded decision as the scheduler service returns it (no ORM objects leave the service)."""

    id: UUID
    task_id: UUID
    node_id: UUID | None
    node_hostname: str | None
    attempt: int
    outcome: str
    trigger: str
    score: float | None
    strategy: str
    reason: str
    candidate_count: int
    scheduler_version: str
    decided_at: datetime
    explanation: dict[str, Any] | None = None
    task_name: str | None = None


@dataclass(frozen=True, slots=True)
class CycleReport:
    """Result of one scheduler cycle."""

    skipped: bool = False
    considered: int = 0
    placed: int = 0
    unschedulable: int = 0
    conflicts: int = 0
    failovers: int = 0
    duration_seconds: float = 0.0
