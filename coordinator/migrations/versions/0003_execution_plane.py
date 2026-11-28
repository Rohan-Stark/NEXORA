"""Execution plane: failure classification, container metadata and placement association (DM-0039).

Revision ID: 0003
Revises: 0002

All columns are nullable and additive; existing rows and older agents are unaffected.

Index decision: `placement_id` is a foreign key with ON DELETE SET NULL, so deleting a placement (a task's
cascade) must find the referencing result without scanning the table. The index is partial because most
rows of a young installation have no association yet and the lookups only ever ask for a specific id.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CATEGORIES = (
    "image_pull",
    "container_startup",
    "execution",
    "timeout",
    "oom",
    "node",
    "communication",
)


def upgrade() -> None:
    op.add_column("execution_results", sa.Column("failure_category", sa.Text(), nullable=True))
    op.add_column("execution_results", sa.Column("retryable", sa.Boolean(), nullable=True))
    op.add_column("execution_results", sa.Column("recovery", sa.Text(), nullable=True))
    op.add_column("execution_results", sa.Column("output_bytes", sa.BigInteger(), nullable=True))
    op.add_column(
        "execution_results", sa.Column("container_metadata", postgresql.JSONB(), nullable=True)
    )
    op.add_column("execution_results", sa.Column("placement_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_execution_results_placement_id",
        "execution_results",
        "placement_history",
        ["placement_id"],
        ["id"],
        ondelete="SET NULL",
    )
    listed = ", ".join(f"'{item}'" for item in _CATEGORIES)
    op.create_check_constraint(
        "ck_execution_results_failure_category",
        "execution_results",
        f"failure_category IS NULL OR failure_category IN ({listed})",
    )
    op.create_check_constraint(
        "ck_execution_results_output_bytes",
        "execution_results",
        "output_bytes IS NULL OR output_bytes >= 0",
    )
    op.create_check_constraint(
        "ck_execution_results_container_metadata",
        "execution_results",
        "container_metadata IS NULL OR jsonb_typeof(container_metadata) = 'object'",
    )
    op.create_index(
        "ix_execution_results_placement",
        "execution_results",
        ["placement_id"],
        postgresql_where=sa.text("placement_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_execution_results_placement", table_name="execution_results")
    op.drop_constraint(
        "ck_execution_results_container_metadata", "execution_results", type_="check"
    )
    op.drop_constraint("ck_execution_results_output_bytes", "execution_results", type_="check")
    op.drop_constraint("ck_execution_results_failure_category", "execution_results", type_="check")
    op.drop_constraint("fk_execution_results_placement_id", "execution_results", type_="foreignkey")
    for column in (
        "placement_id",
        "container_metadata",
        "output_bytes",
        "recovery",
        "retryable",
        "failure_category",
    ):
        op.drop_column("execution_results", column)
