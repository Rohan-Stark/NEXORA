from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class DurationStat:
    """Count, total, maximum and last value of a measured duration, in seconds."""

    count: int = 0
    total: float = 0.0
    maximum: float = 0.0
    last: float = 0.0

    def observe(self, seconds: float) -> None:
        self.count += 1
        self.total += seconds
        self.maximum = max(self.maximum, seconds)
        self.last = seconds

    def snapshot(self) -> dict[str, float | int]:
        average = self.total / self.count if self.count else 0.0
        return {
            "count": self.count,
            "avg_seconds": round(average, 3),
            "max_seconds": round(self.maximum, 3),
            "last_seconds": round(self.last, 3),
            "sum_seconds": round(self.total, 3),
        }


DURATION_NAMES = ("container_start_time", "container_pull_time", "execution_duration")


@dataclass
class RuntimeMetrics:
    """Counters the agent exposes on its health endpoint. Updated from the event loop only."""

    heartbeat_success_count: int = 0
    heartbeat_failure_count: int = 0
    task_execution_count: int = 0
    task_failure_count: int = 0
    registration_count: int = 0
    retry_count: int = 0
    logs_sent_count: int = 0
    logs_dropped_count: int = 0
    deliveries_dropped_count: int = 0
    task_execution_total: int = 0
    task_execution_success: int = 0
    task_execution_failure: int = 0
    execution_timeout_count: int = 0
    log_delivery_failures: int = 0
    result_delivery_failures: int = 0
    cleanup_success_count: int = 0
    cleanup_failure_count: int = 0
    orphan_containers_removed: int = 0
    image_pull_count: int = 0
    durations: dict[str, DurationStat] = field(
        default_factory=lambda: {name: DurationStat() for name in DURATION_NAMES}
    )

    def increment(self, name: str, by: int = 1) -> None:
        if name == "durations" or not hasattr(self, name):
            raise AttributeError(f"unknown metric '{name}'")
        setattr(self, name, getattr(self, name) + by)

    def observe(self, name: str, seconds: float) -> None:
        if name not in self.durations:
            raise AttributeError(f"unknown duration metric '{name}'")
        self.durations[name].observe(seconds)

    def record_execution(
        self, *, success: bool, timed_out: bool, duration_seconds: float | None
    ) -> None:
        """One finished execution: the totals and the duration."""
        self.task_execution_count += 1
        self.task_execution_total += 1
        if success:
            self.task_execution_success += 1
        else:
            self.task_failure_count += 1
            self.task_execution_failure += 1
        if timed_out:
            self.execution_timeout_count += 1
        if duration_seconds is not None:
            self.observe("execution_duration", duration_seconds)

    def snapshot(self) -> dict[str, Any]:
        data = asdict(self)
        data["durations"] = {name: stat.snapshot() for name, stat in self.durations.items()}
        return data
