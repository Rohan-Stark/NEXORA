from nexora_coordinator.domain.enums import NodeStatus
from nexora_coordinator.services.scheduler.contracts import NodeFilter
from nexora_coordinator.services.scheduler.enums import RejectionCode
from nexora_coordinator.services.scheduler.models import (
    FilterResult,
    NodeSnapshot,
    PlacementRequest,
    SchedulingPolicy,
)


class NodeHealthFilter(NodeFilter):
    """The node must be online or busy (it runs tasks) and have sent a heartbeat recently.

    `busy` is the coordinator's name for an online node that already runs tasks; `offline` covers the
    brief's OFFLINE, ERROR and REGISTERING (registration is atomic, DM-0015).
    """

    name = "node_health"

    def evaluate(
        self, node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> FilterResult:
        codes: list[RejectionCode] = []
        details: list[str] = []
        if node.facts.status is NodeStatus.OFFLINE:
            codes.append(RejectionCode.NODE_OFFLINE)
            details.append("node is offline")
        age = node.load.heartbeat_age_seconds
        if age is not None and age > policy.heartbeat_stale_seconds:
            codes.append(RejectionCode.HEARTBEAT_STALE)
            details.append(
                f"last heartbeat {age:.0f}s ago (limit {policy.heartbeat_stale_seconds:.0f}s)"
            )
        return FilterResult(self.name, not codes, tuple(codes), "; ".join(details))
