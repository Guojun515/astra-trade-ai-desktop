"""校准旧默认手续费率（0.0006 -> 0.0004）与日内 G6 空间门槛（1.2 -> 0.7）。

仅修正仍等于旧出厂默认值的记录，不覆盖用户自定义配置。

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-12-28 09:55:00.000000
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b2c3d4e5f6a7"
down_revision: str | Sequence[str] | None = "a1b2c3d4e5f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_FEE = 0.0006
_NEW_FEE = 0.0004
_OLD_INTRADAY_HEADROOM = 1.2
_NEW_INTRADAY_HEADROOM = 0.7
_EPS = 1e-9


def _is_close(value: object, target: float) -> bool:
    if value is None or isinstance(value, bool):
        return False
    try:
        return abs(float(str(value)) - target) < _EPS
    except (TypeError, ValueError):
        return False


def _patch_headroom(
    conn: sa.Connection,
    *,
    from_val: float,
    to_val: float,
    now_ms: int,
) -> None:
    setup_rows = conn.execute(
        sa.text("SELECT id, gate_overrides_json FROM setup_config WHERE scan_profile = 'intraday'")
    ).fetchall()
    for row_id, raw_json in setup_rows:
        try:
            ov = json.loads(raw_json or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(ov, dict) and _is_close(ov.get("min_headroom_r"), from_val):
            ov["min_headroom_r"] = to_val
            conn.execute(
                sa.text(
                    "UPDATE setup_config SET gate_overrides_json = :ov, updated_at_ms = :ts WHERE id = :id"
                ),
                {"ov": json.dumps(ov, ensure_ascii=False), "ts": now_ms, "id": row_id},
            )

    prof_row = conn.execute(
        sa.text(
            "SELECT id, setup_params_json FROM trading_profile WHERE profile_id = 'builtin_intraday'"
        )
    ).fetchone()
    if prof_row is not None:
        prof_id, raw_params = prof_row
        try:
            params = json.loads(raw_params or "{}")
        except (TypeError, ValueError):
            params = None
        if isinstance(params, dict):
            ov = params.get("gate_overrides")
            if isinstance(ov, dict) and _is_close(ov.get("min_headroom_r"), from_val):
                ov["min_headroom_r"] = to_val
                conn.execute(
                    sa.text(
                        "UPDATE trading_profile SET setup_params_json = :sp, updated_at_ms = :ts WHERE id = :id"
                    ),
                    {"sp": json.dumps(params, ensure_ascii=False), "ts": now_ms, "id": prof_id},
                )


def upgrade() -> None:
    """幂等校准旧默认费率与日内 G6 空间门槛。"""
    conn = op.get_bind()
    now_ms = int(time.time() * 1000)

    conn.execute(
        sa.text(
            "UPDATE setup_config "
            "SET fee_rate = :new_fee, updated_at_ms = :ts "
            "WHERE ABS(CAST(fee_rate AS REAL) - :old_fee) < :eps"
        ),
        {"new_fee": _NEW_FEE, "old_fee": _OLD_FEE, "eps": _EPS, "ts": now_ms},
    )
    _patch_headroom(
        conn,
        from_val=_OLD_INTRADAY_HEADROOM,
        to_val=_NEW_INTRADAY_HEADROOM,
        now_ms=now_ms,
    )


def downgrade() -> None:
    """回退由本次校准改写的旧默认值。"""
    conn = op.get_bind()
    now_ms = int(time.time() * 1000)

    conn.execute(
        sa.text(
            "UPDATE setup_config "
            "SET fee_rate = :old_fee, updated_at_ms = :ts "
            "WHERE ABS(CAST(fee_rate AS REAL) - :new_fee) < :eps"
        ),
        {"new_fee": _NEW_FEE, "old_fee": _OLD_FEE, "eps": _EPS, "ts": now_ms},
    )
    _patch_headroom(
        conn,
        from_val=_NEW_INTRADAY_HEADROOM,
        to_val=_OLD_INTRADAY_HEADROOM,
        now_ms=now_ms,
    )
