from collections import Counter, deque
from typing import Any

from nexora_coordinator.services.scheduler.models import PlacementResult

_SAMPLES = 2048


def _percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1, round(fraction * (len(sorted_values) - 1)))
    return sorted_values[index]


class SchedulerMetrics:
    """In-process scheduler counters, exposed at `GET /scheduler/metrics`. Updated from the event loop."""

    def __init__(self) -> None:
        self.requests: Counter[str] = Counter()
        self.success_total = 0
        self.failure_total = 0
        self.filtered_nodes_total = 0
        self.filtered_by_code: Counter[str] = Counter()
        self.filtered_by_filter: Counter[str] = Counter()
        self.reschedule_count = 0
        self.duration_total = 0.0
        self.duration_max = 0.0
        self.duration_count = 0
        self._durations: deque[float] = deque(maxlen=_SAMPLES)
        self.candidate_observations = 0
        self.candidate_total = 0
        self.candidate_last = 0

    def record_request(self, operation: str) -> None:
        self.requests[operation] += 1

    def record_decision(self, result: PlacementResult, *, success: bool) -> None:
        """Count one placement attempt: filtered nodes, feasible candidates and decision time."""
        if success:
            self.success_total += 1
        else:
            self.failure_total += 1
        for evaluation in result.evaluations:
            if evaluation.accepted:
                continue
            self.filtered_nodes_total += 1
            for filter_result in evaluation.filters:
                if not filter_result.passed:
                    self.filtered_by_filter[filter_result.name] += 1
                for code in filter_result.codes:
                    self.filtered_by_code[code.value] += 1
        feasible = len(result.feasible)
        self.candidate_observations += 1
        self.candidate_total += feasible
        self.candidate_last = feasible
        seconds = result.timings.total_seconds
        self.duration_count += 1
        self.duration_total += seconds
        self.duration_max = max(self.duration_max, seconds)
        self._durations.append(seconds)

    def record_reschedule(self) -> None:
        self.reschedule_count += 1

    def snapshot(self) -> dict[str, Any]:
        ordered = sorted(self._durations)
        return {
            "scheduler_requests_total": {
                "total": sum(self.requests.values()),
                "by_operation": dict(self.requests),
            },
            "scheduler_success_total": self.success_total,
            "scheduler_failure_total": self.failure_total,
            "node_filter_count": {
                "total": self.filtered_nodes_total,
                "by_code": dict(self.filtered_by_code),
                "by_filter": dict(self.filtered_by_filter),
            },
            "placement_duration": {
                "count": self.duration_count,
                "sum_seconds": round(self.duration_total, 6),
                "avg_seconds": round(self.duration_total / self.duration_count, 6)
                if self.duration_count
                else 0.0,
                "max_seconds": round(self.duration_max, 6),
                "p50_seconds": round(_percentile(ordered, 0.5), 6),
                "p95_seconds": round(_percentile(ordered, 0.95), 6),
            },
            "reschedule_count": self.reschedule_count,
            "candidate_count": {
                "observations": self.candidate_observations,
                "total": self.candidate_total,
                "last": self.candidate_last,
                "avg": round(self.candidate_total / self.candidate_observations, 3)
                if self.candidate_observations
                else 0.0,
            },
        }
