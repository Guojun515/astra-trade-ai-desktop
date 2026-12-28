"""交易账户服务：向 Agent 提供账户绑定的行情、风控、策略与交易能力。

Agent 只能通过本服务访问行情、账户、策略与交易；所有交易调用最终落到
统一 Trading Engine 与 Risk Manager。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from decimal import ROUND_DOWN, Decimal
from typing import Any

import structlog

from astra_trade.backend.modules.exchange.service import LeverageConfigService
from astra_trade.backend.modules.market.service import DerivativeQueryService
from astra_trade.backend.modules.trading.common import _occupied_maps, _strategy_notional
from astra_trade.backend.modules.trading.engine import MarketData, StrategyEngine, TradingEngine
from astra_trade.backend.modules.trading.engine.direct import build_direct_plan
from astra_trade.backend.modules.trading.engine.grid import (
    calculate_grid,
    margin_requirement,
    round_to_tick,
)
from astra_trade.backend.modules.trading.repository import StrategyRepository, TradingRepository
from astra_trade.backend.modules.trading.service.risk_service import RiskManager
from astra_trade.common.domain.atr import MAX_STOP_ATR_MULTIPLE
from astra_trade.common.domain.kline_session import (
    DEFAULT_KLINE_SESSION_MODE,
    KlineSessionMode,
    normalize_kline_session_mode,
    resample_daily_from_1h,
    session_offset_ms,
)
from astra_trade.common.domain.risk import (
    RiskConfig,
    RiskDecision,
    TakeProfitMode,
    amount_text,
    margin_cap,
    margins_by_leverage,
    total_occupied_notional,
)
from astra_trade.common.domain.strategy import (
    DirectConfig,
    GridConfig,
    GridMode,
    StrategyEventType,
    StrategyMode,
    StrategySource,
    StrategyStatus,
    StrategyValidationError,
    decimal_or_none,
)
from astra_trade.common.domain.trading import (
    OrderRequest,
    OrderSide,
    OrderType,
    PositionSide,
    PositionSnapshot,
)
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

# 行情断流导致预检拒绝时，提示模型的重试间隔；与 hub 的 REST 兜底节流同档。
_PREFLIGHT_RETRY_AFTER_MS = 5_000

# 反算每格建议张数时用的单位计划预算：只取「每张」的名义量，先给足避免被拒。
_UNIT_PLAN_BUDGET = Decimal("1000000000")


def _decimal(value: Any, default: Decimal | None = None) -> Decimal:
    """把参数转换为 Decimal。"""
    if value is None:
        if default is None:
            raise ValueError("缺少数字参数")
        return default
    return Decimal(str(value))


def _contract_value(rule: Mapping[str, Any], key: str, default: Decimal) -> Decimal:
    """优先读取交易所合约规则，缺失时使用调用方提供的兜底值。"""
    value = rule.get(key)
    if value is None or value == "":
        return default
    return _decimal(value)


def _suggest_grid_band(
    *, price: Decimal, atr: Decimal, multiplier: Decimal, price_tick: Decimal
) -> tuple[Decimal, Decimal]:
    """按当前价 ± ``multiplier``×ATR 给出建议网格区间（对齐价格步长）。

    Args:
        price: 当前价，同时作为网格参考价。
        atr: 风控选定周期的 ATR。
        multiplier: 区间宽度乘数；非正时退化为 1×ATR。
        price_tick: 价格步长。

    Returns:
        ``(下限, 上限)``；下限一定小于当前价、上限一定大于当前价，
        否则网格一层都挂不出来。
    """
    distance = atr * multiplier if multiplier > 0 else atr
    lower = round_to_tick(price - distance, price_tick)
    upper = round_to_tick(price + distance, price_tick, up=True)
    # 剧烈波动时 price - N×ATR 可能贴零甚至为负，下限兜底到当前价的一半。
    if lower <= 0 or lower >= price:
        lower = round_to_tick(price / Decimal("2"), price_tick, up=True)
    if upper <= price or upper <= lower:
        upper = round_to_tick(price + distance, price_tick, up=True)
    return lower, upper


def _suggest_grid_quantity(
    *,
    max_position_amount: Decimal,
    unit_exposure: Decimal,
) -> Decimal:
    """按单策略最大名义仓位反算每格建议张数。

    网格每格张数相同，单侧最大敞口与张数成正比；用每格 1 张时的
    ``unit_exposure`` 除以可用的策略名义额度即可得到允许张数。

    Args:
        max_position_amount: 可用策略名义仓位上限（USDT）。
        unit_exposure: 每格 1 张时的单侧最大敞口。

    Returns:
        建议每格张数，至少 1 张；单位量缺失时退化为 1 张。
    """
    if unit_exposure <= 0 or max_position_amount <= 0:
        return Decimal("1")
    cap = (max_position_amount / unit_exposure).to_integral_value(rounding=ROUND_DOWN)
    return max(cap, Decimal("1"))


class TradingAccountService:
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
        """绑定 Worker 内部服务。

        Args:
            market: 行情来源。
            trading: 统一交易引擎。
            strategies: 策略分发引擎。
            strategy_repository: 策略仓储。
            trading_repository: 交易仓储。
            risk: 风控管理器。
            leverage: 账户-合约杠杆配置；策略杠杆以它为准。
            derivative_repository: 衍生品情绪指标仓储。
            exchange_id: 新建策略归属的交易所 ID，用于账户隔离。
            account_id: 新建策略归属的账户 ID；仓储按账户过滤时缺了它就查不到。
            account_code: 账户代码标签，供 Agent 审计记录账户归属。
            kline_session_provider: 可选，返回当前 K 线时区与涨跌幅基准模式。
        """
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
            # 交易所单次最多返回 2000 根 1h（约 83 天）；当调用方需要更多日线（如 220 根算 EMA200）时，
            # 用更早的原生 1d K 线向前拼接，保留最近 ~83 天的精确时区重采样边界。
            if hourly_limit == 2000 and len(resampled) < target:
                native = [dict(item) for item in await self._market.klines(symbol, "1d", target)]
                if native:
                    earliest_resampled = (
                        int(resampled[0]["open_time_ms"]) if resampled else None
                    )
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
        """获取持仓。

        ``notional`` 与 ``initial_margin`` 必须一并返回：调用方（例如 Agent
        上下文）要按名义金额累计已有敞口，只给 ``volume`` 与 ``mark_price``
        时无法还原名义金额——``volume`` 是张数，还差一个合约面值。
        """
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
        """获取策略生成必须遵守的风控上限（含按币种覆盖、实际杠杆与参数生效标注）。"""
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
        """返回账户-合约的实际期望杠杆，保证 Agent 以损定仓与 Worker 下单口径一致。"""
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

    async def _renew_stale_market(self, symbol: str) -> dict[str, Any]:
        """行情陈旧时主动 REST 续期一次，并返回新鲜度明细。

        与 ``MarketStreamHub._fallback_once`` 同一套语义：REST ticker 成功
        即认定行情可达，把新鲜度时钟拨到现在；失败或行情源无 ticker
        能力时保持陈旧，交由风控闸门拒绝。明细字段随预检记录落库，
        便于模型与人工判断何时值得重试。
        """
        guard = getattr(self._risk, "freshness", None)
        if guard is None:
            return {}
        detail: dict[str, Any] = {}
        if guard.is_stale(symbol):
            detail["stale_ms_before"] = guard.stale_duration_ms(symbol)
            renewed = False
            fetch = getattr(self._market, "ticker_snapshot", None) or getattr(
                self._market, "ticker", None
            )
            if fetch is not None:
                try:
                    await fetch(symbol)
                    guard.record_update(symbol, utc_now_ms())
                    renewed = True
                except Exception as exc:
                    logger.warning(
                        "worker.preflight_market_renew_failed", symbol=symbol, error=str(exc)
                    )
            detail["renewed"] = renewed
        detail["stale"] = guard.is_stale(symbol)
        detail["stale_ms"] = guard.stale_duration_ms(symbol)
        detail["max_stale_ms"] = guard.max_stale_ms
        return detail

    async def check_strategy_risk(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """在创建策略前预检 DIRECT 计划或 GRID 整体敞口。"""
        mode, symbol, direct, grid = _strategy_configs(
            params,
            await self._contract_rule(str(params.get("symbol") or "BTC-USDT")),
            await self._risk.config_for(str(params.get("symbol") or "BTC-USDT")),
        )
        risk_config = await self._risk.config_for(symbol)
        # 杠杆以账户-合约配置为准：Agent/用户传入的 leverage 只作无配置时的兜底。
        fallback_leverage = (
            direct.leverage if direct is not None else _grid_leverage_for(grid)  # type: ignore[arg-type]
        )
        leverage = await self._leverage_rate(symbol, fallback_leverage)
        if direct is not None:
            direct = replace(direct, leverage=leverage)
        # 先尝试把陈旧行情续期，再读价格与 ATR，避免 WS 静默造成假拒绝。
        market_detail = await self._renew_stale_market(symbol)
        account = await self._trading.account()
        positions = await self._trading.positions()
        active_strategies = await self._strategies.list_strategies()
        atr = await self._market.atr(symbol, risk_config.atr_timeframe, risk_config.atr_period)
        price = await self._market.price(symbol)
        existing = sum(
            (_position_notional(item) for item in positions if item.symbol == symbol),
            Decimal("0"),
        )
        adjusted: dict[str, Any] = {}
        plan_stop: Decimal | None = None
        if mode is StrategyMode.DIRECT:
            assert direct is not None
            try:
                direct_plan = build_direct_plan(
                    strategy_id="agent-preflight",
                    symbol=symbol,
                    config=direct,
                    entry_price=price,
                    atr=atr,
                    atr_multiplier=risk_config.atr_multiplier,
                    atr_timeframe=risk_config.atr_timeframe,
                    atr_period=risk_config.atr_period,
                )
            except StrategyValidationError as exc:
                checks = [("stop_distance_cap", False)]
                reason = str(exc)
                decision = RiskDecision(False, reason, tuple(checks))
                await self._risk.record_strategy_preflight(
                    symbol=symbol,
                    position_side=(
                        direct.direction if direct.direction in {"long", "short"} else "long"
                    ),
                    decision=decision,
                    checks=checks,
                    plan={
                        "stop_loss_price": (
                            str(direct.stop_loss_price)
                            if direct.stop_loss_price is not None
                            else None
                        ),
                        "atr": str(atr),
                        "max_stop_atr_multiple": str(MAX_STOP_ATR_MULTIPLE),
                    },
                    stop_loss_price=direct.stop_loss_price,
                    details=market_detail or None,
                )
                return {
                    "approved": False,
                    "reason": reason,
                    "checks": dict(checks),
                    "mode": mode.value,
                    "symbol": symbol,
                    "plan": {
                        "stop_loss_price": (
                            str(direct.stop_loss_price)
                            if direct.stop_loss_price is not None
                            else None
                        ),
                        "atr": str(atr),
                        "max_stop_atr_multiple": str(MAX_STOP_ATR_MULTIPLE),
                    },
                    "limits": {},
                    "risk": risk_config.to_dict(),
                }
            plan_volume = direct_plan.volume
            plan_notional = direct_plan.notional
            request = OrderRequest(
                symbol=symbol,
                side=OrderSide.BUY if direct_plan.side == "buy" else OrderSide.SELL,
                volume=plan_volume,
                order_type=OrderType.MARKET,
                position_side=PositionSide(direct_plan.position_side),
                reduce_only=False,
                strategy_id="agent-preflight",
                leverage=direct_plan.leverage,
                notional=plan_notional,
                stop_loss_price=direct_plan.stop_loss_price,
                metadata=dict(direct_plan.metadata),
            )
            decision = await self._risk.evaluate(
                request,
                account=account,
                positions=positions,
                active_strategies=active_strategies,
            )
            checks = list(decision.checks)
            summary = {
                "notional": str(plan_notional),
                "volume": str(plan_volume),
                "stop_loss_price": str(direct_plan.stop_loss_price),
                "leverage": direct_plan.leverage,
            }
            plan_stop = direct_plan.stop_loss_price
        else:
            assert grid is not None
            contract_size = grid.contract_size
            grid_plan = calculate_grid(grid, reference_price=price, atr=atr)
            level = max(
                grid_plan.levels,
                key=lambda item: abs(item.price * item.volume * contract_size),
            )
            # 不再限制单笔名义：风控改为按网格整体敞口校验单策略仓位与账户总名义额度。
            grid_both_sides = grid.grid_mode is GridMode.NEUTRAL
            required_margin = margin_requirement(
                grid_plan.levels,
                contract_size,
                leverage,
                both_sides=grid_both_sides,
            )
            request = OrderRequest(
                symbol=symbol,
                side=OrderSide.BUY if level.side == "buy" else OrderSide.SELL,
                volume=level.volume,
                order_type=OrderType.LIMIT,
                price=level.price,
                position_side=PositionSide(level.position_side),
                reduce_only=False,
                strategy_id="agent-preflight",
                leverage=leverage,
                notional=grid_plan.max_exposure,
                metadata={
                    # 与 ``EngineGridPort.place`` 下单口径保持一致：网格不带逐单止损价，
                    # 风控只认整体止损元数据，避免预检靠 ``atr`` 蒙对而启动被拒。
                    "grid_order": True,
                    "grid_overall_stop_price": str(grid_plan.overall_stop_price),
                    # 让风控按整个网格的双边保证金占用判断，而不是只看这一格。
                    "grid_required_margin": str(required_margin),
                },
            )
            decision = await self._risk.evaluate(
                request,
                account=account,
                positions=positions,
                active_strategies=active_strategies,
            )
            checks = list(decision.checks)
            exposure_ok = (
                grid_plan.max_exposure <= grid.max_position_amount
                and grid.max_position_amount <= risk_config.max_position_amount
            )
            margin_ok = account is not None and account.available >= required_margin
            checks.extend(
                [
                    ("grid_max_exposure", exposure_ok),
                    ("grid_available_margin", margin_ok),
                ]
            )
            if decision.approved and not exposure_ok:
                decision = type(decision)(
                    False,
                    f"网格整体敞口 {grid_plan.max_exposure} 超过单策略最大名义仓位 "
                    f"{risk_config.max_position_amount}",
                    tuple(checks),
                )
            elif decision.approved and not margin_ok:
                decision = type(decision)(
                    False,
                    f"可用保证金不足，无法承接网格整体敞口：需要 {amount_text(required_margin)}，"
                    f"可用 {amount_text(account.available) if account is not None else '未知'}",
                    tuple(checks),
                )
            summary = {
                "max_exposure": str(grid_plan.max_exposure),
                "level_count": len(grid_plan.levels),
                "overall_stop_price": str(grid_plan.overall_stop_price),
                "leverage": leverage,
                "required_margin": amount_text(required_margin),
                "both_sides": grid_both_sides,
            }
            plan_stop = grid_plan.overall_stop_price
        pos_by_symbol, strat_by_symbol = _occupied_maps(positions, active_strategies)
        existing_total = total_occupied_notional(pos_by_symbol, strat_by_symbol)
        if mode is StrategyMode.DIRECT:
            assert direct is not None
            leverage = direct.leverage
        available = account.available if account is not None else None
        limits = {
            "max_position_amount": amount_text(risk_config.max_position_amount),
            "max_total_position_amount": amount_text(risk_config.max_total_position_amount),
            "current_total_notional": amount_text(existing_total),
            "max_leverage": risk_config.max_leverage,
            "leverage": leverage,
            "max_margin": amount_text(
                margin_cap(
                    risk_config,
                    leverage,
                    existing_notional=existing,
                    existing_total_notional=existing_total,
                    available_margin=available,
                )
            ),
        }
        # 分档保证金上限对 DIRECT 与 GRID 都要给出：模型会按杠杆档位取 M 再反算
        # amount/每格张数，只给 DIRECT 时网格决策拿不到额度，只能退回猜数字。
        limits["max_margin_by_leverage"] = margins_by_leverage(
            risk_config,
            existing_notional=existing,
            existing_total_notional=existing_total,
            available_margin=available,
        )
        if mode is StrategyMode.DIRECT:
            assert direct is not None
            limits["min_margin"] = amount_text(
                direct.min_volume * price * direct.contract_size / Decimal(leverage)
            )
        summary.update({"leverage": leverage, "max_margin": limits["max_margin"]})
        if adjusted:
            # 降额结果同步落进审计 plan，回看时不必从 requested_* 反推。
            summary["adjusted"] = adjusted
        await self._risk.record_strategy_preflight(
            symbol=symbol,
            position_side=request.position_side.value,
            decision=decision,
            checks=checks,
            plan=summary,
            stop_loss_price=plan_stop,
            details=market_detail or None,
        )
        result: dict[str, Any] = {
            "approved": decision.approved,
            "reason": decision.reason,
            "checks": dict(checks),
            "mode": mode.value,
            "symbol": symbol,
            "plan": summary,
            "limits": limits,
            "risk": risk_config.to_dict(),
        }
        if adjusted:
            result["adjusted"] = adjusted
        if market_detail:
            result["market"] = market_detail
        if not decision.approved and any(
            name == "market_freshness" and not ok for name, ok in checks
        ):
            # 行情断流是暂时性失败：给出明确的重试节奏，避免模型立刻换金额硬撞。
            result["retry_after_ms"] = _PREFLIGHT_RETRY_AFTER_MS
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

    async def calculate_atr(self, symbol: str, timeframe: str, period: int) -> dict[str, Any]:
        """计算 ATR。"""
        value = await self._market.atr(symbol, timeframe, period)
        return {"symbol": symbol, "timeframe": timeframe, "period": period, "atr": str(value)}

    async def calculate_grid(self, symbol: str, **params: Any) -> dict[str, Any]:
        """计算网格参数；面值与步长取自交易所合约规则。

        工具调用方经常只带 ``symbol``（模型还拿不到区间时的预检），
        此时按当前价±N×ATR 给出建议区间，而不是报「缺少数字参数」，
        否则该工具对模型永远失败。返回体中的 ``band_source`` 用于区分
        区间是调用方指定的还是后台推导的。

        同时返回 ``suggested_quantity_per_grid``：按单策略最大名义仓位与
        账户总名义剩余额度反算出的每格建议张数。历史缺陷是缺省按 1 张落库，网格单笔名义
        远低于风控允许值，模型也无从得知该填多少。
        """
        risk_config = await self._risk.config_for(symbol)
        rule = await self._contract_rule(symbol)
        atr = await self._market.atr(symbol, risk_config.atr_timeframe, risk_config.atr_period)
        price = await self._market.price(symbol)
        price_tick = _contract_value(
            rule, "price_tick", _decimal(params.get("price_tick"), Decimal("0.01"))
        )
        stop_atr_multiplier = _decimal(
            params.get("stop_atr_multiplier"), risk_config.atr_multiplier
        )
        requested_lower = decimal_or_none(params.get("lower_price"))
        requested_upper = decimal_or_none(params.get("upper_price"))
        if requested_lower is None or requested_upper is None:
            # 区间缺失或不完整：只给一侧无法保证网格宽度，干脆按行情重算。
            if atr <= 0:
                raise StrategyValidationError(
                    "行情 ATR 无效，无法推导建议网格区间，请显式传入 lower_price 与 upper_price"
                )
            lower_price, upper_price = _suggest_grid_band(
                price=price,
                atr=atr,
                multiplier=stop_atr_multiplier,
                price_tick=price_tick,
            )
            band_source = "derived"
        else:
            lower_price, upper_price = requested_lower, requested_upper
            band_source = "requested"
        contract_size = _contract_value(
            rule, "contract_size", _decimal(params.get("contract_size"), Decimal("1"))
        )
        grid_mode = GridMode(str(params.get("grid_mode") or "NEUTRAL").upper())
        grid_count = int(params.get("grid_count") or 10)
        max_position_amount = _decimal(
            params.get("max_position_amount"), risk_config.max_position_amount
        )
        # 每格张数按调用方传值（缺省 1 张）计算，保持既有返回语义；
        # 建议张数另用「1 张」的单位计划反算，两者互不干扰。
        unit_config = GridConfig(
            grid_mode=grid_mode,
            lower_price=lower_price,
            upper_price=upper_price,
            grid_count=grid_count,
            quantity_per_grid=Decimal("1"),
            contract_size=contract_size,
            price_tick=price_tick,
            stop_atr_multiplier=stop_atr_multiplier,
            # 单位计划只用来取「每张」的名义量，预算给足，避免反算阶段先被拒。
            max_position_amount=_UNIT_PLAN_BUDGET,
        )
        unit_plan = calculate_grid(unit_config, reference_price=price, atr=atr)
        # 建议每格张数只按「单策略最大名义仓位」与「账户总名义剩余额度」反算。
        positions = await self._trading.positions()
        active_strategies = await self._strategies.list_strategies()
        pos_by_symbol, strat_by_symbol = _occupied_maps(positions, active_strategies)
        existing_symbol = pos_by_symbol.get(symbol, Decimal("0"))
        existing_total = total_occupied_notional(pos_by_symbol, strat_by_symbol)
        max_position_cap = min(max_position_amount, risk_config.max_position_amount)
        remaining_symbol = max(max_position_cap - existing_symbol, Decimal("0"))
        remaining_total = max(
            risk_config.max_total_position_amount - existing_total,
            Decimal("0"),
        )
        suggested_quantity = _suggest_grid_quantity(
            max_position_amount=min(remaining_symbol, remaining_total),
            unit_exposure=unit_plan.max_exposure,
        )
        config = GridConfig(
            grid_mode=grid_mode,
            lower_price=lower_price,
            upper_price=upper_price,
            grid_count=grid_count,
            quantity_per_grid=_decimal(params.get("quantity_per_grid"), Decimal("1")),
            contract_size=contract_size,
            price_tick=price_tick,
            stop_atr_multiplier=stop_atr_multiplier,
            max_position_amount=max_position_amount,
        )
        plan = calculate_grid(config, reference_price=price, atr=atr)
        leverage = await self._leverage_rate(symbol, _grid_leverage_for(config))
        level_notional = max(
            (abs(level.price * level.volume * config.contract_size) for level in plan.levels),
            default=Decimal("0"),
        )
        # 中性网格同时在参考价上下挂单，买卖两侧都占用保证金；只报最大单侧
        # 会让下游把下单能力高估近一倍，这里直接给出真实占用。
        both_sides = config.grid_mode is GridMode.NEUTRAL
        if both_sides:
            both_side_exposure = sum(
                (abs(level.price * level.volume * config.contract_size) for level in plan.levels),
                Decimal("0"),
            )
        else:
            both_side_exposure = plan.max_exposure
        required_margin = margin_requirement(
            plan.levels,
            config.contract_size,
            leverage,
            both_sides=both_sides,
        )
        return {
            "symbol": symbol,
            "grid_mode": config.grid_mode.value,
            "reference_price": str(plan.reference_price),
            "lower_price": str(config.lower_price),
            "upper_price": str(config.upper_price),
            "grid_count": config.grid_count,
            "quantity_per_grid": str(config.quantity_per_grid),
            "suggested_quantity_per_grid": str(suggested_quantity),
            "max_position_amount": str(max_position_cap),
            "max_total_position_amount": str(risk_config.max_total_position_amount),
            "band_source": band_source,
            "spacing": str(plan.spacing),
            "overall_stop_price": str(plan.overall_stop_price),
            "max_exposure": str(plan.max_exposure),
            "both_side_exposure": str(both_side_exposure),
            "required_margin": str(required_margin),
            "level_notional": str(level_notional),
            "contract_size": str(config.contract_size),
            "price_tick": str(config.price_tick),
            "leverage": leverage,
            "levels": [
                {
                    "index": level.index,
                    "price": str(level.price),
                    "side": level.side,
                    "volume": str(level.volume),
                    "take_profit_price": str(level.take_profit_price),
                }
                for level in plan.levels
            ],
        }

    async def create_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """创建策略，可选择立即启动。"""
        mode = StrategyMode(str(params.get("mode") or "DIRECT").upper())
        symbol = str(params.get("symbol") or "BTC-USDT").upper()
        rule = await self._contract_rule(symbol)
        risk_config = await self._risk.config_for(symbol)
        mode, symbol, direct, grid = _strategy_configs(params, rule, risk_config)
        if direct is not None:
            # 杠杆统一由账户-合约配置决定，忽略调用方传入值。
            direct = replace(direct, leverage=await self._leverage_rate(symbol, direct.leverage))
        source = StrategySource(str(params.get("source") or StrategySource.MANUAL.value).upper())
        execution_id = params.get("source_execution_id")
        decision_id = params.get("source_decision_id")
        idempotency_key = str(params.get("idempotency_key") or "").strip() or None
        if source is StrategySource.AGENT and not (execution_id and decision_id):
            raise StrategyValidationError("Agent 策略必须关联运行 ID 与决策 ID")
        strategy = await self._strategies.create(
            name=str(params.get("name") or f"AI {mode.value}"),
            symbol=symbol,
            mode=mode,
            direct=direct,
            grid=grid,
            budget=risk_config.max_position_amount,
            exchange_id=self._exchange_id,
            account_id=self._account_id,
            source=source,
            source_execution_id=str(execution_id) if execution_id else None,
            source_decision_id=str(decision_id) if decision_id else None,
            idempotency_key=idempotency_key,
        )
        if bool(params.get("auto_start")) and strategy.status is StrategyStatus.DRAFT:
            await self._strategies.start(strategy.strategy_id)
            refreshed = await self._strategies.get(strategy.strategy_id)
            return _strategy_dict(refreshed)
        return _strategy_dict(strategy)

    async def migrate_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """迁移未成交的 DIRECT 限价策略：撤销旧挂单并按新信号改价重挂。"""
        strategy_id = str(params.get("strategy_id") or "").strip()
        if not strategy_id:
            raise StrategyValidationError("缺少策略编码，无法迁移重挂")
        strategy = await self._strategies.get(strategy_id)
        if strategy.mode is not StrategyMode.DIRECT or strategy.direct is None:
            raise StrategyValidationError("仅 DIRECT 策略支持限价挂单迁移重挂")
        if strategy.status is not StrategyStatus.PENDING_ENTRY:
            raise StrategyValidationError("仅未成交的限价挂单策略支持迁移重挂")
        current = strategy.direct
        symbol = strategy.symbol
        rule = await self._contract_rule(symbol)
        risk_config = await self._risk.config_for(symbol)
        take_profit_mode, take_profit_distance = _take_profit_params(
            params,
            current,
            source=strategy.source,
            risk_config=risk_config,
        )
        entry_price = _decimal(params.get("entry_price"), current.entry_price)
        if entry_price is None or entry_price <= 0:
            raise StrategyValidationError("新信号缺少有效入场价，无法迁移重挂")
        fallback_leverage = int(_decimal(params.get("leverage"), Decimal(current.leverage)))
        direct = DirectConfig(
            direction=str(params.get("direction") or current.direction).lower(),
            amount=_decimal(params.get("amount"), current.amount),
            leverage=await self._leverage_rate(symbol, fallback_leverage),
            contract_size=_contract_value(rule, "contract_size", current.contract_size),
            take_profit_mode=take_profit_mode,
            take_profit_distance=take_profit_distance,
            price_tick=_contract_value(rule, "price_tick", current.price_tick),
            min_volume=_contract_value(rule, "min_volume", current.min_volume),
            entry_type="limit",
            entry_price=entry_price,
            stop_loss_price=(
                _decimal(params["stop_loss_price"])
                if params.get("stop_loss_price") is not None
                else current.stop_loss_price
            ),
            target1_price=(
                _decimal(params["target1_price"])
                if params.get("target1_price") is not None
                else current.target1_price
            ),
            target2_price=(
                _decimal(params["target2_price"])
                if params.get("target2_price") is not None
                else (None if "target2_price" in params else current.target2_price)
            ),
            expire_at_ms=(
                int(params["expire_at_ms"])
                if params.get("expire_at_ms") is not None
                else (None if "expire_at_ms" in params else current.expire_at_ms)
            ),
            entry_drift_ceiling=(
                _decimal(params["entry_drift_ceiling"])
                if params.get("entry_drift_ceiling") is not None
                else (None if "entry_drift_ceiling" in params else current.entry_drift_ceiling)
            ),
            signal_id=str(params.get("signal_id") or current.signal_id or "") or None,
            pending_order_id=None,
        )
        result = await self._strategies.migrate_pending_entry(strategy_id, direct)
        refreshed = await self._strategies.get(strategy_id)
        payload = _strategy_dict(refreshed)
        payload["message"] = result.message
        return payload

    async def update_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """更新策略参数。"""
        strategy_id = str(params.get("strategy_id") or "")
        strategy = await self._strategies.get(strategy_id)
        risk_config = await self._risk.config_for(strategy.symbol)
        if strategy.mode is StrategyMode.GRID and params.get("lower_price") is not None:
            current_grid = strategy.grid
            if current_grid is None:
                raise ValueError("GRID 配置缺失")
            take_profit_mode, take_profit_distance = _take_profit_params(
                params,
                current_grid,
                source=strategy.source,
                risk_config=risk_config,
            )
            new_grid = GridConfig(
                grid_mode=GridMode(str(params.get("grid_mode") or current_grid.grid_mode.value)),
                lower_price=_decimal(params.get("lower_price"), current_grid.lower_price),
                upper_price=_decimal(params.get("upper_price"), current_grid.upper_price),
                grid_count=int(params.get("grid_count") or current_grid.grid_count),
                quantity_per_grid=_decimal(
                    params.get("quantity_per_grid"), current_grid.quantity_per_grid
                ),
                contract_size=current_grid.contract_size,
                price_tick=current_grid.price_tick,
                take_profit_mode=take_profit_mode,
                take_profit_distance=take_profit_distance,
                stop_atr_multiplier=current_grid.stop_atr_multiplier,
                max_position_amount=current_grid.max_position_amount,
            )
            await self._strategies.update_grid(strategy_id, new_grid)
            # 策略预算统一由风控单策略最大名义仓位决定。
            return _strategy_dict(
                await self._strategy_repository.update_config(
                    strategy_id, budget=risk_config.max_position_amount
                )
            )
        if strategy.status not in {
            StrategyStatus.DRAFT,
            StrategyStatus.STOPPED,
            StrategyStatus.ERROR,
        }:
            raise StrategyValidationError("运行中或暂停的策略不能直接调整参数")
        await self._ensure_strategy_editable(strategy)
        direct: DirectConfig | None = None
        if strategy.mode is StrategyMode.DIRECT:
            current_direct = strategy.direct
            if current_direct is None:
                raise StrategyValidationError("DIRECT 配置缺失")
            rule = await self._contract_rule(strategy.symbol)
            take_profit_mode, take_profit_distance = _take_profit_params(
                params,
                current_direct,
                source=strategy.source,
                risk_config=risk_config,
            )
            direct = DirectConfig(
                direction=str(params.get("direction") or current_direct.direction).lower(),
                amount=_decimal(params.get("amount"), current_direct.amount),
                leverage=await self._leverage_rate(strategy.symbol, current_direct.leverage),
                contract_size=_contract_value(
                    rule,
                    "contract_size",
                    _decimal(params.get("contract_size"), current_direct.contract_size),
                ),
                take_profit_mode=take_profit_mode,
                take_profit_distance=take_profit_distance,
                price_tick=_contract_value(
                    rule,
                    "price_tick",
                    _decimal(params.get("price_tick"), current_direct.price_tick),
                ),
                min_volume=_contract_value(
                    rule,
                    "min_volume",
                    _decimal(params.get("min_volume"), current_direct.min_volume),
                ),
            )
        updated = await self._strategy_repository.update_config(
            strategy_id,
            name=params.get("name"),
            budget=risk_config.max_position_amount,
            direct=direct,
        )
        return _strategy_dict(updated)

    async def edit_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """编辑未启动或已停止且无持仓、无挂单的策略。"""
        strategy_id = str(params.get("strategy_id") or "")
        strategy = await self._strategies.get(strategy_id)
        await self._ensure_strategy_editable(strategy)

        symbol = str(params.get("symbol") or strategy.symbol).upper()
        mode = StrategyMode(str(params.get("mode") or strategy.mode.value).upper())
        if symbol != strategy.symbol or mode is not strategy.mode:
            raise StrategyValidationError("交易对和策略模式不可修改")
        rule = await self._contract_rule(symbol)
        risk_config = await self._risk.config_for(symbol)

        name = str(params.get("name") or "").strip()
        if not name:
            raise StrategyValidationError("策略名称不能为空")
        # 策略预算统一由风控单策略最大名义仓位决定，不接受手工值。
        budget = risk_config.max_position_amount

        direct: DirectConfig | None = None
        grid: GridConfig | None = None
        if strategy.mode is StrategyMode.DIRECT:
            current_direct = strategy.direct
            if current_direct is None:
                raise StrategyValidationError("DIRECT 配置缺失")
            take_profit_mode, take_profit_distance = _take_profit_params(
                params,
                current_direct,
                source=strategy.source,
                risk_config=risk_config,
            )
            direct = DirectConfig(
                direction=str(params.get("direction") or current_direct.direction).lower(),
                amount=_decimal(params.get("amount"), current_direct.amount),
                leverage=await self._leverage_rate(symbol, current_direct.leverage),
                contract_size=_contract_value(
                    rule,
                    "contract_size",
                    _decimal(params.get("contract_size"), current_direct.contract_size),
                ),
                take_profit_mode=take_profit_mode,
                take_profit_distance=take_profit_distance,
                price_tick=_contract_value(
                    rule,
                    "price_tick",
                    _decimal(params.get("price_tick"), current_direct.price_tick),
                ),
                min_volume=_contract_value(
                    rule,
                    "min_volume",
                    _decimal(params.get("min_volume"), current_direct.min_volume),
                ),
            )
        else:
            current_grid = strategy.grid
            if current_grid is None:
                raise StrategyValidationError("GRID 配置缺失")
            take_profit_mode, take_profit_distance = _take_profit_params(
                params,
                current_grid,
                source=strategy.source,
                risk_config=risk_config,
            )
            grid = GridConfig(
                grid_mode=GridMode(
                    str(params.get("grid_mode") or current_grid.grid_mode.value).upper()
                ),
                lower_price=_decimal(params.get("lower_price"), current_grid.lower_price),
                upper_price=_decimal(params.get("upper_price"), current_grid.upper_price),
                grid_count=int(params.get("grid_count") or current_grid.grid_count),
                quantity_per_grid=_decimal(
                    params.get("quantity_per_grid"), current_grid.quantity_per_grid
                ),
                contract_size=_contract_value(
                    rule,
                    "contract_size",
                    _decimal(params.get("contract_size"), current_grid.contract_size),
                ),
                price_tick=_contract_value(
                    rule,
                    "price_tick",
                    _decimal(params.get("price_tick"), current_grid.price_tick),
                ),
                take_profit_mode=take_profit_mode,
                take_profit_distance=take_profit_distance,
                stop_atr_multiplier=_decimal(
                    params.get("stop_atr_multiplier"), current_grid.stop_atr_multiplier
                ),
                max_position_amount=current_grid.max_position_amount,
            )

        await self._ensure_strategy_editable(await self._strategies.get(strategy_id))
        updated = await self._strategy_repository.update_config(
            strategy_id,
            name=name,
            budget=budget,
            direct=direct,
            grid=grid,
        )
        if updated.status is StrategyStatus.ERROR:
            updated = await self._strategy_repository.update_status(
                strategy_id, StrategyStatus.DRAFT
            )
        await self._strategy_repository.append_execution(
            strategy_id,
            StrategyEventType.ADJUSTED,
            status=updated.status.value,
            message="策略参数已更新",
        )
        return _strategy_dict(updated)

    async def _contract_rule(self, symbol: str) -> dict[str, Any]:
        """读取交易所合约规则；离线行情源允许退回客户端参数。"""
        loader = getattr(self._market, "contract_info", None)
        if loader is None:
            return {}
        try:
            rule = dict(await loader(symbol))
        except NotImplementedError:
            return {}
        if rule.get("tradable") is False:
            raise StrategyValidationError(f"{symbol} 当前不可交易")
        return rule

    async def _ensure_strategy_editable(self, strategy: Any) -> None:
        """确认策略当前没有运行风险，允许安全修改配置。"""
        if strategy.status not in {
            StrategyStatus.DRAFT,
            StrategyStatus.STOPPED,
            StrategyStatus.ERROR,
        }:
            raise StrategyValidationError("只有未启动或已停止的策略可以编辑")
        positions = await self._trading.positions()
        if any(item.symbol == strategy.symbol and item.volume > 0 for item in positions):
            raise StrategyValidationError("策略交易对仍有持仓，请先平仓后再编辑")
        orders = await self._trading_repository.list_open_orders()
        if any(item.symbol == strategy.symbol for item in orders):
            raise StrategyValidationError("策略交易对仍有未完成委托，请先撤单后再编辑")

    async def stop_strategy(
        self,
        strategy_id: str,
        *,
        reason: str = "agent",
        exit_kind: str = "",
        source_decision_id: str = "",
    ) -> dict[str, Any]:
        """停止策略并透传结构化离场原因与来源决策 ID。"""
        updated = await self._strategies.stop(
            strategy_id,
            reason=reason,
            exit_kind=exit_kind,
            source_decision_id=source_decision_id,
        )
        return _strategy_dict(updated)

    async def execute_trade(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """启动/恢复策略，由 Trading Engine 完成实际下单。"""
        strategy_id = str(params.get("strategy_id") or "")
        strategy = await self._strategies.get(strategy_id)
        if strategy.status in {StrategyStatus.DRAFT, StrategyStatus.STOPPED, StrategyStatus.ERROR}:
            result = await self._strategies.start(strategy_id)
            if hasattr(result, "strategy"):
                return _strategy_dict(result.strategy)
            return _strategy_dict(result)
        if strategy.status is StrategyStatus.PAUSED:
            return _strategy_dict(await self._strategies.resume(strategy_id))
        return _strategy_dict(strategy)

    async def close_position(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """平仓或 AI 提前止损。"""
        strategy_id = str(params.get("strategy_id") or "")
        reason = str(params.get("reason") or "agent")
        strategy = await self._strategies.get(strategy_id)
        if not strategy.agent_monitored:
            raise StrategyValidationError("不启用止盈的策略不允许 Agent 提前退出")
        if bool(params.get("early")):
            result = await self._strategies.early_exit(strategy_id, reason=reason)
        else:
            result = await self._strategies.close(strategy_id, reason=reason)
        return {
            "strategy_id": strategy_id,
            "orders": (
                [item.local_order_id for item in result]
                if isinstance(result, list)
                else [result.local_order_id]
                if result is not None
                else []
            ),
        }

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
                # 优先取包含标准 exit_cause 的 position_closed/stopped 事件，避免被尾随的 generic agent 覆盖。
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
                    # 策略全生命周期口径（含开仓 + 平仓全部手续费）；区别于 position_closed 的单笔离场口径。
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


def _strategy_configs(
    params: Mapping[str, Any], rule: Mapping[str, Any], risk_config: Any
) -> tuple[StrategyMode, str, DirectConfig | None, GridConfig | None]:
    """按交易所合约规则构建策略配置，供创建与预检共用。"""
    mode = StrategyMode(str(params.get("mode") or "DIRECT").upper())
    symbol = str(params.get("symbol") or "BTC-USDT").upper()
    contract_size = _contract_value(
        rule, "contract_size", _decimal(params.get("contract_size"), Decimal("1"))
    )
    price_tick = _contract_value(
        rule, "price_tick", _decimal(params.get("price_tick"), Decimal("0.01"))
    )
    min_volume = _contract_value(
        rule, "min_volume", _decimal(params.get("min_volume"), Decimal("1"))
    )
    source = StrategySource(str(params.get("source") or StrategySource.MANUAL.value).upper())
    if source is StrategySource.AGENT:
        take_profit_mode = risk_config.take_profit_mode
        take_profit_distance = (
            risk_config.take_profit
            if risk_config.take_profit_mode is TakeProfitMode.MANUAL
            else None
        )
    else:
        take_profit_mode = TakeProfitMode(str(params.get("take_profit_mode") or "NONE"))
        take_profit_distance = (
            _decimal(params["take_profit_distance"])
            if params.get("take_profit_distance") is not None
            else None
        )
    if mode is StrategyMode.DIRECT:
        return (
            mode,
            symbol,
            DirectConfig(
                direction=str(params.get("direction") or "long"),
                amount=_decimal(params.get("amount"), Decimal("100")),
                leverage=int(params.get("leverage") or 3),
                contract_size=contract_size,
                take_profit_mode=take_profit_mode,
                take_profit_distance=take_profit_distance,
                price_tick=price_tick,
                min_volume=min_volume,
                entry_type=str(params.get("entry_type") or "market"),
                entry_price=(
                    _decimal(params["entry_price"])
                    if params.get("entry_price") is not None
                    else None
                ),
                stop_loss_price=(
                    _decimal(params["stop_loss_price"])
                    if params.get("stop_loss_price") is not None
                    else None
                ),
                target1_price=(
                    _decimal(params["target1_price"])
                    if params.get("target1_price") is not None
                    else None
                ),
                target2_price=(
                    _decimal(params["target2_price"])
                    if params.get("target2_price") is not None
                    else None
                ),
                expire_at_ms=(
                    int(params["expire_at_ms"]) if params.get("expire_at_ms") is not None else None
                ),
                entry_drift_ceiling=(
                    _decimal(params["entry_drift_ceiling"])
                    if params.get("entry_drift_ceiling") is not None
                    else None
                ),
                signal_id=str(params["signal_id"]) if params.get("signal_id") else None,
            ),
            None,
        )
    return (
        mode,
        symbol,
        None,
        GridConfig(
            grid_mode=GridMode(str(params.get("grid_mode") or "NEUTRAL").upper()),
            lower_price=_decimal(params.get("lower_price")),
            upper_price=_decimal(params.get("upper_price")),
            grid_count=int(params.get("grid_count") or 10),
            quantity_per_grid=_decimal(params.get("quantity_per_grid"), Decimal("1")),
            contract_size=contract_size,
            price_tick=price_tick,
            take_profit_mode=take_profit_mode,
            take_profit_distance=take_profit_distance,
            stop_atr_multiplier=_decimal(
                params.get("stop_atr_multiplier"), risk_config.atr_multiplier
            ),
            max_position_amount=_decimal(
                params.get("max_position_amount"), risk_config.max_position_amount
            ),
        ),
    )


def _grid_leverage_for(config: GridConfig) -> int:
    """网格默认杠杆；最终订单仍由 Trading Engine 再次校验。"""
    return 3


def _position_notional(position: PositionSnapshot) -> Decimal:
    """估算已有持仓名义金额，与风控检查使用同一口径。

    优先用交易所口径的 ``notional``；缺失时用 ``initial_margin × leverage``
    反推。只有两者都没有才退回价格乘张数——那条路径忽略了合约面值，在
    BTC/ETH 这类 ``contract_size < 1`` 的币种上会放大上百倍。
    """
    if position.notional > 0:
        return abs(position.notional)
    if position.initial_margin > 0 and position.leverage > 0:
        return abs(position.initial_margin * Decimal(position.leverage))
    price = position.mark_price or position.entry_price
    return abs(price * position.volume)


def _take_profit_params(
    params: Mapping[str, Any],
    current: DirectConfig | GridConfig,
    *,
    source: StrategySource,
    risk_config: Any,
) -> tuple[TakeProfitMode, Decimal | None]:
    """解析止盈参数；Agent 策略始终继承风控管理模式。"""
    if source is StrategySource.AGENT:
        return (
            risk_config.take_profit_mode,
            risk_config.take_profit
            if risk_config.take_profit_mode is TakeProfitMode.MANUAL
            else None,
        )
    mode = TakeProfitMode(
        str(params.get("take_profit_mode") or current.take_profit_mode.value).upper()
    )
    raw_distance = params.get("take_profit_distance")
    if raw_distance is None:
        distance = current.take_profit_distance if current.take_profit_mode is mode else None
    elif raw_distance == "":
        distance = None
    else:
        distance = _decimal(raw_distance)
    return mode, distance


def _strategy_health(strategy: Any, *, engine_loaded: bool | None = None) -> str:
    """返回策略可观测健康状态，区分数据库状态与引擎实际状态。"""
    if strategy.status is StrategyStatus.ERROR:
        return "error"
    if engine_loaded is False:
        return "unavailable"
    return "healthy"


def _strategy_dict(strategy: Any) -> dict[str, Any]:
    """把策略对象转换为工具返回值。"""
    return {
        "strategy_id": strategy.strategy_id,
        "name": strategy.name,
        "source": strategy.source.value,
        "source_execution_id": strategy.source_execution_id,
        "source_decision_id": strategy.source_decision_id,
        "agent_monitored": strategy.agent_monitored,
        "symbol": strategy.symbol,
        "mode": strategy.mode.value,
        "status": strategy.status.value,
        "budget": str(strategy.budget),
        "notional": str(_strategy_notional(strategy)),
        "error": strategy.error,
    }


__all__ = ["TradingAccountService"]
