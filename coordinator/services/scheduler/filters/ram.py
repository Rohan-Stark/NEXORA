from nexora_coordinator.domain.capacity import allocatable_memory_mib
from nexora_coordinator.services.scheduler.contracts import NodeFilter
from nexora_coordinator.services.scheduler.enums import RejectionCode
from nexora_coordinator.services.scheduler.models import (
    FilterResult,
    NodeSnapshot,
    PlacementRequest,
    SchedulingPolicy,
)


class RAMFilter(NodeFilter):
    """Unreserved memory must cover the request, and so must the memory the heartbeat reports as free."""

    name = "ram"

    def evaluate(
        self, node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> FilterResult:
        needed = request.requirement.memory_mib
        free = (
            allocatable_memory_mib(node.facts, policy.allocatable_fraction)
            - node.reserved.memory_mib
        )
        if free < needed:
            return FilterResult(
                self.name,
                False,
                (RejectionCode.INSUFFICIENT_MEMORY,),
                f"{max(int(free), 0)} MiB unreserved, {needed} MiB requested",
            )
        usage = node.load.ram_usage_percent
        if usage is not None:
            available = node.facts.ram_total_mib * (1 - usage / 100)
            if available < needed:
                return FilterResult(
                    self.name,
                    False,
                    (RejectionCode.INSUFFICIENT_MEMORY,),
                    f"{int(available)} MiB free on the node right now, {needed} MiB requested",
                )
        return FilterResult(self.name, True)
