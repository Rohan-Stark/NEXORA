from enum import StrEnum

from nexora_coordinator.domain.enums import (
    PlacementOutcome,
    SchedulerEventType,
    ScheduleTrigger,
)

__all__ = [
    "FailoverCause",
    "PlacementOutcome",
    "PlacementStrategy",
    "RejectionCode",
    "ScheduleTrigger",
    "SchedulerEventType",
]


class PlacementStrategy(StrEnum):
    """`spread` rewards free headroom (default); `pack` prefers busier nodes among the feasible."""

    SPREAD = "spread"
    PACK = "pack"


class RejectionCode(StrEnum):
    """Why a node was filtered out; stable codes shown to operators."""

    NODE_OFFLINE = "node_offline"
    HEARTBEAT_STALE = "heartbeat_stale"
    DOCKER_UNAVAILABLE = "docker_unavailable"
    OS_MISMATCH = "os_mismatch"
    GPU_REQUIRED = "gpu_required"
    GPU_BUSY = "gpu_busy"
    GPU_MODEL_MISMATCH = "gpu_model_mismatch"
    INSUFFICIENT_CPU = "insufficient_cpu"
    INSUFFICIENT_MEMORY = "insufficient_memory"
    NODE_OVERLOADED = "node_overloaded"
    TAG_MISMATCH = "tag_mismatch"
    RECENTLY_FAILED = "recently_failed"


class FailoverCause(StrEnum):
    NODE_OFFLINE = "node_offline"
    HEARTBEAT_TIMEOUT = "heartbeat_timeout"
    NODE_UNHEALTHY = "node_unhealthy"
    EXECUTION_FAILURE = "execution_failure"
    ASSIGNMENT_TIMEOUT = "assignment_timeout"
    AGENT_LOST_TASK = "agent_lost_task"
    MANUAL = "manual"
