import time
from collections.abc import Sequence

from nexora_coordinator.domain.placement import PlacementCandidate, PlacementDecision
from nexora_coordinator.services.scheduler.contracts import NodeSelector, PlacementEngine
from nexora_coordinator.services.scheduler.explainability_engine import (
    ExplainabilityEngine,
    summarize,
)
from nexora_coordinator.services.scheduler.filters.chain import FilterChain
from nexora_coordinator.services.scheduler.models import (
    NodeEvaluation,
    NodeSnapshot,
    PlacementRequest,
    PlacementResult,
    PlacementTimings,
    SchedulingPolicy,
)
from nexora_coordinator.services.scheduler.scoring_engine import ScoringEngine
from nexora_coordinator.services.scheduler.selectors.highest_score import HighestScoreSelector


class DefaultPlacementEngine(PlacementEngine):
    """Filter, score, select (DM-0019). No I/O; collaborators are injected so each phase is testable."""

    def __init__(
        self,
        filters: FilterChain | None = None,
        scoring: ScoringEngine | None = None,
        selector: NodeSelector | None = None,
        explainer: ExplainabilityEngine | None = None,
    ) -> None:
        self._filters = filters or FilterChain()
        self._scoring = scoring or ScoringEngine()
        self._selector = selector or HighestScoreSelector()
        self._explainer = explainer or ExplainabilityEngine()

    def decide(
        self,
        request: PlacementRequest,
        nodes: Sequence[NodeSnapshot],
        policy: SchedulingPolicy,
    ) -> PlacementResult:
        started = time.perf_counter()
        filtered = [(node, self._filters.run(node, request, policy)) for node in nodes]
        after_filter = time.perf_counter()
        evaluations: list[NodeEvaluation] = []
        for node, results in filtered:
            accepted = all(result.passed for result in results)
            score = self._scoring.score(node, request, policy) if accepted else None
            evaluations.append(NodeEvaluation(node, results, score))
        after_score = time.perf_counter()

        selected = self._selector.select(evaluations)
        explanation = self._explainer.explain(request, evaluations, selected, policy)
        ordered = sorted(
            evaluations,
            key=lambda item: (
                not item.accepted,
                -(item.score.total if item.score else 0.0),
                item.node.hostname,
            ),
        )
        decision = PlacementDecision(
            outcome="placed" if selected else "unschedulable",
            strategy=policy.strategy.value,
            summary=summarize(selected, evaluations),
            node_id=selected.node.node_id if selected else None,
            score=selected.score.total if selected and selected.score else None,
            candidates=tuple(
                PlacementCandidate(
                    node_id=item.node.node_id,
                    hostname=item.node.hostname,
                    accepted=item.accepted,
                    score=item.score.total if item.score else None,
                    rejections=tuple(code.value for code in item.rejections),
                )
                for item in ordered
            ),
        )
        finished = time.perf_counter()
        return PlacementResult(
            request=request,
            decision=decision,
            evaluations=tuple(evaluations),
            selected=selected,
            explanation=explanation,
            timings=PlacementTimings(
                filter_seconds=after_filter - started,
                score_seconds=after_score - after_filter,
                total_seconds=finished - started,
            ),
        )
