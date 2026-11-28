from nexora_coordinator.services.scheduler.contracts import NodeFilter
from nexora_coordinator.services.scheduler.enums import RejectionCode
from nexora_coordinator.services.scheduler.models import (
    FilterResult,
    NodeSnapshot,
    PlacementRequest,
    SchedulingPolicy,
)


class ExclusionFilter(NodeFilter):
    """Keeps a task off the nodes a failover recently moved it away from."""

    name = "failover_exclusion"

    def evaluate(
        self, node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> FilterResult:
        if node.node_id in request.excluded_node_ids:
            return FilterResult(
                self.name,
                False,
                (RejectionCode.RECENTLY_FAILED,),
                "this task recently failed over from the node",
            )
        return FilterResult(self.name, True)
