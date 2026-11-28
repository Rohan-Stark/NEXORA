"""Cleanup: nothing an execution created may outlive it, and nothing a dead agent left may stay."""

import asyncio
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.execution.docker.container_builder import LABEL_MANAGED, LABEL_OWNER, LABEL_TASK
from nexora_agent.execution.docker.container_lifecycle import ExecutionRecord
from nexora_agent.execution.docker.docker_client import DockerClient
from nexora_agent.execution.docker.errors import DockerError
from nexora_agent.execution.execution_event import EventKind
from nexora_agent.logging.logger import get_logger
from nexora_agent.logging.records import LogLevel

_log = get_logger(__name__)
REMOVE_ATTEMPTS = 3


@dataclass(slots=True)
class CleanupReport:
    container_removed: bool = True
    work_dir_removed: bool = True
    volumes_removed: int = 0
    networks_removed: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.container_removed and self.work_dir_removed and not self.problems


@dataclass(slots=True)
class SweepReport:
    containers_removed: int = 0
    volumes_removed: int = 0
    networks_removed: int = 0
    problems: list[str] = field(default_factory=list)


class CleanupManager:
    """Removes an execution's container, volumes, networks and temporary files, and sweeps orphans."""

    def __init__(
        self,
        client: DockerClient,
        *,
        owner: str,
        metrics: RuntimeMetrics | None = None,
        retry_delay: float = 0.2,
    ) -> None:
        self._client = client
        self._owner = owner
        self._metrics = metrics
        self._retry_delay = retry_delay

    async def cleanup(
        self, record: ExecutionRecord, *, work_dir: Path | None = None
    ) -> CleanupReport:
        report = CleanupReport()
        if record.container_id is not None:
            report.container_removed = await self._remove_container(record, report)
        await self._remove_labelled_resources(record, report)
        directory = work_dir if work_dir is not None else record.context.working_dir
        report.work_dir_removed = await asyncio.to_thread(self._remove_directory, directory, report)
        if self._metrics is not None:
            self._metrics.increment(
                "cleanup_success_count" if report.ok else "cleanup_failure_count"
            )
        record.events.emit(
            EventKind.CLEANUP,
            "cleanup finished"
            if report.ok
            else "cleanup incomplete: " + "; ".join(report.problems),
            LogLevel.INFO if report.ok else LogLevel.ERROR,
            container_removed=report.container_removed,
        )
        return report

    async def _remove_container(self, record: ExecutionRecord, report: CleanupReport) -> bool:
        assert record.container_id is not None  # noqa: S101 - checked by the caller
        for attempt in range(1, REMOVE_ATTEMPTS + 1):
            try:
                await self._client.remove_container(record.container_id)
                if await self._client.inspect_container(record.container_id) is None:
                    return True
            except DockerError as error:
                _log.warning("cleanup.remove_failed", attempt=attempt, error=error.message)
                last = error.message
            else:
                last = "container still present after removal"
            if attempt < REMOVE_ATTEMPTS:
                await asyncio.sleep(self._retry_delay * attempt)
        report.problems.append(f"container {record.container_id[:12]} not removed: {last}")
        return False

    async def _remove_labelled_resources(
        self, record: ExecutionRecord, report: CleanupReport
    ) -> None:
        labels = [f"{LABEL_TASK}={record.context.task_id}", f"{LABEL_OWNER}={self._owner}"]
        try:
            for volume in await self._client.list_volumes(labels):
                await self._client.remove_volume(volume.resource_id)
                report.volumes_removed += 1
            for network in await self._client.list_networks(labels):
                await self._client.remove_network(network.resource_id)
                report.networks_removed += 1
        except DockerError as error:
            report.problems.append(f"volume or network cleanup failed: {error.message}")

    @staticmethod
    def _remove_directory(directory: Path, report: CleanupReport) -> bool:
        if not directory.exists():
            return True
        shutil.rmtree(directory, ignore_errors=True)
        if directory.exists():
            report.problems.append(f"temporary directory {directory} not removed")
            return False
        return True

    async def sweep(
        self,
        keep_container_ids: set[str],
        keep_task_ids: frozenset[str] = frozenset(),
        *,
        min_age_seconds: float = 0.0,
    ) -> SweepReport:
        """Remove every container this agent owns that no execution is tracking (orphans and zombies).

        `min_age_seconds` protects a container created a moment ago whose execution has not recorded
        its id yet.
        """
        report = SweepReport()
        labels = [f"{LABEL_MANAGED}=true", f"{LABEL_OWNER}={self._owner}"]
        try:
            containers = await self._client.list_containers(labels)
        except DockerError as error:
            report.problems.append(f"could not list containers: {error.message}")
            return report
        now = datetime.now(UTC)
        for container in containers:
            if container.container_id in keep_container_ids:
                continue
            if (
                min_age_seconds > 0
                and container.created_at is not None
                and (now - container.created_at).total_seconds() < min_age_seconds
            ):
                continue
            try:
                await self._client.remove_container(container.container_id)
                report.containers_removed += 1
                if self._metrics is not None:
                    self._metrics.increment("orphan_containers_removed")
                _log.warning(
                    "cleanup.orphan_removed",
                    container=container.container_id[:12],
                    name=container.name,
                )
            except DockerError as error:
                report.problems.append(f"{container.container_id[:12]}: {error.message}")
        try:
            for volume in await self._client.list_volumes(labels):
                if volume.labels.get(LABEL_TASK) in keep_task_ids:
                    continue
                await self._client.remove_volume(volume.resource_id)
                report.volumes_removed += 1
            for network in await self._client.list_networks(labels):
                if network.labels.get(LABEL_TASK) in keep_task_ids:
                    continue
                await self._client.remove_network(network.resource_id)
                report.networks_removed += 1
        except DockerError as error:
            report.problems.append(f"could not sweep volumes or networks: {error.message}")
        return report
