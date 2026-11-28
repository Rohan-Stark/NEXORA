"""Result collection: turns what happened to a container into the result sent to the coordinator."""

import asyncio
import contextlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nexora_agent.execution.docker.container_builder import MIB
from nexora_agent.execution.docker.container_lifecycle import ExecutionRecord
from nexora_agent.execution.docker.models import ContainerInfo
from nexora_agent.execution.failures import (
    FailureCategory,
    StructuredError,
    structured_error,
)
from nexora_agent.execution.log_capture import LogCapture
from nexora_agent.execution.result import (
    ContainerMetadata,
    ExecutionResult,
    TerminationReason,
    clip_message,
    normalize_exit_code,
)
from nexora_agent.logging.logger import get_logger

_log = get_logger(__name__)


class ExecutionResultCollector:
    """Builds `ExecutionResult`s and keeps a local archive of the last ones.

    The archive is the node's own copy: if the coordinator never learns a result, an operator can still
    read what the task printed and how the container ended.
    """

    def __init__(self, archive_dir: Path | None = None, *, keep: int = 50) -> None:
        self._archive_dir = archive_dir
        self._keep = keep

    # -- after the container ran ----------------------------------------------------------------

    def collect(
        self,
        record: ExecutionRecord,
        info: ContainerInfo | None,
        capture: LogCapture | None,
        *,
        node_error: StructuredError | None = None,
        limits: dict[str, Any] | None = None,
    ) -> ExecutionResult:
        duration = self._duration(record)
        exit_code = (
            None if info is None or info.exit_code is None else normalize_exit_code(info.exit_code)
        )
        oom = record.oom_killed or (info is not None and info.oom_killed)
        failure: StructuredError | None = None
        message: str | None = None
        reason = TerminationReason.EXITED
        if node_error is not None:
            reason = node_error.termination_reason or TerminationReason.START_FAILED
            failure, message, exit_code = node_error, node_error.message, None
        elif record.timed_out:
            reason, exit_code = TerminationReason.TIMEOUT, None
            message = f"task exceeded its timeout of {record.context.timeout_seconds:g} seconds"
            failure = structured_error(
                FailureCategory.TIMEOUT,
                "run_timeout",
                message,
                timeout_seconds=record.context.timeout_seconds,
            )
        elif oom:
            reason = TerminationReason.OOM_KILLED
            limit = limits.get("memory_mib") if limits else None
            message = (
                f"the container ran out of memory (limit {limit} MiB)"
                if limit
                else "the container ran out of memory"
            )
            failure = structured_error(FailureCategory.OOM, "oom_killed", message, memory_mib=limit)
        elif record.stop_reason is not None:
            message = f"stopped: {record.stop_reason}"
        elif exit_code is not None and exit_code != 0:
            message = f"the command exited with code {exit_code}"
            failure = structured_error(
                FailureCategory.EXECUTION, "non_zero_exit", message, exit_code=exit_code
            )
        if record.stop_reason is not None and failure is None and exit_code not in (None, 0):
            failure = structured_error(
                FailureCategory.EXECUTION,
                "stopped",
                f"stopped: {record.stop_reason}",
                exit_code=exit_code,
            )
        return ExecutionResult(
            termination_reason=reason,
            exit_code=exit_code,
            duration_seconds=duration,
            error_message=clip_message(message) if message else None,
            stdout=capture.stdout if capture else "",
            stderr=capture.stderr if capture else "",
            stdout_truncated=capture.stdout_truncated if capture else False,
            stderr_truncated=capture.stderr_truncated if capture else False,
            started_at=record.started_at,
            output_bytes=capture.output_bytes if capture else 0,
            failure=failure.to_json() if failure else None,
            container=self._metadata(record, info, limits),
        )

    # -- the container never ran ---------------------------------------------------------------

    def collect_failure(
        self, record: ExecutionRecord, error: StructuredError, limits: dict[str, Any] | None = None
    ) -> ExecutionResult:
        reason = error.termination_reason or TerminationReason.START_FAILED
        return ExecutionResult(
            termination_reason=reason,
            error_message=clip_message(error.message),
            started_at=None,
            failure=error.to_json(),
            container=self._metadata(record, None, limits),
        )

    # -- helpers -------------------------------------------------------------------------------

    @staticmethod
    def _duration(record: ExecutionRecord) -> float | None:
        if record.started_monotonic is None:
            return None
        return round(time.monotonic() - record.started_monotonic, 3)

    @staticmethod
    def _metadata(
        record: ExecutionRecord, info: ContainerInfo | None, limits: dict[str, Any] | None
    ) -> ContainerMetadata:
        peak = record.peak_memory_bytes / MIB if record.peak_memory_bytes else None
        return ContainerMetadata(
            container_id=record.container_id,
            image=record.image,
            image_id=record.image_id,
            oom_killed=record.oom_killed or bool(info and info.oom_killed),
            started_at=record.started_at,
            finished_at=(info.finished_at if info else None) or datetime.now(UTC),
            pull_seconds=record.pull_seconds,
            start_seconds=record.start_seconds,
            peak_memory_mib=round(peak, 1) if peak is not None else None,
            limits=limits or {},
            lifecycle=record.machine.timeline(),
        )

    # -- local archive -------------------------------------------------------------------------

    async def archive(self, record: ExecutionRecord, result: ExecutionResult) -> Path | None:
        """Write the result, events and output tails to the node's own archive."""
        if self._archive_dir is None:
            return None
        document = {
            "task_id": str(record.context.task_id),
            "attempt": record.context.attempt,
            "result": result.model_dump(mode="json"),
            "events": record.events.to_json(),
        }
        name = f"{record.context.task_id}-{record.context.attempt}.json"
        try:
            return await asyncio.to_thread(self._write, name, document)
        except OSError as error:
            _log.warning("execution.archive_failed", error=str(error))
            return None

    def _write(self, name: str, document: dict[str, Any]) -> Path:
        assert self._archive_dir is not None  # noqa: S101 - checked by the caller
        self._archive_dir.mkdir(parents=True, exist_ok=True)
        target = self._archive_dir / name
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(document, indent=2), encoding="utf-8")
        temporary.replace(target)
        self._prune()
        return target

    def _prune(self) -> None:
        assert self._archive_dir is not None  # noqa: S101 - checked by the caller
        files = sorted(self._archive_dir.glob("*.json"), key=lambda item: item.stat().st_mtime)
        for stale in files[: max(0, len(files) - self._keep)]:
            with contextlib.suppress(OSError):
                stale.unlink()
