"""``TradingAccountService`` 成交归因与策略历史统计混入。"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from astra_trade.backend.modules.trading.engine import StrategyEngine
from astra_trade.backend.modules.trading.repository import StrategyRepository, TradingRepository
from astra_trade.backend.modules.trading.service.trading_account_helpers import _strategy_dict
from astra_trade.common.domain.strategy import StrategyStatus
from astra_trade.common.utils.time import utc_now_ms


class TradingAccountAnalyticsMixin:
    """为 ``TradingAccountService`` 提供只读成交流水、归因与策略历史统计。"""

    if TYPE_CHECKING:
        _strategies: StrategyEngine
        _strategy_repository: StrategyRepository
        _trading_repository: TradingRepository

    async def list_strategy_realized_metrics(
        self, strategy_ids: list[str] | tuple[str, ...]
    ) -> dict[str, dict[str, Any]]:
        """批量返回策略真实成交汇总与初始止损口径，供 ``signal_outcome.realized_r`` 自动回填。"""
        ids = [str(sid).strip() for sid in strategy_ids if str(sid).strip()]
        if not ids:
            return {}
        fills_by_strat = await self._trading_repository.list_fills_by_strategies(ids)
        result: dict[str, dict[str, Any]] = {}
        for sid in ids:
            try:
                strat = await self._strategies.get(sid)
            except Exception:
                continue
            fills = fills_by_strat.get(sid, [])
            if not fills:
                continue
            open_fills = [f for f in fills if f.realized_pnl == 0]
            close_fills = [f for f in fills if f.realized_pnl != 0]
            if not close_fills:
                continue
            open_vol = sum((f.volume for f in open_fills), Decimal("0"))
            avg_entry: Decimal | None = (
                sum((f.price * f.volume for f in open_fills), Decimal("0")) / open_vol
                if open_vol > 0
                else (strat.direct.entry_price if strat.direct is not None else None)
            )
            stop_price = strat.direct.stop_loss_price if strat.direct is not None else None
            contract_size = strat.direct.contract_size if strat.direct is not None else Decimal("1")
            close_vol = sum((f.volume for f in close_fills), Decimal("0"))
            total_fee = sum((f.fee for f in fills), Decimal("0"))
            total_pnl = sum((f.realized_pnl for f in fills), Decimal("0"))
            result[sid] = {
                "status": strat.status.value,
                "entry_price": str(avg_entry) if avg_entry is not None else None,
                "stop_loss_price": str(stop_price) if stop_price is not None else None,
                "contract_size": str(contract_size),
                "close_volume": str(close_vol),
                "total_fee": str(total_fee),
                "total_realized_pnl": str(total_pnl),
                "net_pnl": str(total_pnl - total_fee),
            }
        return result

    async def list_fills_summary(
        self,
        *,
        symbol: str = "",
        since_hours: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        """只读查询历史成交流水与盈亏/手续费/胜率汇总（供对话数据分析工具使用）。"""
        since_ms = max(0, utc_now_ms() - int(since_hours) * 3600 * 1000) if since_hours > 0 else 0
        fills = await self._trading_repository.list_fills_since(since_ms)
        sym = symbol.strip().upper()
        if sym:
            fills = [f for f in fills if f.symbol.upper() == sym]
        total_fee = sum((f.fee for f in fills), Decimal("0"))
        total_pnl = sum((f.realized_pnl for f in fills), Decimal("0"))
        closing = [f for f in fills if f.realized_pnl != 0]
        bound_fills = [f for f in fills if f.strategy_id]
        win_cnt = sum(1 for f in closing if f.realized_pnl > 0)
        loss_cnt = sum(1 for f in closing if f.realized_pnl < 0)
        win_rate = round(win_cnt / len(closing), 4) if closing else None
        cap = max(1, min(500, int(limit or 100)))
        recent = list(reversed(fills))[:cap]
        return {
            "summary": {
                "fill_count": len(fills),
                "strategy_bound_count": len(bound_fills),
                "strategy_bound_rate": (round(len(bound_fills) / len(fills), 4) if fills else None),
                "closing_fill_count": len(closing),
                "win_count": win_cnt,
                "loss_count": loss_cnt,
                "win_rate": win_rate,
                "total_fee": str(total_fee.normalize()),
                "total_realized_pnl": str(total_pnl.normalize()),
                "net_pnl": str((total_pnl - total_fee).normalize()),
            },
            "items": [
                {
                    "exchange_trade_id": f.exchange_trade_id,
                    "exchange_order_id": f.exchange_order_id,
                    "strategy_id": f.strategy_id,
                    "symbol": f.symbol,
                    "side": f.side.value,
                    "position_side": f.position_side.value,
                    "price": str(f.price),
                    "volume": str(f.volume),
                    "fee": str(f.fee),
                    "fee_currency": f.fee_currency or None,
                    "realized_pnl": str(f.realized_pnl),
                    "created_at_ms": f.created_at_ms,
                }
                for f in recent
            ],
        }

    async def get_strategy_history(
        self,
        *,
        strategy_id: str = "",
        limit: int = 50,
    ) -> dict[str, Any]:
        """只读查询单策略或全部策略执行事件时间线与数据质量指标。"""
        sid = strategy_id.strip()
        cap = max(1, min(200, int(limit or 50)))
        if sid:
            strategy = await self._strategies.get(sid)
            executions = await self._strategy_repository.list_executions(sid, limit=cap)
            last_fill_at = next(
                (
                    ev["created_at_ms"]
                    for ev in executions
                    if ev.get("event_type") in {"filled", "position_opened"}
                ),
                None,
            )
            fills_map = await self._trading_repository.list_fills_by_strategies([sid])
            strat_fills = fills_map.get(sid, [])
            return {
                "strategy": _strategy_dict(strategy),
                "last_fill_at": last_fill_at,
                "fills_count": len(strat_fills),
                "realized_pnl": (
                    str(sum((f.realized_pnl for f in strat_fills), Decimal("0")).normalize())
                    if strat_fills
                    else None
                ),
                "total_fee": (
                    str(sum((f.fee for f in strat_fills), Decimal("0")).normalize())
                    if strat_fills
                    else None
                ),
                "executions": executions,
            }
        strategies = await self._strategy_repository.list_strategies(limit=cap)
        orphans = await self._strategy_repository.list_orphan_stopped_strategies()
        stopped = [s for s in strategies if s.status is StrategyStatus.STOPPED]
        fills_by_strat = await self._trading_repository.list_fills_by_strategies(
            [s.strategy_id for s in strategies]
        )
        reason_ok = 0
        unattributable_cnt = 0
        attributable_stopped = 0
        pnl_ok = 0
        items: list[dict[str, Any]] = []
        for s in strategies:
            evs = await self._strategy_repository.list_executions(s.strategy_id, limit=20)
            last_ev = evs[0] if evs else None
            last_fill_at = next(
                (
                    ev["created_at_ms"]
                    for ev in evs
                    if ev.get("event_type") in {"filled", "position_opened"}
                ),
                None,
            )
            strat_fills = fills_by_strat.get(s.strategy_id, [])
            has_closing_fill = any(f.realized_pnl != 0 for f in strat_fills)
            fill_fee = sum((f.fee for f in strat_fills), Decimal("0")) if strat_fills else None
            fill_pnl = (
                sum((f.realized_pnl for f in strat_fills), Decimal("0"))
                if has_closing_fill
                else None
            )
            exit_cause: str | None = None
            exit_kind: str | None = None
            is_unattributable = False
            if s.status is StrategyStatus.STOPPED:
                structured_ev = next(
                    (
                        ev
                        for ev in evs
                        if ev.get("event_type") in {"position_closed", "stopped"}
                        and isinstance(ev.get("payload"), dict)
                        and (ev["payload"].get("exit_cause") or ev["payload"].get("exit_kind"))
                    ),
                    None,
                )
                fallback_ev = next(
                    (ev for ev in evs if ev.get("event_type") in {"position_closed", "stopped"}),
                    None,
                )
                exit_ev = structured_ev or fallback_ev
                ev_pnl = None
                if exit_ev is not None:
                    pl = exit_ev.get("payload") or {}
                    msg = str(exit_ev.get("message") or "").strip()
                    if isinstance(pl, dict):
                        exit_cause = (
                            str(pl.get("exit_cause")).strip() if pl.get("exit_cause") else None
                        )
                        exit_kind = (
                            str(pl.get("exit_kind")).strip() if pl.get("exit_kind") else None
                        )
                        ev_pnl = pl.get("realized_pnl")
                        is_unattributable = bool(pl.get("unattributable"))
                    if is_unattributable:
                        unattributable_cnt += 1
                    else:
                        attributable_stopped += 1
                        if exit_cause or exit_kind or (msg and msg != "agent"):
                            reason_ok += 1
                else:
                    attributable_stopped += 1
                if ev_pnl not in (None, "") or fill_pnl is not None:
                    pnl_ok += 1
            items.append(
                {
                    **_strategy_dict(s),
                    "last_fill_at": last_fill_at,
                    "exit_cause": exit_cause,
                    "exit_kind": exit_kind,
                    "unattributable": is_unattributable,
                    "realized_pnl": str(fill_pnl.normalize()) if fill_pnl is not None else None,
                    "fee": str(fill_fee.normalize()) if fill_fee is not None else None,
                    "net_pnl": (
                        str((fill_pnl - fill_fee).normalize())
                        if fill_pnl is not None and fill_fee is not None
                        else None
                    ),
                    "last_event": last_ev,
                }
            )
        return {
            "quality": {
                "total_strategies": len(strategies),
                "stopped_count": len(stopped),
                "attributable_stopped_count": attributable_stopped,
                "unattributable_count": unattributable_cnt,
                "unattributable_rate": (
                    round(unattributable_cnt / len(stopped), 4) if stopped else None
                ),
                "orphan_status_count": len(orphans),
                "exit_reason_completeness": (
                    round(reason_ok / attributable_stopped, 4) if attributable_stopped else None
                ),
                "pnl_coverage": round(pnl_ok / len(stopped), 4) if stopped else None,
            },
            "items": items,
        }


__all__ = ["TradingAccountAnalyticsMixin"]
