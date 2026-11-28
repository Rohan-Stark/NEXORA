from nexora_coordinator.domain.capacity import allocatable_cpu, allocatable_memory_mib
from nexora_coordinator.services.scheduler.enums import PlacementStrategy
from nexora_coordinator.services.scheduler.models import (
    NodeSnapshot,
    PlacementRequest,
    SchedulingPolicy,
    ScoreBreakdown,
    ScoreComponent,
)

_PRESSURE_START_PERCENT = 80.0
_PRESSURE_MAX_PENALTY = 40.0
_FAILURE_PENALTY = 50.0


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, value))


class ScoringEngine:
    """Weighted node score from 0 to 100 (higher is better); weights come from the policy.

    CPU, RAM, GPU, health and recent failures are each scored 0 to 100 and combined with the policy's
    normalized weights (default 30/30/25/10/5). Under `pack` the CPU and RAM terms reward utilization
    instead of headroom. The function is pure: the same inputs always give the same score.
    """

    def score(
        self, node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> ScoreBreakdown:
        weights = policy.weights.normalized()
        parts = {
            "cpu": self._cpu(node, request, policy),
            "ram": self._ram(node, request, policy),
            "gpu": self._gpu(node, request, policy),
            "health": self._health(node, policy),
            "failures": self._failures(node),
        }
        components = tuple(
            ScoreComponent(name, round(value, 2), round(weights[name], 4), detail)
            for name, (value, detail) in parts.items()
        )
        total = _clamp(sum(item.weighted for item in components))
        return ScoreBreakdown(round(total, 2), components)

    @staticmethod
    def _cpu(
        node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> tuple[float, str]:
        allocatable = float(allocatable_cpu(node.facts, policy.allocatable_fraction))
        reserved = float(node.reserved.cpu_cores + request.requirement.cpu_cores)
        reserved_percent = 100.0 * reserved / allocatable if allocatable > 0 else 100.0
        measured = node.load.cpu_usage_percent
        utilization = _clamp(max(reserved_percent, measured if measured is not None else 0.0))
        value = utilization if policy.strategy is PlacementStrategy.PACK else 100.0 - utilization
        shown = measured if measured is not None else reserved_percent
        return (
            value,
            f"CPU utilization {shown:.0f}% ({reserved_percent:.0f}% reserved after placement)",
        )

    @staticmethod
    def _ram(
        node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> tuple[float, str]:
        allocatable = float(allocatable_memory_mib(node.facts, policy.allocatable_fraction))
        reserved = float(node.reserved.memory_mib + request.requirement.memory_mib)
        reserved_percent = 100.0 * reserved / allocatable if allocatable > 0 else 100.0
        measured = node.load.ram_usage_percent
        utilization = _clamp(max(reserved_percent, measured if measured is not None else 0.0))
        free_mib = allocatable - reserved
        if measured is not None:
            free_mib = min(free_mib, node.facts.ram_total_mib * (1 - measured / 100.0))
        value = utilization if policy.strategy is PlacementStrategy.PACK else 100.0 - utilization
        return value, f"RAM available {max(free_mib, 0.0) / 1024:.1f} GiB"

    @staticmethod
    def _gpu(
        node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> tuple[float, str]:
        if request.requirement.gpu:
            usage = node.load.gpu_usage_percent
            value = 100.0 if usage is None else 100.0 - usage
            detail = f"GPU available ({node.facts.gpu_model})"
            return _clamp(value), detail + ("" if usage is None else f", utilization {usage:.0f}%")
        if node.facts.gpu_present and not node.reserved.gpu:
            return _clamp(100.0 - policy.gpu_idle_penalty), "idle GPU kept free for GPU tasks"
        return 100.0, "no GPU to protect" if not node.facts.gpu_present else "GPU already in use"

    @staticmethod
    def _health(node: NodeSnapshot, policy: SchedulingPolicy) -> tuple[float, str]:
        age = node.load.heartbeat_age_seconds
        fresh, stale = policy.heartbeat_fresh_seconds, policy.heartbeat_stale_seconds
        if age is None or age <= fresh:
            freshness = 100.0
        elif age >= stale:
            freshness = 0.0
        else:
            freshness = 100.0 * (stale - age) / (stale - fresh)
        pressure = max(node.load.cpu_usage_percent or 0.0, node.load.ram_usage_percent or 0.0)
        span = policy.overload_threshold_percent - _PRESSURE_START_PERCENT
        penalty = (
            _PRESSURE_MAX_PENALTY
            * _clamp(100.0 * (pressure - _PRESSURE_START_PERCENT) / span)
            / 100.0
            if span > 0 and pressure > _PRESSURE_START_PERCENT
            else 0.0
        )
        value = _clamp(freshness - penalty)
        return value, f"Health score {value:.0f}"

    @staticmethod
    def _failures(node: NodeSnapshot) -> tuple[float, str]:
        value = _clamp(100.0 - _FAILURE_PENALTY * node.recent_failures)
        return value, f"{node.recent_failures} recent failover(s)"
