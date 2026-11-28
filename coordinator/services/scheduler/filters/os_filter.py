from nexora_coordinator.services.scheduler.contracts import NodeFilter
from nexora_coordinator.services.scheduler.enums import RejectionCode
from nexora_coordinator.services.scheduler.models import (
    FilterResult,
    NodeSnapshot,
    PlacementRequest,
    SchedulingPolicy,
)


class OSFilter(NodeFilter):
    name = "os"

    def evaluate(
        self, node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> FilterResult:
        wanted = request.requirement.os_type
        if wanted is not None and wanted is not node.facts.os_type:
            return FilterResult(
                self.name,
                False,
                (RejectionCode.OS_MISMATCH,),
                f"task needs {wanted.value}, node runs {node.facts.os_type.value}",
            )
        return FilterResult(self.name, True)
