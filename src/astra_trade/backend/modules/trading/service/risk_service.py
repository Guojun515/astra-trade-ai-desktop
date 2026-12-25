"""风控检查链与强制止损管理。

风控独立于 Agent 在线状态：Trading Worker 在每次下单、每次监控循环中
直接调用本模块，不依赖 Agent 决策。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import structlog

from astra_trade.backend.modules.trading.common import (
    _grid_overall_stop,
    _occupied_maps,
    _position_notional,
    _request_notional,
    _required_margin,
    total_occupied_notional,
)
from astra_trade.common.domain.atr import stop_loss_price
from astra_trade.common.domain.errors import RiskRejectedError
from astra_trade.common.domain.risk import (
    ProtectionSource,
    ProtectionStatus,
    RiskConfig,
    RiskDecision,
    RiskRecordType,
    StopProtection,
)
from astra_trade.common.domain.trading import AccountSnapshot, OrderRequest, PositionSnapshot
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.money import money_text

if TYPE_CHECKING:
    # 仅在类型检查时导入：仓储模块反向引用风控配置，运行时导入会形成环。
    from astra_trade.backend.modules.trading.repository import RiskRepository

logger = structlog.get_logger(__name__)


class RiskManager:
    """风控检查链、止损保护与全局停止。"""

    def __init__(
        self,
        repository: RiskRepository,
        config: RiskConfig | None = None,
        *,
        freshness: Any | None = None,
        strategy_repository: Any | None = None,
    ) -> None:
        """绑定仓储与初始配置。

        Args:
            repository: 风控仓储。
            config: 可选的进程内配置；为空时从仓储读取。
            freshness: 可选的行情新鲜度守卫（Java 版 MarketFreshnessGuard 等价物）；
                提供时行情陈旧的品种拒绝新开仓。
            strategy_repository: 可选的策略仓储，用于统计在运行策略占用的总名义额度。
        """
        self._repository = repository
        self.freshness = freshness
        self._strategy_repository = strategy_repository
        self._config = config
        self._last_decision = RiskDecision(approved=True)

    async def _load_strategies(self, active_strategies: Iterable[Any] | None) -> list[Any]:
        """读取策略列表；显式传入时直接使用，否则从仓储查询。"""
        if active_strategies is not None:
            return list(active_strategies)
        if self._strategy_repository is None:
            return []
        loader = getattr(self._strategy_repository, "list_strategies", None)
        if loader is None:
            return []
        try:
            return list(await loader() or [])
        except Exception as exc:
            logger.warning("risk.strategies_load_failed", error=str(exc))
            return []

    @property
    def last_decision(self) -> RiskDecision:
        """最近一次风控检查结果。"""
        return self._last_decision

    async def config(self) -> RiskConfig:
        """读取当前风控配置（优先使用最新持久化值）。"""
        self._config = await self._repository.get_config()
        return self._config

    async def config_for(self, symbol: str) -> RiskConfig:
        """按币种读取风控配置：账户默认叠加币种覆盖。"""
        config = await self._repository.get_config_for(symbol)
        self._config = config
        return config

    async def symbol_overrides(self) -> dict[str, dict[str, Any]]:
        """读取全部币种覆盖，供 Agent 上下文与界面预览。"""
        return await self._repository.overrides_map()

    async def update_config(self, config: RiskConfig, *, updated_by: str = "ui") -> RiskConfig:
        """保存风控配置。

        运行中的强制止损不能被关闭；只允许通过 :meth:`set_global_stop`
        停止新开仓，已有仓位的止损仍由 Worker 执行。
        """
        if not config.stop_loss_enabled:
            raise RiskRejectedError("运行策略必须启用强制止损，不能关闭 stop_loss_enabled")
        saved = await self._repository.save_config(config, updated_by=updated_by)
        self._config = saved
        await self._repository.add_record(
            RiskRecordType.CONFIG_CHANGE,
            status="saved",
            reason=f"updated_by={updated_by}",
            payload=saved.to_dict(),
        )
        return saved

    async def set_global_stop(self, enabled: bool, *, reason: str = "") -> RiskConfig:
        """设置或解除全局停止新开仓。"""
        current = await self.config()
        saved = await self._repository.save_config(
            current.with_changes(global_stop=enabled), updated_by="risk_manager"
        )
        self._config = saved
        await self._repository.add_record(
            RiskRecordType.GLOBAL_STOP,
            status="enabled" if enabled else "disabled",
            reason=reason,
        )
        logger.warning("risk.global_stop", enabled=enabled, reason=reason)
        return saved

    async def check(
        self,
        request: OrderRequest,
        *,
        account: AccountSnapshot | None,
        positions: list[PositionSnapshot],
    ) -> OrderRequest:
        """执行风控检查；拒绝时抛出 :class:`RiskRejectedError`。

        这是 :class:`astra_trade.backend.modules.trading.engine.engine.RiskGate` 的实现。
        ``reduce_only`` 订单在全局停止期间仍然允许，用于撤单、减仓、止损与平仓。

        Returns:
            实际用于下单的请求；单笔金额超限时返回降到上限后的请求。
        """
        decision = await self.evaluate(request, account=account, positions=positions)
        self._last_decision = decision
        if not decision.approved:
            await self._repository.add_record(
                RiskRecordType.CHECK,
                status="rejected",
                strategy_id=request.strategy_id,
                symbol=request.symbol,
                position_side=request.position_side.value,
                reason=decision.reason,
                payload={"checks": dict(decision.checks)},
            )
            raise RiskRejectedError(decision.reason)

        await self._repository.add_record(
            RiskRecordType.CHECK,
            status="approved",
            strategy_id=request.strategy_id,
            symbol=request.symbol,
            position_side=request.position_side.value,
            payload={"checks": dict(decision.checks)},
        )
        return request

    async def evaluate(
        self,
        request: OrderRequest,
        *,
        account: AccountSnapshot | None,
        positions: list[PositionSnapshot],
        active_strategies: Iterable[Any] | None = None,
    ) -> RiskDecision:
        """计算风控结果而不抛异常，便于测试和 UI 预览。"""
        config = await self.config_for(request.symbol)
        checks: list[tuple[str, bool]] = []

        if request.reduce_only:
            checks.append(("reduce_only_bypass", True))
            return RiskDecision(approved=True, checks=tuple(checks))

        checks.append(("enable_trading", config.enable_trading))
        if not config.enable_trading:
            return RiskDecision(False, "系统交易开关未开启", tuple(checks))

        checks.append(("global_stop", not config.global_stop))
        if config.global_stop:
            return RiskDecision(False, "全局停止新开仓已启用", tuple(checks))

        guard = self.freshness
        if guard is not None and guard.is_stale(request.symbol):
            stale_ms = guard.stale_duration_ms(request.symbol)
            checks.append(("market_freshness", False))
            return RiskDecision(
                False,
                f"行情断流或延迟过大（{stale_ms if stale_ms >= 0 else '无数据'}ms），禁止开仓",
                tuple(checks),
            )
        checks.append(("market_freshness", True))

        checks.append(("stop_loss_enabled", config.stop_loss_enabled))
        if not config.stop_loss_enabled:
            return RiskDecision(False, "未启用强制止损，禁止开仓", tuple(checks))

        attached = request.strategy_id is not None or bool(request.metadata.get("allow_unattached"))
        checks.append(("strategy_attached", attached))
        if not attached:
            return RiskDecision(False, "开仓必须绑定策略", tuple(checks))

        has_stop = (
            request.stop_loss_price is not None
            or request.metadata.get("atr") is not None
            or _grid_overall_stop(request) is not None
        )
        checks.append(("stop_loss_configured", has_stop))
        if not has_stop:
            return RiskDecision(False, "缺少有效止损保护，禁止开仓", tuple(checks))

        leverage = request.leverage or config.max_leverage
        leverage_ok = 1 <= leverage <= config.max_leverage
        checks.append(("max_leverage", leverage_ok))
        if not leverage_ok:
            return RiskDecision(
                False,
                f"杠杆 {leverage} 超过上限 {config.max_leverage}",
                tuple(checks),
            )

        notional = _request_notional(request)
        if notional is None:
            checks.append(("notional_known", False))
            return RiskDecision(False, "无法计算下单名义金额，禁止开仓", tuple(checks))
        checks.append(("notional_known", True))

        existing = sum(
            (_position_notional(item) for item in positions if item.symbol == request.symbol),
            Decimal("0"),
        )
        position_ok = existing + notional <= config.max_position_amount
        checks.append(("max_position_amount", position_ok))
        if not position_ok:
            return RiskDecision(
                False,
                f"持仓金额 {money_text(existing + notional)} 超过单策略最大名义仓位 "
                f"{money_text(config.max_position_amount)}",
                tuple(checks),
            )

        strategies = await self._load_strategies(active_strategies)
        pos_by_symbol, strat_by_symbol = _occupied_maps(positions, strategies)
        sym_key = str(request.symbol or "").strip().upper()
        pos_by_symbol[sym_key] = pos_by_symbol.get(sym_key, Decimal("0")) + notional
        projected_total = total_occupied_notional(pos_by_symbol, strat_by_symbol)
        total_ok = projected_total <= config.max_total_position_amount
        checks.append(("max_total_position_amount", total_ok))
        if not total_ok:
            return RiskDecision(
                False,
                f"总持仓及运行策略名义金额 {money_text(projected_total)} 超过总名义额度 "
                f"{money_text(config.max_total_position_amount)}",
                tuple(checks),
            )

        margin_required = _required_margin(request, notional, leverage)
        margin_ok = account is not None and account.available >= margin_required
        checks.append(("available_margin", margin_ok))
        if not margin_ok:
            return RiskDecision(
                False,
                f"可用保证金不足：需要 {margin_required}，可用 {account.available if account else '未知'}",
                tuple(checks),
            )

        return RiskDecision(
            approved=True,
            checks=tuple(checks),
        )

    async def record_strategy_preflight(
        self,
        *,
        symbol: str,
        position_side: str,
        decision: RiskDecision,
        checks: list[tuple[str, bool]],
        plan: Mapping[str, Any] | None = None,
        stop_loss_price: Decimal | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        """记录 Agent 创建策略前的计划预检，不改变最终下单风控。

        ``stop_loss_price`` 取计划里的止损价写入记录列，避免与 ``plan``
        内的止损形成两个事实源；``details`` 为行情新鲜度等过程明细，
        随 payload 落库供审计与模型阅读。
        """
        payload: dict[str, Any] = {
            "phase": "agent_strategy_preflight",
            "checks": dict(checks),
            "plan": dict(plan or {}),
            "reason": decision.reason,
        }
        if details:
            payload["market"] = dict(details)
        await self._repository.add_record(
            RiskRecordType.CHECK,
            status="approved" if decision.approved else "rejected",
            strategy_id="agent-preflight",
            symbol=symbol,
            position_side=position_side,
            reason=decision.reason,
            stop_loss_price=stop_loss_price if stop_loss_price is not None else Decimal("0"),
            payload=payload,
        )

    async def guard_strategy_start(
        self,
        *,
        strategy_id: str,
        symbol: str,
        position_side: str,
        strategy_notional: Decimal | None = None,
        positions: Iterable[PositionSnapshot] | None = None,
        active_strategies: Iterable[Any] | None = None,
    ) -> None:
        """策略启动前的强制检查。

        Raises:
            RiskRejectedError: 未启用止损、全局停止、配置非法或运行策略总额超限。
        """
        config = await self.config_for(symbol)
        if not config.stop_loss_enabled:
            raise RiskRejectedError("未配置有效止损，策略不能启动")
        if not config.enable_trading:
            raise RiskRejectedError("系统交易开关未开启，策略不能启动")
        if config.global_stop:
            raise RiskRejectedError("全局停止新开仓期间不能启动策略")
        if strategy_notional is not None and strategy_notional > 0:
            strategies = await self._load_strategies(active_strategies)
            pos_by_symbol, strat_by_symbol = _occupied_maps(
                positions or (), strategies, exclude_strategy_id=strategy_id
            )
            sym_key = str(symbol or "").strip().upper()
            strat_by_symbol[sym_key] = (
                strat_by_symbol.get(sym_key, Decimal("0")) + strategy_notional
            )
            projected_total = total_occupied_notional(pos_by_symbol, strat_by_symbol)
            if projected_total > config.max_total_position_amount:
                raise RiskRejectedError(
                    f"运行策略总名义额度 {money_text(projected_total)} 超过总名义上限 "
                    f"{money_text(config.max_total_position_amount)}"
                )
        await self._repository.add_record(
            RiskRecordType.CHECK,
            status="strategy_start",
            strategy_id=strategy_id,
            symbol=symbol,
            position_side=position_side,
            payload=config.to_dict(),
        )

    async def create_protection(
        self,
        *,
        strategy_id: str,
        symbol: str,
        position_side: str,
        entry_price: Decimal,
        atr: Decimal,
        atr_timeframe: str | None = None,
        atr_period: int | None = None,
        atr_multiplier: Decimal | None = None,
        stop_loss_price_value: Decimal | None = None,
        take_profit_price_value: Decimal | None = None,
        target2_price_value: Decimal | None = None,
        min_volume: Decimal = Decimal("1"),
        source: ProtectionSource = ProtectionSource.LOCAL,
        note: str = "",
    ) -> StopProtection:
        """计算并持久化一笔止损保护（初始状态 pending）。

        Raises:
            RiskRejectedError: 止损价非法。
        """
        config = await self.config_for(symbol)
        timeframe = atr_timeframe or config.atr_timeframe
        period = atr_period or config.atr_period
        multiplier = atr_multiplier or config.atr_multiplier
        if stop_loss_price_value is not None:
            if position_side == "long" and stop_loss_price_value >= entry_price:
                raise RiskRejectedError("多单结构止损价必须低于开仓价")
            if position_side == "short" and stop_loss_price_value <= entry_price:
                raise RiskRejectedError("空单结构止损价必须高于开仓价")
            stop_price = stop_loss_price_value
        else:
            try:
                stop_price = stop_loss_price(
                    entry_price=entry_price,
                    atr=atr,
                    multiplier=multiplier,
                    position_side=position_side,
                )
            except ValueError as exc:
                raise RiskRejectedError(f"止损价计算失败: {exc}") from exc

        # 止盈由策略自身的止盈模式决定；风控管理中的模式只用于 Agent 策略继承，
        # 不能在人工策略显式不启用止盈时补出全局固定止盈。
        target = take_profit_price_value

        protection = StopProtection(
            protection_id=new_id("prot"),
            strategy_id=strategy_id,
            symbol=symbol,
            position_side=position_side,
            entry_price=entry_price,
            atr=atr,
            atr_timeframe=timeframe,
            atr_period=period,
            atr_multiplier=multiplier,
            stop_loss_price=stop_price,
            take_profit_price=target,
            target2_price=target2_price_value,
            min_volume=min_volume,
            status=ProtectionStatus.PENDING,
            source=source,
            note=note,
            initial_stop_loss_price=stop_price,
            trailing_stop_enabled=config.trailing_stop_enabled,
            breakeven_trigger_atr=config.breakeven_trigger_atr,
            breakeven_fee_buffer=config.breakeven_fee_buffer,
            trailing_stop_atr=config.trailing_stop_atr,
        )
        await self._repository.add_protection(protection)
        logger.info(
            "risk.protection_created",
            protection_id=protection.protection_id,
            strategy_id=strategy_id,
            symbol=symbol,
            stop_loss=str(stop_price),
        )
        return protection

    async def confirm_protection(
        self,
        protection_id: str,
        *,
        source: ProtectionSource | None = None,
        note: str = "",
    ) -> None:
        """确认止损保护已生效。"""
        await self._repository.update_record_status(
            protection_id,
            ProtectionStatus.ACTIVE,
            reason=note
            or ("交易所原生止损" if source is ProtectionSource.EXCHANGE else "本地兜底监控"),
        )

    async def mark_protection(
        self,
        protection_id: str,
        status: ProtectionStatus,
        *,
        reason: str = "",
    ) -> None:
        """把保护记录标记为失败、未知、已触发或已关闭。"""
        await self._repository.update_record_status(protection_id, status, reason=reason)

    async def tighten_stop(self, protection_id: str, new_stop_price: Decimal) -> None:
        """收紧止损：只允许向降低风险的方向调整。

        Raises:
            RiskRejectedError: 新止损价放宽了风险。
        """
        record = await self._repository.get_record(protection_id)
        if record is None:
            raise RiskRejectedError(f"止损保护不存在: {protection_id}")
        current = Decimal(str(record["stop_loss_price"]))
        side = str(record["position_side"])
        tighter = new_stop_price > current if side == "long" else new_stop_price < current
        if not tighter:
            raise RiskRejectedError("止损只能收紧，不能放宽")
        raw_payload = record.get("payload")
        payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
        payload_updates = (
            None
            if "initial_stop_loss_price" in payload
            else {"initial_stop_loss_price": str(current)}
        )
        await self._repository.update_record_status(
            protection_id,
            str(record["status"]),
            reason="tightened",
            stop_loss_price=new_stop_price,
            payload_updates=payload_updates,
        )

    async def save_excursion(self, protection_id: str, excursion: Mapping[str, Any]) -> None:
        """持久化保护单期间的 MFE/MAE 极值，避免服务重启后丢失。"""
        record = await self._repository.get_record(protection_id)
        if record is None:
            return
        await self._repository.update_record_status(
            protection_id,
            str(record["status"]),
            payload_updates={"excursion": dict(excursion)},
        )

    async def mark_t1_triggered(
        self,
        protection_id: str,
        *,
        new_stop_price: Decimal,
        new_take_profit_price: Decimal | None,
    ) -> None:
        """记录 T1 分批止盈已完成，同步推保本止损并将目标切换至 T2。"""
        record = await self._repository.get_record(protection_id)
        if record is None:
            raise RiskRejectedError(f"止损保护不存在: {protection_id}")
        current = Decimal(str(record["stop_loss_price"]))
        side = str(record["position_side"])
        effective_stop = (
            max(current, new_stop_price) if side == "long" else min(current, new_stop_price)
        )
        await self._repository.update_record_status(
            protection_id,
            str(record["status"]),
            reason="t1_partial_breakeven",
            stop_loss_price=effective_stop,
            take_profit_price=new_take_profit_price,
            update_take_profit=True,
            payload_updates={"t1_triggered": True},
        )

    async def active_protections(self) -> list[StopProtection]:
        """读取需要恢复监控的止损保护。"""
        return await self._repository.active_protections()

    async def latest_protection(self, strategy_id: str) -> StopProtection | None:
        """读取策略最近一条止损保护。"""
        return await self._repository.latest_protection(strategy_id)

    async def record_early_stop(
        self,
        *,
        strategy_id: str,
        symbol: str,
        position_side: str,
        reason: str,
        payload: Mapping[str, Any] | None = None,
    ) -> str:
        """记录 AI 提前止损事件。"""
        return await self._repository.add_record(
            RiskRecordType.EARLY_STOP,
            status="requested",
            strategy_id=strategy_id,
            symbol=symbol,
            position_side=position_side,
            reason=reason,
            payload=payload,
        )


__all__ = [
    "RiskManager",
]


def __getattr__(name: str) -> Any:
    if name == "StopLossMonitor":
        from astra_trade.backend.modules.trading.job import StopLossMonitor

        return StopLossMonitor
    if name == "stop_distance_for_config":
        from astra_trade.backend.modules.trading.common import stop_distance_for_config

        return stop_distance_for_config
    raise AttributeError(name)
