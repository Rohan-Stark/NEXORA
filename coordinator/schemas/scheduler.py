import re
from decimal import Decimal
from typing import Annotated, Any, Self
from uuid import UUID

from pydantic import Field, StringConstraints, field_validator, model_validator

from nexora_coordinator.domain.enums import OsType
from nexora_coordinator.schemas.common import (
    Flag,
    Integer,
    Number,
    RequestModel,
    ResponseModel,
    UtcDatetime,
)
from nexora_coordinator.services.scheduler.enums import PlacementStrategy
from nexora_coordinator.services.scheduler.models import (
    PlacementResult,
    StoredPlacement,
    TaskRequirement,
)

_TAG = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,62}$")


class TaskRequirementRequest(RequestModel):
    """What a task needs; an optional `strategy` overrides the configured one for this evaluation."""

    cpu_cores: Annotated[Number, Field(gt=0, le=4096)] = 1.0
    memory_mib: Annotated[Integer, Field(ge=16, le=16_777_216)] = 512
    gpu: Flag = False
    gpu_model: Annotated[str, StringConstraints(min_length=1, max_length=128)] | None = None
    os_type: OsType | None = None
    tags: Annotated[list[str], Field(max_length=32)] = Field(default_factory=list)
    priority: Annotated[Integer, Field(ge=0, le=100)] = 0
    estimated_runtime_seconds: Annotated[Integer, Field(ge=1, le=86_400)] | None = None
    strategy: PlacementStrategy | None = None

    @field_validator("tags")
    @classmethod
    def _tags(cls, value: list[str]) -> list[str]:
        for tag in value:
            if not _TAG.fullmatch(tag):
                raise ValueError(f"invalid tag '{tag[:32]}'")
        return value

    @model_validator(mode="after")
    def _gpu_model_needs_gpu(self) -> Self:
        if self.gpu_model is not None and not self.gpu:
            raise ValueError("gpu_model is only allowed when gpu is true")
        return self

    def to_requirement(self) -> TaskRequirement:
        return TaskRequirement(
            cpu_cores=Decimal(str(self.cpu_cores)),
            memory_mib=self.memory_mib,
            gpu=self.gpu,
            gpu_model=self.gpu_model,
            os_type=self.os_type,
            tags=frozenset(self.tags),
            priority=self.priority,
            estimated_runtime_seconds=self.estimated_runtime_seconds,
        )


class FilterDecisionOut(ResponseModel):
    name: str
    passed: bool
    codes: list[str]
    detail: str


class ScoreComponentOut(ResponseModel):
    name: str
    value: float
    weight: float
    weighted: float
    detail: str


class CandidateOut(ResponseModel):
    node_id: UUID
    hostname: str
    accepted: bool
    score: float | None
    rejections: list[str]
    filters: list[FilterDecisionOut]
    components: list[ScoreComponentOut]


class SelectedNodeOut(ResponseModel):
    node_id: UUID
    hostname: str
    score: float | None


class ExplanationTask(ResponseModel):
    id: UUID | None
    name: str | None


class ExplanationDocument(ResponseModel):
    """The stored explanation: why a node was chosen, or why none could be."""

    format: int
    scheduler_version: str
    task: ExplanationTask
    requirement: dict[str, Any]
    outcome: str
    strategy: str
    selected: SelectedNodeOut | None
    summary: str
    reasons: list[str]
    weights: dict[str, float]
    evaluated: int
    feasible: int
    candidates: list[CandidateOut]
    truncated: bool


class EvaluationResponse(ResponseModel):
    outcome: str
    selected_node_id: UUID | None
    selected_hostname: str | None
    score: float | None
    strategy: str
    summary: str
    evaluated_count: int
    candidate_count: int
    duration_ms: float
    scheduler_version: str
    candidates: list[CandidateOut]
    explanation: ExplanationDocument

    @classmethod
    def from_result(cls, result: PlacementResult) -> Self:
        document = ExplanationDocument.model_validate(result.explanation.to_json())
        return cls(
            outcome=document.outcome,
            selected_node_id=document.selected.node_id if document.selected else None,
            selected_hostname=document.selected.hostname if document.selected else None,
            score=document.selected.score if document.selected else None,
            strategy=document.strategy,
            summary=document.summary,
            evaluated_count=document.evaluated,
            candidate_count=document.feasible,
            duration_ms=round(result.timings.total_seconds * 1000, 3),
            scheduler_version=document.scheduler_version,
            candidates=document.candidates,
            explanation=document,
        )


class NodeFilterDecisions(ResponseModel):
    node_id: UUID
    hostname: str
    accepted: bool
    rejections: list[str]
    filters: list[FilterDecisionOut]


class NodeScore(ResponseModel):
    node_id: UUID
    hostname: str
    score: float
    components: list[ScoreComponentOut]


class ExplanationResponse(ResponseModel):
    task_id: UUID
    decision_id: UUID
    attempt: int
    outcome: str
    trigger: str
    selected_node_id: UUID | None
    selected_hostname: str | None
    score: float | None
    strategy: str
    reason: str
    scheduler_version: str
    decided_at: UtcDatetime
    filter_decisions: list[NodeFilterDecisions]
    scores: list[NodeScore]
    explanation: ExplanationDocument

    @classmethod
    def from_stored(cls, stored: StoredPlacement) -> Self:
        document = ExplanationDocument.model_validate(stored.explanation or {})
        return cls(
            task_id=stored.task_id,
            decision_id=stored.id,
            attempt=stored.attempt,
            outcome=stored.outcome,
            trigger=stored.trigger,
            selected_node_id=stored.node_id,
            selected_hostname=stored.node_hostname,
            score=stored.score,
            strategy=stored.strategy,
            reason=stored.reason,
            scheduler_version=stored.scheduler_version,
            decided_at=stored.decided_at,
            filter_decisions=[
                NodeFilterDecisions(
                    node_id=item.node_id,
                    hostname=item.hostname,
                    accepted=item.accepted,
                    rejections=item.rejections,
                    filters=item.filters,
                )
                for item in document.candidates
            ],
            scores=[
                NodeScore(
                    node_id=item.node_id,
                    hostname=item.hostname,
                    score=item.score,
                    components=item.components,
                )
                for item in document.candidates
                if item.score is not None
            ],
            explanation=document,
        )


class CycleOut(ResponseModel):
    considered: int
    placed: int
    unschedulable: int
    conflicts: int
    failovers: int
    skipped: bool
    duration_seconds: float


class SchedulerStatus(ResponseModel):
    """Whether the scheduler is configured, alive and what its last cycle did."""

    enabled: bool
    loop_running: bool
    version: str
    strategy: str
    interval_seconds: float
    failover_enabled: bool
    require_container_runtime: bool
    weights: dict[str, float]
    last_cycle_at: UtcDatetime | None
    last_cycle: CycleOut | None


class PlacementHistoryItem(ResponseModel):
    id: UUID
    task_id: UUID
    task_name: str | None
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
    decided_at: UtcDatetime

    @classmethod
    def from_stored(cls, stored: StoredPlacement) -> Self:
        return cls.model_validate(stored, from_attributes=True)
