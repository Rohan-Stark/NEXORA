"""Baseline schema: nodes, heartbeats, tasks, task_logs, execution_results, task_events.

Revision ID: 0001
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("now()")
_UUID = sa.text("gen_random_uuid()")
_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "nodes",
        sa.Column("id", sa.Uuid(), server_default=_UUID, nullable=False),
        sa.Column("owner_scope", sa.Text(), server_default="default", nullable=False),
        sa.Column("machine_id", sa.Text(), nullable=False),
        sa.Column("hostname", sa.Text(), nullable=False),
        sa.Column("ip_address", postgresql.INET(), nullable=False),
        sa.Column("os_type", sa.Text(), nullable=False),
        sa.Column("os_version", sa.Text(), nullable=True),
        sa.Column("arch", sa.Text(), nullable=False),
        sa.Column("cpu_cores", sa.Integer(), nullable=False),
        sa.Column("ram_total_mib", sa.BigInteger(), nullable=False),
        sa.Column("gpu_present", sa.Boolean(), nullable=False),
        sa.Column("gpu_model", sa.Text(), nullable=True),
        sa.Column("docker_available", sa.Boolean(), nullable=False),
        sa.Column("agent_version", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="online", nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("registered_at", _TS, server_default=_NOW, nullable=False),
        sa.Column("last_seen_at", _TS, server_default=_NOW, nullable=False),
        sa.Column("status_changed_at", _TS, server_default=_NOW, nullable=False),
        sa.Column("updated_at", _TS, server_default=_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_nodes"),
        sa.UniqueConstraint("owner_scope", "machine_id", name="uq_nodes_owner_scope_machine_id"),
        sa.UniqueConstraint("token_hash", name="uq_nodes_token_hash"),
        sa.CheckConstraint(
            "char_length(owner_scope) BETWEEN 1 AND 64", name="ck_nodes_owner_scope"
        ),
        sa.CheckConstraint("char_length(machine_id) BETWEEN 8 AND 128", name="ck_nodes_machine_id"),
        sa.CheckConstraint("char_length(hostname) BETWEEN 1 AND 253", name="ck_nodes_hostname"),
        sa.CheckConstraint("os_type IN ('windows', 'linux', 'macos')", name="ck_nodes_os_type"),
        sa.CheckConstraint(
            "os_version IS NULL OR char_length(os_version) <= 128", name="ck_nodes_os_version"
        ),
        sa.CheckConstraint("arch IN ('x86_64', 'arm64')", name="ck_nodes_arch"),
        sa.CheckConstraint("cpu_cores > 0 AND cpu_cores <= 4096", name="ck_nodes_cpu_cores"),
        sa.CheckConstraint("ram_total_mib > 0", name="ck_nodes_ram_total_mib"),
        sa.CheckConstraint(
            "(gpu_present AND gpu_model IS NOT NULL) OR (NOT gpu_present AND gpu_model IS NULL)",
            name="ck_nodes_gpu_model",
        ),
        sa.CheckConstraint("status IN ('online', 'busy', 'offline')", name="ck_nodes_status"),
        sa.CheckConstraint("char_length(token_hash) = 64", name="ck_nodes_token_hash"),
    )
    op.create_index(
        "ix_nodes_liveness",
        "nodes",
        ["last_seen_at"],
        postgresql_where=sa.text("status <> 'offline'"),
    )
    op.create_index("ix_nodes_scope_status", "nodes", ["owner_scope", "status"])
    op.create_index(
        "ix_nodes_scope_registered",
        "nodes",
        ["owner_scope", sa.text("registered_at DESC"), sa.text("id DESC")],
    )

    op.create_table(
        "heartbeats",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("node_id", sa.Uuid(), nullable=False),
        sa.Column("cpu_usage_percent", sa.Numeric(5, 2), nullable=False),
        sa.Column("ram_usage_percent", sa.Numeric(5, 2), nullable=False),
        sa.Column("gpu_usage_percent", sa.Numeric(5, 2), nullable=True),
        sa.Column("disk_usage_percent", sa.Numeric(5, 2), nullable=False),
        sa.Column("recorded_at", _TS, server_default=_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_heartbeats"),
        sa.ForeignKeyConstraint(
            ["node_id"], ["nodes.id"], name="fk_heartbeats_node_id", ondelete="CASCADE"
        ),
        sa.CheckConstraint("cpu_usage_percent BETWEEN 0 AND 100", name="ck_heartbeats_cpu_usage"),
        sa.CheckConstraint("ram_usage_percent BETWEEN 0 AND 100", name="ck_heartbeats_ram_usage"),
        sa.CheckConstraint(
            "gpu_usage_percent IS NULL OR gpu_usage_percent BETWEEN 0 AND 100",
            name="ck_heartbeats_gpu_usage",
        ),
        sa.CheckConstraint("disk_usage_percent BETWEEN 0 AND 100", name="ck_heartbeats_disk_usage"),
    )
    op.create_index(
        "ix_heartbeats_node_id_recorded_at",
        "heartbeats",
        ["node_id", sa.text("recorded_at DESC")],
    )
    op.create_index("ix_heartbeats_recorded_at", "heartbeats", ["recorded_at"])

    op.create_table(
        "tasks",
        sa.Column("id", sa.Uuid(), server_default=_UUID, nullable=False),
        sa.Column("owner_scope", sa.Text(), server_default="default", nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("task_type", sa.Text(), server_default="container", nullable=False),
        sa.Column("image", sa.Text(), nullable=False),
        sa.Column("command", postgresql.JSONB(), nullable=True),
        sa.Column(
            "environment", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("req_cpu_cores", sa.Numeric(7, 2), nullable=False),
        sa.Column("req_memory_mib", sa.BigInteger(), nullable=False),
        sa.Column("req_gpu", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("req_gpu_model", sa.Text(), nullable=True),
        sa.Column("req_os_type", sa.Text(), nullable=True),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column("attempt", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("run_count", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("status", sa.Text(), server_default="created", nullable=False),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("status_changed_at", _TS, server_default=_NOW, nullable=False),
        sa.Column("assigned_node_id", sa.Uuid(), nullable=True),
        sa.Column("placement", postgresql.JSONB(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("idempotency_hash", sa.Text(), nullable=True),
        sa.Column("log_entry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("log_byte_count", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("log_truncated", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", _TS, server_default=_NOW, nullable=False),
        sa.Column("started_at", _TS, nullable=True),
        sa.Column("completed_at", _TS, nullable=True),
        sa.Column("updated_at", _TS, server_default=_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_tasks"),
        sa.ForeignKeyConstraint(
            ["assigned_node_id"],
            ["nodes.id"],
            name="fk_tasks_assigned_node_id",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "char_length(owner_scope) BETWEEN 1 AND 64", name="ck_tasks_owner_scope"
        ),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 128", name="ck_tasks_name"),
        sa.CheckConstraint("task_type IN ('container')", name="ck_tasks_task_type"),
        sa.CheckConstraint("char_length(image) BETWEEN 1 AND 255", name="ck_tasks_image"),
        sa.CheckConstraint(
            "command IS NULL OR jsonb_typeof(command) = 'array'", name="ck_tasks_command"
        ),
        sa.CheckConstraint("jsonb_typeof(environment) = 'object'", name="ck_tasks_environment"),
        sa.CheckConstraint("req_cpu_cores > 0", name="ck_tasks_req_cpu_cores"),
        sa.CheckConstraint("req_memory_mib > 0", name="ck_tasks_req_memory_mib"),
        sa.CheckConstraint("req_gpu OR req_gpu_model IS NULL", name="ck_tasks_req_gpu_model"),
        sa.CheckConstraint(
            "req_os_type IS NULL OR req_os_type IN ('windows', 'linux', 'macos')",
            name="ck_tasks_req_os_type",
        ),
        sa.CheckConstraint("timeout_seconds BETWEEN 1 AND 86400", name="ck_tasks_timeout_seconds"),
        sa.CheckConstraint("max_attempts BETWEEN 1 AND 5", name="ck_tasks_max_attempts"),
        sa.CheckConstraint("attempt >= 0", name="ck_tasks_attempt"),
        sa.CheckConstraint("run_count >= 0 AND run_count <= attempt", name="ck_tasks_run_count"),
        sa.CheckConstraint(
            "status IN ('created', 'queued', 'assigned', 'running', 'success', 'failed')",
            name="ck_tasks_status",
        ),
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
    )
    op.create_index(
        "ix_tasks_queue",
        "tasks",
        ["created_at", "id"],
        postgresql_where=sa.text("status IN ('created','queued')"),
    )
    op.create_index(
        "ix_tasks_active_node",
        "tasks",
        ["assigned_node_id"],
        postgresql_where=sa.text("status IN ('assigned','running')"),
    )
    op.create_index(
        "ix_tasks_active_changed",
        "tasks",
        ["status_changed_at"],
        postgresql_where=sa.text("status IN ('assigned','running')"),
    )
    op.create_index(
        "ix_tasks_scope_created",
        "tasks",
        ["owner_scope", sa.text("created_at DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "ix_tasks_scope_status_created",
        "tasks",
        ["owner_scope", "status", sa.text("created_at DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "uq_tasks_scope_idempotency_key",
        "tasks",
        ["owner_scope", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )

    op.create_table(
        "task_logs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("attempt", sa.SmallInteger(), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("level", sa.Text(), nullable=False),
        sa.Column("stream", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("logged_at", _TS, nullable=False),
        sa.Column("received_at", _TS, server_default=_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_task_logs"),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name="fk_task_logs_task_id", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("task_id", "attempt", "seq", name="uq_task_logs_task_id_attempt_seq"),
        sa.CheckConstraint("attempt >= 1", name="ck_task_logs_attempt"),
        sa.CheckConstraint("seq >= 0", name="ck_task_logs_seq"),
        sa.CheckConstraint(
            "level IN ('debug', 'info', 'warning', 'error')", name="ck_task_logs_level"
        ),
        sa.CheckConstraint("stream IN ('stdout', 'stderr', 'system')", name="ck_task_logs_stream"),
        sa.CheckConstraint("octet_length(message) <= 8192", name="ck_task_logs_message"),
    )
    op.create_index("ix_task_logs_received_at", "task_logs", ["received_at"])

    op.create_table(
        "execution_results",
        sa.Column("id", sa.Uuid(), server_default=_UUID, nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("node_id", sa.Uuid(), nullable=False),
        sa.Column("attempt", sa.SmallInteger(), nullable=False),
        sa.Column("termination_reason", sa.Text(), nullable=False),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("success", sa.Boolean(), nullable=False),
        sa.Column("duration_seconds", sa.Numeric(12, 3), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("output_location", sa.Text(), nullable=False),
        sa.Column("created_at", _TS, server_default=_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_execution_results"),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name="fk_execution_results_task_id", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["node_id"], ["nodes.id"], name="fk_execution_results_node_id", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("task_id", name="uq_execution_results_task_id"),
        sa.CheckConstraint("attempt >= 1", name="ck_execution_results_attempt"),
        sa.CheckConstraint(
            "termination_reason IN ('exited', 'oom_killed', 'timeout', 'image_pull_failed', "
            "'start_failed', 'lost')",
            name="ck_execution_results_reason",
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

    op.create_table(
        "task_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("node_id", sa.Uuid(), nullable=True),
        sa.Column("from_status", sa.Text(), nullable=True),
        sa.Column("to_status", sa.Text(), nullable=False),
        sa.Column("attempt", sa.SmallInteger(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("detail", postgresql.JSONB(), nullable=True),
        sa.Column("occurred_at", _TS, server_default=_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_task_events"),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name="fk_task_events_task_id", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["node_id"], ["nodes.id"], name="fk_task_events_node_id", ondelete="RESTRICT"
        ),
        sa.CheckConstraint(
            "from_status IS NULL OR from_status IN "
            "('created', 'queued', 'assigned', 'running', 'success', 'failed')",
            name="ck_task_events_from_status",
        ),
        sa.CheckConstraint(
            "to_status IN ('created', 'queued', 'assigned', 'running', 'success', 'failed')",
            name="ck_task_events_to_status",
        ),
        sa.CheckConstraint("attempt >= 0", name="ck_task_events_attempt"),
    )
    op.create_index(
        "ix_task_events_task_id_occurred_at", "task_events", ["task_id", "occurred_at", "id"]
    )


def downgrade() -> None:
    op.drop_table("task_events")
    op.drop_table("execution_results")
    op.drop_table("task_logs")
    op.drop_table("tasks")
    op.drop_table("heartbeats")
    op.drop_table("nodes")
