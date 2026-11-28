import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePath

from nexora_agent.execution.context import CommandKind

PYTHON_NAMES = frozenset({"python", "python3", "py"})
_SECRET_NAME = re.compile(
    r"token|secret|passw(or)?d|credential|api[_-]?key|private[_-]?key|auth", re.IGNORECASE
)
_RESERVED_PREFIX = "NEXORA_"
_POWERSHELL = ("powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File")


@dataclass(frozen=True, slots=True)
class LaunchPlan:
    kind: CommandKind
    argv: tuple[str, ...] | None = None
    shell_line: str | None = None


def _script_runner(suffix: str, platform: str, python: str) -> tuple[str, ...] | None:
    suffix = suffix.lower()
    if suffix == ".py":
        return (python,)
    if suffix == ".sh" and platform != "win32":
        return ("/bin/sh",)
    if suffix == ".ps1":
        return _POWERSHELL if platform == "win32" else ("pwsh", "-NoProfile", "-File")
    if suffix in (".bat", ".cmd") and platform == "win32":
        return ("cmd.exe", "/d", "/c")
    return None


def plan_launch(
    command: Sequence[str], *, platform: str = sys.platform, python: str = sys.executable
) -> LaunchPlan:
    """Decide how a task command line is run.

    A single string is a shell command line. A list is an argument vector run without a shell:
    `python`/`python3`/`py` select the agent's interpreter, and a recognised script extension selects
    its interpreter.
    """
    if not command:
        raise ValueError("a command is required")
    first = command[0]
    rest = tuple(command[1:])
    if first in PYTHON_NAMES:
        return LaunchPlan(CommandKind.PYTHON, (python, *rest))
    is_command_line = len(command) == 1 and any(ch.isspace() for ch in first)
    runner = None if is_command_line else _script_runner(PurePath(first).suffix, platform, python)
    if runner is not None:
        return LaunchPlan(CommandKind.SCRIPT, (*runner, first, *rest))
    if len(command) == 1:
        return LaunchPlan(CommandKind.SHELL, shell_line=first)
    return LaunchPlan(CommandKind.PROGRAM, tuple(command))


def build_environment(
    base: Mapping[str, str],
    task_environment: Mapping[str, str],
    *,
    task_id: str,
    attempt: int,
    kind: CommandKind,
) -> dict[str, str]:
    """Child environment: host variables minus secrets, the task's own variables, Nexora markers."""
    environment = {
        key: value
        for key, value in base.items()
        if not _SECRET_NAME.search(key) and not key.upper().startswith(_RESERVED_PREFIX)
    }
    environment.update(task_environment)
    environment[f"{_RESERVED_PREFIX}TASK_ID"] = task_id
    environment[f"{_RESERVED_PREFIX}ATTEMPT"] = str(attempt)
    if kind is CommandKind.PYTHON:
        environment.setdefault("PYTHONUNBUFFERED", "1")
        environment.setdefault("PYTHONIOENCODING", "utf-8")
    return environment


def host_environment() -> dict[str, str]:
    return dict(os.environ)
