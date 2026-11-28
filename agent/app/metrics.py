from dataclasses import asdict, dataclass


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

    def increment(self, name: str, by: int = 1) -> None:
        if not hasattr(self, name):
            raise AttributeError(f"unknown metric '{name}'")
        setattr(self, name, getattr(self, name) + by)

    def snapshot(self) -> dict[str, int]:
        return asdict(self)
