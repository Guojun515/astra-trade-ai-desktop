"""交易账户服务（按职责拆分为 preflight/strategies/analytics/helpers 子模块）。

Agent 只能通过本服务访问行情、账户、策略与交易；所有交易调用最终落到
统一 Trading Engine 与 Risk Manager。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import structlog

from astra_trade.backend.modules.exchange.service import LeverageConfigService
from astra_trade.backend.modules.market.service import DerivativeQueryService
from astra_trade.backend.modules.trading.engine import MarketData, StrategyEngine, TradingEngine
from astra_trade.backend.modules.trading.repository import StrategyRepository, TradingRepository
from astra_trade.backend.modules.trading.service.risk_service import RiskManager
from astra_trade.backend.modules.trading.service.trading_account_analytics import (
    TradingAccountAnalyticsMixin,
)
from astra_trade.backend.modules.trading.service.trading_account_helpers import (
    _strategy_dict,
    _strategy_health,
)
from astra_trade.backend.modules.trading.service.trading_account_preflight import (
    TradingAccountPreflightMixin,
)
from astra_trade.backend.modules.trading.service.trading_account_strategies import (
    TradingAccountStrategiesMixin,
)
from astra_trade.common.domain.kline_session import (
    DEFAULT_KLINE_SESSION_MODE,
    KlineSessionMode,
    normalize_kline_session_mode,
    resample_daily_from_1h,
    session_offset_ms,
)
from astra_trade.common.domain.risk import RiskConfig
from astra_trade.common.domain.strategy import StrategyEventType, StrategyMode, StrategyStatus

logger = structlog.get_logger(__name__)


class TradingAccountService(
    TradingAccountPreflightMixin,
    TradingAccountStrategiesMixin,
    TradingAccountAnalyticsMixin,
):
    """按账户绑定的交易服务（行情/账户/风控/策略/交易）。"""

    def __init__(
        self,
        *,
        market: MarketData,
        trading: TradingEngine,
        strategies: StrategyEngine,
        strategy_repository: StrategyRepository,
        trading_repository: TradingRepository,
        risk: RiskManager,
        leverage: LeverageConfigService | None = None,
        derivative_repository: DerivativeQueryService | None = None,
        exchange_id: int = 0,
        account_id: int = 0,
        account_code: str = "",
        kline_session_provider: Callable[[], str] | None = None,
    ) -> None:
        """绑定 Worker 内部服务。"""
        self._market = market
        self._trading = trading
        self._strategies = strategies
        self._strategy_repository = strategy_repository
        self._trading_repository = trading_repository
        self._risk = risk
        self._leverage = leverage
        self._derivative_repository = derivative_repository
        self._exchange_id = exchange_id
        self._account_id = account_id
        self._account_code = account_code
        self._kline_session_provider = kline_session_provider

    async def get_account_scope(self) -> dict[str, Any]:
        """返回当前工具后端绑定的账户归属信息。"""
        return {
            "exchange_id": self._exchange_id,
            "account_id": self._account_id,
            "account_label": self._account_code or str(self._account_id),
        }

    async def _leverage_rate(self, symbol: str, fallback: int) -> int:
        """读取账户-合约杠杆；未配置时回退调用方给的属性值。"""
        if self._leverage is None:
            return max(1, int(fallback))
        return await self._leverage.rate(symbol, fallback=fallback)

    async def get_market_data(self, symbol: str) -> dict[str, Any]:
        """获取行情。"""
        if hasattr(self._market, "ticker"):
            data = await self._market.ticker(symbol)
            return dict(data)
        return {"symbol": symbol, "last_price": str(await self._market.price(symbol))}

    async def get_derivatives_sentiment(self, symbol: str) -> dict[str, Any]:
        """获取指定交易对的 HTX 衍生品情绪指标、24h 变化与 30 天历史分位。"""
        if self._derivative_repository is None:
            return {
                "symbol": symbol,
                "funding_rate": None,
                "open_interest": None,
                "elite_account_ls": None,
                "elite_position_ls": None,
                "changes_24h": {},
                "percentiles_30d": {},
                "updated_at_ms": 0,
            }
        return await self._derivative_repository.summarize_symbol(
            symbol, exchange_id=self._exchange_id
        )

    async def get_kline(self, symbol: str, timeframe: str, limit: int) -> list[dict[str, Any]]:
        """获取 K 线；当请求日线且为非 UTC+8 模式时，从 1h 零未来函数重采样聚合。"""
        if not hasattr(self._market, "klines"):
            return []
        tf_norm = str(timeframe or "").strip().lower()
        mode = normalize_kline_session_mode(
            self._kline_session_provider()
            if self._kline_session_provider is not None
            else DEFAULT_KLINE_SESSION_MODE
        )
        if tf_norm in {"1d", "1day"} and mode is not KlineSessionMode.UTC_8:
            target = int(limit)
            hourly_limit = min(max(target * 24 + 24, 48), 2000)
            hourly = await self._market.klines(symbol, "1h", hourly_limit)
            resampled = resample_daily_from_1h(
                [dict(item) for item in hourly],
                offset_ms=session_offset_ms(mode),
            )
            if hourly_limit == 2000 and len(resampled) < target:
                native = [dict(item) for item in await self._market.klines(symbol, "1d", target)]
                if native:
                    earliest_resampled = int(resampled[0]["open_time_ms"]) if resampled else None
                    older = (
                        [
                            bar
                            for bar in native
                            if int(bar.get("open_time_ms") or 0) < earliest_resampled
                        ]
                        if earliest_resampled is not None
                        else native
                    )
                    resampled = sorted(
                        [*older, *resampled],
                        key=lambda bar: int(bar.get("open_time_ms") or 0),
                    )
            return resampled[-target:]
        items = await self._market.klines(symbol, timeframe, limit)
        return [dict(item) for item in items]

    async def get_account_info(self) -> dict[str, Any]:
        """获取账户快照。"""
        account = await self._trading.account()
        if account is None:
            return {"available": "0", "equity": "0", "currency": "USDT"}
        return {
            "exchange_id": account.exchange_id,
            "account_id": account.account_id,
            "currency": account.currency,
            "equity": str(account.equity),
            "available": str(account.available),
            "margin": str(account.margin),
            "unrealized_pnl": str(account.unrealized_pnl),
            "updated_at_ms": account.updated_at_ms,
        }

    async def get_position(self, symbol: str | None = None) -> list[dict[str, Any]]:
        """获取持仓（含 ``notional`` 与 ``initial_margin``）。"""
        positions = await self._trading.positions()
        return [
            {
                "symbol": item.symbol,
                "position_side": item.position_side.value,
                "margin_mode": item.margin_mode,
                "volume": str(item.volume),
                "available": str(item.available),
                "entry_price": str(item.entry_price),
                "mark_price": str(item.mark_price),
                "unrealized_pnl": str(item.unrealized_pnl),
                "profit_rate": (str(item.profit_rate) if item.profit_rate is not None else None),
                "margin_rate": (str(item.margin_rate) if item.margin_rate is not None else None),
                "leverage": item.leverage,
                "notional": str(item.notional),
                "initial_margin": str(item.initial_margin),
                "liquidation_price": (
                    str(item.liquidation_price) if item.liquidation_price is not None else None
                ),
            }
            for item in positions
            if symbol is None or item.symbol == symbol
        ]

    async def get_risk_config(self) -> dict[str, Any]:
        """获取策略生成必须遵守的风控上限。"""
        payload = (await self._risk.config()).to_dict()
        payload["symbol_overrides"] = await self._risk.symbol_overrides()
        payload["symbol_leverages"] = await self._symbol_leverages()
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

    async def update_risk_config(
        self,
        body: Mapping[str, Any],
        *,
        updated_by: str = "agent_chat",
    ) -> dict[str, Any]:
        """更新当前账户风控配置（硬锁 ``stop_loss_enabled=True`` 与派生 ``max_leverage``）。"""
        current = await self._risk.config()
        merged = current.to_dict()
        for key, value in body.items():
            if key in {"max_leverage", "stop_loss_enabled", "global_stop"}:
                continue
            merged[key] = value
        merged["stop_loss_enabled"] = True
        if self._leverage is not None:
            derived = await self._leverage.max_rate()
            if derived > 0:
                merged["max_leverage"] = derived
        config = RiskConfig.from_mapping(merged)
        saved = await self._risk.update_config(config, updated_by=updated_by)
        return dict(saved.to_dict())

    async def _symbol_leverages(self) -> dict[str, int]:
        """返回账户-合约的实际期望杠杆。"""
        if self._leverage is None:
            return {}
        try:
            rows = await self._leverage.list()
        except Exception as exc:
            logger.warning("worker.leverage_context_failed", error=str(exc))
            return {}
        result: dict[str, int] = {}
        for row in rows:
            symbol = str(row.get("symbol") or "").strip().upper()
            rate = row.get("lever_rate")
            if symbol and rate:
                result[symbol] = int(rate)
        return result

    async def get_strategies(self) -> list[dict[str, Any]]:
        """获取策略运行状态、最近事件与止损保护，供 Agent 持续监控。"""
        result: list[dict[str, Any]] = []
        for strategy in await self._strategies.list_strategies():
            executions = await self._strategy_repository.list_executions(strategy.strategy_id)
            protection = await self._risk.latest_protection(strategy.strategy_id)
            payload = _strategy_dict(strategy)
            engine_loaded = (
                strategy.strategy_id in self._strategies.grid.plans
                if strategy.mode is StrategyMode.GRID and strategy.status is StrategyStatus.RUNNING
                else None
            )
            grid_monitoring = self._strategies.grid.monitoring(strategy.strategy_id)
            last_fill_at = grid_monitoring["last_fill_at"]
            if last_fill_at is None:
                last_fill_at = next(
                    (
                        item["created_at_ms"]
                        for item in executions
                        if item.get("event_type")
                        in {StrategyEventType.FILLED.value, StrategyEventType.POSITION_OPENED.value}
                    ),
                    None,
                )
            payload.update(
                {
                    "engine_loaded": engine_loaded,
                    "open_order_count": len(self._strategies.grid.orders(strategy.strategy_id)),
                    "health": _strategy_health(strategy, engine_loaded=engine_loaded),
                    "generation": grid_monitoring["generation"],
                    "last_fill_at": last_fill_at,
                    "agent_monitored": strategy.agent_monitored,
                }
            )
            payload.update(
                {
                    "updated_at_ms": strategy.updated_at_ms,
                    "last_event": executions[0] if executions else None,
                    "protection": (
                        {
                            "status": protection.status.value,
                            "stop_loss_price": str(protection.stop_loss_price),
                            "take_profit_price": (
                                str(protection.take_profit_price)
                                if protection.take_profit_price is not None
                                else None
                            ),
                        }
                        if protection is not None
                        else None
                    ),
                }
            )
            result.append(payload)
        return result

    async def get_order(self, order_id: str) -> dict[str, Any] | None:
        """按本地订单 ID 查询。"""
        order = await self._trading_repository.get_order(order_id)
        if order is None:
            return None
        return {
            "local_order_id": order.local_order_id,
            "exchange_order_id": order.exchange_order_id,
            "symbol": order.symbol,
            "side": order.side.value,
            "status": order.status.value,
            "price": str(order.price) if order.price is not None else None,
            "volume": str(order.volume),
            "filled_volume": str(order.filled_volume),
            "avg_price": str(order.avg_price),
            "strategy_id": order.strategy_id,
        }


__all__ = ["TradingAccountService"]
