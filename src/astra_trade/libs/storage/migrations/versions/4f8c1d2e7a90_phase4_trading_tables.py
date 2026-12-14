"""Phase 4：创建交易域表。

Revision ID: 4f8c1d2e7a90
Revises: 18baf15731d0
Create Date: 2026-12-07 23:30:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# Alembic 版本标识；不要随意修改。
revision: str = "4f8c1d2e7a90"
down_revision: Union[str, Sequence[str], None] = "18baf15731d0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """升级：创建订单、成交、持仓、账户快照与交易事件表。"""
    op.create_table(
        "trade_order",
        sa.Column("local_order_id", sa.String(length=64), nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("exchange_order_id", sa.String(length=64), nullable=True),
        sa.Column("client_order_id", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("symbol", sa.String(length=64), nullable=False),
        sa.Column("side", sa.String(length=16), nullable=False),
        sa.Column("position_side", sa.String(length=16), nullable=False),
        sa.Column("order_type", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("margin_mode", sa.String(length=16), nullable=False),
        sa.Column("time_in_force", sa.String(length=16), nullable=False),
        sa.Column("strategy_id", sa.String(length=64), nullable=True),
        sa.Column("price", sa.Numeric(precision=38, scale=18), nullable=True),
        sa.Column("volume", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("filled_volume", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("avg_price", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("reduce_only", sa.Boolean(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("submitted_at_ms", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("local_order_id", name=op.f("pk_trade_order")),
        sa.UniqueConstraint(
            "exchange",
            "exchange_order_id",
            name="uq_trade_order_exchange_order",
        ),
    )
    op.create_index(op.f("ix_trade_order_exchange"), "trade_order", ["exchange"])
    op.create_index(
        op.f("ix_trade_order_exchange_order_id"), "trade_order", ["exchange_order_id"]
    )
    op.create_index(
        op.f("ix_trade_order_client_order_id"), "trade_order", ["client_order_id"]
    )
    op.create_index(
        op.f("ix_trade_order_idempotency_key"),
        "trade_order",
        ["idempotency_key"],
        unique=True,
    )
    op.create_index(op.f("ix_trade_order_symbol"), "trade_order", ["symbol"])
    op.create_index(op.f("ix_trade_order_status"), "trade_order", ["status"])
    op.create_index(op.f("ix_trade_order_strategy_id"), "trade_order", ["strategy_id"])

    op.create_table(
        "trade_fill",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("exchange_trade_id", sa.String(length=64), nullable=False),
        sa.Column("exchange_order_id", sa.String(length=64), nullable=False),
        sa.Column("local_order_id", sa.String(length=64), nullable=False),
        sa.Column("symbol", sa.String(length=64), nullable=False),
        sa.Column("side", sa.String(length=16), nullable=False),
        sa.Column("position_side", sa.String(length=16), nullable=False),
        sa.Column("price", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("volume", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("fee", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("fee_currency", sa.String(length=16), nullable=False),
        sa.Column("realized_pnl", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trade_fill")),
        sa.UniqueConstraint(
            "exchange",
            "exchange_trade_id",
            name="uq_trade_fill_exchange_trade",
        ),
    )
    op.create_index(op.f("ix_trade_fill_exchange"), "trade_fill", ["exchange"])
    op.create_index(
        op.f("ix_trade_fill_exchange_trade_id"), "trade_fill", ["exchange_trade_id"]
    )
    op.create_index(
        op.f("ix_trade_fill_exchange_order_id"), "trade_fill", ["exchange_order_id"]
    )
    op.create_index(
        op.f("ix_trade_fill_local_order_id"), "trade_fill", ["local_order_id"]
    )
    op.create_index(op.f("ix_trade_fill_symbol"), "trade_fill", ["symbol"])

    op.create_table(
        "trade_position",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("symbol", sa.String(length=64), nullable=False),
        sa.Column("position_side", sa.String(length=16), nullable=False),
        sa.Column("margin_mode", sa.String(length=16), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("volume", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("available", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("entry_price", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("mark_price", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("unrealized_pnl", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("leverage", sa.Integer(), nullable=False),
        sa.Column("liquidation_price", sa.Numeric(precision=38, scale=18), nullable=True),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trade_position")),
        sa.UniqueConstraint(
            "exchange",
            "symbol",
            "position_side",
            "margin_mode",
            name="uq_trade_position_key",
        ),
    )
    op.create_index(op.f("ix_trade_position_exchange"), "trade_position", ["exchange"])
    op.create_index(op.f("ix_trade_position_symbol"), "trade_position", ["symbol"])

    op.create_table(
        "trade_account_snapshot",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("currency", sa.String(length=16), nullable=False),
        sa.Column("equity", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("available", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("margin", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("unrealized_pnl", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trade_account_snapshot")),
    )
    op.create_index(
        op.f("ix_trade_account_snapshot_exchange"),
        "trade_account_snapshot",
        ["exchange"],
    )
    op.create_index(
        op.f("ix_trade_account_snapshot_updated_at_ms"),
        "trade_account_snapshot",
        ["updated_at_ms"],
    )

    op.create_table(
        "trade_event",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("local_order_id", sa.String(length=64), nullable=True),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trade_event")),
    )
    op.create_index(
        op.f("ix_trade_event_event_id"), "trade_event", ["event_id"], unique=True
    )
    op.create_index(
        op.f("ix_trade_event_local_order_id"), "trade_event", ["local_order_id"]
    )
    op.create_index(op.f("ix_trade_event_event_type"), "trade_event", ["event_type"])
    op.create_index(
        op.f("ix_trade_event_created_at_ms"), "trade_event", ["created_at_ms"]
    )


def downgrade() -> None:
    """回退：删除交易域所有表。"""
    op.drop_table("trade_event")
    op.drop_table("trade_account_snapshot")
    op.drop_table("trade_position")
    op.drop_table("trade_fill")
    op.drop_table("trade_order")


__all__ = ["branch_labels", "depends_on", "down_revision", "revision"]
