import subprocess
from collections.abc import Callable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from nexora_agent.app import osdep
from nexora_agent.app.osdep import CommandRunner

NVIDIA_QUERY = ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"]
NVIDIA_USAGE_QUERY = [
    "nvidia-smi",
    "--query-gpu=utilization.gpu",
    "--format=csv,noheader,nounits",
]
PROBE_TIMEOUT_SECONDS = 10.0


class GpuStatus(StrEnum):
    PRESENT = "present"
    NOT_PRESENT = "not_present"
    UNSUPPORTED = "unsupported"
    PERMISSION_DENIED = "permission_denied"
    ERROR = "error"


class GpuInfo(BaseModel):
    """GPU discovery. DM-0019: only an NVIDIA GPU that `nvidia-smi` can query counts as present."""

    model_config = ConfigDict(frozen=True)

    status: GpuStatus
    model: str | None = None
    vendor: str | None = None
    count: int = 0
    memory_mib: int | None = None
    detail: str | None = None
    other_adapters: list[str] = []

    @property
    def present(self) -> bool:
        return self.status is GpuStatus.PRESENT


def parse_nvidia_smi(output: str) -> list[tuple[str, int | None]]:
    devices: list[tuple[str, int | None]] = []
    for line in output.splitlines():
        name, _, memory = line.partition(",")
        name = name.strip()
        if not name:
            continue
        digits = memory.strip()
        devices.append((name, int(digits) if digits.isdigit() else None))
    return devices


def collect_gpu(
    runner: CommandRunner = osdep.run_command,
    adapters: Callable[[CommandRunner], list[str]] = osdep.list_display_adapters,
) -> GpuInfo:
    try:
        output = runner(NVIDIA_QUERY, PROBE_TIMEOUT_SECONDS)
    except PermissionError as error:
        return GpuInfo(status=GpuStatus.PERMISSION_DENIED, detail=f"nvidia-smi: {error.strerror}")
    except FileNotFoundError:
        return _without_nvidia(runner, adapters)
    except subprocess.TimeoutExpired:
        return GpuInfo(status=GpuStatus.ERROR, detail="nvidia-smi timed out")
    except (subprocess.SubprocessError, OSError) as error:
        return GpuInfo(status=GpuStatus.ERROR, detail=f"nvidia-smi failed: {type(error).__name__}")
    devices = parse_nvidia_smi(output)
    if not devices:
        return GpuInfo(status=GpuStatus.NOT_PRESENT, detail="nvidia-smi reported no devices")
    name, memory = devices[0]
    return GpuInfo(
        status=GpuStatus.PRESENT,
        model=name[:128],
        vendor="NVIDIA",
        count=len(devices),
        memory_mib=memory,
    )


def _without_nvidia(
    runner: CommandRunner, adapters: Callable[[CommandRunner], list[str]]
) -> GpuInfo:
    try:
        names = adapters(runner)
    except PermissionError as error:
        return GpuInfo(
            status=GpuStatus.PERMISSION_DENIED, detail=f"adapter probe: {error.strerror}"
        )
    except (subprocess.SubprocessError, OSError):
        return GpuInfo(status=GpuStatus.NOT_PRESENT, detail="no GPU tooling found")
    discrete = [name for name in names if "basic display" not in name.lower()]
    if not discrete:
        return GpuInfo(status=GpuStatus.NOT_PRESENT, detail="no GPU detected")
    return GpuInfo(
        status=GpuStatus.UNSUPPORTED,
        other_adapters=discrete,
        detail="a GPU was found but nvidia-smi is unavailable, so it is not schedulable",
    )


def read_gpu_usage_percent(runner: CommandRunner = osdep.run_command) -> float | None:
    """Utilization of the first NVIDIA GPU, or None when it cannot be measured."""
    try:
        output = runner(NVIDIA_USAGE_QUERY, PROBE_TIMEOUT_SECONDS)
        value = float(output.splitlines()[0].strip())
    except (subprocess.SubprocessError, OSError, ValueError, IndexError):
        return None
    return min(100.0, max(0.0, value))
