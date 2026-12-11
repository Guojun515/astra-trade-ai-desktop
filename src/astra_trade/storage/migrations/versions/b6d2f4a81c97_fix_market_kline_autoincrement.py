"""修复 market_kline 主键类型：SQLite 只有 INTEGER PRIMARY KEY 才会自增。

原迁移声明的 ``BIGINT PRIMARY KEY`` 在 SQLite 里不是 rowid 别名，
插入时不带 id 会触发 ``NOT NULL constraint failed``，导致 K 线一根都落不了库。
这里重建表把主键改为 ``INTEGER``，数据原样搬迁。

Revision ID: b6d2f4a81c97
Revises: c7f2a91b4d38
Create Date: 2026-12-09 18:00:00.000000
"""

from typing import Any, Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "b6d2f4a81c97"
down_revision: Union[str, Sequence[str], None] = "c7f2a91b4d38"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DECIMAL = sa.Numeric(precision=38, scale=18)
INDEX_NAME = "ix_market_kline_exchange_symbol_timeframe_open_time_ms"
UNIQUE_NAME = "uq_market_kline_exchange_symbol_timeframe_open_time"
_COLUMNS = (
    "id, exchange, symbol, timeframe, open_time_ms, "
    "open, high, low, close, volume, closed, updated_at_ms, source"
)


def _create_table(name: str, id_type: sa.types.TypeEngine[Any]) -> None:
    """按给定主键类型创建 K 线表。"""
    op.create_table(
        name,
        sa.Column("id", id_type, autoincrement=True, primary_key=True),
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
            name=UNIQUE_NAME,
        ),
    )


def _rebuild(id_type: sa.types.TypeEngine[Any]) -> None:
    """重建 market_kline 表并把主键换成 ``id_type``。"""
    temporary = "market_kline_rebuild"
    _create_table(temporary, id_type)
    op.execute(
        f"INSERT INTO {temporary} ({_COLUMNS}) SELECT {_COLUMNS} FROM market_kline"
    )
    op.drop_table("market_kline")
    op.rename_table(temporary, "market_kline")
    op.create_index(
        INDEX_NAME,
        "market_kline",
        ["exchange", "symbol", "timeframe", "open_time_ms"],
    )


def upgrade() -> None:
    """把主键改为 SQLite 可自增的 INTEGER，保留已有数据。"""
    _rebuild(sa.Integer())


def downgrade() -> None:
    """回退为主键 BIGINT（旧行为，插入依赖显式 id）。"""
    _rebuild(sa.BigInteger())


__all__ = ["branch_labels", "depends_on", "down_revision", "revision"]
