"""Container lifecycle: tracked executions and the operations that move a container through its states."""

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.execution.context import ExecutionContext
from nexora_agent.execution.docker.docker_client import DockerClient
from nexora_agent.execution.docker.errors import DockerError
from nexora_agent.execution.docker.models import ContainerSpec
from nexora_agent.execution.execution_event import EventKind, ExecutionEventLog
from nexora_agent.execution.monitoring.container_metrics import ContainerStats
from nexora_agent.execution.runtime_state import (
    ContainerState,
    ExecutionStateMachine,
    StateChange,
)
from nexora_agent.logging.logger import get_logger
from nexora_agent.logging.records import LogLevel

_log = get_logger(__name__)


@dataclass(slots=True)
class ExecutionRecord:
    """The agent's view of one execution, from acceptance to cleanup."""

    context: ExecutionContext
    image: str
    events: ExecutionEventLog
    machine: ExecutionStateMachine
    container_id: str | None = None
    image_id: str | None = None
    spec: ContainerSpec | None = None
    pull_seconds: float | None = None
    start_seconds: float | None = None
    started_at: datetime | None = None
    started_monotonic: float | None = None
    stop_reason: str | None = None
    timed_out: bool = False
    force_killed: bool = False
    oom_killed: bool = False
    last_stats: ContainerStats | None = None
    peak_memory_bytes: int = 0
    warned: set[str] = field(default_factory=set)

    @property
    def key(self) -> tuple[UUID, int]:
        return (self.context.task_id, self.context.attempt)

    @property
    def deadline(self) -> float | None:
        """Monotonic time at which the run timeout expires (None until the container runs)."""
        if self.started_monotonic is None:
            return None
        return self.started_monotonic + self.context.timeout_seconds


class ContainerLifecycleManager:
    """Registers executions and drives container state: create, start, stop, kill, remove."""

    def __init__(
        self,
        client: DockerClient,
        *,
        stop_grace_seconds: float = 5.0,
        metrics: RuntimeMetrics | None = None,
    ) -> None:
        self._client = client
        self._grace = stop_grace_seconds
        self._metrics = metrics
        self._records: dict[tuple[UUID, int], ExecutionRecord] = {}

    def register(self, context: ExecutionContext, image: str) -> ExecutionRecord:
        events = context.events or ExecutionEventLog()

        def on_change(change: StateChange) -> None:
            events.emit(
                EventKind.STATE,
                f"container {change.target.value}"
                + (f": {change.detail}" if change.detail else ""),
                LogLevel.ERROR if change.target is ContainerState.FAILED else LogLevel.INFO,
                state=change.target.value,
            )

        machine = ExecutionStateMachine(on_change)
        record = ExecutionRecord(context=context, image=image, events=events, machine=machine)
        self._records[record.key] = record
        return record

    def active(self) -> list[ExecutionRecord]:
        return list(self._records.values())

    def get(self, key: tuple[UUID, int]) -> ExecutionRecord | None:
        return self._records.get(key)

    def forget(self, record: ExecutionRecord) -> None:
        self._records.pop(record.key, None)

    def active_container_ids(self) -> set[str]:
        return {record.container_id for record in self._records.values() if record.container_id}

    async def create(self, record: ExecutionRecord, spec: ContainerSpec) -> str:
        record.spec = spec
        record.container_id = await self._client.create_container(spec)
        record.events.emit(
            EventKind.CONTAINER,
            f"container created ({record.container_id[:12]})",
            container_id=record.container_id,
        )
        return record.container_id

    async def start(self, record: ExecutionRecord) -> None:
        """Start the created container; STARTING until the runtime confirms, then RUNNING."""
        assert record.container_id is not None  # noqa: S101 - create() comes first
        if record.machine.state is not ContainerState.STARTING:  # a retry stays in STARTING
            record.machine.transition(ContainerState.STARTING)
        began = time.monotonic()
        await self._client.start_container(record.container_id)
        record.start_seconds = round(time.monotonic() - began, 3)
        record.started_monotonic = time.monotonic()
        record.started_at = datetime.now(UTC)
        record.machine.transition(ContainerState.RUNNING)
        if self._metrics is not None:
            self._metrics.observe("container_start_time", record.start_seconds)

    async def stop(self, record: ExecutionRecord, reason: str) -> None:
        """Ask the container to stop (SIGTERM, then SIGKILL after the grace period)."""
        if record.container_id is None:
            return
        record.stop_reason = record.stop_reason or reason
        record.events.emit(EventKind.CONTAINER, f"stopping container: {reason}", LogLevel.WARNING)
        try:
            await self._client.stop_container(record.container_id, self._grace)
        except DockerError as error:
            _log.warning("container.stop_failed", error=error.message)
            await self.kill(record, reason)

    async def kill(self, record: ExecutionRecord, reason: str) -> None:
        if record.container_id is None:
            return
        record.stop_reason = record.stop_reason or reason
        record.force_killed = True
        record.events.emit(EventKind.CONTAINER, f"killing container: {reason}", LogLevel.WARNING)
        try:
            await self._client.kill_container(record.container_id)
        except DockerError as error:
            _log.error("container.kill_failed", error=error.message)

    async def remove(self, record: ExecutionRecord) -> bool:
        """Remove the container and its anonymous volumes; True when it is gone."""
        if record.container_id is None:
            return True
        try:
            await self._client.remove_container(record.container_id)
            return await self._client.inspect_container(record.container_id) is None
        except DockerError as error:
            _log.warning("container.remove_failed", error=error.message)
            return False
