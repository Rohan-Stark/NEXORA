from dataclasses import dataclass
from decimal import Decimal

from nexora_coordinator.domain.enums import NodeStatus, OsType


@dataclass(frozen=True, slots=True)
class NodeFacts:
    status: NodeStatus
    docker_available: bool
    os_type: OsType
    cpu_cores: int
    ram_total_mib: int
    gpu_present: bool
    gpu_model: str | None


@dataclass(frozen=True, slots=True)
class Reserved:
    cpu_cores: Decimal
    memory_mib: int
    gpu: bool
    active_tasks: int


@dataclass(frozen=True, slots=True)
class Requirements:
    cpu_cores: Decimal
    memory_mib: int
    gpu: bool
    gpu_model: str | None
    os_type: OsType | None


def allocatable_cpu(node: NodeFacts, fraction: float) -> Decimal:
    return Decimal(node.cpu_cores) * Decimal(str(fraction))


def allocatable_memory_mib(node: NodeFacts, fraction: float) -> Decimal:
    return Decimal(node.ram_total_mib) * Decimal(str(fraction))


def placement_violations(
    node: NodeFacts,
    reserved: Reserved,
    request: Requirements,
    fraction: float,
    *,
    require_docker: bool = True,
) -> list[str]:
    """Hard-constraint rejection codes (scheduler design, filters 1 to 8); empty means feasible."""
    violations: list[str] = []
    if node.status is NodeStatus.OFFLINE:
        violations.append("node_offline")
    if require_docker and not node.docker_available:
        violations.append("docker_unavailable")
    if request.os_type is not None and request.os_type is not node.os_type:
        violations.append("os_mismatch")
    if request.gpu:
        if not node.gpu_present:
            violations.append("gpu_required")
        elif reserved.gpu:
            violations.append("gpu_busy")
        if (
            request.gpu_model is not None
            and (node.gpu_model or "").casefold() != request.gpu_model.casefold()
        ):
            violations.append("gpu_model_mismatch")
    if allocatable_cpu(node, fraction) - reserved.cpu_cores < request.cpu_cores:
        violations.append("insufficient_cpu")
    if allocatable_memory_mib(node, fraction) - reserved.memory_mib < request.memory_mib:
        violations.append("insufficient_memory")
    return violations
