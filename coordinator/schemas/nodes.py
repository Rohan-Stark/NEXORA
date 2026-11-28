import ipaddress
import re
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, StringConstraints, field_validator, model_validator

from nexora_coordinator.domain.enums import Arch, NodeStatus, OsType
from nexora_coordinator.domain.models import Node
from nexora_coordinator.domain.readmodels import (
    AllocationData,
    AssignmentData,
    MetricsData,
    NodeView,
    StopData,
)
from nexora_coordinator.schemas.common import (
    Flag,
    Integer,
    Number,
    RequestModel,
    ResponseModel,
    UtcDatetime,
)
from nexora_coordinator.schemas.tasks import RequiredResources

_MACHINE_ID = re.compile(r"^[\x21-\x7e]+$")
_HOSTNAME = re.compile(r"^[A-Za-z0-9._-]+$")

Percent = Annotated[Number, Field(ge=0, le=100)]


class NodeRegisterRequest(RequestModel):
    machine_id: Annotated[str, StringConstraints(min_length=8, max_length=128)]
    hostname: Annotated[str, StringConstraints(min_length=1, max_length=253)]
    ip_address: str
    os_type: OsType
    os_version: Annotated[str, StringConstraints(max_length=128)] | None = None
    arch: Arch
    cpu_cores: Annotated[Integer, Field(ge=1, le=4096)]
    ram_total_mib: Annotated[Integer, Field(ge=64, le=2**63 - 1)]
    gpu_present: Flag
    gpu_model: Annotated[str, StringConstraints(min_length=1, max_length=128)] | None = None
    docker_available: Flag
    agent_version: Annotated[str, StringConstraints(min_length=1, max_length=64)]

    @field_validator("machine_id")
    @classmethod
    def _machine_id(cls, value: str) -> str:
        if not _MACHINE_ID.fullmatch(value):
            raise ValueError("must be printable ASCII without whitespace")
        return value

    @field_validator("hostname")
    @classmethod
    def _hostname(cls, value: str) -> str:
        if not _HOSTNAME.fullmatch(value):
            raise ValueError("may only contain letters, digits, '.', '_' and '-'")
        return value

    @field_validator("ip_address")
    @classmethod
    def _ip_address(cls, value: str) -> str:
        try:
            return str(ipaddress.ip_address(value))
        except ValueError as error:
            raise ValueError("must be a valid IPv4 or IPv6 address") from error

    @model_validator(mode="after")
    def _gpu_model_matches_presence(self) -> Self:
        if self.gpu_present and self.gpu_model is None:
            raise ValueError("gpu_model is required when gpu_present is true")
        if not self.gpu_present and self.gpu_model is not None:
            raise ValueError("gpu_model must be null when gpu_present is false")
        return self


class MetricsSample(ResponseModel):
    cpu_usage_percent: float
    ram_usage_percent: float
    gpu_usage_percent: float | None
    disk_usage_percent: float
    recorded_at: UtcDatetime

    @classmethod
    def from_data(cls, data: MetricsData) -> Self:
        return cls.model_validate(data)


class NodeAllocation(ResponseModel):
    reserved_cpu_cores: float
    reserved_memory_mib: int
    gpu_reserved: bool
    active_tasks: int

    @classmethod
    def from_data(cls, data: AllocationData) -> Self:
        return cls.model_validate(data)


class NodeSummary(ResponseModel):
    id: UUID
    hostname: str
    ip_address: str
    os_type: OsType
    cpu_cores: int
    ram_total_mib: int
    gpu_present: bool
    gpu_model: str | None
    status: NodeStatus
    registered_at: UtcDatetime
    last_seen_at: UtcDatetime
    latest_metrics: MetricsSample | None
    allocation: NodeAllocation

    @staticmethod
    def _summary_fields(view: NodeView) -> dict[str, object]:
        node: Node = view.node
        return {
            "id": node.id,
            "hostname": node.hostname,
            "ip_address": str(node.ip_address),
            "os_type": node.os_type,
            "cpu_cores": node.cpu_cores,
            "ram_total_mib": node.ram_total_mib,
            "gpu_present": node.gpu_present,
            "gpu_model": node.gpu_model,
            "status": node.status,
            "registered_at": node.registered_at,
            "last_seen_at": max(node.last_seen_at, view.metrics.recorded_at)
            if view.metrics
            else node.last_seen_at,
            "latest_metrics": MetricsSample.from_data(view.metrics) if view.metrics else None,
            "allocation": NodeAllocation.from_data(view.allocation),
        }

    @classmethod
    def from_view(cls, view: NodeView) -> Self:
        return cls.model_validate(cls._summary_fields(view))


class NodeDetail(NodeSummary):
    arch: Arch
    os_version: str | None
    agent_version: str
    docker_available: bool
    status_changed_at: UtcDatetime
    metrics_history: list[MetricsSample]
    active_task_ids: list[UUID]

    @classmethod
    def from_view(cls, view: NodeView) -> Self:
        node = view.node
        return cls.model_validate(
            {
                **cls._summary_fields(view),
                "arch": node.arch,
                "os_version": node.os_version,
                "agent_version": node.agent_version,
                "docker_available": node.docker_available,
                "status_changed_at": node.status_changed_at,
                "metrics_history": [MetricsSample.from_data(m) for m in view.metrics_history],
                "active_task_ids": view.active_task_ids,
            }
        )


class AgentConfig(ResponseModel):
    heartbeat_interval_seconds: int
    offline_after_seconds: int
    log_batch_max_entries: int
    log_batch_max_bytes: int
    log_message_max_bytes: int


class NodeRegisterResponse(ResponseModel):
    node: NodeDetail
    node_token: str
    config: AgentConfig
    server_time: UtcDatetime


class ActiveTaskRef(RequestModel):
    task_id: UUID
    attempt: Annotated[Integer, Field(ge=1)]


class HeartbeatRequest(RequestModel):
    node_id: UUID
    session_id: UUID
    sequence: Annotated[Integer, Field(ge=0)]
    cpu_usage_percent: Percent
    ram_usage_percent: Percent
    gpu_usage_percent: Percent | None = None
    disk_usage_percent: Percent
    docker_available: Flag
    active_tasks: Annotated[list[ActiveTaskRef], Field(max_length=1000)]


class TaskAssignment(ResponseModel):
    task_id: UUID
    attempt: int
    name: str
    image: str
    command: list[str] | None
    environment: dict[str, str]
    required_resources: RequiredResources
    timeout_seconds: int

    @classmethod
    def from_data(cls, data: AssignmentData) -> Self:
        return cls(
            task_id=data.task_id,
            attempt=data.attempt,
            name=data.name,
            image=data.image,
            command=data.command,
            environment=data.environment,
            required_resources=RequiredResources(
                cpu_cores=float(data.cpu_cores),
                memory_mib=data.memory_mib,
                gpu=data.gpu,
                gpu_model=data.gpu_model,
                os_type=OsType(data.os_type) if data.os_type else None,
            ),
            timeout_seconds=data.timeout_seconds,
        )


class StopOrder(ResponseModel):
    task_id: UUID
    attempt: int
    reason: str

    @classmethod
    def from_data(cls, data: StopData) -> Self:
        return cls.model_validate(data)


class HeartbeatResponse(ResponseModel):
    server_time: UtcDatetime
    node_status: NodeStatus
    heartbeat_interval_seconds: int
    assignments: list[TaskAssignment]
    stop_tasks: list[StopOrder]
