"""为 ``report_task`` 增加可选 ``model_id`` 字段，支持定时任务指定解读模型。

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-12-31 16:15:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5f6a7b8c9d0"
down_revision: str | Sequence[str] | None = "d4e5f6a7b8c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table not in inspector.get_table_names():
        return False
    return any(col["name"] == column for col in inspector.get_columns(table))


def upgrade() -> None:
    """幂等新增 ``report_task.model_id`` 列（空串表示跟随全局默认模型）。"""
    if not _has_column("report_task", "model_id"):
        op.add_column(
            "report_task",
            sa.Column("model_id", sa.String(length=64), nullable=False, server_default=""),
        )


def downgrade() -> None:
    """移除 ``report_task.model_id`` 列。"""
    if _has_column("report_task", "model_id"):
        with op.batch_alter_table("report_task") as batch_op:
            batch_op.drop_column("model_id")
