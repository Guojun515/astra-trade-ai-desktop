"""扩展 ai_model 能力元数据列（对话模式 T2）。

Revision ID: e1f2a3b4c5d6
Revises: d7e4b2c9a861
Create Date: 2026-12-23 09:42:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e1f2a3b4c5d6"
down_revision: str | Sequence[str] | None = "d7e4b2c9a861"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS: tuple[tuple[str, str], ...] = (
    ("supports_tools", "BOOLEAN NOT NULL DEFAULT 1"),
    ("supports_vision", "BOOLEAN NOT NULL DEFAULT 0"),
    ("supports_stream", "BOOLEAN NOT NULL DEFAULT 1"),
    ("context_window", "INTEGER NOT NULL DEFAULT 65536"),
)


def _existing_columns(table_name: str) -> set[str]:
    conn = op.get_bind()
    rows = conn.execute(sa.text(f"PRAGMA table_info({table_name})")).fetchall()
    return {str(row[1]) for row in rows}


def upgrade() -> None:
    """为 ai_model 幂等补充工具/视觉/流式/上下文窗口能力列。"""
    existing = _existing_columns("ai_model")
    for name, ddl in _COLUMNS:
        if name not in existing:
            op.execute(f"ALTER TABLE ai_model ADD COLUMN {name} {ddl}")


def downgrade() -> None:
    """回退：移除 ai_model 新增的能力元数据列。"""
    existing = _existing_columns("ai_model")
    with op.batch_alter_table("ai_model") as batch_op:
        for name, _ in reversed(_COLUMNS):
            if name in existing:
                batch_op.drop_column(name)


__all__ = ["downgrade", "upgrade"]
