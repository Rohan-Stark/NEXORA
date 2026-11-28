from nexora_coordinator.services.scheduler.contracts import NodeFilter
from nexora_coordinator.services.scheduler.enums import RejectionCode
from nexora_coordinator.services.scheduler.models import (
    FilterResult,
    NodeSnapshot,
    PlacementRequest,
    SchedulingPolicy,
)


class TagFilter(NodeFilter):
    """Labels such as `high-memory`, `gpu`, `build-runner`, `testing`. Nodes do not report labels yet,
    so a task that requires tags is unschedulable until a later phase adds them."""

    name = "tags"

    def evaluate(
        self, node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> FilterResult:
        missing = sorted(request.requirement.tags - node.tags)
        if missing:
            return FilterResult(
                self.name,
                False,
                (RejectionCode.TAG_MISMATCH,),
                "missing tags: " + ", ".join(missing),
            )
        return FilterResult(self.name, True)
