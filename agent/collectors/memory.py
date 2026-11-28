import psutil
from pydantic import BaseModel, ConfigDict

from nexora_agent.collectors.base import CollectionStatus

MIB = 1024 * 1024


class MemoryInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    total_mib: int
    available_mib: int
    used_percent: float
    status: CollectionStatus = CollectionStatus.OK


def collect_memory() -> MemoryInfo:
    memory = psutil.virtual_memory()
    return MemoryInfo(
        total_mib=int(memory.total // MIB),
        available_mib=int(memory.available // MIB),
        used_percent=float(memory.percent),
    )
