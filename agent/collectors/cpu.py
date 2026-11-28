import os

import psutil
from pydantic import BaseModel, ConfigDict

from nexora_agent.app import osdep
from nexora_agent.collectors.base import CollectionStatus


class CpuInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    logical_count: int
    physical_count: int | None
    model: str
    frequency_mhz: float | None
    status: CollectionStatus = CollectionStatus.OK


def collect_cpu() -> CpuInfo:
    logical = psutil.cpu_count(logical=True) or os.cpu_count() or 1
    try:
        physical = psutil.cpu_count(logical=False)
    except (OSError, NotImplementedError):
        physical = None
    try:
        frequency = psutil.cpu_freq()
        frequency_mhz = float(frequency.current) if frequency and frequency.current else None
    except (OSError, NotImplementedError, PermissionError):
        frequency_mhz = None
    model = osdep.read_cpu_model()
    return CpuInfo(
        logical_count=max(1, logical),
        physical_count=physical,
        model=model or "unknown",
        frequency_mhz=frequency_mhz,
        status=CollectionStatus.OK if model else CollectionStatus.UNAVAILABLE,
    )
