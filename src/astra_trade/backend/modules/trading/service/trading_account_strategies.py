"""``TradingAccountService`` 策略创建、迁移、编辑与启停命令混入。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from astra_trade.backend.modules.trading.engine import MarketData, StrategyEngine, TradingEngine
from astra_trade.backend.modules.trading.repository import StrategyRepository, TradingRepository
from astra_trade.backend.modules.trading.service.risk_service import RiskManager
from astra_trade.backend.modules.trading.service.trading_account_helpers import (
    _contract_value,
    _decimal,
    _strategy_configs,
    _strategy_dict,
    _take_profit_params,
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
)


class TradingAccountStrategiesMixin:
    """为 ``TradingAccountService`` 提供策略 CRUD、迁移与交易执行能力。"""

    if TYPE_CHECKING:
        _market: MarketData
        _trading: TradingEngine
        _strategies: StrategyEngine
        _strategy_repository: StrategyRepository
        _trading_repository: TradingRepository
        _risk: RiskManager
        _exchange_id: int
        _account_id: int

        async def _leverage_rate(self, symbol: str, fallback: int) -> int: ...

    async def create_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """创建策略，可选择立即启动。"""
        mode = StrategyMode(str(params.get("mode") or "DIRECT").upper())
        symbol = str(params.get("symbol") or "BTC-USDT").upper()
        rule = await self._contract_rule(symbol)
        risk_config = await self._risk.config_for(symbol)
        mode, symbol, direct, grid = _strategy_configs(params, rule, risk_config)
        if direct is not None:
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


__all__ = ["TradingAccountStrategiesMixin"]
