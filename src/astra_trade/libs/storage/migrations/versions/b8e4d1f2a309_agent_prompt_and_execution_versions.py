"""新增 agent_prompt 表，并为 agent_execution 补充提示词版本审计列。

Revision ID: b8e4d1f2a309
Revises: a7c4e2b90d15
Create Date: 2026-12-14 19:15:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b8e4d1f2a309"
down_revision: str | None = "a7c4e2b90d15"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级表结构。"""
    op.create_table(
        "agent_prompt",
        sa.Column("key", sa.String(length=128), primary_key=True),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("mode", sa.String(length=16), nullable=False, server_default="replace"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
    )
    with op.batch_alter_table("agent_execution") as batch_op:
        batch_op.add_column(
            sa.Column("prompt_hash", sa.String(length=32), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column(
                "prompt_versions_json", sa.Text(), nullable=False, server_default="[]"
            )
        )


def downgrade() -> None:
    """回退表结构。"""
    with op.batch_alter_table("agent_execution") as batch_op:
        batch_op.drop_column("prompt_versions_json")
        batch_op.drop_column("prompt_hash")
    op.drop_table("agent_prompt")
