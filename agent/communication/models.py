"""Wire contract with the coordinator (docs/architecture/api-contracts.md), declared independently.

The agent never imports coordinator code (DM-0023); contract tests compare these models with the
coordinator's own schemas.
"""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from nexora_agent.execution.result import ContainerMetadata, TerminationReason
from nexora_agent.logging.records import LogLevel, LogStream

__all__ = [
    "ActiveTaskRef",
    "AgentConfig",
    "AssignmentWire",
    "ContainerMetadata",
    "HeartbeatRequest",
    "HeartbeatResponse",
    "LogBatchRequest",
    "LogBatchResult",
    "LogEntryWire",
    "RegisteredNode",
    "RegistrationRequest",
    "RegistrationResponse",
    "RequiredResourcesWire",
    "ResultRequest",
    "StartedRequest",
    "StopOrder",
    "TerminationReason",
]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Response(BaseModel):
    """Responses tolerate unknown fields so a newer coordinator does not break an older agent."""

    model_config = ConfigDict(extra="ignore")


class RegistrationRequest(_Request):
    machine_id: str
    hostname: str
    ip_address: str
    os_type: str
    os_version: str | None
    arch: str
    cpu_cores: int
    ram_total_mib: int
    gpu_present: bool
    gpu_model: str | None
    docker_available: bool
    agent_version: str


class AgentConfig(_Response):
    heartbeat_interval_seconds: int
    offline_after_seconds: int
    log_batch_max_entries: int
    log_batch_max_bytes: int
    log_message_max_bytes: int


class RegisteredNode(_Response):
    id: UUID
    status: str | None = None


class RegistrationResponse(_Response):
    node: RegisteredNode
    node_token: SecretStr
    config: AgentConfig
    server_time: datetime


class ActiveTaskRef(_Request):
    task_id: UUID
    attempt: int


class HeartbeatRequest(_Request):
    node_id: UUID
    session_id: UUID
    sequence: int
    cpu_usage_percent: float
    ram_usage_percent: float
    gpu_usage_percent: float | None
    disk_usage_percent: float
    docker_available: bool
    active_tasks: list[ActiveTaskRef]


class RequiredResourcesWire(_Response):
    cpu_cores: float = 1.0
    memory_mib: int = 512
    gpu: bool = False
    gpu_model: str | None = None
    os_type: str | None = None


class AssignmentWire(_Response):
    task_id: UUID
    attempt: int
    name: str
    image: str
    command: list[str] | None = None
    environment: dict[str, str] = Field(default_factory=dict)
    required_resources: RequiredResourcesWire = Field(default_factory=RequiredResourcesWire)
    timeout_seconds: int


class StopOrder(_Response):
    task_id: UUID
    attempt: int
    reason: str


class HeartbeatResponse(_Response):
    server_time: datetime
    node_status: str
    heartbeat_interval_seconds: int
    assignments: list[AssignmentWire] = Field(default_factory=list)
    stop_tasks: list[StopOrder] = Field(default_factory=list)


class LogEntryWire(_Request):
    seq: int
    level: LogLevel
    stream: LogStream
    message: str
    timestamp: datetime


class LogBatchRequest(_Request):
    attempt: int
    entries: Annotated[list[LogEntryWire], Field(min_length=1)]


class LogBatchResult(_Response):
    accepted: int
    duplicates: int
    dropped: int
    truncated: bool


class StartedRequest(_Request):
    attempt: int
    container_id: str


class ResultRequest(_Request):
    attempt: int
    termination_reason: TerminationReason
    exit_code: int | None = None
    duration_seconds: float | None = None
    error_message: str | None = None
    failure_category: str | None = None
    retryable: bool | None = None
    recovery: str | None = None
    output_bytes: int | None = None
    container: ContainerMetadata | None = None

    def to_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)
