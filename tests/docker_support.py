"""Builders for execution-plane tests: a full Docker engine stack on `FakeDockerClient`."""

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from docker_fake import FakeDockerClient

from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.app.retry import RetryPolicy
from nexora_agent.execution.context import ExecutionContext, ResourceLimits
from nexora_agent.execution.docker.cleanup_manager import CleanupManager
from nexora_agent.execution.docker.container_builder import ContainerBuilder, ContainerPolicy
from nexora_agent.execution.docker.container_lifecycle import ContainerLifecycleManager
from nexora_agent.execution.docker.docker_executor import DockerExecutionEngine
from nexora_agent.execution.docker.image_manager import ImageManager, PullPolicy
from nexora_agent.execution.execution_event import ExecutionEventLog
from nexora_agent.execution.monitoring.execution_monitor import ExecutionMonitor
from nexora_agent.execution.monitoring.watchdog import Watchdog
from nexora_agent.execution.result_collector import ExecutionResultCollector
from nexora_agent.logging.records import LogStream

OWNER = "test-owner"
NO_RETRY_DELAY = RetryPolicy(3, 0.01, 0.02, jitter=0.0)


class CollectingSink:
    """An output sink that remembers everything written, per stream."""

    def __init__(self) -> None:
        self.lines: list[tuple[LogStream, str]] = []

    def write(self, stream: LogStream, text: str) -> None:
        self.lines.append((stream, text))

    def text(self, stream: LogStream) -> list[str]:
        return [text for kind, text in self.lines if kind is stream]


def make_context(
    tmp_path: Path,
    command: list[str] | tuple[str, ...] = ("python", "-c", "print('hello')"),
    *,
    image: str | None = "python:3.12-alpine",
    timeout: float = 30.0,
    sink: CollectingSink | None = None,
    environment: dict[str, str] | None = None,
    limits: ResourceLimits | None = None,
    events: ExecutionEventLog | None = None,
    task_id: UUID | None = None,
    attempt: int = 1,
) -> ExecutionContext:
    identifier = task_id or uuid4()
    return ExecutionContext(
        task_id=identifier,
        attempt=attempt,
        command=tuple(command),
        environment=environment or {},
        timeout_seconds=timeout,
        working_dir=tmp_path / "work" / f"{identifier}-{attempt}",
        output=sink,
        image=image,
        limits=limits or ResourceLimits(),
        retry_policy=NO_RETRY_DELAY,
        events=events,
    )


async def instant_sleep(seconds: float) -> None:
    await asyncio.sleep(0)


@dataclass
class DockerRig:
    client: FakeDockerClient
    metrics: RuntimeMetrics
    engine: DockerExecutionEngine
    lifecycle: ContainerLifecycleManager
    cleanup: CleanupManager
    images: ImageManager
    collector: ExecutionResultCollector
    monitor: ExecutionMonitor
    watchdog: Watchdog
    builder: ContainerBuilder
    archive_dir: Path
    extras: dict[str, Any] = field(default_factory=dict)


def build_rig(
    tmp_path: Path,
    client: FakeDockerClient | None = None,
    *,
    policy: ContainerPolicy | None = None,
    pull_policy: PullPolicy = PullPolicy.IF_NOT_PRESENT,
    allowed: tuple[str, ...] = ("python", "node", "ubuntu"),
    drain_seconds: float = 5.0,
    monitor_interval: float = 0.05,
    watchdog_grace: float = 0.2,
    capture_bytes: int = 65_536,
) -> DockerRig:
    fake = client or FakeDockerClient()
    metrics = RuntimeMetrics()
    container_policy = policy or ContainerPolicy(owner=OWNER, stop_grace_seconds=1)
    builder = ContainerBuilder(container_policy, host_cpus=8)
    images = ImageManager(
        fake,
        policy=pull_policy,
        pull_timeout_seconds=5,
        allowed=allowed,
        retry=NO_RETRY_DELAY,
        metrics=metrics,
    )
    lifecycle = ContainerLifecycleManager(fake, stop_grace_seconds=1, metrics=metrics)
    cleanup = CleanupManager(fake, owner=OWNER, metrics=metrics, retry_delay=0.01)
    monitor = ExecutionMonitor(fake, interval_seconds=monitor_interval)
    archive_dir = tmp_path / "executions"
    collector = ExecutionResultCollector(archive_dir, keep=5)
    engine = DockerExecutionEngine(
        client=fake,
        images=images,
        builder=builder,
        lifecycle=lifecycle,
        cleanup=cleanup,
        monitor=monitor,
        collector=collector,
        capture_bytes=capture_bytes,
        drain_seconds=drain_seconds,
        wait_slice_seconds=0.05,
        sleep=instant_sleep,
    )
    watchdog = Watchdog(
        lifecycle,
        cleanup,
        interval_seconds=0.05,
        grace_seconds=watchdog_grace,
        sweep_every=1,
        orphan_min_age_seconds=1.0,
        metrics=metrics,
    )
    return DockerRig(
        client=fake,
        metrics=metrics,
        engine=engine,
        lifecycle=lifecycle,
        cleanup=cleanup,
        images=images,
        collector=collector,
        monitor=monitor,
        watchdog=watchdog,
        builder=builder,
        archive_dir=archive_dir,
    )
