"""Plain data exchanged with the container runtime; nothing here depends on the Docker SDK."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True, slots=True)
class ImageInfo:
    reference: str
    image_id: str
    digests: tuple[str, ...] = ()
    size_bytes: int | None = None


@dataclass(frozen=True, slots=True)
class ContainerSpec:
    """Everything needed to create one container; built by `ContainerBuilder`, applied by the client."""

    name: str
    image: str
    command: tuple[str, ...] | None
    environment: Mapping[str, str]
    labels: Mapping[str, str]
    working_dir: str
    user: str | None
    cpu_cores: float
    memory_bytes: int
    pids_limit: int
    read_only: bool
    tmpfs: Mapping[str, str]
    network_mode: str
    cap_drop: tuple[str, ...]
    security_opt: tuple[str, ...]
    init: bool = True
    gpu: bool = False
    log_max_size: str = "10m"
    log_max_files: int = 2
    nofile_limit: int = 4096
    stop_timeout_seconds: int = 5


@dataclass(frozen=True, slots=True)
class ContainerInfo:
    """A container as the runtime reports it (a subset of `docker inspect`)."""

    container_id: str
    name: str
    image: str
    status: str
    running: bool
    exit_code: int | None = None
    oom_killed: bool = False
    error: str = ""
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime | None = None
    labels: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class LogFrame:
    """One chunk of container output: a line (or part of one) with the runtime's timestamp."""

    timestamp: datetime | None
    data: bytes


@dataclass(frozen=True, slots=True)
class ResourceInfo:
    """A volume or network."""

    resource_id: str
    name: str
    labels: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RuntimeInfo:
    available: bool
    version: str | None = None
    detail: str | None = None
    cpus: int | None = None
    memory_bytes: int | None = None


LabelFilter = Sequence[str]
