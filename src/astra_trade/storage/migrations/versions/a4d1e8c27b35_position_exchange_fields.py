"""持仓补充交易所口径字段（保证金、收益率、保证金率）。

Revision ID: a4d1e8c27b35
Revises: c1f4a8b6d2e7
Create Date: 2026-12-10 17:20:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "a4d1e8c27b35"
down_revision: Union[str, Sequence[str], None] = "c1f4a8b6d2e7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DECIMAL = sa.Numeric(precision=38, scale=18)


def upgrade() -> None:
    """增加保证金与收益率字段，使持仓展示与交易所一致。"""
    with op.batch_alter_table("trade_position") as batch:
        batch.add_column(
            sa.Column("initial_margin", DECIMAL, nullable=False, server_default="0")
        )
        batch.add_column(sa.Column("profit_rate", DECIMAL, nullable=True))
        batch.add_column(sa.Column("margin_rate", DECIMAL, nullable=True))


def downgrade() -> None:
    """删除保证金与收益率字段。"""
    with op.batch_alter_table("trade_position") as batch:
        batch.drop_column("margin_rate")
        batch.drop_column("profit_rate")
        batch.drop_column("initial_margin")


__all__ = ["branch_labels", "depends_on", "down_revision", "revision"]
