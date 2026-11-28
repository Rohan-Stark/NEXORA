"""Container statistics: the typed sample and the parser for Docker's raw stats document."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

MIB = 1024 * 1024


@dataclass(frozen=True, slots=True)
class ContainerStats:
    cpu_percent: float
    memory_bytes: int
    memory_limit_bytes: int
    pids: int
    net_rx_bytes: int = 0
    net_tx_bytes: int = 0

    @property
    def memory_mib(self) -> float:
        return self.memory_bytes / MIB

    @property
    def memory_fraction(self) -> float:
        return self.memory_bytes / self.memory_limit_bytes if self.memory_limit_bytes else 0.0


def _int(value: Any) -> int:
    return int(value) if isinstance(value, int | float) else 0


def parse_stats(raw: Mapping[str, Any]) -> ContainerStats:
    """Convert `GET /containers/{id}/stats?stream=false`; missing sections count as zero."""
    cpu = raw.get("cpu_stats") or {}
    before = raw.get("precpu_stats") or {}
    usage = _int((cpu.get("cpu_usage") or {}).get("total_usage"))
    previous = _int((before.get("cpu_usage") or {}).get("total_usage"))
    system = _int(cpu.get("system_cpu_usage"))
    system_before = _int(before.get("system_cpu_usage"))
    cpus = (
        _int(cpu.get("online_cpus"))
        or len((cpu.get("cpu_usage") or {}).get("percpu_usage") or [])
        or 1
    )
    cpu_delta = usage - previous
    system_delta = system - system_before
    percent = 100.0 * cpu_delta / system_delta * cpus if cpu_delta > 0 and system_delta > 0 else 0.0

    memory = raw.get("memory_stats") or {}
    detail = memory.get("stats") or {}
    # Docker's own CLI subtracts the page cache (cgroup v1 "cache", v2 "inactive_file").
    cache = _int(
        detail.get("inactive_file") or detail.get("total_inactive_file") or detail.get("cache")
    )
    used = max(0, _int(memory.get("usage")) - cache)

    received = sent = 0
    for interface in (raw.get("networks") or {}).values():
        received += _int(interface.get("rx_bytes"))
        sent += _int(interface.get("tx_bytes"))
    return ContainerStats(
        cpu_percent=round(percent, 2),
        memory_bytes=used,
        memory_limit_bytes=_int(memory.get("limit")),
        pids=_int((raw.get("pids_stats") or {}).get("current")),
        net_rx_bytes=received,
        net_tx_bytes=sent,
    )
