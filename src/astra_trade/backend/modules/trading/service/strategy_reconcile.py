"""B4 孤儿策略状态对账服务（检测 stopped 但缺少离场事件的策略，不伪造历史数据）。"""

from __future__ import annotations

from typing import Any

from astra_trade.backend.modules.trading.repository import StrategyRepository
from astra_trade.common.domain.strategy import StrategyEventType
from astra_trade.common.utils.time import utc_now_ms


async def reconcile_orphan_stopped_strategies(
    session_factory: Any,
    *,
    account_id: int | None = None,
    apply: bool = False,
) -> list[dict[str, Any]]:
    """扫描并可选补写 ``status=stopped`` 但缺失离场事件的孤儿策略记录。

    严格遵守不伪造历史数据原则：缺失的离场价、盈亏、手续费一律写入 ``None``，
    并显式标注 ``backfill_source="unknown"`` 与 ``unattributable=True``。
    """
    repo = StrategyRepository(session_factory, account_id=account_id)
    orphans = await repo.list_orphan_stopped_strategies()
    results: list[dict[str, Any]] = []
    now_ms = utc_now_ms()
    for item in orphans:
        sid = str(item["strategy_id"])
        payload: dict[str, Any] = {
            "exit_kind": "unknown",
            "exit_cause": "orphan_backfill",
            "reason": None,
            "exit_price": None,
            "exit_qty": None,
            "realized_pnl": None,
            "realized_pnl_net": None,
            "fee": None,
            "fee_currency": None,
            "total_fee": None,
            "net_pnl": None,
            "backfill_source": "unknown",
            "unattributable": True,
            "last_event_before": item["last_event_type"],
            "reconciled_at_ms": now_ms,
        }
        backfilled = False
        if apply:
            orig_ts = item.get("last_event_at_ms") or item.get("updated_at_ms")
            await repo.append_execution(
                sid,
                StrategyEventType.POSITION_CLOSED,
                status="stopped",
                message="孤儿状态对账补写：原离场事件缺失（历史价格/盈亏不可回溯）",
                payload=payload,
                created_at_ms=int(orig_ts) if orig_ts else None,
            )
            backfilled = True
        results.append({**item, "backfilled": backfilled, "payload": payload})
    return results


__all__ = ["reconcile_orphan_stopped_strategies"]
