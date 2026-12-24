"""为 agent_tool_call 增加 source 与 session_id 审计列（对话模式 T10）。

Revision ID: a3b4c5d6e7f8
Revises: f2a3b4c5d6e7
Create Date: 2026-12-23 10:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a3b4c5d6e7f8"
down_revision: str | Sequence[str] | None = "f2a3b4c5d6e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS: tuple[tuple[str, str], ...] = (
    ("source", "VARCHAR(32) NOT NULL DEFAULT 'auto'"),
    ("session_id", "VARCHAR(64) NOT NULL DEFAULT ''"),
)


def _existing_columns(table_name: str) -> set[str]:
    conn = op.get_bind()
    rows = conn.execute(sa.text(f"PRAGMA table_info({table_name})")).fetchall()
    return {str(row[1]) for row in rows}


def upgrade() -> None:
    """幂等增加 agent_tool_call 审计来源与会话列。"""
    existing = _existing_columns("agent_tool_call")
    for name, ddl in _COLUMNS:
        if name not in existing:
            op.execute(f"ALTER TABLE agent_tool_call ADD COLUMN {name} {ddl}")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_agent_tool_call_source ON agent_tool_call (source)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_agent_tool_call_session_id ON agent_tool_call (session_id)"
    )


def downgrade() -> None:
    """回退：移除新增审计列。"""
    op.execute("DROP INDEX IF EXISTS ix_agent_tool_call_source")
    op.execute("DROP INDEX IF EXISTS ix_agent_tool_call_session_id")
    existing = _existing_columns("agent_tool_call")
    with op.batch_alter_table("agent_tool_call") as batch_op:
        for name, _ in reversed(_COLUMNS):
            if name in existing:
                batch_op.drop_column(name)


__all__ = ["downgrade", "upgrade"]
