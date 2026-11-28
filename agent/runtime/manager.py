import asyncio
import contextlib
import shutil
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from nexora_agent import __version__
from nexora_agent.app.identity import NodeIdentity
from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.communication.models import (
    ActiveTaskRef,
    AssignmentWire,
    HeartbeatResponse,
    ResultRequest,
    StopOrder,
)
from nexora_agent.config.settings import AgentSettings
from nexora_agent.exceptions import AgentError, ExecutionFailure, TaskValidationFailure
from nexora_agent.execution.context import ExecutionContext, ResourceLimits
from nexora_agent.execution.engine import ExecutionEngine
from nexora_agent.execution.execution_event import ExecutionEvent, ExecutionEventLog
from nexora_agent.execution.processes import is_same_process, kill_process_tree
from nexora_agent.execution.result import (
    ExecutionResult,
    TerminationReason,
    clip_message,
)
from nexora_agent.logging.logger import bind_task, get_logger
from nexora_agent.logging.records import LogLevel
from nexora_agent.logging.streamer import LogStreamer, TaskLogSink
from nexora_agent.runtime.registry import RunningTask, TaskPhase, TaskRegistry
from nexora_agent.runtime.task import TaskSpec
from nexora_agent.services.reporting import TaskReporter
from nexora_agent.state.local_store import LocalStore, RunningTaskRecord
from nexora_agent.state.node_state import NodeRuntimeState, NodeStateMachine, StateTransition

_log = get_logger(__name__)
_HEALTHY = {NodeRuntimeState.ONLINE, NodeRuntimeState.IDLE, NodeRuntimeState.BUSY}


class RuntimeManager:
    """Owns the node lifecycle: accepting work, running it, keeping the state machine in step.

    Implements the dispatcher side of task delivery and the heartbeat observer side of connectivity.
    The agent never schedules: it runs what it is given and obeys stop orders.
    """

    def __init__(
        self,
        settings: AgentSettings,
        identity: NodeIdentity,
        state: NodeStateMachine,
        engine: ExecutionEngine,
        reporter: TaskReporter,
        streamer: LogStreamer,
        store: LocalStore,
        registry: TaskRegistry,
        metrics: RuntimeMetrics,
    ) -> None:
        self._settings = settings
        self._identity = identity
        self._state = state
        self._engine = engine
        self._reporter = reporter
        self._streamer = streamer
        self._store = store
        self._registry = registry
        self._metrics = metrics
        self._poll_now: Callable[[], None] | None = None
        self._extra_health: Callable[[], dict[str, Any]] | None = None
        self._reregister: Callable[[], Awaitable[object]] | None = None
        self._reregistering: asyncio.Task[None] | None = None
        self._running = False
        self._paused = False
        self._stopping = False
        self._started_at = time.monotonic()
        self.failed = asyncio.Event()
        state.add_listener(self._on_transition)

    @property
    def paused(self) -> bool:
        return self._paused

    def bind_registration(self, reregister: Callable[[], Awaitable[object]]) -> None:
        self._reregister = reregister

    def bind_poll_trigger(self, poll_now: Callable[[], None]) -> None:
        self._poll_now = poll_now

    def bind_health_extra(self, extra: Callable[[], dict[str, Any]]) -> None:
        self._extra_health = extra

    # -- lifecycle ----------------------------------------------------------------------------

    async def start(self) -> None:
        await self._reap_orphans()
        removed = await self._engine.recover()
        if removed:
            _log.warning("runtime.engine_orphans_removed", count=removed)
        await self._engine.open()
        restored_logs = self._streamer.restore()
        restored_reports = self._reporter.restore()
        if restored_logs or restored_reports:
            _log.info("runtime.restored", log_entries=restored_logs, reports=restored_reports)
        self._streamer.start()
        self._reporter.start()
        self._running = True
        self._sync_state()
        _log.info("runtime.started", state=self._state.state.value)

    async def stop(self) -> None:
        """Stop accepting work, let running tasks finish within the grace period, flush, persist."""
        self._stopping = True
        runners = [task.runner for task in self._registry.all() if task.runner is not None]
        if runners:
            _, pending = await asyncio.wait(runners, timeout=self._settings.shutdown_grace_seconds)
            for task in self._registry.all():
                if task.runner in pending:
                    # Unreported on purpose: the coordinator's loss rules (DM-0016) decide the outcome.
                    task.discarded = True
                    _log.warning("task.abandoned_on_shutdown", task_id=str(task.spec.task_id))
                    if task.execution is not None:
                        await task.execution.stop("agent shutdown")
            if pending:
                await asyncio.wait(pending, timeout=self._settings.kill_grace_seconds + 5)
        await self._streamer.stop(self._settings.log_final_flush_timeout)
        await self._reporter.stop(self._settings.shutdown_grace_seconds)
        await self._engine.close()
        if self._reregistering is not None and not self._reregistering.done():
            self._reregistering.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reregistering
        self._running = False
        if self._state.state is not NodeRuntimeState.OFFLINE:
            with contextlib.suppress(AgentError):
                self._state.transition(NodeRuntimeState.OFFLINE, "agent shutdown")
        self._store.state.runtime_state = self._state.state.value
        self._store.save()
        _log.info("runtime.stopped")

    def pause(self) -> None:
        """Stop starting new tasks; running tasks and heartbeats continue."""
        self._paused = True
        _log.info("runtime.paused")

    def resume(self) -> None:
        self._paused = False
        _log.info("runtime.resumed")
        if self._poll_now is not None:
            self._poll_now()

    def health(self) -> dict[str, Any]:
        state = self._state.state
        status = (
            "ok"
            if state in _HEALTHY
            else "error"
            if state is NodeRuntimeState.ERROR
            else "degraded"
        )
        tasks = self._registry.all()
        report: dict[str, Any] = {
            "status": status,
            "state": state.value,
            "version": __version__,
            "environment": self._settings.environment,
            "node_id": str(self._identity.node_id) if self._identity.node_id else None,
            "node_name": self._identity.node_name,
            "tags": list(self._identity.tags),
            "session_id": str(self._identity.session_id),
            "uptime_seconds": round(time.monotonic() - self._started_at, 1),
            "paused": self._paused,
            "tasks": {
                "executing": self._registry.executing_count(),
                "awaiting_report": sum(1 for task in tasks if task.phase is TaskPhase.REPORTING),
                "active": [
                    {
                        "task_id": str(task.spec.task_id),
                        "attempt": task.spec.attempt,
                        "phase": task.phase.value,
                    }
                    for task in tasks
                ],
            },
            "pending": {
                "reports": self._reporter.pending_count,
                "log_entries": self._streamer.pending_count,
            },
            "metrics": self._metrics.snapshot(),
            "transitions": [
                {
                    "from": change.source.value,
                    "to": change.target.value,
                    "reason": change.reason,
                    "at": change.at.isoformat(),
                }
                for change in self._state.history[-10:]
            ],
        }
        if self._extra_health is not None:
            report.update(self._extra_health())
        report.update(self._engine.health())
        return report

    # -- dispatcher (TaskDispatcher) ---------------------------------------------------------

    async def dispatch(self, specs: list[TaskSpec]) -> None:
        if not self._running or self._stopping or self._paused:
            _log.debug(
                "task.not_accepted",
                running=self._running,
                paused=self._paused,
                stopping=self._stopping,
                count=len(specs),
            )
            return
        for spec in specs:
            task = self._registry.add(spec)
            if task is None:
                continue
            _log.info(
                "task.accepted", task_id=str(spec.task_id), attempt=spec.attempt, name=spec.name
            )
            task.runner = asyncio.create_task(self._execute(task), name=f"task-{spec.task_id}")
            task.runner.add_done_callback(self._runner_finished)
        self._sync_state()

    async def reject(self, assignment: AssignmentWire, error: TaskValidationFailure) -> None:
        if self._reporter.has_pending(assignment.task_id, assignment.attempt):
            return
        result = ExecutionResult.start_failure(error.message)
        self._reporter.report_result(
            assignment.task_id,
            assignment.attempt,
            ResultRequest(
                attempt=assignment.attempt,
                termination_reason=TerminationReason.START_FAILED,
                error_message=result.error_message,
            ),
        )
        self._metrics.record_execution(success=False, timed_out=False, duration_seconds=None)

    async def stop_tasks(self, orders: list[StopOrder]) -> None:
        for order in orders:
            task = self._registry.get(order.task_id, order.attempt)
            _log.info(
                "task.stop_ordered",
                task_id=str(order.task_id),
                attempt=order.attempt,
                reason=order.reason,
                known=task is not None,
            )
            if task is None:
                continue
            task.discarded = True
            self._reporter.discard(order.task_id, order.attempt)
            if task.execution is not None:
                await task.execution.stop(order.reason)
            elif task.phase is TaskPhase.REPORTING:
                self._registry.remove(order.task_id, order.attempt)

    # -- heartbeat observer ------------------------------------------------------------------

    def on_heartbeat_success(self, response: HeartbeatResponse) -> None:
        if self._state.state is NodeRuntimeState.OFFLINE and not self._stopping:
            self._state.transition(NodeRuntimeState.ONLINE, "heartbeat succeeded")
        self._sync_state()

    def on_heartbeat_failure(self, error: AgentError, consecutive_failures: int) -> None:
        if (
            consecutive_failures >= self._settings.offline_after_failed_heartbeats
            and self._state.state in _HEALTHY
        ):
            self._state.transition(
                NodeRuntimeState.OFFLINE, f"{consecutive_failures} consecutive heartbeats failed"
            )

    def on_credentials_rejected(self) -> None:
        if self._reregister is None or self._stopping:
            return
        if self._reregistering is None or self._reregistering.done():
            self._reregistering = asyncio.create_task(self._run_reregistration(), name="reregister")

    def active_tasks(self) -> list[ActiveTaskRef]:
        return self._registry.active_refs()

    def on_result_settled(self, task_id: UUID, attempt: int) -> None:
        self._registry.remove(task_id, attempt)

    # -- execution ---------------------------------------------------------------------------

    async def _run_reregistration(self) -> None:
        assert self._reregister is not None  # noqa: S101 - checked by the caller
        try:
            await self._reregister()
        except AgentError as error:
            _log.error(
                "runtime.reregistration_failed", error_code=error.code, message=error.message
            )
        self._sync_state()

    async def _execute(self, task: RunningTask) -> None:
        spec = task.spec
        bind_task(str(spec.task_id), spec.attempt)
        sink = self._streamer.sink_for(spec.task_id, spec.attempt)
        events = ExecutionEventLog(lambda event: _forward_event(sink, event))
        context = ExecutionContext(
            task_id=spec.task_id,
            attempt=spec.attempt,
            command=spec.command,
            environment=spec.environment,
            timeout_seconds=float(spec.timeout_seconds),
            working_dir=self._settings.state_dir / "work" / f"{spec.task_id}-{spec.attempt}",
            output=sink,
            image=spec.image,
            node_id=self._identity.node_id,
            limits=ResourceLimits(spec.cpu_cores, spec.memory_mib, spec.gpu),
            events=events,
        )
        try:
            execution = await self._engine.start(context)
        except ExecutionFailure as failure:
            sink.system(LogLevel.ERROR, failure.message)
            await self._finish(
                task, failure.result or ExecutionResult.start_failure(failure.message), sink
            )
            return
        except Exception as error:
            _log.exception("task.start_crashed")
            message = f"agent error while starting the task: {error}"
            sink.system(LogLevel.ERROR, message)
            await self._finish(task, ExecutionResult.start_failure(message), sink)
            return
        task.execution = execution
        task.phase = TaskPhase.RUNNING
        task.started_at = datetime.now(UTC)
        if task.discarded:
            await execution.stop("stopped before start was reported")
            await self._finish(task, None, sink)
            return
        self._track_process(spec, execution.pid, execution.create_time)
        self._reporter.report_started(spec.task_id, spec.attempt, execution.handle)
        sink.system(LogLevel.INFO, f"task started ({execution.handle})")
        try:
            result: ExecutionResult | None = await execution.wait()
        except Exception as error:
            _log.exception("task.supervision_failed")
            result = ExecutionResult.start_failure(
                f"agent error while supervising the task: {error}"
            )
        await self._finish(task, result, sink)

    async def _finish(
        self, task: RunningTask, result: ExecutionResult | None, sink: TaskLogSink
    ) -> None:
        spec = task.spec
        self._untrack_process(spec)
        await asyncio.to_thread(
            shutil.rmtree,
            self._settings.state_dir / "work" / f"{spec.task_id}-{spec.attempt}",
            True,
        )
        if task.discarded or result is None:
            self._streamer.close_task(spec.task_id, spec.attempt)
            self._registry.remove(spec.task_id, spec.attempt)
            self._sync_state()
            return
        self._metrics.record_execution(
            success=result.success,
            timed_out=result.termination_reason is TerminationReason.TIMEOUT,
            duration_seconds=result.duration_seconds,
        )
        _log.info(
            "task.finished",
            reason=result.termination_reason.value,
            exit_code=result.exit_code,
            duration_seconds=result.duration_seconds,
            success=result.success,
        )
        sink.system(
            LogLevel.INFO if result.success else LogLevel.ERROR,
            f"task finished: {result.termination_reason.value}"
            + (f", exit code {result.exit_code}" if result.exit_code is not None else ""),
        )
        await self._streamer.flush(
            spec.task_id, timeout_seconds=self._settings.log_final_flush_timeout
        )
        self._streamer.close_task(spec.task_id, spec.attempt)
        task.phase = TaskPhase.REPORTING
        self._reporter.report_result(spec.task_id, spec.attempt, _result_request(spec, result))
        self._sync_state()
        if self._poll_now is not None:
            self._poll_now()

    def _runner_finished(self, runner: asyncio.Task[None]) -> None:
        if not runner.cancelled() and runner.exception() is not None:
            _log.error("task.runner_crashed", error=repr(runner.exception()))

    # -- state ---------------------------------------------------------------------------------

    def _sync_state(self) -> None:
        if not self._running or self._state.state not in _HEALTHY:
            return
        busy = self._registry.executing_count() > 0
        target = NodeRuntimeState.BUSY if busy else NodeRuntimeState.IDLE
        reason = "task running" if busy else "no tasks running"
        self._state.ensure(target, reason)

    def _on_transition(self, change: StateTransition) -> None:
        _log.info(
            "state.transition",
            source=change.source.value,
            target=change.target.value,
            reason=change.reason,
        )
        self._store.state.runtime_state = change.target.value
        if change.target is NodeRuntimeState.ERROR:
            self.failed.set()

    # -- local process tracking --------------------------------------------------------------

    def _track_process(self, spec: TaskSpec, pid: int | None, create_time: float | None) -> None:
        if pid is None or create_time is None:
            return
        self._store.state.running_tasks.append(
            RunningTaskRecord(
                task_id=spec.task_id, attempt=spec.attempt, pid=pid, create_time=create_time
            )
        )
        self._store.save()

    def _untrack_process(self, spec: TaskSpec) -> None:
        records = self._store.state.running_tasks
        kept = [r for r in records if not (r.task_id == spec.task_id and r.attempt == spec.attempt)]
        if len(kept) != len(records):
            self._store.state.running_tasks = kept
            self._store.save()

    async def _reap_orphans(self) -> None:
        """Kill processes a previous agent instance started and never reaped."""
        leftovers = self._store.state.running_tasks
        for record in leftovers:
            if is_same_process(record.pid, record.create_time):
                _log.warning("runtime.orphan_killed", task_id=str(record.task_id), pid=record.pid)
                await asyncio.to_thread(
                    kill_process_tree, record.pid, self._settings.kill_grace_seconds
                )
        if leftovers:
            self._store.state.running_tasks = []
            self._store.save()


def _forward_event(sink: TaskLogSink, event: ExecutionEvent) -> None:
    """The platform's own account of the execution goes to the task's log, on the system stream."""
    sink.system(event.level, f"[{event.kind.value}] {event.message}")


def _result_request(spec: TaskSpec, result: ExecutionResult) -> ResultRequest:
    message = result.error_message
    if message is None and not result.success and result.exit_code is not None:
        message = f"the command exited with code {result.exit_code}"
    failure = result.failure or {}
    return ResultRequest(
        attempt=spec.attempt,
        termination_reason=result.termination_reason,
        exit_code=result.exit_code,
        duration_seconds=result.duration_seconds,
        error_message=clip_message(message) if message else None,
        failure_category=failure.get("category"),
        retryable=failure.get("retryable"),
        recovery=clip_message(failure["recommendation"], 512)
        if failure.get("recommendation")
        else None,
        output_bytes=result.output_bytes or None,
        container=result.container,
    )
