from collections import Counter
from collections.abc import Sequence

from nexora_coordinator.services.scheduler.models import (
    MAX_EXPLAINED_CANDIDATES,
    SCHEDULER_VERSION,
    CandidateExplanation,
    NodeEvaluation,
    PlacementExplanation,
    PlacementRequest,
    SchedulingPolicy,
)


def _candidate(evaluation: NodeEvaluation) -> CandidateExplanation:
    score = evaluation.score
    return CandidateExplanation(
        node_id=evaluation.node.node_id,
        hostname=evaluation.node.hostname,
        accepted=evaluation.accepted,
        score=score.total if score else None,
        rejections=tuple(code.value for code in evaluation.rejections),
        filters=tuple(
            {
                "name": result.name,
                "passed": result.passed,
                "codes": [code.value for code in result.codes],
                "detail": result.detail,
            }
            for result in evaluation.filters
        ),
        components=tuple(
            {
                "name": item.name,
                "value": item.value,
                "weight": item.weight,
                "weighted": round(item.weighted, 2),
                "detail": item.detail,
            }
            for item in (score.components if score else ())
        ),
    )


def summarize(selected: NodeEvaluation | None, evaluations: Sequence[NodeEvaluation]) -> str:
    """One line for task listings and logs."""
    if not evaluations:
        return "unschedulable: no nodes are registered"
    feasible = sum(1 for item in evaluations if item.accepted)
    if selected is not None and selected.score is not None:
        return (
            f"placed on {selected.node.hostname}: best score {selected.score.total:.1f} "
            f"of {feasible} feasible node(s)"
        )
    counts = Counter(code.value for item in evaluations for code in item.rejections)
    detail = ", ".join(f"{code} on {count} node(s)" for code, count in counts.most_common())
    return f"unschedulable: {detail}"


class ExplainabilityEngine:
    """Turns a decision into a stored, human-readable explanation (placement explainability)."""

    def explain(
        self,
        request: PlacementRequest,
        evaluations: Sequence[NodeEvaluation],
        selected: NodeEvaluation | None,
        policy: SchedulingPolicy,
    ) -> PlacementExplanation:
        feasible = [item for item in evaluations if item.accepted]
        ranked = sorted(
            evaluations,
            key=lambda item: (
                not item.accepted,
                -(item.score.total if item.score else 0.0),
                item.node.hostname,
            ),
        )
        shown = ranked[:MAX_EXPLAINED_CANDIDATES]
        reasons = (
            self._placed_reasons(request, selected, feasible, evaluations, policy)
            if selected is not None and selected.score is not None
            else self._unschedulable_reasons(evaluations)
        )
        return PlacementExplanation(
            task_id=request.task_id,
            task_name=request.task_name,
            requirement=request.requirement.to_json(),
            outcome="placed" if selected is not None else "unschedulable",
            strategy=policy.strategy.value,
            scheduler_version=SCHEDULER_VERSION,
            selected_node_id=selected.node.node_id if selected else None,
            selected_hostname=selected.node.hostname if selected else None,
            score=selected.score.total if selected and selected.score else None,
            summary=summarize(selected, evaluations),
            reasons=tuple(reasons),
            weights={name: round(value, 4) for name, value in policy.weights.normalized().items()},
            evaluated=len(evaluations),
            feasible=len(feasible),
            candidates=tuple(_candidate(item) for item in shown),
            truncated=len(ranked) > len(shown),
        )

    @staticmethod
    def _placed_reasons(
        request: PlacementRequest,
        selected: NodeEvaluation,
        feasible: Sequence[NodeEvaluation],
        evaluations: Sequence[NodeEvaluation],
        policy: SchedulingPolicy,
    ) -> list[str]:
        assert selected.score is not None  # noqa: S101 - callers pass only scored selections
        score = selected.score
        reasons: list[str] = []
        if request.requirement.gpu:
            reasons.append(score.component("gpu").detail)
        reasons.append(score.component("cpu").detail)
        reasons.append(score.component("ram").detail)
        reasons.append(score.component("health").detail)
        active = selected.node.load.running_tasks
        pending = selected.node.load.queue_depth
        reasons.append(f"Active/pending tasks on node: {active} ({pending} awaiting start)")
        if selected.node.recent_failures:
            reasons.append(score.component("failures").detail)
        reasons.append(f"Placement score {score.total:.1f} ({policy.strategy.value} strategy)")
        others = sorted(
            (item for item in feasible if item is not selected and item.score is not None),
            key=lambda item: (-(item.score.total if item.score else 0.0), item.node.hostname),
        )
        if others and others[0].score is not None:
            reasons.append(
                f"Outscored {len(others)} other feasible node(s); runner-up "
                f"{others[0].node.hostname} ({others[0].score.total:.1f})"
            )
        rejected = len(evaluations) - len(feasible)
        if rejected:
            reasons.append(f"{rejected} node(s) were filtered out")
        return reasons

    @staticmethod
    def _unschedulable_reasons(evaluations: Sequence[NodeEvaluation]) -> list[str]:
        if not evaluations:
            return ["No nodes are registered for this scope"]
        grouped: dict[str, list[str]] = {}
        for item in evaluations:
            for result in item.filters:
                for code in result.codes:
                    grouped.setdefault(code.value, []).append(result.detail)
        return [
            f"{code}: {len(details)} node(s) ({details[0]})"
            if details[0]
            else f"{code}: {len(details)} node(s)"
            for code, details in sorted(grouped.items(), key=lambda pair: -len(pair[1]))
        ]
