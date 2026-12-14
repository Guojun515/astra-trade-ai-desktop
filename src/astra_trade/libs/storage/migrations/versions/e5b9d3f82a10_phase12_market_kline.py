"""Phase 12：行情 K 线本地持久化表。

Revision ID: e5b9d3f82a10
Revises: d4a8c2e61f70
Create Date: 2026-12-09 01:30:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "e5b9d3f82a10"
down_revision: Union[str, Sequence[str], None] = "d4a8c2e61f70"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DECIMAL = sa.Numeric(precision=38, scale=18)


def upgrade() -> None:
    """创建行情 K 线表：交易所+合约+周期+开盘时间唯一。"""
    op.create_table(
        "market_kline",
        sa.Column("id", sa.BigInteger(), autoincrement=True, primary_key=True),
        sa.Column("exchange", sa.String(32), nullable=False, server_default="htx"),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("timeframe", sa.String(16), nullable=False),
        sa.Column("open_time_ms", sa.BigInteger(), nullable=False),
        sa.Column("open", DECIMAL, nullable=False),
        sa.Column("high", DECIMAL, nullable=False),
        sa.Column("low", DECIMAL, nullable=False),
        sa.Column("close", DECIMAL, nullable=False),
        sa.Column("volume", DECIMAL, nullable=False),
        sa.Column("closed", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("source", sa.String(16), nullable=False, server_default="ws"),
        sa.UniqueConstraint(
            "exchange",
            "symbol",
            "timeframe",
            "open_time_ms",
            name="uq_market_kline_exchange_symbol_timeframe_open_time",
        ),
    )
    op.create_index(
        "ix_market_kline_exchange_symbol_timeframe_open_time_ms",
        "market_kline",
        ["exchange", "symbol", "timeframe", "open_time_ms"],
    )


def downgrade() -> None:
    """删除行情 K 线表。"""
    op.drop_table("market_kline")


__all__ = ["branch_labels", "depends_on", "down_revision", "revision"]
