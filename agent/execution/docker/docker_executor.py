"""Docker execution engine: one task, one container, from image resolution to cleanup."""

import asyncio
import contextlib
import time
from typing import Any

from nexora_agent.app.retry import RetryPolicy, Sleep, retry_async
from nexora_agent.exceptions import ExecutionFailure
from nexora_agent.execution.context import ExecutionContext
from nexora_agent.execution.docker.cleanup_manager import CleanupManager
from nexora_agent.execution.docker.container_builder import ContainerBuilder
from nexora_agent.execution.docker.container_lifecycle import (
    ContainerLifecycleManager,
    ExecutionRecord,
)
from nexora_agent.execution.docker.docker_client import DockerClient
from nexora_agent.execution.docker.errors import (
    ContainerCreateError,
    ContainerNotFound,
    ContainerStartError,
    DockerError,
    DockerTimeout,
    DockerUnavailable,
    ImageNotFound,
    ImagePullError,
    ImageRejected,
)
from nexora_agent.execution.docker.image_manager import ImageManager
from nexora_agent.execution.docker.models import ContainerInfo
from nexora_agent.execution.engine import ExecutionEngine, RunningExecution
from nexora_agent.execution.execution_event import EventKind
from nexora_agent.execution.failures import (
    FailureCategory,
    RetryDecision,
    StructuredError,
    structured_error,
)
from nexora_agent.execution.log_capture import LogCapture
from nexora_agent.execution.monitoring.execution_monitor import ExecutionMonitor
from nexora_agent.execution.result import ExecutionResult
from nexora_agent.execution.result_collector import ExecutionResultCollector
from nexora_agent.execution.runtime_state import ContainerState
from nexora_agent.logging.logger import get_logger
from nexora_agent.logging.records import LogLevel

_log = get_logger(__name__)
DEFAULT_RETRY = RetryPolicy(3, 0.5, 4.0)
_COMMAND_PROBLEMS = (
    "executable file not found",
    "no such file or directory",
    "permission denied",
    "not found in $path",
    "is a directory",
    "exec format error",
)
_RUNTIME_OUTAGE_ATTEMPTS = 5


def _is_command_problem(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _COMMAND_PROBLEMS)


class DockerRunningExecution(RunningExecution):
    """A started container; a supervisor task watches it, captures its output and cleans up after it."""

    def __init__(self, engine: "DockerExecutionEngine", record: ExecutionRecord) -> None:
        self._engine = engine
        self._record = record
        assert record.container_id is not None  # noqa: S101 - only built after a successful start
        self._container_id = record.container_id
        self._supervisor = asyncio.create_task(self._supervise(), name=f"docker-{record.key[0]}")
        self._supervisor.add_done_callback(self._after_supervisor)
        self._abandoning: asyncio.Task[None] | None = None

    @property
    def handle(self) -> str:
        return self._container_id

    @property
    def pid(self) -> int | None:
        return None

    @property
    def create_time(self) -> float | None:
        return None

    @property
    def record(self) -> ExecutionRecord:
        return self._record

    async def wait(self) -> ExecutionResult:
        return await asyncio.shield(self._supervisor)

    async def stop(self, reason: str) -> None:
        if not self._supervisor.done():
            await self._engine.lifecycle.stop(self._record, reason)
        with contextlib.suppress(Exception):
            await self._supervisor

    async def _supervise(self) -> ExecutionResult:
        try:
            return await self._engine.supervise(self._record)
        except asyncio.CancelledError:
            await asyncio.shield(self._engine.abandon(self._record))
            raise

    def _after_supervisor(self, task: asyncio.Task[ExecutionResult]) -> None:
        """A supervisor cancelled before its first step never ran its own cleanup; do it here."""
        if task.cancelled() and self._record.machine.state is not ContainerState.COMPLETED:
            self._abandoning = asyncio.get_running_loop().create_task(
                self._engine.abandon(self._record)
            )


class DockerExecutionEngine(ExecutionEngine):
    """Runs each task in its own container (the execution plane of the agent).

    Steps: validate the image, resolve it (pull if missing), build the container definition under the
    node's security policy, create and start it, stream its output while it runs, enforce the timeout,
    inspect how it ended, remove everything it created, and return a structured result.
    """

    def __init__(
        self,
        *,
        client: DockerClient,
        images: ImageManager,
        builder: ContainerBuilder,
        lifecycle: ContainerLifecycleManager,
        cleanup: CleanupManager,
        monitor: ExecutionMonitor,
        collector: ExecutionResultCollector,
        capture_bytes: int = 65_536,
        drain_seconds: float = 10.0,
        wait_slice_seconds: float = 1.0,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._client = client
        self._images = images
        self._builder = builder
        self.lifecycle = lifecycle
        self._cleanup = cleanup
        self._monitor = monitor
        self._collector = collector
        self._capture_bytes = capture_bytes
        self._drain = drain_seconds
        self._slice = wait_slice_seconds
        self._sleep = sleep

    # -- starting --------------------------------------------------------------------------------

    async def start(self, context: ExecutionContext) -> RunningExecution:
        if not context.image:
            raise ExecutionFailure("the task has no image", code="image_missing")
        record = self.lifecycle.register(context, context.image)
        try:
            await self._launch(record)
        except asyncio.CancelledError:
            await asyncio.shield(self.abandon(record))
            raise
        except Exception as error:
            raise await self._launch_failed(record, error) from error
        return DockerRunningExecution(self, record)

    async def _launch(self, record: ExecutionRecord) -> None:
        context = record.context
        assert context.image is not None  # noqa: S101 - checked by start()
        image = self._images.validate(context.image)
        record.image = image
        events = record.events

        events.emit(EventKind.IMAGE, f"resolving image {image}")
        resolved = await self._images.ensure(
            image,
            on_pull=lambda: self._begin_pull(record),
        )
        record.image_id = resolved.info.image_id
        record.pull_seconds = resolved.pull_seconds
        if resolved.pulled:
            events.emit(
                EventKind.IMAGE,
                f"image {image} pulled in {resolved.pull_seconds}s",
                seconds=resolved.pull_seconds,
            )
        else:
            events.emit(EventKind.IMAGE, f"image {image} is available locally")

        spec = self._builder.build(context, image=image)
        policy = context.retry_policy or DEFAULT_RETRY
        await retry_async(
            lambda: self.lifecycle.create(record, spec),
            policy,
            name="container_create",
            sleep=self._sleep,
        )
        await retry_async(
            lambda: self.lifecycle.start(record),
            policy,
            name="container_start",
            sleep=self._sleep,
        )
        events.emit(
            EventKind.CONTAINER,
            f"container running ({record.container_id[:12] if record.container_id else '?'})",
        )

    def _begin_pull(self, record: ExecutionRecord) -> None:
        record.machine.transition(ContainerState.PULLING_IMAGE, record.image)
        record.events.emit(EventKind.IMAGE, f"pulling image {record.image}")

    async def _launch_failed(self, record: ExecutionRecord, error: Exception) -> ExecutionFailure:
        structured = self._classify_launch_error(error)
        machine = record.machine
        if machine.can_transition(ContainerState.FAILED):
            machine.transition(ContainerState.FAILED, structured.code)
        record.events.emit(
            EventKind.FAILURE, structured.message, LogLevel.ERROR, failure=structured.to_json()
        )
        await self._finish_cleanup(record)
        result = self._collector.collect_failure(record, structured, self._limits(record))
        await self._collector.archive(record, result)
        self.lifecycle.forget(record)
        return ExecutionFailure(
            structured.message,
            result=result,
            code=structured.code,
            retryable=structured.retryable,
            category=structured.category.value,
        )

    @staticmethod
    def _classify_image_error(error: Exception) -> StructuredError | None:
        if isinstance(error, ImageNotFound):
            return structured_error(
                FailureCategory.IMAGE_PULL,
                "image_not_found",
                error.message,
                retry=RetryDecision.DO_NOT_RETRY,
            )
        if isinstance(error, ImagePullError):
            return structured_error(
                FailureCategory.IMAGE_PULL,
                "image_pull_failed",
                error.message,
                retry=RetryDecision.DO_NOT_RETRY if error.permanent else RetryDecision.RETRY,
            )
        if isinstance(error, DockerTimeout) and "pulling" in error.message:
            return structured_error(FailureCategory.IMAGE_PULL, "image_pull_timeout", error.message)
        return None

    @classmethod
    def _classify_launch_error(cls, error: Exception) -> StructuredError:
        image_error = cls._classify_image_error(error)
        if image_error is not None:
            return image_error
        if isinstance(error, ImageRejected | ExecutionFailure):
            return structured_error(
                FailureCategory.CONTAINER_STARTUP,
                error.code,
                error.message,
                retry=RetryDecision.DO_NOT_RETRY,
            )
        if isinstance(error, DockerUnavailable | DockerTimeout):
            return structured_error(FailureCategory.NODE, "docker_unavailable", error.message)
        if isinstance(error, ContainerStartError | ContainerCreateError):
            retry = (
                RetryDecision.DO_NOT_RETRY
                if _is_command_problem(error.message)
                else RetryDecision.RETRY_ELSEWHERE
            )
            return structured_error(
                FailureCategory.CONTAINER_STARTUP, error.code, error.message, retry=retry
            )
        if isinstance(error, DockerError):
            return structured_error(FailureCategory.CONTAINER_STARTUP, error.code, error.message)
        _log.exception("execution.launch_crashed", error=repr(error))
        return structured_error(
            FailureCategory.CONTAINER_STARTUP,
            "launch_crashed",
            f"agent error while starting the container: {error}",
        )

    # -- supervising -----------------------------------------------------------------------------

    async def supervise(self, record: ExecutionRecord) -> ExecutionResult:
        """Follow a running container to its end, then clean up and build the result."""
        context = record.context
        assert record.container_id is not None  # noqa: S101 - only called after a successful start
        capture = LogCapture(
            self._client,
            record.container_id,
            sink=context.output,
            events=record.events,
            capture_bytes=self._capture_bytes,
        )
        capture.start()
        monitor_task = self._monitor.watch(record)
        node_error: StructuredError | None = None
        info: ContainerInfo | None = None
        try:
            node_error = await self._await_exit(record)
            info = await self._inspect(record)
            self._settle_state(record, node_error, info)
            if not await capture.drain(self._drain):
                recovered = await capture.recover()
                if not capture.complete:
                    record.events.emit(
                        EventKind.LOGS,
                        "some output could not be captured and is missing from the log",
                        LogLevel.ERROR,
                    )
                else:
                    record.events.emit(
                        EventKind.LOGS, f"recovered {recovered} output lines after a stream break"
                    )
        except Exception as error:
            _log.exception("execution.supervision_failed", error=repr(error))
            node_error = structured_error(
                FailureCategory.NODE,
                "supervision_failed",
                f"agent error while supervising the container: {error}",
            )
            if record.machine.can_transition(ContainerState.FAILED):
                record.machine.transition(ContainerState.FAILED, "supervision_failed")
        finally:
            monitor_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await monitor_task
            await capture.cancel()
        await self._finish_cleanup(record)
        result = self._collector.collect(
            record, info, capture, node_error=node_error, limits=self._limits(record)
        )
        await self._collector.archive(record, result)
        self.lifecycle.forget(record)
        return result

    async def _await_exit(self, record: ExecutionRecord) -> StructuredError | None:
        """Block until the container stops, enforcing the run timeout; returns a node failure, if any."""
        assert record.container_id is not None  # noqa: S101 - only called after a successful start
        outages = 0
        while True:
            deadline = record.deadline
            remaining = (
                self._slice
                if deadline is None or record.timed_out
                else max(0.05, deadline - time.monotonic())
            )
            try:
                code = await self._client.wait_container(
                    record.container_id, min(self._slice, remaining)
                )
            except ContainerNotFound:
                return structured_error(
                    FailureCategory.NODE,
                    "container_vanished",
                    "the container disappeared while it was running",
                )
            except (DockerUnavailable, DockerTimeout) as error:
                outages += 1
                if outages >= _RUNTIME_OUTAGE_ATTEMPTS:
                    return structured_error(
                        FailureCategory.NODE,
                        "docker_unavailable",
                        f"the Docker daemon stopped answering: {error.message}",
                    )
                await self._sleep(0.5 * outages)
                continue
            outages = 0
            if code is not None:
                return None
            if deadline is not None and not record.timed_out and time.monotonic() >= deadline:
                record.timed_out = True
                record.events.emit(
                    EventKind.CONTAINER,
                    f"timeout of {record.context.timeout_seconds:g}s reached",
                    LogLevel.ERROR,
                )
                await self.lifecycle.stop(record, "timeout")

    async def _inspect(self, record: ExecutionRecord) -> ContainerInfo | None:
        assert record.container_id is not None  # noqa: S101 - only called after a successful start
        try:
            info = await self._client.inspect_container(record.container_id)
        except DockerError as error:
            _log.warning("execution.inspect_failed", error=error.message)
            return None
        if info is not None:
            record.oom_killed = info.oom_killed
        return info

    @staticmethod
    def _settle_state(
        record: ExecutionRecord, node_error: StructuredError | None, info: ContainerInfo | None
    ) -> None:
        machine = record.machine
        if machine.state is not ContainerState.RUNNING:
            return
        if node_error is not None:
            machine.transition(ContainerState.FAILED, node_error.code)
        elif record.stop_reason or record.timed_out or record.force_killed:
            machine.transition(ContainerState.STOPPED, record.stop_reason or "timeout")
        else:
            machine.transition(
                ContainerState.EXITED,
                f"exit code {info.exit_code}" if info and info.exit_code is not None else "",
            )

    async def _finish_cleanup(self, record: ExecutionRecord) -> None:
        machine = record.machine
        if machine.can_transition(ContainerState.CLEANING):
            machine.transition(ContainerState.CLEANING)
        await self._cleanup.cleanup(record)
        if machine.can_transition(ContainerState.COMPLETED):
            machine.transition(ContainerState.COMPLETED)

    async def abandon(self, record: ExecutionRecord) -> None:
        """The supervisor was cancelled (agent teardown): never leave the container behind."""
        await self.lifecycle.kill(record, "agent teardown")
        machine = record.machine
        if machine.can_transition(ContainerState.FAILED):
            machine.transition(ContainerState.FAILED, "agent teardown")
        await self._finish_cleanup(record)
        self.lifecycle.forget(record)

    def _limits(self, record: ExecutionRecord) -> dict[str, Any]:
        return self._builder.limits_report(record.spec) if record.spec is not None else {}

    # -- engine hooks ----------------------------------------------------------------------------

    async def recover(self) -> int:
        report = await self._cleanup.sweep(set(), frozenset())
        return report.containers_removed
