"""基于真实 ``risk_record`` + ``trade_fill`` + ``trade_order`` 回填历史归因字段（默认 dry-run）。

用途：
1. 若存在 ``trade_fill.strategy_id`` 为空的历史行，从 ``trade_order.strategy_id`` 真实回填；
2. 对缺少结构化 ``exit_cause`` / 盈亏字段的 ``stopped`` 策略，仅从真实的
   ``risk_record (record_type='protection', status='triggered')`` 与绑定成交回填
   ``position_closed`` 事件；对于无任何真实记录支撑的策略绝不推测、绝不伪造。

用法：
    uv run python scripts/backfill_attribution.py          # 仅预览
    uv run python scripts/backfill_attribution.py --apply  # 写入数据库
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

from astra_trade.common.utils.money import clean_decimal
from astra_trade.common.utils.time import utc_now_ms


def _classify_from_protection(
    side: str,
    entry_price: Any,
    stop_loss_price: Any,
    reason: str,
) -> str:
    if reason.startswith("take_profit"):
        return "take_profit"
    if reason.startswith("stop_loss"):
        try:
            entry = Decimal(str(entry_price))
            sl = Decimal(str(stop_loss_price))
        except Exception:
            return "stop_loss"
        if entry > 0 and ((side == "long" and sl >= entry) or (side == "short" and sl <= entry)):
            return "trailing_stop"
        return "stop_loss"
    return "unknown"


def _fill_summary(cur: sqlite3.Cursor, strategy_id: str) -> dict[str, Any]:
    rows = cur.execute(
        """
        SELECT f.local_order_id, f.price, f.volume, f.fee, f.fee_currency, f.realized_pnl,
               f.created_at_ms, o.reduce_only
        FROM trade_fill f
        LEFT JOIN trade_order o ON o.local_order_id = f.local_order_id
        WHERE COALESCE(NULLIF(f.strategy_id, ''), o.strategy_id) = ?
        ORDER BY f.created_at_ms
        """,
        (strategy_id,),
    ).fetchall()
    if not rows:
        return {}
    total_fee = clean_decimal(sum((Decimal(str(r[3] or 0)) for r in rows), Decimal("0")))
    total_pnl = clean_decimal(sum((Decimal(str(r[5] or 0)) for r in rows), Decimal("0")))
    closing = [r for r in rows if Decimal(str(r[5] or 0)) != 0 or bool(r[7])]
    last_close = closing[-1] if closing else rows[-1]
    exit_fee = (
        clean_decimal(sum((Decimal(str(r[3] or 0)) for r in closing), Decimal("0")))
        if closing
        else None
    )
    exit_pnl = (
        clean_decimal(sum((Decimal(str(r[5] or 0)) for r in closing), Decimal("0")))
        if closing
        else None
    )
    exit_pnl_net = (
        clean_decimal(exit_pnl - exit_fee)
        if exit_pnl is not None and exit_fee is not None
        else None
    )
    currency = next((str(r[4]) for r in rows if r[4]), "")
    return {
        "local_order_id": str(last_close[0] or "") or None,
        "exit_price": str(clean_decimal(Decimal(str(last_close[1] or 0)))) if closing else None,
        "exit_qty": str(clean_decimal(Decimal(str(last_close[2] or 0)))) if closing else None,
        # 离场单口径：与实时 position_closed 一致，仅汇总平仓成交。
        "fee": str(exit_fee) if exit_fee is not None else None,
        "fee_currency": currency or None,
        "realized_pnl": str(exit_pnl) if exit_pnl is not None else None,
        "realized_pnl_net": str(exit_pnl_net) if exit_pnl_net is not None else None,
        # 策略全生命周期口径：含开仓 + 平仓全部手续费，与策略级 net_pnl 一致。
        "total_fee": str(total_fee),
        "net_pnl": str(clean_decimal(total_pnl - total_fee)),
        "closed_at_ms": int(last_close[6]) if last_close[6] else None,
        "has_closing": bool(closing),
    }


def run_backfill(db_path: Path, *, apply: bool = False) -> dict[str, Any]:
    """执行归因字段检查与真实历史回填。"""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cols = {c[1] for c in cur.execute("PRAGMA table_info(trade_fill)").fetchall()}
    has_strat_col = "strategy_id" in cols
    fills_updated = 0
    if has_strat_col:
        fills_to_bind = cur.execute(
            """
            SELECT COUNT(*)
            FROM trade_fill f
            JOIN trade_order o ON o.local_order_id = f.local_order_id
            WHERE (f.strategy_id IS NULL OR f.strategy_id = '')
              AND o.strategy_id IS NOT NULL AND o.strategy_id != ''
            """
        ).fetchone()[0]
        if apply and fills_to_bind:
            cur.execute(
                """
                UPDATE trade_fill
                SET strategy_id = (
                    SELECT o.strategy_id FROM trade_order o
                    WHERE o.local_order_id = trade_fill.local_order_id
                )
                WHERE (strategy_id IS NULL OR strategy_id = '')
                  AND EXISTS (
                      SELECT 1 FROM trade_order o
                      WHERE o.local_order_id = trade_fill.local_order_id
                        AND o.strategy_id IS NOT NULL AND o.strategy_id != ''
                  )
                """
            )
            fills_updated = cur.rowcount
    else:
        fills_to_bind = -1

    stopped = cur.execute(
        "SELECT strategy_id, symbol FROM strategy_info WHERE status = 'stopped'"
    ).fetchall()
    planned_updates: list[dict[str, Any]] = []
    planned_inserts: list[dict[str, Any]] = []
    now_ms = utc_now_ms()

    for sid, sym in stopped:
        exs = cur.execute(
            """
            SELECT id, event_type, status, message, payload_json
            FROM strategy_execution
            WHERE strategy_id = ? AND event_type IN ('position_closed', 'stopped')
            ORDER BY created_at_ms DESC, id DESC
            """,
            (sid,),
        ).fetchall()
        has_structured = any(json.loads(r[4] or "{}").get("exit_cause") for r in exs)
        fills = _fill_summary(cur, sid)
        if has_structured:
            # 对已存在结构化 position_closed 但缺失策略级 total_fee / net_pnl 的全平记录补齐字段，
            # 并将旧回填行（backfill_source 含 +trade_fill）的 fee / realized_pnl_net 统一为离场单口径。
            if fills:
                for r in exs:
                    if r[1] != "position_closed":
                        continue
                    payload = json.loads(r[4] or "{}")
                    if payload.get("partial") or payload.get("unattributable"):
                        continue
                    if payload.get("total_fee") is not None and payload.get("net_pnl") is not None:
                        continue
                    changed = False
                    src = str(payload.get("backfill_source") or "")
                    if src.endswith("+trade_fill"):
                        for k in ("fee", "fee_currency", "realized_pnl", "realized_pnl_net"):
                            if fills.get(k) is not None and payload.get(k) != fills.get(k):
                                payload[k] = fills[k]
                                changed = True
                    for k in ("total_fee", "net_pnl"):
                        if fills.get(k) is not None and payload.get(k) in (None, ""):
                            payload[k] = fills[k]
                            changed = True
                    if changed:
                        planned_updates.append(
                            {
                                "id": r[0],
                                "strategy_id": sid,
                                "symbol": sym,
                                "exit_cause": str(payload.get("exit_cause") or "unknown"),
                                "payload": payload,
                            }
                        )
            continue
        # 情况 1：已有 early_stop 的 position_closed 行，补齐标准 exit_cause 与真实盈亏。
        early_row = next(
            (
                r
                for r in exs
                if r[1] == "position_closed" and str(r[3] or "").startswith("early_stop:")
            ),
            None,
        )
        if early_row is not None:
            payload = json.loads(early_row[4] or "{}")
            payload.update(
                {
                    "exit_cause": "agent_early_stop",
                    "exit_kind": "agent_early_stop",
                    "detail": str(early_row[3] or ""),
                    "backfill_source": "strategy_execution+trade_fill"
                    if fills
                    else "strategy_execution",
                }
            )
            for k in (
                "exit_price",
                "exit_qty",
                "fee",
                "fee_currency",
                "realized_pnl",
                "realized_pnl_net",
                "total_fee",
                "net_pnl",
                "closed_at_ms",
            ):
                if k in fills and payload.get(k) in (None, ""):
                    payload[k] = fills[k]
            planned_updates.append(
                {
                    "id": early_row[0],
                    "strategy_id": sid,
                    "symbol": sym,
                    "exit_cause": "agent_early_stop",
                    "payload": payload,
                }
            )
            continue
        # 情况 2：已有 stopped(expired) 行，直接补齐 exit_cause。
        exp_row = next(
            (r for r in exs if r[1] == "stopped" and str(r[2] or "") == "expired"),
            None,
        )
        if exp_row is not None:
            msg = str(exp_row[3] or "entry_expired").strip() or "entry_expired"
            payload = json.loads(exp_row[4] or "{}")
            payload.update(
                {
                    "exit_cause": msg,
                    "exit_kind": msg,
                    "backfill_source": "strategy_execution",
                }
            )
            planned_updates.append(
                {
                    "id": exp_row[0],
                    "strategy_id": sid,
                    "symbol": sym,
                    "exit_cause": msg,
                    "payload": payload,
                }
            )
            continue
        # 情况 3：查真实 risk_record (protection triggered) 回填 position_closed。
        prot = cur.execute(
            """
            SELECT position_side, entry_price, stop_loss_price, reason, updated_at_ms
            FROM risk_record
            WHERE strategy_id = ? AND record_type = 'protection' AND status = 'triggered'
            ORDER BY updated_at_ms DESC, id DESC
            LIMIT 1
            """,
            (sid,),
        ).fetchone()
        if prot is not None:
            side, entry, sl, reason, updated_ms = prot
            exit_cause = _classify_from_protection(str(side or ""), entry, sl, str(reason or ""))
            payload = {
                "exit_cause": exit_cause,
                "exit_kind": exit_cause,
                "trigger_reason": str(reason or ""),
                "backfill_source": "risk_record+trade_fill" if fills else "risk_record",
                "local_order_id": fills.get("local_order_id"),
                "exit_price": fills.get("exit_price"),
                "exit_qty": fills.get("exit_qty"),
                "fee": fills.get("fee"),
                "fee_currency": fills.get("fee_currency"),
                "realized_pnl": fills.get("realized_pnl"),
                "realized_pnl_net": fills.get("realized_pnl_net"),
                "total_fee": fills.get("total_fee"),
                "net_pnl": fills.get("net_pnl"),
                "closed_at_ms": fills.get("closed_at_ms") or updated_ms,
            }
            planned_inserts.append(
                {
                    "strategy_id": sid,
                    "symbol": sym,
                    "exit_cause": exit_cause,
                    "message": str(reason or exit_cause),
                    "payload": payload,
                    "created_at_ms": int(fills.get("closed_at_ms") or updated_ms or now_ms),
                }
            )

    if apply:
        for upd in planned_updates:
            cur.execute(
                "UPDATE strategy_execution SET payload_json = ? WHERE id = ?",
                (json.dumps(upd["payload"], ensure_ascii=False), upd["id"]),
            )
        for ins in planned_inserts:
            cur.execute(
                """
                INSERT INTO strategy_execution
                    (execution_id, strategy_id, event_type, status, message, payload_json, created_at_ms)
                VALUES (?, ?, 'position_closed', 'filled', ?, ?, ?)
                """,
                (
                    f"exec_{uuid.uuid4().hex}",
                    ins["strategy_id"],
                    ins["message"],
                    json.dumps(ins["payload"], ensure_ascii=False),
                    ins["created_at_ms"],
                ),
            )
        conn.commit()

    cause_dist: dict[str, int] = {}
    for x in (*planned_updates, *planned_inserts):
        c = str(x["exit_cause"])
        cause_dist[c] = cause_dist.get(c, 0) + 1
    conn.close()
    return {
        "apply": apply,
        "has_trade_fill_strategy_id_col": has_strat_col,
        "fills_to_bind": fills_to_bind,
        "fills_updated": fills_updated,
        "stopped_total": len(stopped),
        "planned_updates": len(planned_updates),
        "planned_inserts": len(planned_inserts),
        "cause_distribution": cause_dist,
    }


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="回填历史 exit_cause 与 trade_fill.strategy_id")
    parser.add_argument("--db", default="data/astra_trade.db", help="SQLite 数据库路径")
    parser.add_argument("--apply", action="store_true", help="真正写入数据库（默认仅预览）")
    args = parser.parse_args()
    result = run_backfill(Path(args.db), apply=bool(args.apply))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
