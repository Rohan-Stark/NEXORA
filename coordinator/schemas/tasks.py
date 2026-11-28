import re
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Self
from uuid import UUID

from pydantic import Field, StringConstraints, field_validator, model_validator

from nexora_coordinator.domain.enums import (
    FailureCategory,
    OsType,
    TaskStatus,
    TaskType,
    TerminationReason,
)
from nexora_coordinator.domain.models import ExecutionResult, Task, TaskEvent
from nexora_coordinator.domain.readmodels import TaskView
from nexora_coordinator.schemas.common import (
    Flag,
    Integer,
    Number,
    RequestModel,
    ResponseModel,
    UtcDatetime,
)

_NAME_PART = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_IMAGE = re.compile(
    rf"^(?:[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{{1,5}})?/)?{_NAME_PART}(?:/{_NAME_PART})*"
    r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(?:@sha256:[a-f0-9]{64})?$"
)
_ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class RequiredResources(RequestModel):
    cpu_cores: Annotated[Number, Field(gt=0, le=4096)] = 1.0
    memory_mib: Annotated[Integer, Field(ge=16, le=16_777_216)] = 512
    gpu: Flag = False
    gpu_model: Annotated[str, StringConstraints(min_length=1, max_length=128)] | None = None
    os_type: OsType | None = None

    @field_validator("cpu_cores")
    @classmethod
    def _two_decimals(cls, value: float) -> float:
        if Decimal(str(value)) != Decimal(str(value)).quantize(Decimal("0.01")):
            raise ValueError("must have at most 2 decimal places")
        return value

    @model_validator(mode="after")
    def _gpu_model_needs_gpu(self) -> Self:
        if self.gpu_model is not None and not self.gpu:
            raise ValueError("gpu_model is only allowed when gpu is true")
        return self


class TaskCreateRequest(RequestModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    task_type: TaskType = TaskType.CONTAINER
    image: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    command: Annotated[list[str], Field(min_length=1, max_length=64)] | None = None
    environment: Annotated[dict[str, str], Field(max_length=64)] = Field(default_factory=dict)
    required_resources: RequiredResources = Field(default_factory=RequiredResources)
    timeout_seconds: Annotated[Integer, Field(ge=1, le=86_400)] = 3600
    max_attempts: Annotated[Integer, Field(ge=1, le=5)] = 1
    priority: Annotated[Integer, Field(ge=0, le=100)] = 0

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if _CONTROL.search(value):
            raise ValueError("must not contain control characters")
        return value

    @field_validator("image")
    @classmethod
    def _image(cls, value: str) -> str:
        if not _IMAGE.fullmatch(value):
            raise ValueError("is not a valid Docker image reference")
        return value

    @field_validator("command")
    @classmethod
    def _command(cls, value: list[str] | None) -> list[str] | None:
        if value is not None:
            for item in value:
                if not 1 <= len(item.encode()) <= 4096:
                    raise ValueError("each item must be 1 to 4096 bytes")
        return value

    @field_validator("environment")
    @classmethod
    def _environment(cls, value: dict[str, str]) -> dict[str, str]:
        for key, item in value.items():
            if len(key) > 128 or not _ENV_KEY.fullmatch(key):
                raise ValueError(f"invalid variable name '{key[:32]}'")
            if key.startswith("NEXORA_"):
                raise ValueError("names starting with NEXORA_ are reserved")
            if len(item) > 4096:
                raise ValueError(f"value of '{key}' exceeds 4096 characters")
        return value


class PlacementCandidateOut(ResponseModel):
    node_id: UUID
    hostname: str
    accepted: bool
    score: float | None
    rejections: list[str]


class PlacementDecisionOut(ResponseModel):
    outcome: str
    node_id: UUID | None
    score: float | None
    strategy: str
    candidates: list[PlacementCandidateOut]
    summary: str


class ExecutionResultOut(ResponseModel):
    id: UUID
    node_id: UUID
    attempt: int
    termination_reason: TerminationReason
    exit_code: int | None
    success: bool
    duration_seconds: float | None
    error_message: str | None
    output_location: str
    failure_category: FailureCategory | None = None
    retryable: bool | None = None
    recovery: str | None = None
    output_bytes: int | None = None
    container: dict[str, Any] | None = Field(default=None, validation_alias="container_metadata")
    placement_id: UUID | None = None

    @classmethod
    def from_model(cls, result: ExecutionResult) -> Self:
        return cls.model_validate(result)


class TaskEventOut(ResponseModel):
    from_status: TaskStatus | None
    to_status: TaskStatus
    attempt: int
    node_id: UUID | None
    reason: str | None
    occurred_at: UtcDatetime

    @classmethod
    def from_model(cls, event: TaskEvent) -> Self:
        return cls.model_validate(event)


class TaskSummary(ResponseModel):
    id: UUID
    name: str
    status: TaskStatus
    status_reason: str | None
    assigned_node_id: UUID | None
    priority: int
    created_at: UtcDatetime
    started_at: UtcDatetime | None
    completed_at: UtcDatetime | None

    @classmethod
    def from_model(cls, task: Task) -> Self:
        return cls.model_validate(task)


def _required_resources(task: Task) -> dict[str, Any]:
    return {
        "cpu_cores": float(task.req_cpu_cores),
        "memory_mib": task.req_memory_mib,
        "gpu": task.req_gpu,
        "gpu_model": task.req_gpu_model,
        "os_type": task.req_os_type,
    }


class TaskDetail(TaskSummary):
    task_type: TaskType
    image: str
    command: list[str] | None
    environment: dict[str, str]
    required_resources: RequiredResources
    timeout_seconds: int
    max_attempts: int
    attempt: int
    run_count: int
    placement: PlacementDecisionOut | None
    result: ExecutionResultOut | None
    log_truncated: bool
    events: list[TaskEventOut]

    @classmethod
    def from_view(cls, view: TaskView) -> Self:
        task = view.task
        return cls.model_validate(
            {
                "id": task.id,
                "name": task.name,
                "status": task.status,
                "status_reason": task.status_reason,
                "assigned_node_id": task.assigned_node_id,
                "priority": task.priority,
                "created_at": task.created_at,
                "started_at": task.started_at,
                "completed_at": task.completed_at,
                "task_type": task.task_type,
                "image": task.image,
                "command": task.command,
                "environment": task.environment,
                "required_resources": _required_resources(task),
                "timeout_seconds": task.timeout_seconds,
                "max_attempts": task.max_attempts,
                "attempt": task.attempt,
                "run_count": task.run_count,
                "placement": task.placement,
                "result": ExecutionResultOut.from_model(view.result) if view.result else None,
                "log_truncated": task.log_truncated,
                "events": [TaskEventOut.from_model(event) for event in view.events],
            }
        )


class TaskStartedRequest(RequestModel):
    attempt: Annotated[Integer, Field(ge=1)]
    container_id: Annotated[str, StringConstraints(min_length=1, max_length=128)]


class TaskStartedResponse(ResponseModel):
    task_id: UUID
    status: TaskStatus


class ContainerReport(RequestModel):
    """What the agent's container runtime knew about the execution; stored as reported (bounded)."""

    runtime: Annotated[str, StringConstraints(min_length=1, max_length=32)] = "docker"
    container_id: Annotated[str, StringConstraints(max_length=128)] | None = None
    image: Annotated[str, StringConstraints(max_length=255)] | None = None
    image_id: Annotated[str, StringConstraints(max_length=128)] | None = None
    oom_killed: Flag = False
    started_at: datetime | None = None
    finished_at: datetime | None = None
    pull_seconds: Annotated[Number, Field(ge=0, le=86_400)] | None = None
    start_seconds: Annotated[Number, Field(ge=0, le=86_400)] | None = None
    peak_memory_mib: Annotated[Number, Field(ge=0, le=16_777_216)] | None = None
    limits: Annotated[dict[str, str | int | float | bool | None], Field(max_length=16)] = Field(
        default_factory=dict
    )
    lifecycle: Annotated[list[dict[str, str]], Field(max_length=32)] = Field(default_factory=list)

    @field_validator("limits")
    @classmethod
    def _limits(cls, value: dict[str, Any]) -> dict[str, Any]:
        for key, item in value.items():
            if len(key) > 64 or (isinstance(item, str) and len(item) > 128):
                raise ValueError("limit names and values must be short")
        return value

    @field_validator("lifecycle")
    @classmethod
    def _lifecycle(cls, value: list[dict[str, str]]) -> list[dict[str, str]]:
        for entry in value:
            if len(entry) > 3 or any(len(k) > 32 or len(v) > 256 for k, v in entry.items()):
                raise ValueError("lifecycle entries must be small")
        return value


class TaskResultRequest(RequestModel):
    attempt: Annotated[Integer, Field(ge=1)]
    termination_reason: TerminationReason
    exit_code: Annotated[Integer, Field(ge=-2147483648, le=2147483647)] | None = None
    duration_seconds: Annotated[Number, Field(ge=0, le=999999999.999)] | None = None
    error_message: Annotated[str, StringConstraints(max_length=2048)] | None = None
    failure_category: FailureCategory | None = None
    retryable: Flag | None = None
    recovery: Annotated[str, StringConstraints(max_length=512)] | None = None
    output_bytes: Annotated[Integer, Field(ge=0, le=2**62)] | None = None
    container: ContainerReport | None = None

    @property
    def duration_seconds_db(self) -> Decimal | None:
        return (
            Decimal(str(self.duration_seconds)).quantize(Decimal("0.001"))
            if self.duration_seconds is not None
            else None
        )

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        reason = self.termination_reason
        if reason is TerminationReason.LOST:
            raise ValueError("termination_reason 'lost' can only be set by the coordinator")
        if reason is TerminationReason.EXITED and self.exit_code is None:
            raise ValueError("exit_code is required when termination_reason is 'exited'")
        never_ran = reason in (TerminationReason.IMAGE_PULL_FAILED, TerminationReason.START_FAILED)
        if never_ran and self.exit_code is not None:
            raise ValueError("exit_code must be null for a start failure")
        if not never_ran and self.duration_seconds is None:
            raise ValueError("duration_seconds is required unless the container never started")
        if self.error_message is not None and len(self.error_message.encode()) > 2048:
            raise ValueError("error_message must be at most 2048 bytes")
        return self


class TaskResultResponse(ResponseModel):
    task_id: UUID
    status: TaskStatus
