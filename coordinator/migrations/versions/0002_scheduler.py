"""Scheduler: placement_history and scheduler_events (DM-0033).

Revision ID: 0002
Revises: 0001

Index decisions (docs/architecture/database-design.md has the long form):

- ix_placement_history_task: the explanation endpoint reads the newest decision of one task.
- ix_placement_history_decided: the unfiltered history listing pages by (decided_at, id) descending.
- ix_placement_history_node (partial, node_id IS NOT NULL): node-centric analysis; unschedulable rows have
  no node and would only bloat the index.
- ix_scheduler_events_task (partial): the scheduler reads the failover events of the tasks it is placing.
- ix_scheduler_events_failover_node (partial, failover events only): the "recent failures" score term
  counts failovers per node inside a time window.
- ix_scheduler_events_occurred: retention deletes by age.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("now()")
_UUID = sa.text("gen_random_uuid()")
_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "placement_history",
        sa.Column("id", sa.Uuid(), server_default=_UUID, nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("node_id", sa.Uuid(), nullable=True),
        sa.Column("node_hostname", sa.Text(), nullable=True),
        sa.Column("attempt", sa.SmallInteger(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("trigger", sa.Text(), nullable=False),
        sa.Column("score", sa.Numeric(5, 2), nullable=True),
        sa.Column("strategy", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("candidate_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("explanation", postgresql.JSONB(), nullable=False),
        sa.Column("scheduler_version", sa.Text(), nullable=False),
        sa.Column("decided_at", _TS, server_default=_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_placement_history"),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name="fk_placement_history_task_id", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["node_id"], ["nodes.id"], name="fk_placement_history_node_id", ondelete="SET NULL"
        ),
        sa.CheckConstraint(
            "outcome IN ('placed', 'unschedulable')", name="ck_placement_history_outcome"
        ),
        sa.CheckConstraint(
            "trigger IN ('schedule', 'reschedule')", name="ck_placement_history_trigger"
        ),
        sa.CheckConstraint("attempt >= 0", name="ck_placement_history_attempt"),
        sa.CheckConstraint(
            "score IS NULL OR score BETWEEN 0 AND 100", name="ck_placement_history_score"
        ),
        sa.CheckConstraint("candidate_count >= 0", name="ck_placement_history_candidates"),
        sa.CheckConstraint(
            "jsonb_typeof(explanation) = 'object'", name="ck_placement_history_explanation"
        ),
    )
    op.create_index(
        "ix_placement_history_task",
        "placement_history",
        ["task_id", sa.text("decided_at DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "ix_placement_history_decided",
        "placement_history",
        [sa.text("decided_at DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "ix_placement_history_node",
        "placement_history",
        ["node_id", sa.text("decided_at DESC"), sa.text("id DESC")],
        postgresql_where=sa.text("node_id IS NOT NULL"),
    )

    op.create_table(
        "scheduler_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("node_id", sa.Uuid(), nullable=True),
        sa.Column("detail", postgresql.JSONB(none_as_null=True), nullable=True),
        sa.Column("occurred_at", _TS, server_default=_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_scheduler_events"),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name="fk_scheduler_events_task_id", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["node_id"], ["nodes.id"], name="fk_scheduler_events_node_id", ondelete="SET NULL"
        ),
        sa.CheckConstraint(
            "event_type IN ('placement_selected', 'placement_failed', 'failover_triggered', "
            "'task_reassigned')",
            name="ck_scheduler_events_type",
        ),
    )
    op.create_index(
        "ix_scheduler_events_task",
        "scheduler_events",
        ["task_id", sa.text("occurred_at DESC")],
        postgresql_where=sa.text("task_id IS NOT NULL"),
    )
    op.create_index(
        "ix_scheduler_events_failover_node",
        "scheduler_events",
        ["node_id", sa.text("occurred_at DESC")],
        postgresql_where=sa.text("event_type = 'failover_triggered' AND node_id IS NOT NULL"),
    )
    op.create_index("ix_scheduler_events_occurred", "scheduler_events", ["occurred_at"])


def downgrade() -> None:
    op.drop_table("scheduler_events")
    op.drop_table("placement_history")
