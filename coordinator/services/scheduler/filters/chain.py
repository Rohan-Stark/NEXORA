from collections.abc import Sequence

from nexora_coordinator.services.scheduler.contracts import NodeFilter
from nexora_coordinator.services.scheduler.filters.cpu import CPUFilter
from nexora_coordinator.services.scheduler.filters.exclusion import ExclusionFilter
from nexora_coordinator.services.scheduler.filters.gpu import GPUFilter
from nexora_coordinator.services.scheduler.filters.health import NodeHealthFilter
from nexora_coordinator.services.scheduler.filters.load import OverloadFilter
from nexora_coordinator.services.scheduler.filters.os_filter import OSFilter
from nexora_coordinator.services.scheduler.filters.ram import RAMFilter
from nexora_coordinator.services.scheduler.filters.runtime import ContainerRuntimeFilter
from nexora_coordinator.services.scheduler.filters.tags import TagFilter
from nexora_coordinator.services.scheduler.models import (
    FilterResult,
    NodeSnapshot,
    PlacementRequest,
    SchedulingPolicy,
)


def default_filters() -> tuple[NodeFilter, ...]:
    return (
        NodeHealthFilter(),
        ContainerRuntimeFilter(),
        OSFilter(),
        GPUFilter(),
        CPUFilter(),
        RAMFilter(),
        TagFilter(),
        OverloadFilter(),
        ExclusionFilter(),
    )


class FilterChain:
    """Runs every filter against a node (no short circuit) and returns all results."""

    def __init__(self, filters: Sequence[NodeFilter] | None = None) -> None:
        self._filters = tuple(filters) if filters is not None else default_filters()

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(item.name for item in self._filters)

    def run(
        self, node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> tuple[FilterResult, ...]:
        return tuple(item.evaluate(node, request, policy) for item in self._filters)
