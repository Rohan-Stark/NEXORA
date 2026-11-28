from nexora_coordinator.services.scheduler.contracts import NodeFilter
from nexora_coordinator.services.scheduler.enums import RejectionCode
from nexora_coordinator.services.scheduler.models import (
    FilterResult,
    NodeSnapshot,
    PlacementRequest,
    SchedulingPolicy,
)


class ContainerRuntimeFilter(NodeFilter):
    """Container execution needs Docker on the node; off while tasks run as local processes (DM-0034)."""

    name = "container_runtime"

    def evaluate(
        self, node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> FilterResult:
        if policy.require_container_runtime and not node.facts.docker_available:
            return FilterResult(
                self.name, False, (RejectionCode.DOCKER_UNAVAILABLE,), "Docker is not available"
            )
        return FilterResult(self.name, True)
