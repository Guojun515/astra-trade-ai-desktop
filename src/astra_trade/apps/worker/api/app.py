"""Trading Worker 内部 HTTP API。

Supervisor 与 UI 不直接访问 SQLite/HTX；Agent 也只能通过这里提交工具调用。
所有接口使用 ``X-Astra-Token`` 内部令牌。
"""

from __future__ import annotations

import asyncio
import gc
import os
import secrets
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from decimal import Decimal
from typing import Any, cast

import structlog
from fastapi import (
    Body,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
)

from astra_trade import __version__
from astra_trade.apps.worker.accounts import AccountRuntime
from astra_trade.apps.worker.runtime import TradingWorkerRuntime, runtime_summary
from astra_trade.libs.common.ipc.health import TOKEN_HEADER
from astra_trade.libs.common.money import clean_decimal
from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.common.tools import ToolRegistry
from astra_trade.libs.domain.risk import RiskConfig, RiskConfigError
from astra_trade.libs.domain.strategy import StrategyEventType, StrategyMode, StrategyStatus
from astra_trade.libs.domain.trading import FillSnapshot
from astra_trade.libs.market.cache import TTLCache
from astra_trade.libs.market.stream import MarketInterestRouter, MarketStreamHub

logger = structlog.get_logger(__name__)

# 行情缓存有效期（秒）：UI 定时刷新频率远高于数据变化速度，
# 缓存可避免同一份行情被反复打到交易所。
_TICKER_TTL_SECONDS = 3.0
_KLINE_TTL_SECONDS = {"15m": 5.0, "1h": 10.0, "4h": 20.0, "1d": 30.0}
_DEFAULT_KLINE_TTL_SECONDS = 10.0
_TICKERS_CACHE_KEY = "tickers:all"


def _require_token(expected: str) -> Any:
    """创建内部令牌校验依赖。"""

    async def dependency(
        x_astra_token: str | None = Header(default=None, alias=TOKEN_HEADER),
    ) -> None:
        if not x_astra_token or not secrets.compare_digest(x_astra_token, expected):
            raise HTTPException(status_code=401, detail="无效的内部访问令牌")

    return dependency


def _win_rate(wins: int, losses: int) -> float:
    """胜率：只统计有已实现盈亏的成交。"""
    decided = wins + losses
    return round(wins / decided, 4) if decided else 0.0


def _payload_items(body: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """从请求体提取杠杆条目，非对象元素直接丢弃。"""
    raw = body.get("items")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, Mapping)]


def _pnl_analysis(
    fills: Sequence[FillSnapshot],
    days: int,
) -> dict[str, Any]:
    """汇总已实现盈亏、手续费与胜率。

    盈亏分析只统计成交，不依赖当前持仓：持仓浮动盈亏属于「当前持仓」页签，
    账户权益变化属于仪表盘，避免无持仓时整页变成 0。

    Args:
        fills: 统计区间内的成交。
        days: 统计区间天数。

    Returns:
        可直接 JSON 序列化的盈亏分析结果。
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


def create_worker_app(
    runtime: TradingWorkerRuntime,
    token: str,
    *,
    start_runtime: bool = True,
) -> FastAPI:
    """创建 Worker API 应用。

    Args:
        runtime: 交易运行时。
        token: 内部令牌。
        start_runtime: 是否在 lifespan 中启动周期任务；测试可关闭。
    """
    require_token = _require_token(token)
    market_cache = TTLCache()

    async def load_all_tickers(market_source: Any) -> dict[str, dict[str, Any]]:
        """加载指定账户的行情快照；行情实现不支持批量时返回空。"""
        batch = getattr(market_source, "tickers", None)
        if batch is None:
            return {}
        items = await batch()
        return {str(code): dict(value) for code, value in items.items()}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if start_runtime:
            await runtime.start()
        try:
            yield
        finally:
            if start_runtime:
                await runtime.stop()

    app = FastAPI(
        title="AstraTrade Trading Worker",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    @app.get("/health")
    async def health(
        x_astra_token: str | None = Header(default=None, alias=TOKEN_HEADER),
    ) -> dict[str, Any]:
        """健康检查；令牌错误时拒绝。"""
        if not x_astra_token or not secrets.compare_digest(x_astra_token, token):
            raise HTTPException(status_code=401, detail="无效的内部访问令牌")
        return {
            "status": "ok",
            "role": "worker",
            "version": __version__,
            "pid": os.getpid(),
            "time_ms": utc_now_ms(),
            **runtime_summary(runtime),
        }

    @app.get("/api/status", dependencies=[Depends(require_token)])
    async def status() -> dict[str, Any]:
        """运行状态摘要。"""
        return runtime_summary(runtime)

    @app.get("/api/accounts", dependencies=[Depends(require_token)])
    async def accounts() -> list[dict[str, Any]]:
        """列出已加载的交易所账户。"""
        return [item.summary() for item in runtime.accounts.values()]

    @app.post("/api/reload", dependencies=[Depends(require_token)])
    async def reload_config() -> dict[str, Any]:
        """重新加载交易所账户配置。"""
        await runtime.reload()
        return runtime_summary(runtime)

    def account_runtime(account: str | None) -> AccountRuntime:
        """按 account 参数选择运行时；为空时使用主账户。"""
        try:
            return runtime.account(account)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    def tools_for(account: str | None) -> ToolRegistry:
        """按账户选择工具注册表；未指定账户时使用主账户。"""
        if not account:
            return runtime.tools
        resolver = getattr(runtime, "tools_for", None)
        if resolver is None:
            return runtime.tools
        try:
            return cast("ToolRegistry", resolver(account))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/account", dependencies=[Depends(require_token)])
    async def account(account: str | None = None) -> dict[str, Any]:
        """最新账户快照。"""
        selected = account_runtime(account)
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

    @app.get("/api/account/pnl", dependencies=[Depends(require_token)])
    async def account_pnl(
        start_ms: int = Query(..., ge=0),
        account: str | None = None,
    ) -> dict[str, Any]:
        """区间盈亏与累计盈亏都按成交汇总计算。

        Note:
            两者都不能用权益差值：权益里含本金，充入或划出资金会被算成盈亏。
            成交口径的已实现盈亏与资金划转无关，因此区间盈亏取 ``start_ms``
            之后的成交汇总，累计盈亏取全历史成交汇总，两者都扣除手续费。
            权益快照只用于展示最新权益，不再参与盈亏计算。
        """
        selected = account_runtime(account)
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
        if fill_count_all > 0:
            total_pnl = str(clean_decimal(realized_all - fees_all))
        return {
            "range_pnl": range_pnl,
            "total_pnl": total_pnl,
            "latest_equity": str(latest_equity) if latest_equity is not None else None,
            "updated_at_ms": latest.updated_at_ms if latest is not None else None,
        }

    @app.get("/api/analysis/pnl", dependencies=[Depends(require_token)])
    async def pnl_analysis(
        days: int = Query(default=30, ge=1, le=365),
        account: str | None = None,
    ) -> dict[str, Any]:
        """盈亏分析：区间成交汇总（与当前持仓无关）。"""
        selected = account_runtime(account)
        since_ms = utc_now_ms() - days * 86_400_000
        fills = await selected.trading_repository.list_fills_since(since_ms)
        return _pnl_analysis(fills, days)

    @app.get("/api/positions", dependencies=[Depends(require_token)])
    async def positions(account: str | None = None) -> list[dict[str, Any]]:
        """当前持仓；字段口径与交易所持仓一致。"""
        items = await account_runtime(account).trading.positions()
        return [
            {
                "exchange_id": item.exchange_id,
                "account_id": item.account_id,
                "symbol": item.symbol,
                "position_side": item.position_side.value,
                "margin_mode": item.margin_mode,
                "volume": str(item.volume),
                "available": str(item.available),
                "notional": str(item.notional),
                "initial_margin": str(item.initial_margin),
                "entry_price": str(item.entry_price),
                "mark_price": str(item.mark_price),
                "unrealized_pnl": str(item.unrealized_pnl),
                "profit_rate": (str(item.profit_rate) if item.profit_rate is not None else None),
                "margin_rate": (str(item.margin_rate) if item.margin_rate is not None else None),
                "leverage": item.leverage,
                "liquidation_price": (
                    str(item.liquidation_price) if item.liquidation_price is not None else None
                ),
            }
            for item in items
        ]

    @app.get("/api/orders", dependencies=[Depends(require_token)])
    async def orders(
        limit: int = Query(default=100, ge=1, le=1000),
        account: str | None = None,
    ) -> list[dict[str, Any]]:
        """最近订单。"""
        runtime = account_runtime(account)
        items = await runtime.trading_repository.list_orders(limit=limit)
        # 成交手续费按订单汇总（逐笔成交表求和），无成交记录时为 0。
        fees = await runtime.trading_repository.fee_totals_by_order(
            [item.local_order_id for item in items]
        )
        return [
            {
                "local_order_id": item.local_order_id,
                "exchange_id": item.exchange_id,
                "account_id": item.account_id,
                "exchange_order_id": item.exchange_order_id,
                "symbol": item.symbol,
                "side": item.side.value,
                "position_side": item.position_side.value,
                "order_type": item.order_type.value,
                "status": item.status.value,
                "price": str(item.price) if item.price is not None else None,
                "volume": str(item.volume),
                "filled_volume": str(item.filled_volume),
                "avg_price": str(item.avg_price),
                "fee": str(fees.get(item.local_order_id, Decimal("0"))),
                "reduce_only": item.reduce_only,
                "strategy_id": item.strategy_id,
                "created_at_ms": item.created_at_ms,
                "updated_at_ms": item.updated_at_ms,
            }
            for item in items
        ]

    @app.post("/api/agent/events", dependencies=[Depends(require_token)])
    async def agent_events(body: dict[str, Any] = Body(...)) -> dict[str, bool]:
        """接收 Agent 模型调用与运行结果，转发现有实时流。"""
        data = body.get("data")
        if not isinstance(data, dict):
            raise HTTPException(status_code=422, detail="data 必须是对象")
        hub = _market_hub()
        if hub is None:
            raise HTTPException(status_code=503, detail="行情总线未初始化")
        symbols = data.get("symbols")
        if not isinstance(symbols, list):
            result = data.get("result")
            symbols = [result.get("symbol")] if isinstance(result, dict) else []
        ensure = getattr(runtime, "ensure_background_market", None)
        if ensure is not None:
            await ensure([str(item) for item in symbols if str(item)])
        hub.publish_agent_event(data)
        return {"ok": True}

    @app.get("/api/events", dependencies=[Depends(require_token)])
    async def events(
        limit: int = Query(default=100, ge=1, le=1000),
        account: str | None = None,
    ) -> list[dict[str, Any]]:
        """合并策略执行、关键交易与风控事件，按时间倒序返回。"""
        selected = account_runtime(account)
        trade_events, strategy_events, risk_records, strategies = await asyncio.gather(
            selected.trading_repository.list_events(limit=limit, exclude_routine=True),
            selected.strategy_repository.list_recent_executions(limit=limit),
            selected.risk_repository.list_records(limit=limit),
            selected.strategies.list_strategies(),
        )
        strategy_names = {item.strategy_id: item.name for item in strategies}
        risk_events = [
            {
                "event_id": record["record_id"],
                "category": "risk",
                "strategy_id": record["strategy_id"],
                "strategy_name": strategy_names.get(record["strategy_id"], ""),
                "symbol": record["symbol"],
                "event_type": record["record_type"],
                "status": record["status"],
                "message": record["reason"],
                "payload": {
                    **record["payload"],
                    "position_side": record["position_side"],
                    "stop_loss_price": record["stop_loss_price"],
                    "take_profit_price": record["take_profit_price"],
                },
                "created_at_ms": record["created_at_ms"],
            }
            for record in risk_records
            if not (
                record["record_type"] == "check"
                and record["status"] in {"approved", "strategy_start"}
            )
        ]
        # 合约规格每轮都会校准，重复的 adjusted 记录不属于需要关注的业务事件。
        items = [
            *trade_events,
            *risk_events,
            *(item for item in strategy_events if item.get("event_type") != "adjusted"),
        ]
        items.sort(key=lambda item: item.get("created_at_ms", 0), reverse=True)
        return items[:limit]

    @app.post("/api/orders/{local_order_id}/cancel", dependencies=[Depends(require_token)])
    async def cancel_order(
        local_order_id: str,
        account: str | None = None,
    ) -> dict[str, Any]:
        """撤销订单。"""
        try:
            order = await account_runtime(account).trading.cancel(local_order_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"local_order_id": order.local_order_id, "status": order.status.value}

    @app.post("/api/positions/close", dependencies=[Depends(require_token)])
    async def close_position(
        body: dict[str, Any] = Body(...),
        account: str | None = None,
    ) -> dict[str, Any]:
        """手动平仓（只允许减仓）。"""
        from astra_trade.libs.domain.trading import PositionSide

        try:
            side = PositionSide(str(body.get("position_side") or ""))
            volume = body.get("volume")
            if volume is None:
                raise ValueError("缺少平仓数量")
            order = await account_runtime(account).trading.close_position(
                symbol=str(body.get("symbol") or ""),
                position_side=side,
                volume=str(volume),
                strategy_id=body.get("strategy_id"),
                reason="manual_ui",
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"local_order_id": order.local_order_id, "status": order.status.value}

    async def strategy_payload(
        selected: AccountRuntime,
        item: Any,
        *,
        snapshot: dict[str, Any] | None = None,
        position_limit: Decimal | None = None,
    ) -> dict[str, Any]:
        """策略 API 数据附带最近一条 AI 决策与名义占用。"""
        if snapshot is None:
            snapshot = await _exposure_snapshot(selected)
        if position_limit is None:
            # 单策略名义上限按币种取：账户默认叠加币种覆盖。
            position_limit = (await selected.risk.config_for(item.symbol)).max_position_amount
        occupied, occupied_source = _occupied_notional(item, snapshot)
        payload = _strategy_dict(item)
        payload["ai_decision"] = await selected.agent_repository.latest_decision(
            strategy_id=item.strategy_id, symbol=item.symbol
        )
        is_running_grid = item.mode is StrategyMode.GRID and item.status is StrategyStatus.RUNNING
        engine_loaded = (
            item.strategy_id in selected.strategies.grid.plans if is_running_grid else None
        )
        monitoring = selected.strategies.grid.monitoring(item.strategy_id)
        payload.update(
            {
                "engine_loaded": engine_loaded,
                "open_order_count": len(selected.strategies.grid.orders(item.strategy_id)),
                "health": (
                    "error"
                    if item.status is StrategyStatus.ERROR
                    else "unavailable"
                    if engine_loaded is False
                    else "healthy"
                ),
                "generation": monitoring["generation"],
                "last_fill_at": monitoring["last_fill_at"],
                "agent_monitored": item.agent_monitored,
                "occupied_notional": str(occupied),
                "occupied_source": occupied_source,
                "risk_position_limit": str(position_limit),
            }
        )
        return payload

    @app.get("/api/strategies", dependencies=[Depends(require_token)])
    async def strategies(account: str | None = None) -> list[dict[str, Any]]:
        """策略列表。"""
        selected = account_runtime(account)
        items = await selected.strategies.list_strategies()
        if not items:
            return []
        # 持仓/挂单只读一次；名义上限按币种取（账户默认 + 币种覆盖）。
        snapshot = await _exposure_snapshot(selected)
        symbols = {item.symbol for item in items}
        limits = {
            symbol: (await selected.risk.config_for(symbol)).max_position_amount
            for symbol in symbols
        }
        return [
            await strategy_payload(
                selected,
                item,
                snapshot=snapshot,
                position_limit=limits.get(item.symbol),
            )
            for item in items
        ]

    @app.get("/api/strategies/{strategy_id}", dependencies=[Depends(require_token)])
    async def strategy_detail(
        strategy_id: str,
        account: str | None = None,
    ) -> dict[str, Any]:
        """策略详情。"""
        selected = account_runtime(account)
        try:
            item = await selected.strategies.get(strategy_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        payload = await strategy_payload(selected, item)
        # 详情页只看归属本策略的决策；列表页只带最近一条，避免逐策略查询。
        payload["ai_decisions"] = await selected.agent_repository.list_strategy_decisions(
            strategy_id=strategy_id
        )
        payload["executions"] = await selected.strategy_repository.list_executions(strategy_id)
        if payload["last_fill_at"] is None:
            payload["last_fill_at"] = next(
                (
                    event["created_at_ms"]
                    for event in payload["executions"]
                    if event.get("event_type") == StrategyEventType.FILLED.value
                ),
                None,
            )
        return payload

    @app.post("/api/strategies", dependencies=[Depends(require_token)])
    async def create_strategy(
        body: dict[str, Any] = Body(...),
        account: str | None = None,
    ) -> dict[str, Any]:
        """创建策略（Agent/UI 共用）；策略归属于 account 指定的账户。"""
        try:
            result = await tools_for(account).call("create_strategy", body)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result

    @app.put("/api/strategies/{strategy_id}", dependencies=[Depends(require_token)])
    async def edit_strategy(
        strategy_id: str,
        body: dict[str, Any] = Body(...),
        account: str | None = None,
    ) -> dict[str, Any]:
        """编辑未启动或已停止且无持仓、无委托的策略。"""
        payload = {**body, "strategy_id": strategy_id}
        try:
            return await tools_for(account).call("edit_strategy", payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post(
        "/api/strategies/{strategy_id}/migrate",
        dependencies=[Depends(require_token)],
    )
    async def migrate_strategy(
        strategy_id: str,
        body: dict[str, Any] = Body(...),
        account: str | None = None,
    ) -> dict[str, Any]:
        """迁移未成交限价挂单策略：撤销旧挂单并按新信号改价重挂。"""
        payload = {**body, "strategy_id": strategy_id}
        try:
            return await tools_for(account).call("migrate_strategy", payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/strategies/{strategy_id}/{action}", dependencies=[Depends(require_token)])
    async def strategy_action(
        strategy_id: str,
        action: str,
        account: str | None = None,
    ) -> dict[str, Any]:
        """启动、暂停、恢复、停止或平仓策略。"""
        strategies = account_runtime(account).strategies
        try:
            if action == "start":
                result = await strategies.start(strategy_id)
                selected = account_runtime(account)
                if hasattr(result, "strategy"):
                    return await strategy_payload(selected, result.strategy)
                return await strategy_payload(selected, result)
            if action == "pause":
                return await strategy_payload(
                    account_runtime(account), await strategies.pause(strategy_id)
                )
            if action == "resume":
                return await strategy_payload(
                    account_runtime(account), await strategies.resume(strategy_id)
                )
            if action == "stop":
                return await strategy_payload(
                    account_runtime(account), await strategies.stop(strategy_id)
                )
            if action == "close":
                closed = await strategies.close(strategy_id)
                return {"strategy_id": strategy_id, "orders": _order_ids(closed)}
            if action == "early-exit":
                exited = await strategies.early_exit(strategy_id, reason="agent")
                return {"strategy_id": strategy_id, "orders": _order_ids(exited)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        raise HTTPException(status_code=404, detail=f"未知操作: {action}")

    @app.get("/api/risk/config", dependencies=[Depends(require_token)])
    async def risk_config(account: str | None = None) -> dict[str, Any]:
        """当前风控配置；附带按币种覆盖以便界面展示。"""
        selected = account_runtime(account)
        payload = (await selected.risk.config()).to_dict()
        payload["symbol_overrides"] = await selected.risk.symbol_overrides()
        return payload

    @app.put("/api/risk/overrides/{symbol}", dependencies=[Depends(require_token)])
    async def save_risk_override(
        symbol: str,
        body: dict[str, Any] = Body(...),
        account: str | None = None,
    ) -> dict[str, Any]:
        """保存币种覆盖；字段为空即继承账户默认，全部为空则删除覆盖。"""
        selected = account_runtime(account)
        try:
            result = await selected.risk_repository.save_override(symbol, body)
        except (RiskConfigError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await _sync_strategy_budgets(selected)
        return result

    @app.delete("/api/risk/overrides/{symbol}", dependencies=[Depends(require_token)])
    async def delete_risk_override(symbol: str, account: str | None = None) -> dict[str, Any]:
        """删除币种覆盖，回到账户默认。"""
        selected = account_runtime(account)
        deleted = await selected.risk_repository.delete_override(symbol)
        await _sync_strategy_budgets(selected)
        return {"symbol": symbol.strip().upper(), "deleted": deleted}

    @app.get("/api/leverage", dependencies=[Depends(require_token)])
    async def leverage_list(
        account: str | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """账户-合约杠杆配置；``refresh`` 为真时回读交易所实际值。"""
        selected = account_runtime(account)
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

    @app.put("/api/leverage", dependencies=[Depends(require_token)])
    async def save_leverage(
        body: dict[str, Any] = Body(...),
        account: str | None = None,
    ) -> dict[str, Any]:
        """保存期望杠杆；只落库，不下发交易所。"""
        selected = account_runtime(account)
        items = _payload_items(body)
        try:
            rows = await selected.leverage_repository.save(items)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await _sync_leverage_ceiling(selected)
        return {"items": rows}

    @app.post("/api/leverage/sync", dependencies=[Depends(require_token)])
    async def sync_leverage(
        body: dict[str, Any] = Body(...),
        account: str | None = None,
    ) -> dict[str, Any]:
        """保存并下发杠杆到交易所。

        有持仓或挂单的合约默认跳过（改杠杆会改变强平价），``force`` 为真时
        才真正下发；逐合约返回 ``synced`` / ``skipped`` / ``failed``。
        """
        selected = account_runtime(account)
        raw_items = body.get("items")
        items = _payload_items(body) if raw_items is not None else None
        if items is not None:
            try:
                await selected.leverage_repository.save(items)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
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
                await selected.leverage_repository.mark_sync(
                    symbol, status="failed", message=message
                )
                results.append({"symbol": symbol, "status": "failed", "message": message})
                continue
            holding = any(item.symbol == symbol and item.volume > 0 for item in positions)
            pending = any(item.symbol == symbol for item in open_orders)
            if (holding or pending) and not force:
                message = "存在持仓或挂单，需确认风险后手动下发"
                await selected.leverage_repository.mark_sync(
                    symbol, status="skipped", message=message
                )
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
                await selected.leverage_repository.mark_sync(
                    symbol, status="failed", message=str(exc)
                )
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

    @app.post("/api/exchange/test", dependencies=[Depends(require_token)])
    async def exchange_test(account: str | None = None) -> dict[str, Any]:
        """测试 HTX 私有连接与权限。"""
        try:
            snapshot = await account_runtime(account).adapter.get_balance()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return {
            "ok": True,
            "currency": snapshot.currency,
            "equity": str(snapshot.equity),
            "available": str(snapshot.available),
        }

    @app.put("/api/risk/config", dependencies=[Depends(require_token)])
    async def update_risk_config(
        body: dict[str, Any] = Body(...),
        account: str | None = None,
    ) -> dict[str, Any]:
        """更新风控配置；未提供的字段保留当前值。

        杠杆已改为账户-合约配置，``max_leverage`` 不再接受页面写入，
        而是同步为杠杆表中的最大值，保持本地校验与交易所一致。
        """
        try:
            selected = account_runtime(account)
            current = await selected.risk.config()
            merged = current.to_dict()
            merged.update({key: value for key, value in body.items() if key != "max_leverage"})
            derived = await selected.leverage_repository.max_rate()
            if derived > 0:
                merged["max_leverage"] = derived
            config = RiskConfig.from_mapping(merged)
            saved = await selected.risk.update_config(config, updated_by="ui")
            await _sync_strategy_budgets(selected)
        except (RiskConfigError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return saved.to_dict()

    @app.post("/api/risk/kill-switch", dependencies=[Depends(require_token)])
    async def kill_switch(
        body: dict[str, Any] = Body(...),
        account: str | None = None,
    ) -> dict[str, Any]:
        """全局停止/恢复新开仓。"""
        enabled = bool(body.get("enabled"))
        config = await account_runtime(account).risk.set_global_stop(
            enabled, reason=str(body.get("reason") or "ui")
        )
        return config.to_dict()

    @app.get("/api/risk/records", dependencies=[Depends(require_token)])
    async def risk_records(
        strategy_id: str | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
        account: str | None = None,
    ) -> list[dict[str, Any]]:
        """风控记录。"""
        return await account_runtime(account).risk_repository.list_records(
            strategy_id=strategy_id, limit=limit
        )

    @app.get("/api/agent/executions", dependencies=[Depends(require_token)])
    async def agent_executions(
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        """Agent 运行记录（只读）。"""
        return await runtime.agent_repository.list_executions(limit=limit)

    @app.get("/api/agent/decisions", dependencies=[Depends(require_token)])
    async def agent_decisions(
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        """AI 决策记录（只读）。"""
        return await runtime.agent_repository.list_decisions(limit=limit)

    @app.get("/api/agent/tool-calls", dependencies=[Depends(require_token)])
    async def agent_tool_calls(
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        """工具调用记录（只读）。"""
        return await runtime.agent_repository.list_tool_calls(limit=limit)

    day_open_cache: dict[tuple[str, str, int], Decimal] = {}

    def _current_session_mode() -> str:
        from astra_trade.libs.market.kline_session import normalize_kline_session_mode

        return normalize_kline_session_mode(getattr(runtime, "kline_session_mode", "utc_8")).value

    async def _resolve_day_open(
        symbol: str,
        *,
        mode: str,
        account: str | None = None,
    ) -> Decimal | None:
        from astra_trade.libs.market.kline_session import (
            day_bucket_open_ms,
            session_offset_ms,
        )

        if mode == "rolling_24h":
            return None
        offset_ms = session_offset_ms(mode)
        bucket_ms = day_bucket_open_ms(utc_now_ms(), offset_ms)
        cache_key = (symbol.upper(), mode, bucket_ms)
        if cache_key in day_open_cache:
            return day_open_cache[cache_key]
        tools = tools_for(account)
        try:
            res = await tools.call("get_kline", {"symbol": symbol, "timeframe": "1d", "limit": 3})
            items = res.get("items") if isinstance(res, dict) else []
            for bar in reversed(list(items or [])):
                if not isinstance(bar, dict):
                    continue
                if int(bar.get("open_time_ms") or 0) == bucket_ms and bar.get("open") is not None:
                    val = Decimal(str(bar["open"]))
                    day_open_cache[cache_key] = val
                    return val
        except Exception:
            return None
        return None

    async def _apply_session_change(
        symbol: str,
        ticker: dict[str, Any],
        *,
        account: str | None = None,
    ) -> dict[str, Any]:
        from astra_trade.libs.market.kline_session import compute_session_change_pct

        mode = _current_session_mode()
        if mode == "rolling_24h":
            return ticker
        day_open = await _resolve_day_open(symbol, mode=mode, account=account)
        updated = dict(ticker)
        if day_open is not None:
            updated["day_open"] = str(day_open)
            pct = compute_session_change_pct(
                updated.get("last_price"),
                mode=mode,
                ticker_change_24h=updated.get("change_percent_24h"),
                day_open=day_open,
            )
            if pct is not None:
                updated["change_percent_24h"] = pct
        return updated

    @app.post("/api/market/session-mode", dependencies=[Depends(require_token)])
    async def set_market_session_mode(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """更新 Worker 的 K 线与涨跌幅基准模式并清空相关缓存。"""
        from astra_trade.libs.market.kline_session import normalize_kline_session_mode

        mode = normalize_kline_session_mode(body.get("kline_session_mode")).value
        runtime.kline_session_mode = mode  # type: ignore[attr-defined]
        market_cache.clear()
        day_open_cache.clear()
        return {"ok": True, "kline_session_mode": mode}

    @app.get("/api/market/tickers", dependencies=[Depends(require_token)])
    async def market_tickers(
        symbols: str = Query(default=""),
        account: str | None = None,
    ) -> dict[str, Any]:
        """批量行情快照，供 UI 市场列表使用。

        未指定账户时优先读取行情总线（HTX WebSocket 推送）的最新快照；
        指定账户时按该账户行情实现拉取，缓存键按账户隔离。

        Args:
            symbols: 逗号分隔的合约代码。
            account: 账户运行时键；为空时使用主账户。

        Returns:
            ``{"tickers": {合约代码: 行情}}``；未命中的代码不会出现在结果中。
        """
        wanted = [item.strip().upper() for item in symbols.split(",") if item.strip()]
        if not wanted:
            raise HTTPException(status_code=400, detail="symbols 不能为空")
        source = account_runtime(account).market if account else runtime.market
        snapshot: dict[str, dict[str, Any]] = {}
        # 行情总线是全局公共流，不区分账户，仅未指定账户时可用。
        hub = _market_hub() if not account else None
        if hub is not None:
            snapshot = hub.snapshot_tickers(wanted)
        missing = [code for code in wanted if code not in snapshot]
        if missing:
            try:
                loaded = await market_cache.get_or_load(
                    f"{_TICKERS_CACHE_KEY}:{account or 'primary'}",
                    lambda: load_all_tickers(source),
                    _TICKER_TTL_SECONDS,
                )
            except Exception as exc:
                if not snapshot:
                    raise HTTPException(status_code=502, detail=f"行情获取失败: {exc}") from exc
                loaded = {}
            snapshot.update({code: loaded[code] for code in missing if code in loaded})
        mode = _current_session_mode()
        if mode != "rolling_24h" and snapshot:
            enriched = await asyncio.gather(
                *(
                    _apply_session_change(code, data, account=account)
                    for code, data in snapshot.items()
                )
            )
            snapshot = {code: item for code, item in zip(snapshot.keys(), enriched, strict=True)}
        return {"tickers": snapshot}

    @app.get("/api/market/derivatives", dependencies=[Depends(require_token)])
    async def market_derivatives(
        symbol: str = Query(default="BTC-USDT"),
        metric: str | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=2000),
    ) -> dict[str, Any]:
        """查询衍生品情绪汇总与可选指标历史序列。"""
        exchange_id = runtime.primary.config.exchange_id
        summary = await runtime.derivative_repository.summarize_symbol(
            symbol, exchange_id=exchange_id
        )
        if metric:
            series = await runtime.derivative_repository.list_series(
                symbol, metric, exchange_id=exchange_id, limit=limit
            )
            return {"summary": summary, "series": series}
        return {"summary": summary}

    @app.get("/api/market/{symbol}/contract", dependencies=[Depends(require_token)])
    async def market_contract(
        symbol: str,
        account: str | None = None,
    ) -> dict[str, Any]:
        """返回交易所合约规格，供策略创建与编辑自动回填。"""
        try:
            return await account_runtime(account).market.contract_info(symbol)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"合约规则获取失败: {exc}") from exc

    @app.get("/api/market/{symbol}", dependencies=[Depends(require_token)])
    async def market_data(
        symbol: str,
        timeframe: str = Query(default="1h"),
        limit: int = Query(default=200, ge=1, le=1000),
        account: str | None = None,
    ) -> dict[str, Any]:
        """行情与 K 线，供 UI 图表使用；按 account 指定的账户取数。"""
        tools = tools_for(account)
        scope = account or "primary"
        mode = _current_session_mode()
        try:
            # 行情与 K 线互不依赖，并行拉取；两者都走 TTL 缓存，
            # 避免 UI 定时刷新把同一份数据反复打到交易所。
            ticker, klines = await asyncio.gather(
                market_cache.get_or_load(
                    f"ticker:{scope}:{symbol}",
                    lambda: tools.call("get_market_data", {"symbol": symbol}),
                    _TICKER_TTL_SECONDS,
                ),
                market_cache.get_or_load(
                    f"kline:{scope}:{symbol}:{timeframe}:{limit}:{mode}",
                    lambda: tools.call(
                        "get_kline",
                        {"symbol": symbol, "timeframe": timeframe, "limit": limit},
                    ),
                    _KLINE_TTL_SECONDS.get(timeframe, _DEFAULT_KLINE_TTL_SECONDS),
                ),
            )
            ticker = await _apply_session_change(symbol, dict(ticker), account=account)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"行情获取失败: {exc}") from exc
        return {"ticker": ticker, "klines": klines.get("items", [])}

    @app.get("/api/tools", dependencies=[Depends(require_token)])
    async def list_tools(account: str | None = Query(default=None)) -> dict[str, Any]:
        """返回 Worker 提供的工具规格目录（供 Agent 动态发现与 UI 展示）。"""
        tools_reg = tools_for(account)
        return {"service": "worker", "tools": tools_reg.descriptors()}

    @app.post("/api/tools/{tool_name}", dependencies=[Depends(require_token)])
    async def call_tool(
        tool_name: str, body: dict[str, Any] = Body(default_factory=dict)
    ) -> dict[str, Any]:
        """通用工具调用；Agent RemoteToolBackend 使用。"""
        try:
            return await runtime.tools.call(tool_name, body)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/system/cleanup", dependencies=[Depends(require_token)])
    async def system_cleanup(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        """释放 Worker 内的行情残留与过期缓存。

        退订只减引用计数，切过的交易对快照会一直留在状态表里；
        TTL 缓存也只在同键覆写时顺带淘汰。这里按引用清残留，
        默认不动仍在订阅的品种（``deep`` 为真时连订阅品种一起清）。

        Args:
            body: ``{"deep": bool}``。

        Returns:
            各类型被清理的条目数与深清理标志。
        """
        from astra_trade.libs.storage.db import shrink_memory

        deep = bool(body.get("deep", False))
        details: dict[str, Any] = {}
        hub = getattr(runtime, "market_hub", None)
        if hub is not None:
            details["market_snapshots"] = hub.clear_snapshots(deep=deep)
        details["expired_cache"] = market_cache.purge_expired()
        # 落库节流表按 (symbol, timeframe) 累积，切换品种后同样会残留。
        reset = getattr(getattr(runtime, "kline_store", None), "reset_throttle", None)
        if reset is not None:
            reset()
        for _ in range(2):
            gc.collect()
        await shrink_memory()
        return {"deep": deep, **details}

    def _market_hub() -> MarketStreamHub | None:
        """读取行情总线；假运行时可能没有该属性。"""
        return getattr(runtime, "market_hub", None)

    @app.websocket("/ws/market")
    async def market_stream(
        websocket: WebSocket,
        supplied_token: str = Query(default="", alias="token"),
    ) -> None:
        """行情推送流：订阅 ticker/kline/depth/trades，聚合后推给 Supervisor。"""
        if not supplied_token or not secrets.compare_digest(supplied_token, token):
            await websocket.close(code=4401)
            return
        hub = _market_hub()
        await websocket.accept()
        if hub is None:
            await websocket.send_json({"channel": "state", "connected": False})
            await websocket.close()
            return

        queue = hub.subscribe()
        router = MarketInterestRouter(hub)

        async def pump() -> None:
            """把总线事件转发到这条连接。"""
            while True:
                event = await queue.get()
                try:
                    await websocket.send_json(event)
                except Exception:
                    # 连接已断开；由外层 receive 循环感知并清理。
                    return

        pump_task = asyncio.create_task(pump())
        try:
            await websocket.send_json({"channel": "state", "connected": not hub.stale})
            while True:
                try:
                    message = await websocket.receive_json()
                except ValueError:
                    await websocket.send_json({"channel": "error", "message": "消息不是 JSON 对象"})
                    continue
                if not isinstance(message, dict):
                    continue
                failure = await router.apply(message)
                if failure is not None:
                    await websocket.send_json({"channel": "error", "message": failure})
        except WebSocketDisconnect:
            pass
        finally:
            pump_task.cancel()
            with suppress(asyncio.CancelledError):
                await pump_task
            await router.rollback()
            hub.unsubscribe(queue)

    return app


async def _exposure_snapshot(selected: AccountRuntime) -> dict[str, Any]:
    """读取当前持仓、挂单与网格计划，用于计算策略名义占用。"""
    return {
        "positions": await selected.trading.positions(),
        "orders": await selected.trading_repository.list_open_orders(),
        "plans": selected.strategies.grid.plans,
    }


def _occupied_notional(item: Any, snapshot: dict[str, Any]) -> tuple[Decimal, str]:
    """计算策略名义占用（USDT）及来源。

    DIRECT 运行中优先使用持仓与挂单的实际名义额，未运行时使用
    ``amount × leverage`` 的计划额；GRID 优先使用已加载计划的最大敞口。

    Args:
        item: 策略定义。
        snapshot: :func:`_exposure_snapshot` 的结果。

    Returns:
        ``(名义占用, 来源)``；来源为 ``position`` / ``plan`` / ``config`` / ``none``。
    """
    if item.mode is StrategyMode.GRID:
        plan = snapshot["plans"].get(item.strategy_id)
        if plan is not None:
            return abs(plan.max_exposure), "plan"
    if item.status in {StrategyStatus.RUNNING, StrategyStatus.PAUSED, StrategyStatus.STARTING}:
        actual = _symbol_exposure(snapshot, item.symbol)
        if actual > 0:
            return actual, "position"
    if item.mode is StrategyMode.DIRECT and item.direct is not None:
        return abs(item.direct.amount * Decimal(item.direct.leverage)), "config"
    return Decimal("0"), "none"


def _symbol_exposure(snapshot: dict[str, Any], symbol: str) -> Decimal:
    """汇总同一交易对的持仓与挂单名义金额。"""
    total = Decimal("0")
    for position in snapshot["positions"]:
        if position.symbol != symbol:
            continue
        if position.notional > 0:
            total += abs(position.notional)
        elif position.initial_margin > 0 and position.leverage > 0:
            # 没有交易所口径的名义金额时用保证金反推，避免退回价格乘张数
            # ——那条路径漏了合约面值，会把 BTC/ETH 的敞口放大上百倍。
            total += abs(position.initial_margin * Decimal(position.leverage))
        else:
            price = position.mark_price or position.entry_price
            total += abs(price * position.volume)
    for order in snapshot["orders"]:
        if order.symbol != symbol or getattr(order, "reduce_only", False):
            # 减仓单（止盈/止损）不增加敞口，不计入占用。
            continue
        price = order.price or order.avg_price
        remaining = order.remaining_volume
        if price is not None and price > 0 and remaining > 0:
            total += abs(price * remaining)
    return total


def _strategy_dict(item: Any) -> dict[str, Any]:
    """把策略对象转换为 API 字典。"""
    return {
        "strategy_id": item.strategy_id,
        "name": item.name,
        "source": item.source.value,
        "source_execution_id": item.source_execution_id,
        "source_decision_id": item.source_decision_id,
        "agent_monitored": item.agent_monitored,
        "exchange_id": item.exchange_id,
        "account_id": item.account_id,
        "symbol": item.symbol,
        "mode": item.mode.value,
        "status": item.status.value,
        "budget": str(item.budget),
        "stop_loss_enabled": item.stop_loss_enabled,
        "error": item.error,
        "created_at_ms": item.created_at_ms,
        "updated_at_ms": item.updated_at_ms,
        "direct": _direct_dict(item.direct),
        "grid": _grid_dict(item.grid),
    }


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


def _order_ids(result: Any) -> list[str]:
    """把平仓结果转换为订单 ID 列表。"""
    if result is None:
        return []
    if isinstance(result, list):
        return [item.local_order_id for item in result]
    return [result.local_order_id]


def _direct_dict(config: Any) -> dict[str, Any] | None:
    """DIRECT 配置序列化。"""
    if config is None:
        return None
    return {
        "direction": config.direction,
        "amount": str(config.amount),
        "leverage": config.leverage,
        "contract_size": str(config.contract_size),
        "take_profit_mode": config.take_profit_mode.value,
        "take_profit_distance": (
            str(config.take_profit_distance) if config.take_profit_distance is not None else None
        ),
        "price_tick": str(config.price_tick),
        "min_volume": str(config.min_volume),
    }


def _grid_dict(config: Any) -> dict[str, Any] | None:
    """GRID 配置序列化。"""
    if config is None:
        return None
    return {
        "grid_mode": config.grid_mode.value,
        "lower_price": str(config.lower_price),
        "upper_price": str(config.upper_price),
        "grid_count": config.grid_count,
        "quantity_per_grid": str(config.quantity_per_grid),
        "contract_size": str(config.contract_size),
        "price_tick": str(config.price_tick),
        "take_profit_mode": config.take_profit_mode.value,
        "take_profit_distance": (
            str(config.take_profit_distance) if config.take_profit_distance is not None else None
        ),
        "stop_atr_multiplier": str(config.stop_atr_multiplier),
        "max_position_amount": str(config.max_position_amount),
    }


def run_worker_server(runtime: TradingWorkerRuntime, token: str, port: int) -> None:
    """阻塞运行 Worker API 服务。"""
    import uvicorn

    uvicorn.run(
        create_worker_app(runtime, token),
        host="127.0.0.1",
        port=port,
        log_level="warning",
        # 沿用到 configure_logging 的 root handlers：开发环境进控制台，文件日志不丢。
        log_config=None,
        # 窗口版没有 stdout，避免 uvicorn 默认格式器探测控制台。
        use_colors=False,
    )


__all__ = ["create_worker_app", "run_worker_server"]
