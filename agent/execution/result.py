from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field

MAX_ERROR_MESSAGE_BYTES = 2048
_INT32_MAX = 2**31 - 1
_UINT32_RANGE = 2**32


class TerminationReason(StrEnum):
    EXITED = "exited"
    OOM_KILLED = "oom_killed"
    TIMEOUT = "timeout"
    IMAGE_PULL_FAILED = "image_pull_failed"
    START_FAILED = "start_failed"


def normalize_exit_code(code: int) -> int:
    """Windows reports exit codes as unsigned 32-bit values; the coordinator accepts signed int32."""
    return code - _UINT32_RANGE if code > _INT32_MAX else code


def clip_message(message: str, limit: int = MAX_ERROR_MESSAGE_BYTES) -> str:
    encoded = message.encode()
    if len(encoded) <= limit:
        return message
    return encoded[:limit].decode(errors="ignore")


class ContainerMetadata(BaseModel):
    """What the container runtime knew about the execution; persisted by the coordinator."""

    model_config = ConfigDict(frozen=True)

    runtime: str = "docker"
    container_id: str | None = None
    image: str | None = None
    image_id: str | None = None
    oom_killed: bool = False
    started_at: datetime | None = None
    finished_at: datetime | None = None
    pull_seconds: float | None = None
    start_seconds: float | None = None
    peak_memory_mib: float | None = None
    limits: dict[str, Any] = Field(default_factory=dict)
    lifecycle: list[dict[str, str]] = Field(default_factory=list)


class ExecutionResult(BaseModel):
    """Structured outcome of one execution, independent of how the command was run."""

    model_config = ConfigDict(frozen=True)

    termination_reason: TerminationReason
    exit_code: int | None = None
    duration_seconds: float | None = None
    error_message: str | None = None
    stdout: str = ""
    stderr: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    started_at: datetime | None = None
    finished_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    output_bytes: int = 0
    failure: dict[str, Any] | None = None
    container: ContainerMetadata | None = None

    @property
    def success(self) -> bool:
        return self.termination_reason is TerminationReason.EXITED and self.exit_code == 0

    @classmethod
    def start_failure(
        cls,
        message: str,
        reason: TerminationReason = TerminationReason.START_FAILED,
    ) -> Self:
        return cls(termination_reason=reason, error_message=clip_message(message))
