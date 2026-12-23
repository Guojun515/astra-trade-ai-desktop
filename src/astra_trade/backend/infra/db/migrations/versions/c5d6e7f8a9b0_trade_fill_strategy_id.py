"""trade_fill 增加 strategy_id 字段并从 trade_order 回填历史绑定。

Revision ID: c5d6e7f8a9b0
Revises: b4c5d6e7f8a9
Create Date: 2026-12-23 16:50:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5d6e7f8a9b0"
down_revision: str | Sequence[str] | None = "b4c5d6e7f8a9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """新增可空索引列 ``trade_fill.strategy_id`` 并基于 ``trade_order`` 回填。"""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("trade_fill")}
    if "strategy_id" not in cols:
        with op.batch_alter_table("trade_fill") as batch:
            batch.add_column(sa.Column("strategy_id", sa.String(length=64), nullable=True))
            batch.create_index("ix_trade_fill_strategy_id", ["strategy_id"], unique=False)
    op.execute(
        """
        UPDATE trade_fill
        SET strategy_id = (
            SELECT trade_order.strategy_id
            FROM trade_order
            WHERE trade_order.local_order_id = trade_fill.local_order_id
        )
        WHERE (strategy_id IS NULL OR strategy_id = '')
          AND EXISTS (
              SELECT 1
              FROM trade_order
              WHERE trade_order.local_order_id = trade_fill.local_order_id
                AND trade_order.strategy_id IS NOT NULL
                AND trade_order.strategy_id != ''
          )
        """
    )


def downgrade() -> None:
    """回退：移除 ``trade_fill.strategy_id`` 列与索引。"""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("trade_fill")}
    if "strategy_id" in cols:
        with op.batch_alter_table("trade_fill") as batch:
            batch.drop_index("ix_trade_fill_strategy_id")
            batch.drop_column("strategy_id")
