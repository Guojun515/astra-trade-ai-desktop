"""新增独立入场闸门配置表 ``gate_config`` 并从 ``setup_config`` 迁移存量开关与私有参数。

保留 ``setup_config`` 旧列（标记 deprecated，不再双写）以确保 ``downgrade`` 无损回退。

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-12-31 12:55:00.000000
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "c3d4e5f6a7b8"
down_revision: str | Sequence[str] | None = "b2c3d4e5f6a7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_GATE_DEFAULTS: list[tuple[str, int, bool, dict[str, Any]]] = [
    ("G12_MIN_LOT_RISK", 1, True, {"min_lot_risk_cap_multiple": "1.5"}),
    (
        "G9_ANTI_REVENGE",
        2,
        True,
        {
            "same_side_stop_cooldown_hours": 6,
            "loss_streak_cooldown_hours": 24,
            "max_consecutive_losses": 3,
        },
    ),
    ("G11_CORR_EXP", 3, True, {"max_same_direction": 2}),
    ("G5_STOP_WIDTH", 4, True, {"min_stop_atr": 0.70, "max_stop_atr": 2.0}),
    ("G4_FEE_RATIO", 5, True, {"min_fee_coverage_multiple": "10.0"}),
    ("G3_NET_RR", 6, True, {"min_rr": "2.0"}),
    ("G6_HEADROOM", 7, True, {"min_headroom_r": 1.50}),
    ("G10_PRICE_DRIFT", 8, True, {"max_drift_atr": 0.25}),
    (
        "G2_EXTENSION",
        9,
        True,
        {
            "max_ema20_dev_atr": 1.20,
            "max_trigger_rsi_long": 68.0,
            "min_trigger_rsi_short": 32.0,
        },
    ),
    ("G1_POSITION", 10, True, {"max_position_pct": 80.0, "max_range_edge_pct": 18.0}),
    ("G8_NEWS_COOL", 11, False, {"news_cooldown_minutes": 60}),
    ("G7_CROWDING", 12, False, {"max_funding_pctl_long": 0.90, "min_funding_pctl_short": 0.10}),
    ("G0_SCORE", 13, True, {"min_score": 60}),
]


def _extract_gate_params(
    code: str,
    defaults: dict[str, Any],
    *,
    min_score: int,
    min_rr: object,
    max_same_direction: int,
    ov: dict[str, Any],
) -> dict[str, Any]:
    params = dict(defaults)
    if code == "G0_SCORE":
        params["min_score"] = int(min_score)
    elif code == "G3_NET_RR":
        params["min_rr"] = str(min_rr)
    elif code == "G11_CORR_EXP":
        params["max_same_direction"] = int(max_same_direction)
    elif code == "G9_ANTI_REVENGE":
        if "same_side_stop_cooldown_hours" in ov:
            val = int(ov["same_side_stop_cooldown_hours"])
            params["same_side_stop_cooldown_hours"] = val
            params["loss_streak_cooldown_hours"] = int(ov.get("loss_streak_cooldown_hours", val))
        if "max_consecutive_losses" in ov:
            params["max_consecutive_losses"] = int(ov["max_consecutive_losses"])
    else:
        for key in list(params.keys()):
            if key in ov and ov[key] is not None:
                params[key] = ov[key]
    return params


def upgrade() -> None:
    """创建 ``gate_config`` 表并从 ``setup_config`` 回填存量账户配置。"""
    op.create_table(
        "gate_config",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("exchange_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("account_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("gate_code", sa.String(length=32), nullable=False),
        sa.Column("priority_order", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("params_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.UniqueConstraint(
            "exchange_id", "account_id", "gate_code", name="uq_gate_config_account_code"
        ),
    )
    op.create_index(
        "ix_gate_config_account_order",
        "gate_config",
        ["exchange_id", "account_id", "priority_order"],
    )

    conn = op.get_bind()
    now_ms = int(time.time() * 1000)
    rows = conn.execute(
        sa.text(
            "SELECT exchange_id, account_id, min_score, min_rr, max_same_direction, "
            "gate_overrides_json FROM setup_config"
        )
    ).fetchall()

    insert_sql = sa.text(
        "INSERT INTO gate_config "
        "(exchange_id, account_id, gate_code, priority_order, enabled, params_json, updated_at_ms) "
        "VALUES (:exchange_id, :account_id, :gate_code, :priority_order, :enabled, :params_json, :updated_at_ms)"
    )
    for ex_id, acc_id, min_score, min_rr, max_same_dir, raw_ov in rows:
        try:
            ov = json.loads(raw_ov or "{}")
        except ValueError:
            ov = {}
        if not isinstance(ov, dict):
            ov = {}
        raw_enabled = ov.get("enabled_gates")
        enabled_set = (
            {str(c).strip().upper() for c in raw_enabled}
            if isinstance(raw_enabled, list)
            else None
        )
        for code, order, default_enabled, defaults in _GATE_DEFAULTS:
            enabled = (code in enabled_set) if enabled_set is not None else default_enabled
            params = _extract_gate_params(
                code,
                defaults,
                min_score=int(min_score or 60),
                min_rr=min_rr if min_rr is not None else "2.0",
                max_same_direction=int(max_same_dir or 2),
                ov=ov,
            )
            conn.execute(
                insert_sql,
                {
                    "exchange_id": int(ex_id or 0),
                    "account_id": int(acc_id or 0),
                    "gate_code": code,
                    "priority_order": order,
                    "enabled": bool(enabled),
                    "params_json": json.dumps(params, ensure_ascii=False),
                    "updated_at_ms": now_ms,
                },
            )


def downgrade() -> None:
    """删除 ``gate_config`` 表（``setup_config`` 旧列完好保留）。"""
    op.drop_index("ix_gate_config_account_order", table_name="gate_config")
    op.drop_table("gate_config")
