from typing import Self
from uuid import UUID

from nexora_coordinator.domain.enums import NodeStatus, OsType, PlacementOutcome, TaskStatus
from nexora_coordinator.schemas.common import ResponseModel, UtcDatetime
from nexora_coordinator.services.cluster_summary import ClusterSummaryData


class NodeCountsOut(ResponseModel):
    total: int
    online: int
    busy: int
    offline: int
    gpu: int
    stale: int


class TaskCountsOut(ResponseModel):
    total: int
    created: int
    queued: int
    assigned: int
    running: int
    success: int
    failed: int


class CapacityOut(ResponseModel):
    total: float
    online: float
    reserved: float
    available: float


class GpuCapacityOut(ResponseModel):
    total: int
    online: int
    reserved: int


class ResourcesOut(ResponseModel):
    cpu_cores: CapacityOut
    memory_mib: CapacityOut
    gpu_nodes: GpuCapacityOut


class LivenessOut(ResponseModel):
    heartbeat_interval_seconds: int
    offline_after_seconds: int
    stale_after_seconds: int


class ActivityBucketOut(ResponseModel):
    start: UtcDatetime
    created: int
    succeeded: int
    failed: int
    placed: int
    unschedulable: int


class NodeBriefOut(ResponseModel):
    id: UUID
    hostname: str
    os_type: OsType
    status: NodeStatus
    registered_at: UtcDatetime
    last_seen_at: UtcDatetime
    status_changed_at: UtcDatetime


class FinishedTaskOut(ResponseModel):
    id: UUID
    name: str
    status: TaskStatus
    status_reason: str | None
    node_id: UUID | None
    node_hostname: str | None
    started_at: UtcDatetime | None
    completed_at: UtcDatetime
    duration_seconds: float | None


class PlacementBriefOut(ResponseModel):
    id: UUID
    task_id: UUID
    task_name: str
    node_id: UUID | None
    node_hostname: str | None
    outcome: PlacementOutcome
    score: float | None
    reason: str
    decided_at: UtcDatetime


class RecentActivityOut(ResponseModel):
    registrations: list[NodeBriefOut]
    executions: list[FinishedTaskOut]
    failures: list[FinishedTaskOut]
    placements: list[PlacementBriefOut]


class ClusterSummary(ResponseModel):
    """Everything the overview and health pages need, read in one consistent request."""

    generated_at: UtcDatetime
    window_hours: int
    bucket_minutes: int
    nodes: NodeCountsOut
    tasks: TaskCountsOut
    resources: ResourcesOut
    liveness: LivenessOut
    activity: list[ActivityBucketOut]
    unresponsive_nodes: list[NodeBriefOut]
    stale_nodes: list[NodeBriefOut]
    recovered_nodes: list[NodeBriefOut]
    recent: RecentActivityOut

    @classmethod
    def from_data(cls, data: ClusterSummaryData) -> Self:
        return cls.model_validate(data)
