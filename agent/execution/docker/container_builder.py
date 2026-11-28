"""Builds the container definition for a task: the one place that decides isolation and limits."""

import os
import re
import secrets
from dataclasses import dataclass, field

from nexora_agent.exceptions import ExecutionFailure
from nexora_agent.execution.context import ExecutionContext
from nexora_agent.execution.docker.models import ContainerSpec

MIB = 1024 * 1024
MIN_MEMORY_MIB = 16
LABEL_MANAGED = "nexora.managed"
LABEL_OWNER = "nexora.owner"
LABEL_TASK = "nexora.task_id"
LABEL_ATTEMPT = "nexora.attempt"
LABEL_NODE = "nexora.node_id"
_ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_USER = re.compile(r"^[A-Za-z0-9_.-]+(:[A-Za-z0-9_.-]+)?$")


@dataclass(frozen=True, slots=True)
class ContainerPolicy:
    """Node-wide container rules. Every default is the restrictive choice (docs/architecture/security-model.md)."""

    owner: str = "default"
    user: str | None = "65534:65534"
    read_only: bool = True
    network_mode: str = "none"
    pids_limit: int = 256
    disk_limit_mib: int = 256
    workdir: str = "/workspace"
    cap_drop: tuple[str, ...] = ("ALL",)
    security_opt: tuple[str, ...] = ("no-new-privileges",)
    init: bool = True
    stop_grace_seconds: int = 5
    nofile_limit: int = 4096
    max_cpu_cores: float | None = None
    max_memory_mib: int | None = None
    log_max_size: str = "10m"
    log_max_files: int = 2
    extra_tmpfs: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.user is not None and not _USER.fullmatch(self.user):
            raise ValueError("container user must look like 'name', 'uid' or 'uid:gid'")
        if self.network_mode in ("host", "container") or self.network_mode.startswith("container:"):
            raise ValueError("host and container-shared networking are not allowed")
        if self.pids_limit < 1 or self.disk_limit_mib < 1:
            raise ValueError("pids_limit and disk_limit_mib must be positive")


def plan_container_command(command: tuple[str, ...]) -> tuple[str, ...] | None:
    """Exec form as given; a lone string with whitespace is a shell line (as on the local engine)."""
    if not command:
        return None  # the image's own default command
    if len(command) == 1 and any(ch.isspace() for ch in command[0]):
        return ("/bin/sh", "-c", command[0])
    return command


class ContainerBuilder:
    def __init__(self, policy: ContainerPolicy, *, host_cpus: int | None = None) -> None:
        self._policy = policy
        self._host_cpus = host_cpus or os.cpu_count() or 1

    @property
    def policy(self) -> ContainerPolicy:
        return self._policy

    def build(self, context: ExecutionContext, *, image: str) -> ContainerSpec:
        policy = self._policy
        limits = context.limits
        if limits.cpu_cores <= 0:
            raise ExecutionFailure("cpu_cores must be greater than zero", code="limits_invalid")
        if limits.memory_mib < MIN_MEMORY_MIB:
            raise ExecutionFailure(
                f"memory_mib must be at least {MIN_MEMORY_MIB}", code="limits_invalid"
            )
        cpu = min(limits.cpu_cores, float(self._host_cpus))
        if policy.max_cpu_cores is not None:
            cpu = min(cpu, policy.max_cpu_cores)
        memory_mib = limits.memory_mib
        if policy.max_memory_mib is not None:
            memory_mib = min(memory_mib, policy.max_memory_mib)
        for key in context.environment:
            if not _ENV_KEY.fullmatch(key):
                raise ExecutionFailure(
                    f"invalid environment variable name '{key[:32]}'", code="environment_invalid"
                )
        environment = dict(context.environment)
        environment["NEXORA_TASK_ID"] = str(context.task_id)
        environment["NEXORA_ATTEMPT"] = str(context.attempt)
        environment.setdefault("PYTHONUNBUFFERED", "1")
        disk = f"size={policy.disk_limit_mib}m,mode=1777,nosuid"
        tmpfs = {
            "/tmp": f"rw,noexec,{disk}",  # noqa: S108 - a container path, not a host path
            policy.workdir: f"rw,{disk}",
            **policy.extra_tmpfs,
        }
        labels = {
            LABEL_MANAGED: "true",
            LABEL_OWNER: policy.owner,
            LABEL_TASK: str(context.task_id),
            LABEL_ATTEMPT: str(context.attempt),
        }
        if context.node_id is not None:
            labels[LABEL_NODE] = str(context.node_id)
        return ContainerSpec(
            name=f"nexora-{str(context.task_id)[:8]}-{context.attempt}-{secrets.token_hex(3)}",
            image=image,
            command=plan_container_command(context.command),
            environment=environment,
            labels=labels,
            working_dir=policy.workdir,
            user=policy.user,
            cpu_cores=cpu,
            memory_bytes=memory_mib * MIB,
            pids_limit=policy.pids_limit,
            read_only=policy.read_only,
            tmpfs=tmpfs,
            network_mode=policy.network_mode,
            cap_drop=policy.cap_drop,
            security_opt=policy.security_opt,
            init=policy.init,
            gpu=limits.gpu,
            log_max_size=policy.log_max_size,
            log_max_files=policy.log_max_files,
            nofile_limit=policy.nofile_limit,
            stop_timeout_seconds=policy.stop_grace_seconds,
        )

    def limits_report(self, spec: ContainerSpec) -> dict[str, object]:
        """The limits actually applied, for the stored result."""
        return {
            "cpu_cores": spec.cpu_cores,
            "memory_mib": spec.memory_bytes // MIB,
            "pids": spec.pids_limit,
            "disk_mib": self._policy.disk_limit_mib,
            "network": spec.network_mode,
            "read_only": spec.read_only,
            "user": spec.user,
            "gpu": spec.gpu,
        }
