from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Protocol
from uuid import UUID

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
class ExecutionContext:
    task_id: UUID
    attempt: int
    command: tuple[str, ...]
    environment: Mapping[str, str]
    timeout_seconds: float
    working_dir: Path
    output: OutputSink | None = field(default=None)
