"""策略模式分发与统一生命周期服务。"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from astra_trade.backend.infra.ports import MarketData
from astra_trade.backend.modules.trading.engine.direct import DirectRunResult, DirectStrategyEngine
from astra_trade.backend.modules.trading.engine.grid import GridStrategyEngine
from astra_trade.backend.modules.trading.repository import StrategyRepository
from astra_trade.backend.modules.trading.service import RiskManager
from astra_trade.common.domain.strategy import (
    DirectConfig,
    GridConfig,
    StrategyDefinition,
    StrategyEventType,
    StrategyMode,
    StrategySource,
    StrategyStatus,
    StrategyValidationError,
)
from astra_trade.common.domain.trading import OrderSnapshot
from astra_trade.common.utils.ids import new_id


class StrategyEngine:
    """策略创建、启动、暂停、停止与运行检查的统一入口。"""

    def __init__(
        self,
        repository: StrategyRepository,
        direct: DirectStrategyEngine,
        grid: GridStrategyEngine,
        risk: RiskManager,
        market: MarketData,
    ) -> None:
        """绑定策略仓储、DIRECT/GRID 引擎、风控与行情。"""
        self._repository = repository
        self._direct = direct
        self._grid = grid
        self._risk = risk
        self._market = market

    @property
    def grid(self) -> GridStrategyEngine:
        """网格引擎，供 API 读取计划、代次与挂单引用。"""
        return self._grid

    async def create(
        self,
        *,
        name: str,
        symbol: str,
        mode: StrategyMode,
        direct: DirectConfig | None = None,
        grid: GridConfig | None = None,
        budget: Decimal = Decimal("1000"),
        exchange_id: int = 0,
        account_id: int = 0,
        source: StrategySource = StrategySource.MANUAL,
        source_execution_id: str | None = None,
        source_decision_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> StrategyDefinition:
        """创建草稿策略；来源仅创建时写入。"""
        if idempotency_key:
            existing = await self._repository.get_by_idempotency_key(idempotency_key)
            if existing is not None:
                return existing
        strategy = StrategyDefinition(
            strategy_id=new_id("str"),
            name=name,
            symbol=symbol,
            mode=mode,
            status=StrategyStatus.DRAFT,
            exchange_id=exchange_id,
            account_id=account_id,
            source=source,
            source_execution_id=source_execution_id,
            source_decision_id=source_decision_id,
            idempotency_key=idempotency_key,
            budget=budget,
            direct=direct,
            grid=grid,
        )
        return await self._repository.create(strategy)

    async def get(self, strategy_id: str) -> StrategyDefinition:
        """读取策略，不存在时抛出 KeyError。"""
        strategy = await self._repository.get(strategy_id)
        if strategy is None:
            raise KeyError(f"策略不存在: {strategy_id}")
        return strategy

    async def list_strategies(self) -> list[StrategyDefinition]:
        """列出全部策略。"""
        return await self._repository.list_strategies()

    async def start(self, strategy_id: str) -> DirectRunResult | StrategyDefinition:
        """启动策略；仅 running 状态允许产生新开仓。"""
        strategy = await self._refresh_contract_spec(await self.get(strategy_id))
        if strategy.mode is StrategyMode.DIRECT:
            return await self._direct.start(strategy)
        await self._grid.start(strategy)
        return await self.get(strategy_id)

    async def _refresh_contract_spec(self, strategy: StrategyDefinition) -> StrategyDefinition:
        """启动前按交易所规则刷新合约面值、价格精度与最小下单量。"""
        loader = getattr(self._market, "contract_info", None)
        if loader is None:
            return strategy
        try:
            rule = dict(await loader(strategy.symbol))
        except NotImplementedError:
            return strategy
        if not rule:
            return strategy
        if rule.get("tradable") is False:
            raise StrategyValidationError(f"{strategy.symbol} 当前不可交易")
        if strategy.direct is not None:
            direct = replace(
                strategy.direct,
                contract_size=Decimal(
                    str(rule.get("contract_size") or strategy.direct.contract_size)
                ),
                price_tick=Decimal(str(rule.get("price_tick") or strategy.direct.price_tick)),
                min_volume=Decimal(str(rule.get("min_volume") or strategy.direct.min_volume)),
            )
            if direct == strategy.direct:
                return strategy
            updated = await self._repository.update_config(strategy.strategy_id, direct=direct)
        elif strategy.grid is not None:
            grid = replace(
                strategy.grid,
                contract_size=Decimal(
                    str(rule.get("contract_size") or strategy.grid.contract_size)
                ),
                price_tick=Decimal(str(rule.get("price_tick") or strategy.grid.price_tick)),
            )
            if grid == strategy.grid:
                return strategy
            updated = await self._repository.update_config(strategy.strategy_id, grid=grid)
        else:
            return strategy
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.ADJUSTED,
            status=updated.status.value,
            message="合约规格已按交易所规则刷新",
        )
        return updated

    async def pause(self, strategy_id: str) -> StrategyDefinition:
        """暂停策略。已有仓位的止损保护继续生效。"""
        strategy = await self.get(strategy_id)
        if strategy.mode is StrategyMode.DIRECT:
            return await self._direct.pause(strategy)
        updated = await self._repository.update_status(strategy_id, StrategyStatus.PAUSED)
        await self._repository.append_execution(
            strategy_id, StrategyEventType.PAUSED, status="paused"
        )
        return updated

    async def resume(self, strategy_id: str) -> StrategyDefinition:
        """恢复已暂停或异常的策略；网格缺少内存计划时一并从历史与挂单恢复。"""
        strategy = await self.get(strategy_id)
        if strategy.mode is StrategyMode.DIRECT:
            return await self._direct.resume(strategy)
        updated = await self._repository.update_status(strategy_id, StrategyStatus.RUNNING)
        if strategy_id not in self._grid.plans:
            restored = await self._grid.restore(updated)
            if not restored:
                return await self.get(strategy_id)
            return updated
        await self._repository.append_execution(
            strategy_id, StrategyEventType.RESUMED, status="running"
        )
        return updated

    async def stop(
        self,
        strategy_id: str,
        *,
        reason: str = "manual",
        exit_kind: str = "",
        source_decision_id: str = "",
    ) -> StrategyDefinition:
        """停止策略，不取消已有仓位的强制止损。"""
        strategy = await self.get(strategy_id)
        if strategy.mode is StrategyMode.DIRECT:
            return await self._direct.stop(
                strategy,
                reason=reason,
                exit_kind=exit_kind,
                source_decision_id=source_decision_id,
            )
        await self._repository.update_status(strategy_id, StrategyStatus.STOPPING)
        await self._grid.stop_and_exit(strategy, reason=f"stop:{reason}")
        return await self.get(strategy_id)

    async def close(
        self, strategy_id: str, *, reason: str = "manual_close"
    ) -> OrderSnapshot | list[OrderSnapshot] | None:
        """平掉策略仓位并结束策略。"""
        strategy = await self.get(strategy_id)
        if strategy.mode is StrategyMode.DIRECT:
            return await self._direct.close(strategy, reason=reason)
        return await self._grid.stop_and_exit(strategy, reason=f"close:{reason}")

    async def early_exit(
        self, strategy_id: str, *, reason: str
    ) -> OrderSnapshot | list[OrderSnapshot] | None:
        """AI 提前止损/退出入口。"""
        strategy = await self.get(strategy_id)
        if strategy.mode is StrategyMode.DIRECT:
            return await self._direct.early_stop(strategy, reason=reason)
        return await self._grid.early_exit(strategy, reason=reason)

    async def migrate_pending_entry(
        self,
        strategy_id: str,
        direct: DirectConfig,
        *,
        reason: str = "signal_migrated",
    ) -> DirectRunResult:
        """撤销未成交限价挂单并按新信号参数重挂（仅 DIRECT 策略）。"""
        strategy = await self.get(strategy_id)
        if strategy.mode is not StrategyMode.DIRECT:
            raise StrategyValidationError("仅 DIRECT 策略支持限价挂单迁移重挂")
        return await self._direct.migrate_pending_entry(strategy, direct, reason=reason)

    async def global_stop(self, *, enabled: bool, reason: str = "") -> None:
        """全局停止新开仓；不关闭 Worker，也不停止已有止损。"""
        await self._risk.set_global_stop(enabled, reason=reason)

    async def tick(self) -> None:
        """运行检查：DIRECT 限价入场看守 + 网格整体止损；运行中 DIRECT 由 StopLossMonitor 检查。"""
        await self._direct.check_pending_entries()
        for strategy in await self._repository.list_running():
            if strategy.mode is not StrategyMode.GRID or strategy.grid is None:
                continue
            price = await self._market.price(strategy.symbol)
            await self._grid.check_overall_stop(strategy, price=price)

    async def update_grid(self, strategy_id: str, new_config: GridConfig) -> StrategyDefinition:
        """调整运行中的网格参数。"""
        strategy = await self.get(strategy_id)
        if strategy.mode is not StrategyMode.GRID:
            raise StrategyValidationError("只有 GRID 策略可以调整网格")
        await self._repository.update_config(strategy_id, grid=new_config)
        updated = await self.get(strategy_id)
        await self._grid.adjust(updated, new_config=new_config)
        return updated


__all__ = ["StrategyEngine"]
