"""新增统一交易方案表 trading_profile 并预置三套默认周期方案。

Revision ID: a1b2c3d4e5f6
Revises: e9c3a5d7f1b2
Create Date: 2026-12-25 16:30:00.000000
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: str | Sequence[str] | None = "e9c3a5d7f1b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DEFAULT_GATES = [
    "G0_SCORE",
    "G1_POSITION",
    "G2_EXTENSION",
    "G3_NET_RR",
    "G4_FEE_RATIO",
    "G5_STOP_WIDTH",
    "G6_HEADROOM",
    "G9_ANTI_REVENGE",
    "G11_CORR_EXP",
]

_SEED_ROWS = [
    {
        "profile_id": "builtin_intraday",
        "name": "日内-稳健",
        "description": "4h/1h/15m 日内周期预设，默认可修改，修改后以用户保存为准。",
        "is_builtin": True,
        "sort_order": 10,
        "setup_params": {
            "scan_profile": "intraday",
            "trend_timeframe": "4h",
            "structure_timeframe": "1h",
            "trigger_timeframe": "15m",
            "signal_valid_bars": 4,
            "min_score": 55,
            "min_rr": 1.5,
            "max_same_direction": 2,
            "enabled_setups": ["trend_pullback", "range_reversion"],
            "gate_overrides": {
                "min_headroom_r": 1.2,
                "risk_per_trade_pct": 0.01,
                "enabled_gates": _DEFAULT_GATES,
            },
        },
        "risk_params": {
            "atr_timeframe": "1h",
            "atr_period": 14,
            "atr_multiplier": "2.0",
            "take_profit_mode": "AGENT",
            "take_profit": None,
            "take_profit_atr_multiplier": "4.0",
            "trailing_stop_enabled": True,
            "breakeven_trigger_atr": "1.0",
            "breakeven_fee_buffer": "0.0015",
            "trailing_stop_atr": "1.0",
            "reverse_probe_enabled": False,
            "reverse_min_confidence": "0.6",
            "reverse_cooldown_seconds": 900,
        },
    },
    {
        "profile_id": "builtin_swing",
        "name": "波段-标准",
        "description": "1d/4h/1h 波段周期预设，默认可修改，修改后以用户保存为准。",
        "is_builtin": True,
        "sort_order": 20,
        "setup_params": {
            "scan_profile": "swing",
            "trend_timeframe": "1d",
            "structure_timeframe": "4h",
            "trigger_timeframe": "1h",
            "signal_valid_bars": 3,
            "min_score": 60,
            "min_rr": 2.0,
            "max_same_direction": 2,
            "enabled_setups": ["trend_pullback", "range_reversion"],
            "gate_overrides": {
                "min_headroom_r": 1.5,
                "risk_per_trade_pct": 0.01,
                "enabled_gates": _DEFAULT_GATES,
            },
        },
        "risk_params": {
            "atr_timeframe": "4h",
            "atr_period": 14,
            "atr_multiplier": "2.0",
            "take_profit_mode": "AGENT",
            "take_profit": None,
            "take_profit_atr_multiplier": "4.0",
            "trailing_stop_enabled": True,
            "breakeven_trigger_atr": "1.0",
            "breakeven_fee_buffer": "0.0015",
            "trailing_stop_atr": "1.2",
            "reverse_probe_enabled": False,
            "reverse_min_confidence": "0.6",
            "reverse_cooldown_seconds": 900,
        },
    },
    {
        "profile_id": "builtin_position",
        "name": "中长线-趋势",
        "description": "1w/1d/4h 中长线周期预设，默认可修改，修改后以用户保存为准。",
        "is_builtin": True,
        "sort_order": 30,
        "setup_params": {
            "scan_profile": "position",
            "trend_timeframe": "1w",
            "structure_timeframe": "1d",
            "trigger_timeframe": "4h",
            "signal_valid_bars": 3,
            "min_score": 65,
            "min_rr": 2.2,
            "max_same_direction": 1,
            "enabled_setups": ["trend_pullback", "range_reversion"],
            "gate_overrides": {
                "min_headroom_r": 1.5,
                "risk_per_trade_pct": 0.01,
                "enabled_gates": _DEFAULT_GATES,
            },
        },
        "risk_params": {
            "atr_timeframe": "4h",
            "atr_period": 14,
            "atr_multiplier": "2.5",
            "take_profit_mode": "AGENT",
            "take_profit": None,
            "take_profit_atr_multiplier": "5.0",
            "trailing_stop_enabled": True,
            "breakeven_trigger_atr": "1.2",
            "breakeven_fee_buffer": "0.0015",
            "trailing_stop_atr": "1.5",
            "reverse_probe_enabled": False,
            "reverse_min_confidence": "0.6",
            "reverse_cooldown_seconds": 1800,
        },
    },
]


def upgrade() -> None:
    """创建 trading_profile 表并写入默认三套周期方案。"""
    table = op.create_table(
        "trading_profile",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("profile_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("description", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("is_builtin", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("setup_params_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("risk_params_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.UniqueConstraint("profile_id", name="uq_trading_profile_id"),
        sa.UniqueConstraint("name", name="uq_trading_profile_name"),
    )
    op.create_index("ix_trading_profile_profile_id", "trading_profile", ["profile_id"])
    now_ms = int(time.time() * 1000)
    op.bulk_insert(
        table,
        [
            {
                "profile_id": row["profile_id"],
                "name": row["name"],
                "description": row["description"],
                "is_builtin": row["is_builtin"],
                "sort_order": row["sort_order"],
                "setup_params_json": json.dumps(row["setup_params"], ensure_ascii=False),
                "risk_params_json": json.dumps(row["risk_params"], ensure_ascii=False),
                "created_at_ms": now_ms,
                "updated_at_ms": now_ms,
            }
            for row in _SEED_ROWS
        ],
    )


def downgrade() -> None:
    """删除 trading_profile 表。"""
    op.drop_index("ix_trading_profile_profile_id", table_name="trading_profile")
    op.drop_table("trading_profile")
