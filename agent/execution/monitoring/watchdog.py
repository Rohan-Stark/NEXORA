"""Execution watchdog: the backstop that forces cleanup when normal supervision does not."""

import asyncio
import contextlib
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.execution.docker.cleanup_manager import CleanupManager
from nexora_agent.execution.docker.container_lifecycle import ContainerLifecycleManager
from nexora_agent.execution.execution_event import EventKind
from nexora_agent.execution.runtime_state import ContainerState
from nexora_agent.logging.logger import get_logger
from nexora_agent.logging.records import LogLevel

_log = get_logger(__name__)
_ABUSE_SAMPLES = 3
_ABUSE_FRACTION = 0.98


@dataclass(slots=True)
class WatchdogReport:
    killed: list[str] = field(default_factory=list)
    abusive: list[str] = field(default_factory=list)
    orphans_removed: int = 0


class Watchdog:
    """Periodically checks every running container.

    * Timeout: the executor stops a task at its deadline; if the container is still running
      `grace_seconds` later (a hung stop, a stuck agent task), the watchdog kills it.
    * Resource abuse: memory pinned at the limit for several samples is reported while it happens.
    * Zombies: containers this agent owns that no execution tracks are removed.
    """

    def __init__(
        self,
        lifecycle: ContainerLifecycleManager,
        cleanup: CleanupManager,
        *,
        interval_seconds: float = 5.0,
        grace_seconds: float = 15.0,
        sweep_every: int = 6,
        orphan_min_age_seconds: float = 30.0,
        metrics: RuntimeMetrics | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lifecycle = lifecycle
        self._cleanup = cleanup
        self._interval = interval_seconds
        self._grace = grace_seconds
        self._sweep_every = max(1, sweep_every)
        self._min_age = orphan_min_age_seconds
        self._metrics = metrics
        self._clock = clock
        self._cycles = 0
        self._pinned: dict[tuple[object, int], int] = {}

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.check_once()
            except Exception:
                _log.exception("watchdog.cycle_failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=self._interval)

    async def check_once(self) -> WatchdogReport:
        report = WatchdogReport()
        now = self._clock()
        records = self._lifecycle.active()
        for record in records:
            if record.machine.state is not ContainerState.RUNNING:
                continue
            deadline = record.deadline
            if deadline is not None and now > deadline + self._grace and not record.force_killed:
                record.timed_out = True
                record.events.emit(
                    EventKind.WATCHDOG,
                    f"still running {now - deadline:.0f}s past its deadline; killing",
                    LogLevel.ERROR,
                )
                await self._lifecycle.kill(record, "watchdog: deadline exceeded")
                report.killed.append(str(record.context.task_id))
                continue
            stats = record.last_stats
            if stats is not None and stats.memory_fraction >= _ABUSE_FRACTION:
                count = self._pinned.get(record.key, 0) + 1
                self._pinned[record.key] = count
                if count == _ABUSE_SAMPLES:
                    record.events.emit(
                        EventKind.WATCHDOG,
                        "memory has been at its limit for several samples; the task may be killed",
                        LogLevel.WARNING,
                    )
                    report.abusive.append(str(record.context.task_id))
            else:
                self._pinned.pop(record.key, None)
        live = {record.key for record in records}
        for key in [key for key in self._pinned if key not in live]:
            del self._pinned[key]
        self._cycles += 1
        if self._cycles % self._sweep_every == 0:
            sweep = await self._cleanup.sweep(
                self._lifecycle.active_container_ids(),
                frozenset(str(record.context.task_id) for record in records),
                min_age_seconds=self._min_age,
            )
            report.orphans_removed = sweep.containers_removed
        return report
