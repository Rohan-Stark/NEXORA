"""Task priority: the scheduler serves higher priority first (DM-0045).

Revision ID: 0004
Revises: 0003

`priority` is 0 to 100, default 0; it orders the queue and never preempts running work. The queue index
changes with it: `ix_tasks_queue` serves `ORDER BY priority DESC, created_at, id` over queued tasks, so it is
rebuilt with the priority first (the table is small relative to the cost of getting the order wrong).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_QUEUE = sa.text("status IN ('created','queued')")


def upgrade() -> None:
    op.add_column(
        "tasks", sa.Column("priority", sa.SmallInteger(), server_default="0", nullable=False)
    )
    op.create_check_constraint("ck_tasks_priority", "tasks", "priority BETWEEN 0 AND 100")
    op.drop_index("ix_tasks_queue", table_name="tasks")
    op.create_index(
        "ix_tasks_queue",
        "tasks",
        [sa.text("priority DESC"), "created_at", "id"],
        postgresql_where=_QUEUE,
    )


def downgrade() -> None:
    op.drop_index("ix_tasks_queue", table_name="tasks")
    op.create_index("ix_tasks_queue", "tasks", ["created_at", "id"], postgresql_where=_QUEUE)
    op.drop_constraint("ck_tasks_priority", "tasks", type_="check")
    op.drop_column("tasks", "priority")
