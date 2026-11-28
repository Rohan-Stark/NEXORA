from nexora_coordinator.domain.capacity import allocatable_cpu
from nexora_coordinator.services.scheduler.contracts import NodeFilter
from nexora_coordinator.services.scheduler.enums import RejectionCode
from nexora_coordinator.services.scheduler.models import (
    FilterResult,
    NodeSnapshot,
    PlacementRequest,
    SchedulingPolicy,
)


class CPUFilter(NodeFilter):
    """Unreserved CPU (allocatable fraction minus reservations) must cover the request."""

    name = "cpu"

    def evaluate(
        self, node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> FilterResult:
        free = allocatable_cpu(node.facts, policy.allocatable_fraction) - node.reserved.cpu_cores
        needed = request.requirement.cpu_cores
        if free < needed:
            return FilterResult(
                self.name,
                False,
                (RejectionCode.INSUFFICIENT_CPU,),
                f"{max(free, 0):.2f} cores unreserved, {needed} requested",
            )
        return FilterResult(self.name, True)
