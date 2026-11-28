import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import psutil

from nexora_agent.app.osdep import CommandRunner, run_command
from nexora_agent.collectors.docker import DockerInfo, collect_docker
from nexora_agent.collectors.gpu import read_gpu_usage_percent
from nexora_agent.exceptions import HeartbeatFailure

DOCKER_PROBE_TTL_SECONDS = 30.0


@dataclass(frozen=True, slots=True)
class UsageSample:
    cpu_percent: float
    ram_percent: float
    gpu_percent: float | None
    disk_percent: float
    docker_available: bool


def _percent(value: float) -> float:
    return round(min(100.0, max(0.0, float(value))), 2)


class UsageSampler:
    """Measures current usage for heartbeats. Blocking: call it from a worker thread."""

    def __init__(
        self,
        work_dir: Path,
        *,
        gpu_present: bool,
        gpu_runner: CommandRunner = run_command,
        docker_probe: Callable[[], DockerInfo] = collect_docker,
        docker_ttl: float = DOCKER_PROBE_TTL_SECONDS,
    ) -> None:
        self._work_dir = work_dir
        self.gpu_present = gpu_present
        self._gpu_runner = gpu_runner
        self._docker_probe = docker_probe
        self._docker_ttl = docker_ttl
        self._docker: tuple[float, bool] | None = None
        self._last_disk: float | None = None

    def prime(self) -> None:
        """The first CPU reading is meaningless; take it at startup so heartbeats report real values."""
        psutil.cpu_percent(interval=None)

    def sample(self) -> UsageSample:
        return UsageSample(
            cpu_percent=_percent(psutil.cpu_percent(interval=None)),
            ram_percent=_percent(psutil.virtual_memory().percent),
            gpu_percent=self._gpu_usage(),
            disk_percent=self._disk_usage(),
            docker_available=self._docker_available(),
        )

    def _gpu_usage(self) -> float | None:
        if not self.gpu_present:
            return None
        value = read_gpu_usage_percent(self._gpu_runner)
        return None if value is None else _percent(value)

    def _disk_usage(self) -> float:
        target = self._work_dir
        while not target.exists() and target != target.parent:
            target = target.parent
        try:
            value = _percent(psutil.disk_usage(str(target)).percent)
        except OSError as error:
            if self._last_disk is None:
                raise HeartbeatFailure(
                    f"disk usage cannot be measured: {error.strerror or error}",
                    code="disk_unavailable",
                    retryable=False,
                ) from error
            return self._last_disk
        self._last_disk = value
        return value

    def _docker_available(self) -> bool:
        now = time.monotonic()
        if self._docker is None or now - self._docker[0] >= self._docker_ttl:
            self._docker = (now, self._docker_probe().available)
        return self._docker[1]
