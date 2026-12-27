from dataclasses import asdict, dataclass
from typing import Any, ClassVar
from uuid import UUID


@dataclass(frozen=True, slots=True)
class DomainEvent:
    """Facts emitted by services and published after the transaction that caused them commits."""

    name: ClassVar[str]

    def payload(self) -> dict[str, Any]:
        return {
            key: str(value) if isinstance(value, UUID) else value
            for key, value in asdict(self).items()
        }


@dataclass(frozen=True, slots=True)
class NodeRegistered(DomainEvent):
    name: ClassVar[str] = "node.registered"
    node_id: UUID
    hostname: str
    os_type: str


@dataclass(frozen=True, slots=True)
class NodeReregistered(DomainEvent):
    name: ClassVar[str] = "node.reregistered"
    node_id: UUID
    hostname: str


@dataclass(frozen=True, slots=True)
class NodeStatusChanged(DomainEvent):
    name: ClassVar[str] = "node.status_changed"
    node_id: UUID
    from_status: str
    to_status: str
    reason: str


@dataclass(frozen=True, slots=True)
class TaskCreated(DomainEvent):
    name: ClassVar[str] = "task.created"
    task_id: UUID
    task_name: str


@dataclass(frozen=True, slots=True)
class TaskTransitioned(DomainEvent):
    name: ClassVar[str] = "task.transitioned"
    task_id: UUID
    from_status: str | None
    to_status: str
    attempt: int
    reason: str
    node_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class LogsTruncated(DomainEvent):
    name: ClassVar[str] = "logs.truncated"
    task_id: UUID
    attempt: int


@dataclass(frozen=True, slots=True)
class PlacementSelected(DomainEvent):
    name: ClassVar[str] = "placement_selected"
    task_id: UUID
    node_id: UUID
    hostname: str
    score: float
    strategy: str
    trigger: str
    decision_id: UUID


@dataclass(frozen=True, slots=True)
class PlacementFailed(DomainEvent):
    name: ClassVar[str] = "placement_failed"
    task_id: UUID
    summary: str
    decision_id: UUID


@dataclass(frozen=True, slots=True)
class FailoverTriggered(DomainEvent):
    name: ClassVar[str] = "failover_triggered"
    task_id: UUID
    node_id: UUID | None
    cause: str


@dataclass(frozen=True, slots=True)
class TaskReassigned(DomainEvent):
    name: ClassVar[str] = "task_reassigned"
    task_id: UUID
    node_id: UUID
    attempt: int
    previous_node_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class InviteCreated(DomainEvent):
    name: ClassVar[str] = "invite.created"
    invite_id: UUID
    code: str
    target_name: str | None = None
    target_ip: str | None = None


@dataclass(frozen=True, slots=True)
class InviteAccepted(DomainEvent):
    name: ClassVar[str] = "invite.accepted"
    invite_id: UUID
    code: str
    hostname: str | None = None


@dataclass(frozen=True, slots=True)
class InviteDeclined(DomainEvent):
    name: ClassVar[str] = "invite.declined"
    invite_id: UUID
    code: str


@dataclass(frozen=True, slots=True)
class InviteRevoked(DomainEvent):
    name: ClassVar[str] = "invite.revoked"
    invite_id: UUID
    code: str
