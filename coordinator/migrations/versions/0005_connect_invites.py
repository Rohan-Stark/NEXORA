"""Connect invites: server-initiated invitations with single-use claim tickets.

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = ("pending", "accepted", "declined", "revoked", "expired")


def upgrade() -> None:
    listed = ", ".join(f"'{item}'" for item in _STATUSES)
    op.create_table(
        "connect_invites",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("owner_scope", sa.Text(), server_default="default", nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("claim_token_hash", sa.Text(), nullable=True),
        sa.Column("target_name", sa.Text(), nullable=True),
        sa.Column("target_ip", postgresql.INET(), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default="pending", nullable=False),
        sa.Column("accepted_node_id", sa.Uuid(), nullable=True),
        sa.Column("accepted_by_ip", postgresql.INET(), nullable=True),
        sa.Column("accepted_by_hostname", sa.Text(), nullable=True),
        sa.Column("token_consumed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["accepted_node_id"], ["nodes.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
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
        sa.CheckConstraint(f"status IN ({listed})", name="ck_connect_invites_status"),
    )
    op.create_index(
        "ix_connect_invites_scope_created",
        "connect_invites",
        ["owner_scope", sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_connect_invites_pending_expires",
        "connect_invites",
        ["expires_at"],
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index("ix_connect_invites_pending_expires", table_name="connect_invites")
    op.drop_index("ix_connect_invites_scope_created", table_name="connect_invites")
    op.drop_table("connect_invites")
