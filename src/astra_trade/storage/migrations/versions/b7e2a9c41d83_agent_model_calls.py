"""Agent 模型调用明细：日志与 Token 统计。

Revision ID: b7e2a9c41d83
Revises: b6d2f4a81c97
Create Date: 2026-12-09 18:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7e2a9c41d83"
down_revision: str | Sequence[str] | None = "b6d2f4a81c97"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """新增逐次模型调用审计表。"""
    op.create_table(
        "agent_model_call",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("call_id", sa.String(length=64), nullable=False),
        sa.Column("execution_id", sa.String(length=64), nullable=False),
        sa.Column("model_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("model", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("task", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="ok"),
        sa.Column("request_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("response_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_model_call")),
        sa.UniqueConstraint("call_id", name=op.f("uq_agent_model_call_call_id")),
    )
    op.create_index(
        op.f("ix_agent_model_call_call_id"), "agent_model_call", ["call_id"], unique=True
    )
    op.create_index(op.f("ix_agent_model_call_execution_id"), "agent_model_call", ["execution_id"])
    op.create_index(op.f("ix_agent_model_call_model_id"), "agent_model_call", ["model_id"])
    op.create_index(
        op.f("ix_agent_model_call_created_at_ms"), "agent_model_call", ["created_at_ms"]
    )


def downgrade() -> None:
    """删除模型调用明细表。"""
    op.drop_table("agent_model_call")
