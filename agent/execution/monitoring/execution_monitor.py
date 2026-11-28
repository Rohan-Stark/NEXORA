"""Execution monitor: periodic resource samples of a running container."""

import asyncio
import contextlib
from collections.abc import Callable

from nexora_agent.app.retry import Sleep
from nexora_agent.execution.docker.container_lifecycle import ExecutionRecord
from nexora_agent.execution.docker.docker_client import DockerClient
from nexora_agent.execution.docker.errors import DockerError
from nexora_agent.execution.execution_event import EventKind
from nexora_agent.execution.monitoring.container_metrics import ContainerStats
from nexora_agent.logging.logger import get_logger
from nexora_agent.logging.records import LogLevel

_log = get_logger(__name__)


class ExecutionMonitor:
    """Samples CPU, memory and process count; remembers the peak; warns before a limit is hit."""

    def __init__(
        self,
        client: DockerClient,
        *,
        interval_seconds: float = 5.0,
        warn_fraction: float = 0.9,
        sleep: Sleep = asyncio.sleep,
        on_sample: Callable[[ExecutionRecord, ContainerStats], None] | None = None,
    ) -> None:
        self._client = client
        self._interval = interval_seconds
        self._warn_fraction = warn_fraction
        self._sleep = sleep
        self._on_sample = on_sample

    async def sample(self, record: ExecutionRecord) -> ContainerStats | None:
        if record.container_id is None:
            return None
        try:
            stats = await self._client.stats(record.container_id)
        except DockerError as error:
            _log.debug("monitor.sample_failed", error=error.message)
            return None
        if stats is None:
            return None
        record.last_stats = stats
        record.peak_memory_bytes = max(record.peak_memory_bytes, stats.memory_bytes)
        self._warn(record, stats)
        if self._on_sample is not None:
            self._on_sample(record, stats)
        return stats

    def watch(self, record: ExecutionRecord) -> asyncio.Task[None]:
        return asyncio.create_task(self._loop(record), name=f"monitor-{record.key[0]}")

    async def _loop(self, record: ExecutionRecord) -> None:
        with contextlib.suppress(asyncio.CancelledError):
            while True:
                await self.sample(record)
                await self._sleep(self._interval)

    def _warn(self, record: ExecutionRecord, stats: ContainerStats) -> None:
        limit = record.spec.pids_limit if record.spec else 0
        checks = (
            ("memory", stats.memory_fraction, f"memory at {stats.memory_mib:.0f} MiB"),
            ("pids", stats.pids / limit if limit else 0.0, f"{stats.pids} processes"),
        )
        for name, fraction, text in checks:
            if fraction >= self._warn_fraction and name not in record.warned:
                record.warned.add(name)
                record.events.emit(
                    EventKind.LIMIT,
                    f"{text} is {fraction:.0%} of the {name} limit",
                    LogLevel.WARNING,
                    resource=name,
                    fraction=round(fraction, 3),
                )
