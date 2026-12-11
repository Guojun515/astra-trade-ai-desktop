"""Phase 5-8：风控、策略与 Agent 表。

Revision ID: 7a1c9e4d2b30
Revises: 4f8c1d2e7a90
Create Date: 2026-12-07 23:50:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "7a1c9e4d2b30"
down_revision: Union[str, Sequence[str], None] = "4f8c1d2e7a90"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DECIMAL = sa.Numeric(precision=38, scale=18)


def upgrade() -> None:
    """创建 risk_config、risk_record、策略与 Agent 审计表。"""
    op.create_table(
        "risk_config",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("max_leverage", sa.Integer(), nullable=False),
        sa.Column("max_order_amount", DECIMAL, nullable=False),
        sa.Column("max_position_amount", DECIMAL, nullable=False),
        sa.Column("stop_loss_enabled", sa.Boolean(), nullable=False),
        sa.Column("atr_timeframe", sa.String(length=8), nullable=False),
        sa.Column("atr_period", sa.Integer(), nullable=False),
        sa.Column("atr_multiplier", DECIMAL, nullable=False),
        sa.Column("take_profit_mode", sa.String(length=16), nullable=False),
        sa.Column("take_profit", DECIMAL, nullable=True),
        sa.Column("enable_trading", sa.Boolean(), nullable=False),
        sa.Column("global_stop", sa.Boolean(), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_risk_config")),
        sa.UniqueConstraint("exchange", name="uq_risk_config_exchange"),
    )
    op.create_index(op.f("ix_risk_config_exchange"), "risk_config", ["exchange"])

    op.create_table(
        "risk_record",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("record_id", sa.String(length=64), nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("record_type", sa.String(length=32), nullable=False),
        sa.Column("strategy_id", sa.String(length=64), nullable=True),
        sa.Column("symbol", sa.String(length=64), nullable=False),
        sa.Column("position_side", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("atr_timeframe", sa.String(length=8), nullable=False),
        sa.Column("atr_period", sa.Integer(), nullable=False),
        sa.Column("atr_multiplier", DECIMAL, nullable=False),
        sa.Column("atr_value", DECIMAL, nullable=False),
        sa.Column("entry_price", DECIMAL, nullable=False),
        sa.Column("stop_loss_price", DECIMAL, nullable=False),
        sa.Column("take_profit_price", DECIMAL, nullable=True),
        sa.Column("take_profit_mode", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_risk_record")),
        sa.UniqueConstraint("record_id", name=op.f("uq_risk_record_record_id")),
    )
    op.create_index(op.f("ix_risk_record_record_id"), "risk_record", ["record_id"], unique=True)
    op.create_index(op.f("ix_risk_record_exchange"), "risk_record", ["exchange"])
    op.create_index(op.f("ix_risk_record_record_type"), "risk_record", ["record_type"])
    op.create_index(op.f("ix_risk_record_strategy_id"), "risk_record", ["strategy_id"])
    op.create_index(op.f("ix_risk_record_symbol"), "risk_record", ["symbol"])
    op.create_index(op.f("ix_risk_record_status"), "risk_record", ["status"])
    op.create_index(op.f("ix_risk_record_created_at_ms"), "risk_record", ["created_at_ms"])

    op.create_table(
        "strategy_info",
        sa.Column("strategy_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("account", sa.String(length=64), nullable=False),
        sa.Column("symbol", sa.String(length=64), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("budget", DECIMAL, nullable=False),
        sa.Column("stop_loss_enabled", sa.Boolean(), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("strategy_id", name=op.f("pk_strategy_info")),
    )
    op.create_index(op.f("ix_strategy_info_exchange"), "strategy_info", ["exchange"])
    op.create_index(op.f("ix_strategy_info_symbol"), "strategy_info", ["symbol"])
    op.create_index(op.f("ix_strategy_info_mode"), "strategy_info", ["mode"])
    op.create_index(op.f("ix_strategy_info_status"), "strategy_info", ["status"])

    op.create_table(
        "strategy_direct_config",
        sa.Column("strategy_id", sa.String(length=64), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("amount", DECIMAL, nullable=False),
        sa.Column("leverage", sa.Integer(), nullable=False),
        sa.Column("contract_size", DECIMAL, nullable=False),
        sa.Column("take_profit_mode", sa.String(length=16), nullable=False),
        sa.Column("take_profit_distance", DECIMAL, nullable=True),
        sa.Column("price_tick", DECIMAL, nullable=False),
        sa.Column("min_volume", DECIMAL, nullable=False),
        sa.ForeignKeyConstraint(
            ["strategy_id"],
            ["strategy_info.strategy_id"],
            name=op.f("fk_strategy_direct_config_strategy_id_strategy_info"),
        ),
        sa.PrimaryKeyConstraint("strategy_id", name=op.f("pk_strategy_direct_config")),
    )

    op.create_table(
        "strategy_grid_config",
        sa.Column("strategy_id", sa.String(length=64), nullable=False),
        sa.Column("grid_mode", sa.String(length=16), nullable=False),
        sa.Column("lower_price", DECIMAL, nullable=False),
        sa.Column("upper_price", DECIMAL, nullable=False),
        sa.Column("grid_count", sa.Integer(), nullable=False),
        sa.Column("quantity_per_grid", DECIMAL, nullable=False),
        sa.Column("contract_size", DECIMAL, nullable=False),
        sa.Column("price_tick", DECIMAL, nullable=False),
        sa.Column("take_profit_mode", sa.String(length=16), nullable=False),
        sa.Column("take_profit_distance", DECIMAL, nullable=True),
        sa.Column("stop_atr_multiplier", DECIMAL, nullable=False),
        sa.Column("max_position_amount", DECIMAL, nullable=False),
        sa.ForeignKeyConstraint(
            ["strategy_id"],
            ["strategy_info.strategy_id"],
            name=op.f("fk_strategy_grid_config_strategy_id_strategy_info"),
        ),
        sa.PrimaryKeyConstraint("strategy_id", name=op.f("pk_strategy_grid_config")),
    )

    op.create_table(
        "strategy_execution",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("execution_id", sa.String(length=64), nullable=False),
        sa.Column("strategy_id", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_strategy_execution")),
        sa.UniqueConstraint("execution_id", name=op.f("uq_strategy_execution_execution_id")),
    )
    op.create_index(
        op.f("ix_strategy_execution_execution_id"),
        "strategy_execution",
        ["execution_id"],
        unique=True,
    )
    op.create_index(op.f("ix_strategy_execution_strategy_id"), "strategy_execution", ["strategy_id"])
    op.create_index(op.f("ix_strategy_execution_event_type"), "strategy_execution", ["event_type"])
    op.create_index(
        op.f("ix_strategy_execution_created_at_ms"), "strategy_execution", ["created_at_ms"]
    )

    op.create_table(
        "agent_execution",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("execution_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("started_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("finished_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_execution")),
        sa.UniqueConstraint("execution_id", name=op.f("uq_agent_execution_execution_id")),
    )
    op.create_index(
        op.f("ix_agent_execution_execution_id"),
        "agent_execution",
        ["execution_id"],
        unique=True,
    )
    op.create_index(op.f("ix_agent_execution_status"), "agent_execution", ["status"])

    op.create_table(
        "agent_decision",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("execution_id", sa.String(length=64), nullable=False),
        sa.Column("strategy_id", sa.String(length=64), nullable=True),
        sa.Column("symbol", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("decision_json", sa.Text(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_decision")),
        sa.UniqueConstraint("decision_id", name=op.f("uq_agent_decision_decision_id")),
    )
    op.create_index(
        op.f("ix_agent_decision_decision_id"), "agent_decision", ["decision_id"], unique=True
    )
    op.create_index(op.f("ix_agent_decision_execution_id"), "agent_decision", ["execution_id"])
    op.create_index(op.f("ix_agent_decision_strategy_id"), "agent_decision", ["strategy_id"])
    op.create_index(op.f("ix_agent_decision_symbol"), "agent_decision", ["symbol"])
    op.create_index(op.f("ix_agent_decision_action"), "agent_decision", ["action"])
    op.create_index(op.f("ix_agent_decision_created_at_ms"), "agent_decision", ["created_at_ms"])

    op.create_table(
        "agent_tool_call",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("call_id", sa.String(length=64), nullable=False),
        sa.Column("execution_id", sa.String(length=64), nullable=False),
        sa.Column("tool_name", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("arguments_json", sa.Text(), nullable=False),
        sa.Column("result_json", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_tool_call")),
        sa.UniqueConstraint("call_id", name=op.f("uq_agent_tool_call_call_id")),
    )
    op.create_index(
        op.f("ix_agent_tool_call_call_id"), "agent_tool_call", ["call_id"], unique=True
    )
    op.create_index(op.f("ix_agent_tool_call_execution_id"), "agent_tool_call", ["execution_id"])
    op.create_index(op.f("ix_agent_tool_call_tool_name"), "agent_tool_call", ["tool_name"])
    op.create_index(op.f("ix_agent_tool_call_created_at_ms"), "agent_tool_call", ["created_at_ms"])


def downgrade() -> None:
    """回退：删除 Agent、策略与风控表。"""
    op.drop_table("agent_tool_call")
    op.drop_table("agent_decision")
    op.drop_table("agent_execution")
    op.drop_table("strategy_execution")
    op.drop_table("strategy_grid_config")
    op.drop_table("strategy_direct_config")
    op.drop_table("strategy_info")
    op.drop_table("risk_record")
    op.drop_table("risk_config")


__all__ = ["branch_labels", "depends_on", "down_revision", "revision"]
