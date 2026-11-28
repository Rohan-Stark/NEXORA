from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict

from nexora_agent.app.osdep import CommandRunner, run_command
from nexora_agent.collectors.base import CollectionStatus
from nexora_agent.collectors.cpu import CpuInfo, collect_cpu
from nexora_agent.collectors.disk import DiskInfo, collect_disk
from nexora_agent.collectors.docker import DockerInfo, collect_docker
from nexora_agent.collectors.gpu import GpuInfo, collect_gpu
from nexora_agent.collectors.memory import MemoryInfo, collect_memory
from nexora_agent.collectors.network import NetworkInfo, collect_network
from nexora_agent.collectors.system import SystemInfo, collect_system


class NodeHardwareSnapshot(BaseModel):
    """Everything the agent measured about this machine at one moment."""

    model_config = ConfigDict(frozen=True)

    collected_at: datetime
    system: SystemInfo
    cpu: CpuInfo
    memory: MemoryInfo
    gpu: GpuInfo
    disk: DiskInfo
    network: NetworkInfo
    docker: DockerInfo
    warnings: list[str]

    @classmethod
    def from_parts(
        cls,
        *,
        system: SystemInfo,
        cpu: CpuInfo,
        memory: MemoryInfo,
        gpu: GpuInfo,
        disk: DiskInfo,
        network: NetworkInfo,
        docker: DockerInfo,
    ) -> Self:
        warnings: list[str] = []
        for name, status in (
            ("system", system.status),
            ("cpu", cpu.status),
            ("disk", disk.status),
            ("network", network.status),
        ):
            if status is not CollectionStatus.OK:
                warnings.append(f"{name} discovery degraded: {status.value}")
        if not gpu.present and gpu.detail:
            warnings.append(f"gpu: {gpu.detail}")
        if not docker.available and docker.detail:
            warnings.append(f"docker: {docker.detail}")
        return cls(
            collected_at=datetime.now(UTC),
            system=system,
            cpu=cpu,
            memory=memory,
            gpu=gpu,
            disk=disk,
            network=network,
            docker=docker,
            warnings=warnings,
        )


class HardwareCollector:
    """Runs every probe once; blocking, so callers run it in a worker thread."""

    def __init__(
        self,
        work_dir: Path,
        state_dir: Path,
        coordinator_host: str | None = None,
        gpu_runner: CommandRunner = run_command,
        docker_probe: Callable[[], DockerInfo] = collect_docker,
    ) -> None:
        self._work_dir = work_dir
        self._state_dir = state_dir
        self._coordinator_host = coordinator_host
        self._gpu_runner = gpu_runner
        self._docker_probe = docker_probe

    def collect(self) -> NodeHardwareSnapshot:
        return NodeHardwareSnapshot.from_parts(
            system=collect_system(self._state_dir / "machine-id"),
            cpu=collect_cpu(),
            memory=collect_memory(),
            gpu=collect_gpu(self._gpu_runner),
            disk=collect_disk(self._work_dir),
            network=collect_network(self._coordinator_host),
            docker=self._docker_probe(),
        )
