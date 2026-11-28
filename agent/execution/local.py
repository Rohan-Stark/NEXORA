import asyncio
import codecs
import contextlib
import time
from collections import deque
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import psutil

from nexora_agent.app.osdep import spawn_options
from nexora_agent.exceptions import ExecutionFailure
from nexora_agent.execution.commands import build_environment, host_environment, plan_launch
from nexora_agent.execution.context import ExecutionContext
from nexora_agent.execution.engine import ExecutionEngine, RunningExecution
from nexora_agent.execution.processes import kill_process_tree
from nexora_agent.execution.result import (
    ExecutionResult,
    TerminationReason,
    clip_message,
    normalize_exit_code,
)
from nexora_agent.logging import LogStream, get_logger

_CHUNK_BYTES = 8192
_MAX_LINE_CHARS = 8192
_DRAIN_SECONDS = 2.0
_log = get_logger(__name__)


class _TailBuffer:
    """Keeps the most recent output up to a byte limit."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._parts: deque[str] = deque()
        self._size = 0
        self.truncated = False

    def append(self, text: str) -> None:
        size = len(text.encode())
        if self._limit == 0:
            self.truncated = self.truncated or size > 0
            return
        self._parts.append(text)
        self._size += size
        while self._size > self._limit and len(self._parts) > 1:
            self._size -= len(self._parts.popleft().encode())
            self.truncated = True
        if self._size > self._limit:
            only = self._parts.pop().encode()[-self._limit :].decode(errors="ignore")
            self._parts.append(only)
            self._size = len(only.encode())
            self.truncated = True

    @property
    def text(self) -> str:
        return "".join(self._parts)


class LocalRunningExecution(RunningExecution):
    def __init__(
        self,
        process: asyncio.subprocess.Process,
        context: ExecutionContext,
        *,
        capture_bytes: int,
        kill_grace_seconds: float,
    ) -> None:
        self._process = process
        self._context = context
        self._kill_grace = kill_grace_seconds
        self._out = _TailBuffer(capture_bytes)
        self._err = _TailBuffer(capture_bytes)
        self._stop_reason: str | None = None
        self._create_time: float | None = None
        with contextlib.suppress(psutil.Error):
            self._create_time = psutil.Process(process.pid).create_time()
        # Output is drained from the first byte so a chatty process never blocks on a full pipe.
        self._supervisor = asyncio.create_task(self._supervise())

    @property
    def handle(self) -> str:
        return f"local:{self._process.pid}"

    @property
    def pid(self) -> int | None:
        return self._process.pid

    @property
    def create_time(self) -> float | None:
        return self._create_time

    async def wait(self) -> ExecutionResult:
        return await asyncio.shield(self._supervisor)

    async def stop(self, reason: str) -> None:
        self._stop_reason = reason
        await self._kill_tree()
        with contextlib.suppress(Exception):
            await self._supervisor

    async def _kill_tree(self) -> None:
        if self._process.returncode is None:
            await asyncio.to_thread(kill_process_tree, self._process.pid, self._kill_grace)

    async def _supervise(self) -> ExecutionResult:
        process = self._process
        started_at = datetime.now(UTC)
        began = time.monotonic()
        stdout, stderr = process.stdout, process.stderr
        if stdout is None or stderr is None:
            raise ExecutionFailure("the process was started without output pipes")
        readers = [
            asyncio.create_task(self._pump(stdout, LogStream.STDOUT, self._out)),
            asyncio.create_task(self._pump(stderr, LogStream.STDERR, self._err)),
        ]
        timed_out = False
        try:
            await asyncio.wait_for(process.wait(), timeout=self._context.timeout_seconds)
        except TimeoutError:
            timed_out = True
            await self._kill_tree()
            await process.wait()
        duration = round(time.monotonic() - began, 3)
        _, stragglers = await asyncio.wait(readers, timeout=_DRAIN_SECONDS)
        for reader in stragglers:
            reader.cancel()
        await asyncio.gather(*readers, return_exceptions=True)

        reason = TerminationReason.TIMEOUT if timed_out else TerminationReason.EXITED
        message: str | None = None
        if timed_out:
            message = f"task exceeded its timeout of {self._context.timeout_seconds:g} seconds"
        elif self._stop_reason is not None:
            message = f"stopped: {self._stop_reason}"
        returncode = process.returncode
        return ExecutionResult(
            termination_reason=reason,
            exit_code=None if timed_out or returncode is None else normalize_exit_code(returncode),
            duration_seconds=duration,
            error_message=clip_message(message) if message else None,
            stdout=self._out.text,
            stderr=self._err.text,
            stdout_truncated=self._out.truncated,
            stderr_truncated=self._err.truncated,
            started_at=started_at,
        )

    async def _pump(
        self, reader: asyncio.StreamReader, stream: LogStream, capture: _TailBuffer
    ) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        pending = ""
        while True:
            chunk = await reader.read(_CHUNK_BYTES)
            pending += decoder.decode(chunk, final=not chunk)
            *lines, pending = pending.split("\n")
            for line in lines:
                self._emit_line(stream, line.rstrip("\r"), capture)
            while len(pending) > _MAX_LINE_CHARS:
                self._emit(stream, pending[:_MAX_LINE_CHARS], capture)
                pending = pending[_MAX_LINE_CHARS:]
            if not chunk:
                break
        if pending:
            self._emit(stream, pending.rstrip("\r"), capture)

    def _emit_line(self, stream: LogStream, line: str, capture: _TailBuffer) -> None:
        for start in range(0, max(len(line), 1), _MAX_LINE_CHARS):
            self._emit(stream, line[start : start + _MAX_LINE_CHARS], capture)

    def _emit(self, stream: LogStream, line: str, capture: _TailBuffer) -> None:
        capture.append(line + "\n")
        sink = self._context.output
        if sink is None:
            return
        try:
            sink.write(stream, line)
        except Exception:
            _log.exception("execution.output_sink_failed", task_id=str(self._context.task_id))


class LocalExecutionEngine(ExecutionEngine):
    """Runs task commands as child processes of the agent (Phase 3; Docker follows in a later phase)."""

    def __init__(
        self,
        *,
        kill_grace_seconds: float = 5.0,
        capture_bytes: int = 65_536,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self._kill_grace = kill_grace_seconds
        self._capture_bytes = capture_bytes
        self._environ = environ

    async def start(self, context: ExecutionContext) -> RunningExecution:
        try:
            plan = plan_launch(context.command)
        except ValueError as error:
            raise ExecutionFailure(str(error), code="command_invalid") from error
        environment = build_environment(
            self._environ if self._environ is not None else host_environment(),
            context.environment,
            task_id=str(context.task_id),
            attempt=context.attempt,
            kind=plan.kind,
        )
        common: dict[str, Any] = {
            "stdin": asyncio.subprocess.DEVNULL,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
            "cwd": context.working_dir,
            "env": environment,
            **spawn_options(),
        }
        try:
            context.working_dir.mkdir(parents=True, exist_ok=True)
            if plan.shell_line is not None:
                process = await asyncio.create_subprocess_shell(plan.shell_line, **common)
            else:
                assert plan.argv is not None  # noqa: S101 - exactly one of argv and shell_line is set
                process = await asyncio.create_subprocess_exec(*plan.argv, **common)
        except FileNotFoundError as error:
            raise ExecutionFailure(
                f"command not found: {plan.argv[0] if plan.argv else context.command[0]}",
                code="command_not_found",
            ) from error
        except PermissionError as error:
            raise ExecutionFailure(
                f"permission denied starting the command: {error.strerror or error}",
                code="permission_denied",
            ) from error
        except OSError as error:
            raise ExecutionFailure(
                f"the command could not be started: {error.strerror or error}", code="spawn_failed"
            ) from error
        return LocalRunningExecution(
            process,
            context,
            capture_bytes=self._capture_bytes,
            kill_grace_seconds=self._kill_grace,
        )
