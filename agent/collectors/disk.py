from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import psutil
from pydantic import BaseModel, ConfigDict

from nexora_agent.collectors.base import CollectionStatus

UsageReader = Callable[[str], Any]
PartitionsReader = Callable[[], Sequence[Any]]


class PartitionInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    mount: str
    filesystem: str
    total_bytes: int
    free_bytes: int


class DiskInfo(BaseModel):
    """Capacity of the filesystem that holds the agent's work directory, plus the fixed partitions."""

    model_config = ConfigDict(frozen=True)

    path: str
    total_bytes: int
    free_bytes: int
    used_percent: float
    partitions: list[PartitionInfo]
    skipped_mounts: list[str]
    status: CollectionStatus = CollectionStatus.OK


def _existing_ancestor(path: Path) -> Path:
    candidate = path
    while not candidate.exists() and candidate != candidate.parent:
        candidate = candidate.parent
    return candidate


def collect_disk(
    path: Path,
    *,
    usage_reader: UsageReader = psutil.disk_usage,
    partitions_reader: PartitionsReader = psutil.disk_partitions,
) -> DiskInfo:
    partitions: list[PartitionInfo] = []
    skipped: list[str] = []
    try:
        listed = list(partitions_reader())
    except (OSError, PermissionError):
        listed = []
    for partition in listed:
        try:
            usage = usage_reader(partition.mountpoint)
        except (OSError, PermissionError):
            # Removable or protected mounts (an empty optical drive, a locked volume) are skipped.
            skipped.append(partition.mountpoint)
            continue
        partitions.append(
            PartitionInfo(
                mount=partition.mountpoint,
                filesystem=partition.fstype or "unknown",
                total_bytes=int(usage.total),
                free_bytes=int(usage.free),
            )
        )
    target = _existing_ancestor(path)
    try:
        usage = usage_reader(str(target))
    except PermissionError:
        return _unreadable(path, partitions, skipped, CollectionStatus.PERMISSION_DENIED)
    except OSError:
        return _unreadable(path, partitions, skipped, CollectionStatus.UNAVAILABLE)
    return DiskInfo(
        path=str(path),
        total_bytes=int(usage.total),
        free_bytes=int(usage.free),
        used_percent=float(usage.percent),
        partitions=partitions,
        skipped_mounts=skipped,
    )


def _unreadable(
    path: Path, partitions: list[PartitionInfo], skipped: list[str], status: CollectionStatus
) -> DiskInfo:
    return DiskInfo(
        path=str(path),
        total_bytes=0,
        free_bytes=0,
        used_percent=0.0,
        partitions=partitions,
        skipped_mounts=skipped,
        status=status,
    )
