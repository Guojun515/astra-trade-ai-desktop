"""波段机会发现系统：新增信号、结果追踪、扫盘配置、因子报告表及风控/直连策略扩展列。

Revision ID: c2e4a6f8b013
Revises: b1d3e5f7a902
Create Date: 2026-12-16 11:10:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c2e4a6f8b013"
down_revision: str | Sequence[str] | None = "b1d3e5f7a902"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DECIMAL = sa.Numeric(precision=38, scale=18)
RATIO = sa.Numeric(precision=18, scale=6)


def upgrade() -> None:
    """创建信号域 4 张新表，并为 risk_config 与 strategy_direct_config 补充扩展列。"""
    op.create_table(
        "market_signal",
        sa.Column("signal_id", sa.String(64), primary_key=True),
        sa.Column("dedup_key", sa.String(160), nullable=False),
        sa.Column("exchange_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("account_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("setup_type", sa.String(32), nullable=False),
        sa.Column("direction", sa.String(16), nullable=False),
        sa.Column("regime", sa.String(24), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("entry_low", DECIMAL, nullable=False),
        sa.Column("entry_high", DECIMAL, nullable=False),
        sa.Column("suggested_entry", DECIMAL, nullable=False),
        sa.Column("stop_price", DECIMAL, nullable=False),
        sa.Column("target1", DECIMAL, nullable=False),
        sa.Column("target2", DECIMAL, nullable=True),
        sa.Column("rr_t1", DECIMAL, nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="candidate"),
        sa.Column("reject_code", sa.String(32), nullable=False, server_default=""),
        sa.Column("reasons_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("score_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("gate_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("features_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("feature_set_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("execution_id", sa.String(64), nullable=True),
        sa.Column("decision_id", sa.String(64), nullable=True),
        sa.Column("strategy_id", sa.String(64), nullable=True),
        sa.Column("llm_confidence", sa.Numeric(10, 4), nullable=True),
        sa.Column("size_factor", sa.Numeric(10, 4), nullable=True),
        sa.Column("anchor_open_time_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("valid_until_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.create_index("ix_market_signal_dedup_key", "market_signal", ["dedup_key"])
    op.create_index("ix_market_signal_symbol_created", "market_signal", ["symbol", "created_at_ms"])
    op.create_index("ix_market_signal_status_valid", "market_signal", ["status", "valid_until_ms"])
    op.create_index("ix_market_signal_strategy_id", "market_signal", ["strategy_id"])

    op.create_table(
        "signal_outcome",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            primary_key=True,
            autoincrement=True,
        ),
        sa.Column("signal_id", sa.String(64), nullable=False),
        sa.Column("horizon", sa.String(16), nullable=False),
        sa.Column("entry_touched", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("mfe_r", RATIO, nullable=False, server_default="0"),
        sa.Column("mae_r", RATIO, nullable=False, server_default="0"),
        sa.Column("hit_t1_first", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("hit_stop_first", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("simulated_r", RATIO, nullable=False, server_default="0"),
        sa.Column("realized_r", RATIO, nullable=True),
        sa.Column("computed_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.UniqueConstraint("signal_id", "horizon", name="uq_signal_outcome_signal_horizon"),
    )
    op.create_index("ix_signal_outcome_signal_id", "signal_outcome", ["signal_id"])

    op.create_table(
        "setup_config",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("exchange_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("account_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("mode", sa.String(16), nullable=False, server_default="shadow"),
        sa.Column("scan_profile", sa.String(16), nullable=False, server_default="swing"),
        sa.Column("trend_timeframe", sa.String(16), nullable=False, server_default="1d"),
        sa.Column("structure_timeframe", sa.String(16), nullable=False, server_default="4h"),
        sa.Column("trigger_timeframe", sa.String(16), nullable=False, server_default="1h"),
        sa.Column("bar_close_delay_seconds", sa.Integer(), nullable=False, server_default="20"),
        sa.Column(
            "enabled_setups_json",
            sa.Text(),
            nullable=False,
            server_default='["trend_pullback","breakout_retest","range_reversion"]',
        ),
        sa.Column("min_score", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("min_rr", sa.Numeric(10, 4), nullable=False, server_default="2.0"),
        sa.Column("fee_rate", sa.Numeric(10, 6), nullable=False, server_default="0.0006"),
        sa.Column("signal_valid_bars", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("max_same_direction", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("gate_overrides_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("symbol_overrides_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.UniqueConstraint("exchange_id", "account_id", name="uq_setup_config_account"),
    )

    op.create_table(
        "factor_report",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            primary_key=True,
            autoincrement=True,
        ),
        sa.Column("provider_namespace", sa.String(32), nullable=False),
        sa.Column("provider_version", sa.String(32), nullable=False, server_default="1.0.0"),
        sa.Column("feature_key", sa.String(128), nullable=False),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("horizon", sa.String(16), nullable=False),
        sa.Column("conditional_setup", sa.String(32), nullable=False, server_default="ALL"),
        sa.Column("sample_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ic_mean", RATIO, nullable=False, server_default="0"),
        sa.Column("rank_ic_mean", RATIO, nullable=False, server_default="0"),
        sa.Column("ic_ir", RATIO, nullable=False, server_default="0"),
        sa.Column("top_bottom_spread_r", RATIO, nullable=False, server_default="0"),
        sa.Column("evaluated_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.create_index(
        "ix_factor_report_lookup",
        "factor_report",
        ["provider_namespace", "feature_key", "symbol", "horizon"],
    )

    with op.batch_alter_table("risk_config") as batch:
        batch.add_column(
            sa.Column(
                "risk_per_trade_pct",
                sa.Numeric(precision=10, scale=6),
                nullable=False,
                server_default="0.01",
            )
        )

    with op.batch_alter_table("strategy_direct_config") as batch:
        batch.add_column(
            sa.Column("entry_type", sa.String(16), nullable=False, server_default="market")
        )
        batch.add_column(sa.Column("entry_price", DECIMAL, nullable=True))
        batch.add_column(sa.Column("stop_loss_price", DECIMAL, nullable=True))
        batch.add_column(sa.Column("target1_price", DECIMAL, nullable=True))
        batch.add_column(sa.Column("target2_price", DECIMAL, nullable=True))
        batch.add_column(sa.Column("expire_at_ms", sa.BigInteger(), nullable=True))
        batch.add_column(sa.Column("entry_drift_ceiling", DECIMAL, nullable=True))
        batch.add_column(sa.Column("signal_id", sa.String(64), nullable=True))
        batch.add_column(sa.Column("pending_order_id", sa.String(64), nullable=True))


def downgrade() -> None:
    """回滚信号域 4 张新表及扩展列。"""
    with op.batch_alter_table("strategy_direct_config") as batch:
        batch.drop_column("pending_order_id")
        batch.drop_column("signal_id")
        batch.drop_column("entry_drift_ceiling")
        batch.drop_column("expire_at_ms")
        batch.drop_column("target2_price")
        batch.drop_column("target1_price")
        batch.drop_column("stop_loss_price")
        batch.drop_column("entry_price")
        batch.drop_column("entry_type")

    with op.batch_alter_table("risk_config") as batch:
        batch.drop_column("risk_per_trade_pct")

    op.drop_table("factor_report")
    op.drop_table("setup_config")
    op.drop_table("signal_outcome")
    op.drop_table("market_signal")
