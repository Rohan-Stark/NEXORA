from nexora_coordinator.services.scheduler.contracts import NodeFilter
from nexora_coordinator.services.scheduler.enums import RejectionCode
from nexora_coordinator.services.scheduler.models import (
    FilterResult,
    NodeSnapshot,
    PlacementRequest,
    SchedulingPolicy,
)


class OverloadFilter(NodeFilter):
    """Excludes nodes whose measured CPU or memory use is at or above the overload threshold."""

    name = "load"

    def evaluate(
        self, node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> FilterResult:
        limit = policy.overload_threshold_percent
        hot = [
            f"{label} {value:.0f}%"
            for label, value in (
                ("cpu", node.load.cpu_usage_percent),
                ("memory", node.load.ram_usage_percent),
            )
            if value is not None and value >= limit
        ]
        if hot:
            return FilterResult(
                self.name,
                False,
                (RejectionCode.NODE_OVERLOADED,),
                ", ".join(hot) + f" (limit {limit:.0f}%)",
            )
        return FilterResult(self.name, True)
