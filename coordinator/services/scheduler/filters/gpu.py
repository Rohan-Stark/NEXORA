from nexora_coordinator.services.scheduler.contracts import NodeFilter
from nexora_coordinator.services.scheduler.enums import RejectionCode
from nexora_coordinator.services.scheduler.models import (
    FilterResult,
    NodeSnapshot,
    PlacementRequest,
    SchedulingPolicy,
)


class GPUFilter(NodeFilter):
    """A GPU task needs a node with a GPU that is not already reserved (one exclusive GPU, DM-0019)."""

    name = "gpu"

    def evaluate(
        self, node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> FilterResult:
        requirement = request.requirement
        if not requirement.gpu:
            return FilterResult(self.name, True)
        codes: list[RejectionCode] = []
        details: list[str] = []
        if not node.facts.gpu_present:
            codes.append(RejectionCode.GPU_REQUIRED)
            details.append("node has no usable GPU")
        elif node.reserved.gpu:
            codes.append(RejectionCode.GPU_BUSY)
            details.append("the GPU is reserved by another task")
        wanted = requirement.gpu_model
        if wanted is not None and (node.facts.gpu_model or "").casefold() != wanted.casefold():
            codes.append(RejectionCode.GPU_MODEL_MISMATCH)
            details.append(f"task needs {wanted}, node has {node.facts.gpu_model or 'none'}")
        return FilterResult(self.name, not codes, tuple(codes), "; ".join(details))
