"""风控配置、币种覆盖、杠杆同步与交易所连通性检测。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

import structlog

from astra_trade.common.domain.risk import RiskConfig, RiskConfigError

logger = structlog.get_logger(__name__)


def _payload_items(body: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """从请求体提取杠杆条目，非对象元素直接丢弃。"""
    raw = body.get("items")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, Mapping)]


def _leverage_sides(position_mode: str) -> tuple[str, ...]:
    """杠杆下发的持仓方向：双向持仓需分别设置多空两侧。"""
    return ("long", "short") if position_mode == "dual_side" else ("both",)


async def _sync_strategy_budgets(selected: Any) -> None:
    """按交易对把策略预算同步为风控单策略最大名义仓位。"""
    try:
        strategies = await selected.strategy_repository.list_strategies()
        budgets: dict[str, Any] = {}
        for item in strategies:
            config = await selected.risk.config_for(item.symbol)
            budgets[item.symbol] = config.max_position_amount
        if budgets:
            await selected.strategy_repository.sync_budget(budgets)
    except Exception as exc:
        logger.warning("worker.strategy_budget_sync_failed", error=str(exc))


async def _sync_leverage_ceiling(selected: Any) -> None:
    """把风控最大杠杆同步为杠杆表最大值，避免本地校验与账户配置不一致。"""
    derived = await selected.leverage_repository.max_rate()
    if derived <= 0:
        return
    current = await selected.risk.config()
    if current.max_leverage == derived:
        return
    try:
        merged = dict(current.to_dict())
        merged["max_leverage"] = derived
        await selected.risk.update_config(RiskConfig.from_mapping(merged), updated_by="leverage")
    except (RiskConfigError, ValueError) as exc:
        logger.warning("worker.leverage_ceiling_sync_failed", error=str(exc))


async def get_risk_config(runtime: Any, account: str | None = None) -> dict[str, Any]:
    """当前风控配置；附带按币种覆盖与参数生效标注以便界面与 Agent 审计。"""
    selected = runtime.account(account)
    payload = cast(dict[str, Any], (await selected.risk.config()).to_dict())
    payload["symbol_overrides"] = await selected.risk.symbol_overrides()
    reverse_enabled = bool(payload.get("reverse_probe_enabled"))
    payload["effective_flags"] = {
        "reverse_min_confidence": {
            "effective": reverse_enabled,
            "disabled_by": None if reverse_enabled else "reverse_probe_enabled",
        },
        "reverse_cooldown_seconds": {
            "effective": reverse_enabled,
            "disabled_by": None if reverse_enabled else "reverse_probe_enabled",
        },
    }
    return payload


async def save_risk_override(
    runtime: Any,
    account: str | None,
    symbol: str,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """保存币种覆盖；字段为空即继承账户默认，全部为空则删除覆盖。"""
    selected = runtime.account(account)
    result = await selected.risk_repository.save_override(symbol, dict(body))
    await _sync_strategy_budgets(selected)
    return dict(result)


async def delete_risk_override(
    runtime: Any,
    account: str | None,
    symbol: str,
) -> dict[str, Any]:
    """删除币种覆盖，回到账户默认。"""
    selected = runtime.account(account)
    deleted = await selected.risk_repository.delete_override(symbol)
    await _sync_strategy_budgets(selected)
    return {"symbol": symbol.strip().upper(), "deleted": deleted}


async def list_leverage(
    runtime: Any,
    account: str | None = None,
    *,
    refresh: bool = False,
) -> dict[str, Any]:
    """账户-合约杠杆配置；``refresh`` 为真时回读交易所实际值。"""
    selected = runtime.account(account)
    rows = await selected.leverage_repository.ensure(
        list(selected.config.exchange.symbols),
        margin_mode=selected.config.margin_mode,
        position_side="both",
    )
    getter = getattr(selected.adapter, "get_leverage", None)
    actuals: dict[str, int] = {}
    read_error = ""
    if refresh:
        # 优先一次拿全：逐合约 GET 会把等待时间放大到 N 倍。
        batch = getattr(selected.adapter, "get_leverages", None)
        if batch is not None:
            try:
                actuals = await batch(margin_mode=selected.config.margin_mode)
            except Exception as exc:
                read_error = str(exc)
        elif getter is not None:
            for row in rows:
                try:
                    actual = await getter(
                        symbol=row["symbol"],
                        margin_mode=row["margin_mode"],
                        position_side=row["position_side"],
                    )
                except Exception as exc:
                    read_error = str(exc)
                    continue
                if actual is not None:
                    actuals[row["symbol"]] = actual
    items: list[dict[str, Any]] = [
        {
            **row,
            "actual_lever_rate": actuals.get(row["symbol"]),
            "actual_error": read_error if refresh and not actuals else "",
        }
        for row in rows
    ]
    return {
        "account_id": selected.config.account_id,
        "exchange_id": selected.config.exchange_id,
        "margin_mode": selected.config.margin_mode,
        "position_mode": selected.config.position_mode,
        "trading_enabled": selected.config.trading_enabled,
        "items": items,
    }


async def save_leverage(
    runtime: Any,
    account: str | None,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """保存期望杠杆；只落库，不下发交易所。"""
    selected = runtime.account(account)
    items = _payload_items(body)
    rows = await selected.leverage_repository.save(items)
    await _sync_leverage_ceiling(selected)
    return {"items": rows}


async def sync_leverage(
    runtime: Any,
    account: str | None,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """保存并下发杠杆到交易所。"""
    selected = runtime.account(account)
    raw_items = body.get("items")
    items = _payload_items(body) if raw_items is not None else None
    if items is not None:
        await selected.leverage_repository.save(items)
    force = bool(body.get("force"))
    raw_symbols = body.get("symbols")
    wanted = (
        {str(item).strip().upper() for item in raw_symbols if str(item).strip()}
        if isinstance(raw_symbols, list) and raw_symbols
        else None
    )
    rows = await selected.leverage_repository.list()
    positions = await selected.trading.positions()
    open_orders = await selected.trading_repository.list_open_orders()
    sides = _leverage_sides(selected.config.position_mode)
    getter = getattr(selected.adapter, "get_leverage", None)
    results: list[dict[str, Any]] = []
    for row in rows:
        symbol = row["symbol"]
        if wanted is not None and symbol not in wanted:
            continue
        if not selected.config.trading_enabled and not selected.config.demo:
            message = "账户未开启允许交易，无法设置交易所杠杆"
            await selected.leverage_repository.mark_sync(symbol, status="failed", message=message)
            results.append({"symbol": symbol, "status": "failed", "message": message})
            continue
        holding = any(item.symbol == symbol and item.volume > 0 for item in positions)
        pending = any(item.symbol == symbol for item in open_orders)
        if (holding or pending) and not force:
            message = "存在持仓或挂单，需确认风险后手动下发"
            await selected.leverage_repository.mark_sync(symbol, status="skipped", message=message)
            results.append({"symbol": symbol, "status": "skipped", "message": message})
            continue
        try:
            for side in sides:
                await selected.trading.ensure_leverage(
                    symbol=symbol,
                    leverage=row["lever_rate"],
                    margin_mode=row["margin_mode"],
                    position_side=side,
                )
        except Exception as exc:
            await selected.leverage_repository.mark_sync(symbol, status="failed", message=str(exc))
            results.append({"symbol": symbol, "status": "failed", "message": str(exc)})
            continue
        actual = row["lever_rate"]
        if getter is not None:
            try:
                actual = (
                    await getter(
                        symbol=symbol,
                        margin_mode=row["margin_mode"],
                        position_side=sides[0],
                    )
                    or actual
                )
            except Exception as exc:
                logger.warning("worker.leverage_readback_failed", symbol=symbol, error=str(exc))
        await selected.leverage_repository.mark_sync(symbol, status="synced", actual=actual)
        results.append(
            {
                "symbol": symbol,
                "status": "synced",
                "lever_rate": row["lever_rate"],
                "actual_lever_rate": actual,
                "message": "",
            }
        )
    await _sync_leverage_ceiling(selected)
    return {"items": results, "rows": await selected.leverage_repository.list()}


async def test_exchange(runtime: Any, account: str | None = None) -> dict[str, Any]:
    """测试 HTX 私有连接与权限。"""
    try:
        snapshot = await runtime.account(account).adapter.get_balance()
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": True,
        "currency": snapshot.currency,
        "equity": str(snapshot.equity),
        "available": str(snapshot.available),
    }


async def update_risk_config(
    runtime: Any,
    account: str | None,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """更新风控配置；未提供的字段保留当前值。"""
    selected = runtime.account(account)
    current = await selected.risk.config()
    merged = current.to_dict()
    merged.update({key: value for key, value in body.items() if key != "max_leverage"})
    derived = await selected.leverage_repository.max_rate()
    if derived > 0:
        merged["max_leverage"] = derived
    config = RiskConfig.from_mapping(merged)
    saved = await selected.risk.update_config(config, updated_by="ui")
    await _sync_strategy_budgets(selected)
    return dict(saved.to_dict())


async def set_kill_switch(
    runtime: Any,
    account: str | None,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """全局停止/恢复新开仓。"""
    enabled = bool(body.get("enabled"))
    config = await runtime.account(account).risk.set_global_stop(
        enabled, reason=str(body.get("reason") or "ui")
    )
    return dict(config.to_dict())


async def list_risk_records(
    runtime: Any,
    account: str | None = None,
    *,
    strategy_id: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """风控记录。"""
    return cast(
        list[dict[str, Any]],
        await runtime.account(account).risk_repository.list_records(
            strategy_id=strategy_id, limit=limit
        ),
    )


__all__ = [
    "delete_risk_override",
    "get_risk_config",
    "list_leverage",
    "list_risk_records",
    "save_leverage",
    "save_risk_override",
    "set_kill_switch",
    "sync_leverage",
    "test_exchange",
    "update_risk_config",
]
