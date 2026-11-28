import math
from collections.abc import Sequence

from nexora_coordinator.services.scheduler.contracts import NodeSelector
from nexora_coordinator.services.scheduler.models import NodeEvaluation


class HighestScoreSelector(NodeSelector):
    """Highest score wins; ties go to the node with fewer running tasks, then lower measured CPU use
    (unknown last), then the longest-registered node, then the smallest node id."""

    def select(self, candidates: Sequence[NodeEvaluation]) -> NodeEvaluation | None:
        feasible = [item for item in candidates if item.accepted and item.score is not None]
        if not feasible:
            return None
        return min(feasible, key=self._order)

    @staticmethod
    def _order(item: NodeEvaluation) -> tuple[float, int, float, float, str]:
        score = item.score.total if item.score else 0.0
        cpu = item.node.load.cpu_usage_percent
        return (
            -score,
            item.node.load.running_tasks,
            math.inf if cpu is None else cpu,
            item.node.registered_at.timestamp(),
            str(item.node.node_id),
        )
