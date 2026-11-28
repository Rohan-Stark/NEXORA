"""Failure categories of the execution plane: structured error, recovery advice, retry decision."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from nexora_agent.execution.result import TerminationReason


class FailureCategory(StrEnum):
    IMAGE_PULL = "image_pull"
    CONTAINER_STARTUP = "container_startup"
    EXECUTION = "execution"
    TIMEOUT = "timeout"
    OOM = "oom"
    NODE = "node"
    COMMUNICATION = "communication"


class RetryDecision(StrEnum):
    RETRY = "retry"  # the same node may succeed (transient)
    RETRY_ELSEWHERE = "retry_elsewhere"  # this node is the problem
    DO_NOT_RETRY = "do_not_retry"  # the task or its configuration is the problem


_ADVICE: dict[FailureCategory, tuple[RetryDecision, str]] = {
    FailureCategory.IMAGE_PULL: (
        RetryDecision.RETRY,
        "Check the image name and tag, registry credentials and the node's network access.",
    ),
    FailureCategory.CONTAINER_STARTUP: (
        RetryDecision.RETRY_ELSEWHERE,
        "Check the command and image; if the command is valid, try another node.",
    ),
    FailureCategory.EXECUTION: (
        RetryDecision.DO_NOT_RETRY,
        "The command ran and failed; read the task output and fix the command or its inputs.",
    ),
    FailureCategory.TIMEOUT: (
        RetryDecision.DO_NOT_RETRY,
        "Raise the task's timeout or make the work faster; a retry would run out of time again.",
    ),
    FailureCategory.OOM: (
        RetryDecision.DO_NOT_RETRY,
        "The task exceeded its memory limit; raise required_resources.memory_mib.",
    ),
    FailureCategory.NODE: (
        RetryDecision.RETRY_ELSEWHERE,
        "The node's container runtime failed; run the task on another node and check Docker here.",
    ),
    FailureCategory.COMMUNICATION: (
        RetryDecision.RETRY,
        "The coordinator was unreachable; logs and results are kept and delivered when it returns.",
    ),
}

_TERMINATION: dict[FailureCategory, TerminationReason | None] = {
    FailureCategory.IMAGE_PULL: TerminationReason.IMAGE_PULL_FAILED,
    FailureCategory.CONTAINER_STARTUP: TerminationReason.START_FAILED,
    FailureCategory.EXECUTION: TerminationReason.EXITED,
    FailureCategory.TIMEOUT: TerminationReason.TIMEOUT,
    FailureCategory.OOM: TerminationReason.OOM_KILLED,
    FailureCategory.NODE: TerminationReason.START_FAILED,
    FailureCategory.COMMUNICATION: None,  # delivery problem, never a task outcome
}


@dataclass(frozen=True, slots=True)
class StructuredError:
    """One failure, machine-readable: what class it is, what happened, what to do about it."""

    category: FailureCategory
    code: str
    message: str
    recommendation: str
    retry: RetryDecision
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def retryable(self) -> bool:
        return self.retry is not RetryDecision.DO_NOT_RETRY

    @property
    def termination_reason(self) -> TerminationReason | None:
        return _TERMINATION[self.category]

    def to_json(self) -> dict[str, Any]:
        return {
            "category": self.category.value,
            "code": self.code,
            "message": self.message,
            "recommendation": self.recommendation,
            "retry": self.retry.value,
            "retryable": self.retryable,
            **({"detail": dict(self.detail)} if self.detail else {}),
        }


def structured_error(
    category: FailureCategory,
    code: str,
    message: str,
    *,
    retry: RetryDecision | None = None,
    recommendation: str | None = None,
    **detail: Any,
) -> StructuredError:
    default_retry, default_advice = _ADVICE[category]
    return StructuredError(
        category=category,
        code=code,
        message=message,
        recommendation=recommendation or default_advice,
        retry=retry or default_retry,
        detail=detail,
    )
