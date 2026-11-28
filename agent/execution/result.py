from datetime import UTC, datetime
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

MAX_ERROR_MESSAGE_BYTES = 2048
_INT32_MAX = 2**31 - 1
_UINT32_RANGE = 2**32


class TerminationReason(StrEnum):
    EXITED = "exited"
    TIMEOUT = "timeout"
    START_FAILED = "start_failed"


def normalize_exit_code(code: int) -> int:
    """Windows reports exit codes as unsigned 32-bit values; the coordinator accepts signed int32."""
    return code - _UINT32_RANGE if code > _INT32_MAX else code


def clip_message(message: str, limit: int = MAX_ERROR_MESSAGE_BYTES) -> str:
    encoded = message.encode()
    if len(encoded) <= limit:
        return message
    return encoded[:limit].decode(errors="ignore")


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

    @property
    def success(self) -> bool:
        return self.termination_reason is TerminationReason.EXITED and self.exit_code == 0

    @classmethod
    def start_failure(cls, message: str) -> Self:
        return cls(
            termination_reason=TerminationReason.START_FAILED, error_message=clip_message(message)
        )
