"""按币种覆盖账户级风控参数。

Revision ID: c1f4a8b6d2e7
Revises: a7c2f5d9b1e4
Create Date: 2026-12-10 11:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c1f4a8b6d2e7"
down_revision: str | Sequence[str] | None = "a7c2f5d9b1e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NUMERIC = sa.Numeric(precision=38, scale=18)


def upgrade() -> None:
    """创建币种风控覆盖表；字段为空表示继承账户默认。"""
    op.create_table(
        "risk_symbol_override",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("exchange_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("account_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("symbol", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("max_order_amount", _NUMERIC, nullable=True),
        sa.Column("max_position_amount", _NUMERIC, nullable=True),
        sa.Column("atr_timeframe", sa.String(length=8), nullable=True),
        sa.Column("atr_period", sa.Integer(), nullable=True),
        sa.Column("atr_multiplier", _NUMERIC, nullable=True),
        sa.Column("take_profit_mode", sa.String(length=16), nullable=True),
        sa.Column("take_profit", _NUMERIC, nullable=True),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.UniqueConstraint("account_id", "symbol", name="uq_risk_override_symbol"),
    )
    op.create_index("ix_risk_symbol_override_account_id", "risk_symbol_override", ["account_id"])
    op.create_index("ix_risk_symbol_override_exchange_id", "risk_symbol_override", ["exchange_id"])
    op.create_index("ix_risk_symbol_override_symbol", "risk_symbol_override", ["symbol"])


def downgrade() -> None:
    """删除币种风控覆盖表。"""
    op.drop_index("ix_risk_symbol_override_symbol", table_name="risk_symbol_override")
    op.drop_index("ix_risk_symbol_override_exchange_id", table_name="risk_symbol_override")
    op.drop_index("ix_risk_symbol_override_account_id", table_name="risk_symbol_override")
    op.drop_table("risk_symbol_override")
