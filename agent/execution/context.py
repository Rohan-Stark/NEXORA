from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Protocol
from uuid import UUID

from nexora_agent.app.retry import RetryPolicy
from nexora_agent.execution.execution_event import ExecutionEventLog
from nexora_agent.logging.records import LogStream


class CommandKind(StrEnum):
    SHELL = "shell"
    PYTHON = "python"
    SCRIPT = "script"
    PROGRAM = "program"


class OutputSink(Protocol):
    """Receives each complete output line; must not block (the process must never wait on logging)."""

    def write(self, stream: LogStream, text: str) -> None: ...


@dataclass(frozen=True, slots=True)
class ResourceLimits:
    """What a task may use; the container engine enforces it, the local engine cannot."""

    cpu_cores: float = 1.0
    memory_mib: int = 512
    gpu: bool = False


@dataclass(frozen=True, slots=True)
class ExecutionContext:
    """Everything one execution needs; a new context per attempt, never shared."""

    task_id: UUID
    attempt: int
    command: tuple[str, ...]
    environment: Mapping[str, str]
    timeout_seconds: float
    working_dir: Path
    output: OutputSink | None = field(default=None)
    image: str | None = None
    node_id: UUID | None = None
    limits: ResourceLimits = field(default_factory=ResourceLimits)
    retry_policy: RetryPolicy | None = None
    events: ExecutionEventLog | None = None
    start_time: datetime = field(default_factory=lambda: datetime.now(UTC))
