"""账户状态、快照与盈亏归因查询。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

from astra_trade.backend.modules.trading.service.runtime import runtime_summary
from astra_trade.common.domain.trading import FillSnapshot
from astra_trade.common.utils.money import clean_decimal
from astra_trade.common.utils.time import utc_now_ms


def _win_rate(wins: int, losses: int) -> float:
    """胜率：只统计有已实现盈亏的成交。"""
    decided = wins + losses
    return round(wins / decided, 4) if decided else 0.0


def _pnl_analysis(
    fills: Sequence[FillSnapshot],
    days: int,
) -> dict[str, Any]:
    """汇总已实现盈亏、手续费与胜率。

    盈亏分析只统计成交，不依赖当前持仓：持仓浮动盈亏属于「当前持仓」页签，
    账户权益变化属于仪表盘，避免无持仓时整页变成 0。
    """
    realized = sum((fill.realized_pnl for fill in fills), Decimal("0"))
    fees = sum((fill.fee for fill in fills), Decimal("0"))
    wins = sum(1 for fill in fills if fill.realized_pnl > 0)
    losses = sum(1 for fill in fills if fill.realized_pnl < 0)

    symbols: dict[str, dict[str, Any]] = {}
    daily: dict[str, dict[str, Any]] = {}
    for fill in fills:
        symbol_row = symbols.setdefault(
            fill.symbol,
            {
                "symbol": fill.symbol,
                "realized_pnl": Decimal("0"),
                "fees": Decimal("0"),
                "fill_count": 0,
                "win_count": 0,
                "loss_count": 0,
            },
        )
        day_key = datetime.fromtimestamp(fill.created_at_ms / 1000).strftime("%m-%d")
        day_row = daily.setdefault(
            day_key,
            {
                "date": day_key,
                "realized_pnl": Decimal("0"),
                "fees": Decimal("0"),
                "fill_count": 0,
                "win_count": 0,
                "loss_count": 0,
                "symbols": {},
            },
        )
        day_symbol_row = day_row["symbols"].setdefault(
            fill.symbol,
            {
                "symbol": fill.symbol,
                "realized_pnl": Decimal("0"),
                "fees": Decimal("0"),
                "fill_count": 0,
                "win_count": 0,
                "loss_count": 0,
            },
        )
        for row in (symbol_row, day_row):
            row["realized_pnl"] += fill.realized_pnl
            row["fees"] += fill.fee
            row["fill_count"] += 1
        for row in (day_symbol_row,):
            row["realized_pnl"] += fill.realized_pnl
            row["fees"] += fill.fee
            row["fill_count"] += 1
        if fill.realized_pnl > 0:
            symbol_row["win_count"] += 1
            day_row["win_count"] += 1
            day_symbol_row["win_count"] += 1
        elif fill.realized_pnl < 0:
            symbol_row["loss_count"] += 1
            day_row["loss_count"] += 1
            day_symbol_row["loss_count"] += 1

    def _symbol_rows(bucket: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        """把逐日交易对桶转为按盈亏降序的可序列化列表。"""
        return [
            {
                "symbol": row["symbol"],
                "realized_pnl": str(row["realized_pnl"]),
                "fees": str(row["fees"]),
                "fill_count": row["fill_count"],
                "win_count": row["win_count"],
                "loss_count": row["loss_count"],
            }
            for row in sorted(bucket.values(), key=lambda item: item["realized_pnl"], reverse=True)
        ]

    # 持仓维度：无（盈亏分析只看成交）。
    return {
        "days": days,
        "summary": {
            "realized_pnl": str(realized),
            "fees": str(fees),
            "fill_count": len(fills),
            "win_count": wins,
            "loss_count": losses,
            "win_rate": _win_rate(wins, losses),
        },
        "symbols": [
            {
                "symbol": row["symbol"],
                "realized_pnl": str(row["realized_pnl"]),
                "fees": str(row["fees"]),
                "fill_count": row["fill_count"],
                "win_count": row["win_count"],
                "loss_count": row["loss_count"],
                "win_rate": _win_rate(row["win_count"], row["loss_count"]),
            }
            for row in sorted(symbols.values(), key=lambda item: item["realized_pnl"], reverse=True)
        ],
        "daily": [
            {
                "date": row["date"],
                "realized_pnl": str(row["realized_pnl"]),
                "fees": str(row["fees"]),
                "fill_count": row["fill_count"],
                "win_count": row["win_count"],
                "loss_count": row["loss_count"],
                "win_rate": _win_rate(row["win_count"], row["loss_count"]),
                "symbols": _symbol_rows(row["symbols"]),
            }
            for row in sorted(daily.values(), key=lambda item: item["date"], reverse=True)
        ],
    }


def list_accounts(runtime: Any) -> list[dict[str, Any]]:
    """列出已加载的交易所账户。"""
    return [item.summary() for item in runtime.accounts.values()]


def runtime_state(runtime: Any) -> dict[str, Any]:
    """运行状态摘要。"""
    return runtime_summary(runtime)


async def reload_runtime(runtime: Any) -> dict[str, Any]:
    """重新加载交易所账户配置并返回最新状态摘要。"""
    await runtime.reload()
    return runtime_summary(runtime)


async def get_account_snapshot(runtime: Any, account: str | None = None) -> dict[str, Any]:
    """最新账户快照。"""
    selected = runtime.account(account)
    snapshot = await selected.trading.account()
    if snapshot is None:
        return {}
    return {
        "exchange_id": snapshot.exchange_id,
        "account_id": snapshot.account_id,
        "currency": snapshot.currency,
        "equity": str(snapshot.equity),
        "available": str(snapshot.available),
        "margin": str(snapshot.margin),
        "unrealized_pnl": str(snapshot.unrealized_pnl),
        "updated_at_ms": snapshot.updated_at_ms,
    }


async def get_account_pnl(
    runtime: Any,
    account: str | None,
    start_ms: int,
) -> dict[str, Any]:
    """区间盈亏与累计盈亏都按成交汇总计算。"""
    selected = runtime.account(account)
    repository = selected.trading_repository
    # 最新权益优先取内存快照，保证仪表盘与账户卡片同步刷新。
    latest = await selected.trading.account()
    if latest is None:
        latest = await repository.latest_account()
    # 权益为 0 的快照视为异常读数（旧版逐仓解析会读成 0），不当作有效权益展示。
    latest_equity = latest.equity if latest is not None else None
    if latest_equity is not None and latest_equity <= 0:
        latest_equity = None
    # 区间盈亏：只汇总区间内的成交，与期间的资金划转无关。
    realized, fees, fill_count = await repository.realized_pnl_totals(start_ms)
    range_pnl: str | None = None
    if fill_count > 0:
        range_pnl = str(clean_decimal(realized - fees))
    # 累计盈亏：全历史成交的已实现盈亏扣除手续费。
    realized_all, fees_all, fill_count_all = await repository.realized_pnl_totals()
    total_pnl: str | None = None
    fee_wear_pct: str | None = None
    if fill_count_all > 0:
        total_pnl = str(clean_decimal(realized_all - fees_all))
        if realized_all > 0:
            fee_wear_pct = str((fees_all / realized_all * Decimal("100")).quantize(Decimal("0.1")))
    return {
        "range_pnl": range_pnl,
        "total_pnl": total_pnl,
        "gross_pnl_all": str(clean_decimal(realized_all)) if fill_count_all > 0 else None,
        "total_fees_all": str(clean_decimal(fees_all)) if fill_count_all > 0 else None,
        "fee_wear_pct": fee_wear_pct,
        "latest_equity": str(latest_equity) if latest_equity is not None else None,
        "updated_at_ms": latest.updated_at_ms if latest is not None else None,
    }


async def get_pnl_analysis(runtime: Any, account: str | None, days: int) -> dict[str, Any]:
    """盈亏分析：区间成交汇总（与当前持仓无关）。"""
    selected = runtime.account(account)
    since_ms = utc_now_ms() - days * 86_400_000
    fills = await selected.trading_repository.list_fills_since(since_ms)
    return _pnl_analysis(fills, days)


__all__ = [
    "get_account_pnl",
    "get_account_snapshot",
    "get_pnl_analysis",
    "list_accounts",
    "reload_runtime",
    "runtime_state",
]
