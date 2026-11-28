"""Execution manager: the single entry point of the execution plane inside the agent.

The runtime hands it a task; it prepares the environment, launches the container, tracks its state,
handles failures and returns a structured result. Reporting that result to the coordinator stays with
the runtime's delivery outbox, which survives coordinator outages.
"""

import asyncio
import contextlib
import hashlib
from typing import Any

from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.app.retry import RetryPolicy
from nexora_agent.config.settings import AgentSettings
from nexora_agent.execution.context import ExecutionContext
from nexora_agent.execution.docker.cleanup_manager import CleanupManager
from nexora_agent.execution.docker.container_builder import ContainerBuilder, ContainerPolicy
from nexora_agent.execution.docker.container_lifecycle import ContainerLifecycleManager
from nexora_agent.execution.docker.docker_client import DockerClient, SdkDockerClient
from nexora_agent.execution.docker.docker_executor import DockerExecutionEngine
from nexora_agent.execution.docker.image_manager import ImageManager, PullPolicy
from nexora_agent.execution.docker.models import RuntimeInfo
from nexora_agent.execution.engine import ExecutionEngine, RunningExecution
from nexora_agent.execution.monitoring.execution_monitor import ExecutionMonitor
from nexora_agent.execution.monitoring.watchdog import Watchdog
from nexora_agent.execution.result_collector import ExecutionResultCollector
from nexora_agent.logging.logger import get_logger

_log = get_logger(__name__)


def owner_id(settings: AgentSettings) -> str:
    """Stable per state directory: a restarted agent recognises, and removes, its own leftovers."""
    return hashlib.sha256(str(settings.state_dir.resolve()).encode()).hexdigest()[:12]


class ExecutionManager(ExecutionEngine):
    """Docker execution plane: owns the collaborators and the watchdog, delegates each task."""

    def __init__(
        self,
        *,
        client: DockerClient,
        executor: DockerExecutionEngine,
        lifecycle: ContainerLifecycleManager,
        cleanup: CleanupManager,
        images: ImageManager,
        watchdog: Watchdog,
    ) -> None:
        self._client = client
        self._executor = executor
        self._lifecycle = lifecycle
        self._cleanup = cleanup
        self._images = images
        self._watchdog = watchdog
        self._stop = asyncio.Event()
        self._watchdog_task: asyncio.Task[None] | None = None
        self.runtime: RuntimeInfo = RuntimeInfo(available=False, detail="not checked yet")

    @classmethod
    def from_settings(
        cls,
        settings: AgentSettings,
        metrics: RuntimeMetrics,
        *,
        client: DockerClient | None = None,
    ) -> "ExecutionManager":
        docker_client = client or SdkDockerClient()
        owner = owner_id(settings)
        policy = ContainerPolicy(
            owner=owner,
            user=settings.container_user,
            read_only=settings.container_read_only,
            network_mode=settings.container_network,
            pids_limit=settings.container_pids_limit,
            disk_limit_mib=settings.container_disk_limit_mib,
            stop_grace_seconds=int(settings.kill_grace_seconds),
            max_cpu_cores=settings.container_max_cpu_cores,
            max_memory_mib=settings.container_max_memory_mib,
        )
        images = ImageManager(
            docker_client,
            policy=PullPolicy(settings.image_pull_policy),
            pull_timeout_seconds=settings.image_pull_timeout,
            allowed=tuple(settings.allowed_images),
            retry=RetryPolicy(
                min(3, settings.retry_max_attempts),
                settings.retry_base_delay,
                settings.retry_max_delay,
                jitter=settings.retry_jitter,
            ),
            metrics=metrics,
        )
        lifecycle = ContainerLifecycleManager(
            docker_client, stop_grace_seconds=settings.kill_grace_seconds, metrics=metrics
        )
        cleanup = CleanupManager(docker_client, owner=owner, metrics=metrics)
        monitor = ExecutionMonitor(docker_client, interval_seconds=settings.monitor_interval)
        collector = ExecutionResultCollector(
            settings.state_dir / "executions", keep=settings.execution_archive_keep
        )
        executor = DockerExecutionEngine(
            client=docker_client,
            images=images,
            builder=ContainerBuilder(policy),
            lifecycle=lifecycle,
            cleanup=cleanup,
            monitor=monitor,
            collector=collector,
            capture_bytes=settings.task_output_capture_bytes,
            drain_seconds=settings.log_drain_timeout,
        )
        watchdog = Watchdog(
            lifecycle,
            cleanup,
            interval_seconds=settings.watchdog_interval,
            grace_seconds=settings.watchdog_grace_seconds,
            metrics=metrics,
        )
        return cls(
            client=docker_client,
            executor=executor,
            lifecycle=lifecycle,
            cleanup=cleanup,
            images=images,
            watchdog=watchdog,
        )

    async def start(self, context: ExecutionContext) -> RunningExecution:
        return await self._executor.start(context)

    async def recover(self) -> int:
        """Remove containers a previous agent instance left behind (it cannot have reported them)."""
        removed = await self._executor.recover()
        if removed:
            _log.warning("execution.orphans_removed", count=removed)
        return removed

    async def open(self) -> None:
        self.runtime = await self._client.ping()
        if self.runtime.available:
            _log.info("execution.docker_ready", version=self.runtime.version)
        else:
            _log.error("execution.docker_unavailable", detail=self.runtime.detail)
        self._stop.clear()
        if self._watchdog_task is None:
            self._watchdog_task = asyncio.create_task(
                self._watchdog.run(self._stop), name="execution-watchdog"
            )

    async def close(self) -> None:
        self._stop.set()
        task, self._watchdog_task = self._watchdog_task, None
        if task is not None:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(task, timeout=5)
        await self._client.close()

    def health(self) -> dict[str, Any]:
        return {
            "execution": {
                "engine": "docker",
                "docker": {
                    "available": self.runtime.available,
                    "version": self.runtime.version,
                    "detail": self.runtime.detail,
                },
                "containers": [
                    {
                        "task_id": str(record.context.task_id),
                        "attempt": record.context.attempt,
                        "state": record.machine.state.value,
                        "container_id": record.container_id,
                    }
                    for record in self._lifecycle.active()
                ],
                "images": [
                    {
                        "image": usage.reference,
                        "uses": usage.uses,
                        "pulls": usage.pulls,
                        "last_used_at": usage.last_used_at.isoformat()
                        if usage.last_used_at
                        else None,
                    }
                    for usage in self._images.usage()
                ],
            }
        }
