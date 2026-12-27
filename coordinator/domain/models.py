import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from nexora_coordinator.database.base import Base
from nexora_coordinator.database.types import EnumText, in_values
from nexora_coordinator.domain.enums import (
    Arch,
    FailureCategory,
    InviteStatus,
    LogLevel,
    LogStream,
    NodeStatus,
    OsType,
    PlacementOutcome,
    SchedulerEventType,
    ScheduleTrigger,
    TaskStatus,
    TaskType,
    TerminationReason,
)

_NOW = sa.text("now()")
_UUID_DEFAULT = sa.text("gen_random_uuid()")


class Node(Base):
    __tablename__ = "nodes"

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid, primary_key=True, default=uuid.uuid4, server_default=_UUID_DEFAULT
    )
    owner_scope: Mapped[str] = mapped_column(sa.Text, server_default="default", default="default")
    machine_id: Mapped[str] = mapped_column(sa.Text)
    hostname: Mapped[str] = mapped_column(sa.Text)
    ip_address: Mapped[str] = mapped_column(INET)
    os_type: Mapped[OsType] = mapped_column(EnumText(OsType))
    os_version: Mapped[str | None] = mapped_column(sa.Text)
    arch: Mapped[Arch] = mapped_column(EnumText(Arch))
    cpu_cores: Mapped[int] = mapped_column(sa.Integer)
    ram_total_mib: Mapped[int] = mapped_column(sa.BigInteger)
    gpu_present: Mapped[bool] = mapped_column(sa.Boolean)
    gpu_model: Mapped[str | None] = mapped_column(sa.Text)
    docker_available: Mapped[bool] = mapped_column(sa.Boolean)
    agent_version: Mapped[str] = mapped_column(sa.Text)
    status: Mapped[NodeStatus] = mapped_column(
        EnumText(NodeStatus), server_default="online", default=NodeStatus.ONLINE
    )
    token_hash: Mapped[str] = mapped_column(sa.Text)
    registered_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=_NOW)
    last_seen_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=_NOW)
    status_changed_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=_NOW
    )
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=_NOW)

    heartbeats: Mapped[list["Heartbeat"]] = relationship(back_populates="node", lazy="raise")
    tasks: Mapped[list["Task"]] = relationship(back_populates="assigned_node", lazy="raise")

    __table_args__ = (
        sa.UniqueConstraint("owner_scope", "machine_id", name="uq_nodes_owner_scope_machine_id"),
        sa.UniqueConstraint("token_hash", name="uq_nodes_token_hash"),
        sa.CheckConstraint(
            "char_length(owner_scope) BETWEEN 1 AND 64", name="ck_nodes_owner_scope"
        ),
        sa.CheckConstraint("char_length(machine_id) BETWEEN 8 AND 128", name="ck_nodes_machine_id"),
        sa.CheckConstraint("char_length(hostname) BETWEEN 1 AND 253", name="ck_nodes_hostname"),
        sa.CheckConstraint(in_values("os_type", OsType), name="ck_nodes_os_type"),
        sa.CheckConstraint(
            "os_version IS NULL OR char_length(os_version) <= 128", name="ck_nodes_os_version"
        ),
        sa.CheckConstraint(in_values("arch", Arch), name="ck_nodes_arch"),
        sa.CheckConstraint("cpu_cores > 0 AND cpu_cores <= 4096", name="ck_nodes_cpu_cores"),
        sa.CheckConstraint("ram_total_mib > 0", name="ck_nodes_ram_total_mib"),
        sa.CheckConstraint(
            "(gpu_present AND gpu_model IS NOT NULL) OR (NOT gpu_present AND gpu_model IS NULL)",
            name="ck_nodes_gpu_model",
        ),
        sa.CheckConstraint(in_values("status", NodeStatus), name="ck_nodes_status"),
        sa.CheckConstraint("char_length(token_hash) = 64", name="ck_nodes_token_hash"),
        sa.Index(
            "ix_nodes_liveness",
            "last_seen_at",
            postgresql_where=sa.text("status <> 'offline'"),
        ),
        sa.Index("ix_nodes_scope_status", "owner_scope", "status"),
        sa.Index(
            "ix_nodes_scope_registered",
            "owner_scope",
            sa.text("registered_at DESC"),
            sa.text("id DESC"),
        ),
    )


class Heartbeat(Base):
    __tablename__ = "heartbeats"

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), primary_key=True)
    node_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("nodes.id", ondelete="CASCADE"))
    cpu_usage_percent: Mapped[Decimal] = mapped_column(sa.Numeric(5, 2))
    ram_usage_percent: Mapped[Decimal] = mapped_column(sa.Numeric(5, 2))
    gpu_usage_percent: Mapped[Decimal | None] = mapped_column(sa.Numeric(5, 2))
    disk_usage_percent: Mapped[Decimal] = mapped_column(sa.Numeric(5, 2))
    recorded_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=_NOW)

    node: Mapped[Node] = relationship(back_populates="heartbeats", lazy="raise")

    __table_args__ = (
        sa.CheckConstraint("cpu_usage_percent BETWEEN 0 AND 100", name="ck_heartbeats_cpu_usage"),
        sa.CheckConstraint("ram_usage_percent BETWEEN 0 AND 100", name="ck_heartbeats_ram_usage"),
        sa.CheckConstraint(
            "gpu_usage_percent IS NULL OR gpu_usage_percent BETWEEN 0 AND 100",
            name="ck_heartbeats_gpu_usage",
        ),
        sa.CheckConstraint("disk_usage_percent BETWEEN 0 AND 100", name="ck_heartbeats_disk_usage"),
        sa.Index("ix_heartbeats_node_id_recorded_at", "node_id", sa.text("recorded_at DESC")),
        sa.Index("ix_heartbeats_recorded_at", "recorded_at"),
    )


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid, primary_key=True, default=uuid.uuid4, server_default=_UUID_DEFAULT
    )
    owner_scope: Mapped[str] = mapped_column(sa.Text, server_default="default", default="default")
    name: Mapped[str] = mapped_column(sa.Text)
    task_type: Mapped[TaskType] = mapped_column(
        EnumText(TaskType), server_default="container", default=TaskType.CONTAINER
    )
    image: Mapped[str] = mapped_column(sa.Text)
    command: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    environment: Mapped[dict[str, str]] = mapped_column(
        JSONB, server_default=sa.text("'{}'::jsonb"), default=dict
    )
    req_cpu_cores: Mapped[Decimal] = mapped_column(sa.Numeric(7, 2))
    req_memory_mib: Mapped[int] = mapped_column(sa.BigInteger)
    req_gpu: Mapped[bool] = mapped_column(sa.Boolean, server_default=sa.false(), default=False)
    req_gpu_model: Mapped[str | None] = mapped_column(sa.Text)
    req_os_type: Mapped[OsType | None] = mapped_column(EnumText(OsType))
    timeout_seconds: Mapped[int] = mapped_column(sa.Integer)
    max_attempts: Mapped[int] = mapped_column(sa.SmallInteger, server_default="1", default=1)
    priority: Mapped[int] = mapped_column(sa.SmallInteger, server_default="0", default=0)
    attempt: Mapped[int] = mapped_column(sa.SmallInteger, server_default="0", default=0)
    run_count: Mapped[int] = mapped_column(sa.SmallInteger, server_default="0", default=0)
    status: Mapped[TaskStatus] = mapped_column(
        EnumText(TaskStatus), server_default="created", default=TaskStatus.CREATED
    )
    status_reason: Mapped[str | None] = mapped_column(sa.Text)
    status_changed_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=_NOW
    )
    assigned_node_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("nodes.id", ondelete="RESTRICT")
    )
    placement: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    idempotency_key: Mapped[str | None] = mapped_column(sa.Text)
    idempotency_hash: Mapped[str | None] = mapped_column(sa.Text)
    log_entry_count: Mapped[int] = mapped_column(sa.Integer, server_default="0", default=0)
    log_byte_count: Mapped[int] = mapped_column(sa.BigInteger, server_default="0", default=0)
    log_truncated: Mapped[bool] = mapped_column(
        sa.Boolean, server_default=sa.false(), default=False
    )
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=_NOW)
    started_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=_NOW)

    assigned_node: Mapped[Node | None] = relationship(back_populates="tasks", lazy="raise")
    logs: Mapped[list["TaskLog"]] = relationship(back_populates="task", lazy="raise")
    result: Mapped["ExecutionResult | None"] = relationship(
        back_populates="task", lazy="raise", uselist=False
    )
    events: Mapped[list["TaskEvent"]] = relationship(back_populates="task", lazy="raise")

    __table_args__ = (
        sa.CheckConstraint(
            "char_length(owner_scope) BETWEEN 1 AND 64", name="ck_tasks_owner_scope"
        ),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 128", name="ck_tasks_name"),
        sa.CheckConstraint(in_values("task_type", TaskType), name="ck_tasks_task_type"),
        sa.CheckConstraint("char_length(image) BETWEEN 1 AND 255", name="ck_tasks_image"),
        sa.CheckConstraint(
            "command IS NULL OR jsonb_typeof(command) = 'array'", name="ck_tasks_command"
        ),
        sa.CheckConstraint("jsonb_typeof(environment) = 'object'", name="ck_tasks_environment"),
        sa.CheckConstraint("req_cpu_cores > 0", name="ck_tasks_req_cpu_cores"),
        sa.CheckConstraint("req_memory_mib > 0", name="ck_tasks_req_memory_mib"),
        sa.CheckConstraint("req_gpu OR req_gpu_model IS NULL", name="ck_tasks_req_gpu_model"),
        sa.CheckConstraint(
            f"req_os_type IS NULL OR {in_values('req_os_type', OsType)}",
            name="ck_tasks_req_os_type",
        ),
        sa.CheckConstraint("timeout_seconds BETWEEN 1 AND 86400", name="ck_tasks_timeout_seconds"),
        sa.CheckConstraint("max_attempts BETWEEN 1 AND 5", name="ck_tasks_max_attempts"),
        sa.CheckConstraint("priority BETWEEN 0 AND 100", name="ck_tasks_priority"),
        sa.CheckConstraint("attempt >= 0", name="ck_tasks_attempt"),
        sa.CheckConstraint("run_count >= 0 AND run_count <= attempt", name="ck_tasks_run_count"),
        sa.CheckConstraint(in_values("status", TaskStatus), name="ck_tasks_status"),
        sa.CheckConstraint(
            "(idempotency_key IS NULL) = (idempotency_hash IS NULL)", name="ck_tasks_idempotency"
        ),
        sa.CheckConstraint(
            "log_entry_count >= 0 AND log_byte_count >= 0", name="ck_tasks_log_counters"
        ),
        sa.CheckConstraint(
            "status NOT IN ('assigned','running') OR assigned_node_id IS NOT NULL",
            name="ck_tasks_active_has_node",
        ),
        sa.CheckConstraint(
            "status NOT IN ('created','queued') OR assigned_node_id IS NULL",
            name="ck_tasks_waiting_has_no_node",
        ),
        sa.CheckConstraint(
            "(status IN ('success','failed')) = (completed_at IS NOT NULL)",
            name="ck_tasks_completed_at",
        ),
        sa.CheckConstraint(
            "status <> 'success' OR started_at IS NOT NULL", name="ck_tasks_success_started"
        ),
        sa.CheckConstraint(
            "status NOT IN ('assigned','running','success') OR attempt >= 1",
            name="ck_tasks_assigned_attempt",
        ),
        sa.Index(
            "ix_tasks_queue",
            sa.text("priority DESC"),
            "created_at",
            "id",
            postgresql_where=sa.text("status IN ('created','queued')"),
        ),
        sa.Index(
            "ix_tasks_active_node",
            "assigned_node_id",
            postgresql_where=sa.text("status IN ('assigned','running')"),
        ),
        sa.Index(
            "ix_tasks_active_changed",
            "status_changed_at",
            postgresql_where=sa.text("status IN ('assigned','running')"),
        ),
        sa.Index(
            "ix_tasks_scope_created",
            "owner_scope",
            sa.text("created_at DESC"),
            sa.text("id DESC"),
        ),
        sa.Index(
            "ix_tasks_scope_status_created",
            "owner_scope",
            "status",
            sa.text("created_at DESC"),
            sa.text("id DESC"),
        ),
        sa.Index(
            "uq_tasks_scope_idempotency_key",
            "owner_scope",
            "idempotency_key",
            unique=True,
            postgresql_where=sa.text("idempotency_key IS NOT NULL"),
        ),
    )


class TaskLog(Base):
    __tablename__ = "task_logs"

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), primary_key=True)
    task_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"))
    attempt: Mapped[int] = mapped_column(sa.SmallInteger)
    seq: Mapped[int] = mapped_column(sa.BigInteger)
    level: Mapped[LogLevel] = mapped_column(EnumText(LogLevel))
    stream: Mapped[LogStream] = mapped_column(EnumText(LogStream))
    message: Mapped[str] = mapped_column(sa.Text)
    logged_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=_NOW)

    task: Mapped[Task] = relationship(back_populates="logs", lazy="raise")

    __table_args__ = (
        sa.UniqueConstraint("task_id", "attempt", "seq", name="uq_task_logs_task_id_attempt_seq"),
        sa.CheckConstraint("attempt >= 1", name="ck_task_logs_attempt"),
        sa.CheckConstraint("seq >= 0", name="ck_task_logs_seq"),
        sa.CheckConstraint(in_values("level", LogLevel), name="ck_task_logs_level"),
        sa.CheckConstraint(in_values("stream", LogStream), name="ck_task_logs_stream"),
        sa.CheckConstraint("octet_length(message) <= 8192", name="ck_task_logs_message"),
        sa.Index("ix_task_logs_received_at", "received_at"),
    )


class ExecutionResult(Base):
    __tablename__ = "execution_results"

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid, primary_key=True, default=uuid.uuid4, server_default=_UUID_DEFAULT
    )
    task_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"))
    node_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("nodes.id", ondelete="RESTRICT"))
    attempt: Mapped[int] = mapped_column(sa.SmallInteger)
    termination_reason: Mapped[TerminationReason] = mapped_column(EnumText(TerminationReason))
    exit_code: Mapped[int | None] = mapped_column(sa.Integer)
    success: Mapped[bool] = mapped_column(sa.Boolean)
    duration_seconds: Mapped[Decimal | None] = mapped_column(sa.Numeric(12, 3))
    error_message: Mapped[str | None] = mapped_column(sa.Text)
    output_location: Mapped[str] = mapped_column(sa.Text)
    failure_category: Mapped[FailureCategory | None] = mapped_column(EnumText(FailureCategory))
    retryable: Mapped[bool | None] = mapped_column(sa.Boolean)
    recovery: Mapped[str | None] = mapped_column(sa.Text)
    output_bytes: Mapped[int | None] = mapped_column(sa.BigInteger)
    container_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    placement_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("placement_history.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=_NOW)

    task: Mapped[Task] = relationship(back_populates="result", lazy="raise")

    __table_args__ = (
        sa.UniqueConstraint("task_id", name="uq_execution_results_task_id"),
        sa.CheckConstraint(
            f"failure_category IS NULL OR {in_values('failure_category', FailureCategory)}",
            name="ck_execution_results_failure_category",
        ),
        sa.CheckConstraint(
            "output_bytes IS NULL OR output_bytes >= 0", name="ck_execution_results_output_bytes"
        ),
        sa.CheckConstraint(
            "container_metadata IS NULL OR jsonb_typeof(container_metadata) = 'object'",
            name="ck_execution_results_container_metadata",
        ),
        sa.Index(
            "ix_execution_results_placement",
            "placement_id",
            postgresql_where=sa.text("placement_id IS NOT NULL"),
        ),
        sa.CheckConstraint("attempt >= 1", name="ck_execution_results_attempt"),
        sa.CheckConstraint(
            in_values("termination_reason", TerminationReason), name="ck_execution_results_reason"
        ),
        sa.CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds >= 0",
            name="ck_execution_results_duration",
        ),
        sa.CheckConstraint(
            "error_message IS NULL OR octet_length(error_message) <= 2048",
            name="ck_execution_results_error_message",
        ),
        sa.CheckConstraint(
            "success = (termination_reason = 'exited' AND exit_code = 0)",
            name="ck_execution_results_success",
        ),
        sa.CheckConstraint(
            "termination_reason <> 'exited' OR exit_code IS NOT NULL",
            name="ck_execution_results_exit_code",
        ),
    )


class TaskEvent(Base):
    __tablename__ = "task_events"

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), primary_key=True)
    task_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"))
    node_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("nodes.id", ondelete="RESTRICT")
    )
    from_status: Mapped[TaskStatus | None] = mapped_column(EnumText(TaskStatus))
    to_status: Mapped[TaskStatus] = mapped_column(EnumText(TaskStatus))
    attempt: Mapped[int] = mapped_column(sa.SmallInteger)
    reason: Mapped[str | None] = mapped_column(sa.Text)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    occurred_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=_NOW)

    task: Mapped[Task] = relationship(back_populates="events", lazy="raise")

    __table_args__ = (
        sa.CheckConstraint(
            f"from_status IS NULL OR {in_values('from_status', TaskStatus)}",
            name="ck_task_events_from_status",
        ),
        sa.CheckConstraint(in_values("to_status", TaskStatus), name="ck_task_events_to_status"),
        sa.CheckConstraint("attempt >= 0", name="ck_task_events_attempt"),
        sa.Index("ix_task_events_task_id_occurred_at", "task_id", "occurred_at", "id"),
    )


class PlacementHistory(Base):
    """One scheduling decision with its full explanation (DM-0033); kept for debugging and analysis."""

    __tablename__ = "placement_history"

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid, primary_key=True, default=uuid.uuid4, server_default=_UUID_DEFAULT
    )
    task_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"))
    node_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("nodes.id", ondelete="SET NULL")
    )
    node_hostname: Mapped[str | None] = mapped_column(sa.Text)
    attempt: Mapped[int] = mapped_column(sa.SmallInteger)
    outcome: Mapped[PlacementOutcome] = mapped_column(EnumText(PlacementOutcome))
    trigger: Mapped[ScheduleTrigger] = mapped_column(EnumText(ScheduleTrigger))
    score: Mapped[Decimal | None] = mapped_column(sa.Numeric(5, 2))
    strategy: Mapped[str] = mapped_column(sa.Text)
    reason: Mapped[str] = mapped_column(sa.Text)
    candidate_count: Mapped[int] = mapped_column(sa.Integer, server_default="0", default=0)
    explanation: Mapped[dict[str, Any]] = mapped_column(JSONB)
    scheduler_version: Mapped[str] = mapped_column(sa.Text)
    decided_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=_NOW)

    __table_args__ = (
        sa.CheckConstraint(
            in_values("outcome", PlacementOutcome), name="ck_placement_history_outcome"
        ),
        sa.CheckConstraint(
            in_values("trigger", ScheduleTrigger), name="ck_placement_history_trigger"
        ),
        sa.CheckConstraint("attempt >= 0", name="ck_placement_history_attempt"),
        sa.CheckConstraint(
            "score IS NULL OR score BETWEEN 0 AND 100", name="ck_placement_history_score"
        ),
        sa.CheckConstraint("candidate_count >= 0", name="ck_placement_history_candidates"),
        sa.CheckConstraint(
            "jsonb_typeof(explanation) = 'object'", name="ck_placement_history_explanation"
        ),
        sa.Index(
            "ix_placement_history_task", "task_id", sa.text("decided_at DESC"), sa.text("id DESC")
        ),
        sa.Index("ix_placement_history_decided", sa.text("decided_at DESC"), sa.text("id DESC")),
        sa.Index(
            "ix_placement_history_node",
            "node_id",
            sa.text("decided_at DESC"),
            sa.text("id DESC"),
            postgresql_where=sa.text("node_id IS NOT NULL"),
        ),
    )


class SchedulerEvent(Base):
    """Notable scheduler facts: placements, failovers and reassignments (DM-0033)."""

    __tablename__ = "scheduler_events"

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), primary_key=True)
    event_type: Mapped[SchedulerEventType] = mapped_column(EnumText(SchedulerEventType))
    task_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"))
    node_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("nodes.id", ondelete="SET NULL")
    )
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    occurred_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=_NOW)

    __table_args__ = (
        sa.CheckConstraint(
            in_values("event_type", SchedulerEventType), name="ck_scheduler_events_type"
        ),
        sa.Index(
            "ix_scheduler_events_task",
            "task_id",
            sa.text("occurred_at DESC"),
            postgresql_where=sa.text("task_id IS NOT NULL"),
        ),
        sa.Index(
            "ix_scheduler_events_failover_node",
            "node_id",
            sa.text("occurred_at DESC"),
            postgresql_where=sa.text("event_type = 'failover_triggered' AND node_id IS NOT NULL"),
        ),
        sa.Index("ix_scheduler_events_occurred", "occurred_at"),
    )


class ConnectInvite(Base):
    """Server-initiated invite allowing a friend's device to join without sharing the master join token."""

    __tablename__ = "connect_invites"

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid, primary_key=True, default=uuid.uuid4, server_default=_UUID_DEFAULT
    )
    owner_scope: Mapped[str] = mapped_column(sa.Text, server_default="default", default="default")
    code: Mapped[str] = mapped_column(sa.Text)
    claim_token_hash: Mapped[str | None] = mapped_column(sa.Text)
    target_name: Mapped[str | None] = mapped_column(sa.Text)
    target_ip: Mapped[str | None] = mapped_column(INET)
    message: Mapped[str | None] = mapped_column(sa.Text)
    status: Mapped[InviteStatus] = mapped_column(
        EnumText(InviteStatus), server_default="pending", default=InviteStatus.PENDING
    )
    accepted_node_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("nodes.id", ondelete="SET NULL")
    )
    accepted_by_ip: Mapped[str | None] = mapped_column(INET)
    accepted_by_hostname: Mapped[str | None] = mapped_column(sa.Text)
    token_consumed: Mapped[bool] = mapped_column(
        sa.Boolean, server_default=sa.false(), default=False
    )
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=_NOW)
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    responded_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=_NOW)

    __table_args__ = (
        sa.UniqueConstraint("code", name="uq_connect_invites_code"),
        sa.UniqueConstraint("claim_token_hash", name="uq_connect_invites_claim_token_hash"),
        sa.CheckConstraint(
            "char_length(owner_scope) BETWEEN 1 AND 64", name="ck_connect_invites_owner_scope"
        ),
        sa.CheckConstraint("char_length(code) BETWEEN 4 AND 32", name="ck_connect_invites_code"),
        sa.CheckConstraint(
            "claim_token_hash IS NULL OR char_length(claim_token_hash) = 64",
            name="ck_connect_invites_claim_token_hash",
        ),
        sa.CheckConstraint(
            "target_name IS NULL OR char_length(target_name) <= 128",
            name="ck_connect_invites_target_name",
        ),
        sa.CheckConstraint(
            "message IS NULL OR char_length(message) <= 280",
            name="ck_connect_invites_message",
        ),
        sa.CheckConstraint(
            "accepted_by_hostname IS NULL OR char_length(accepted_by_hostname) <= 253",
            name="ck_connect_invites_accepted_hostname",
        ),
        sa.CheckConstraint(in_values("status", InviteStatus), name="ck_connect_invites_status"),
        sa.Index("ix_connect_invites_scope_created", "owner_scope", sa.text("created_at DESC")),
        sa.Index(
            "ix_connect_invites_pending_expires",
            "expires_at",
            postgresql_where=sa.text("status = 'pending'"),
        ),
    )
