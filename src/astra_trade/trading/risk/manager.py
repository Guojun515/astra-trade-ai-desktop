"""风控检查链与强制止损管理。

风控独立于 Agent 在线状态：Trading Worker 在每次下单、每次监控循环中
直接调用本模块，不依赖 Agent 决策。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, Protocol

import structlog

from astra_trade.common.ids import new_id
from astra_trade.common.money import money_text
from astra_trade.market.indicators.atr import stop_distance, stop_loss_price
from astra_trade.trading.domain import (
    AccountSnapshot,
    OrderRequest,
    PositionSide,
    PositionSnapshot,
)
from astra_trade.trading.errors import RiskRejectedError
from astra_trade.trading.risk.config import (
    ProtectionSource,
    ProtectionStatus,
    RiskConfig,
    RiskDecision,
    RiskRecordType,
    StopProtection,
)
from astra_trade.trading.risk.limits import reduce_to_order_cap

if TYPE_CHECKING:
    # 仅在类型检查时导入：仓储模块反向引用风控配置，运行时导入会形成环。
    from astra_trade.storage.repositories.risk import RiskRepository

logger = structlog.get_logger(__name__)


class PriceProvider(Protocol):
    """止损/止盈监控所需的价格来源。"""

    async def price(self, symbol: str) -> Decimal:
        """返回交易对最新价格。"""
        ...


class RiskManager:
    """风控检查链、止损保护与全局停止。"""

    def __init__(
        self,
        repository: RiskRepository,
        config: RiskConfig | None = None,
        *,
        freshness: Any | None = None,
    ) -> None:
        """绑定仓储与初始配置。

        Args:
            repository: 风控仓储。
            config: 可选的进程内配置；为空时从仓储读取。
            freshness: 可选的行情新鲜度守卫（Java 版 MarketFreshnessGuard 等价物）；
                提供时行情陈旧的品种拒绝新开仓。
        """
        self._repository = repository
        self.freshness = freshness
        self._config = config
        self._last_decision = RiskDecision(approved=True)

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

        这是 :class:`astra_trade.trading.engine.engine.RiskGate` 的实现。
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
            payload={
                "checks": dict(decision.checks),
                **_adjustment_payload(request, decision),
            },
        )
        return decision.adjusted_request or request

    async def evaluate(
        self,
        request: OrderRequest,
        *,
        account: AccountSnapshot | None,
        positions: list[PositionSnapshot],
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
        adjusted_request: OrderRequest | None = None
        if notional is not None and notional > config.max_order_amount:
            reduced = reduce_to_order_cap(
                volume=request.volume,
                notional=notional,
                cap=config.max_order_amount,
                min_volume=_min_volume(request),
            )
            if reduced is None:
                checks.append(("max_order_amount", False))
                return RiskDecision(
                    False,
                    f"单笔金额 {money_text(notional)} 超过上限 "
                    f"{money_text(config.max_order_amount)}，且降到上限后不足最小下单量",
                    tuple(checks),
                )
            volume, notional = reduced
            adjusted_request = replace(
                request,
                volume=volume,
                notional=notional,
                metadata={
                    **dict(request.metadata),
                    "order_volume_requested": str(request.volume),
                    "order_notional_requested": str(_request_notional(request)),
                },
            )
            checks.append(("max_order_amount", True))
            checks.append(("order_amount_reduced", True))
            logger.warning(
                "risk.order_amount_reduced",
                symbol=request.symbol,
                strategy_id=request.strategy_id,
                volume_requested=str(request.volume),
                volume=str(volume),
                notional_requested=str(_request_notional(request)),
                notional=str(notional),
                max_order_amount=str(config.max_order_amount),
            )
        else:
            order_ok = notional is not None and notional <= config.max_order_amount
            checks.append(("max_order_amount", order_ok))
            if not order_ok:
                return RiskDecision(
                    False,
                    f"单笔金额 {money_text(notional or 0)} 超过上限 "
                    f"{money_text(config.max_order_amount)}",
                    tuple(checks),
                )

        assert notional is not None
        existing = sum(
            (_position_notional(item) for item in positions if item.symbol == request.symbol),
            Decimal("0"),
        )
        position_ok = existing + notional <= config.max_position_amount
        checks.append(("max_position_amount", position_ok))
        if not position_ok:
            return RiskDecision(
                False,
                f"持仓金额 {money_text(existing + notional)} 超过上限 "
                f"{money_text(config.max_position_amount)}",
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
            adjusted_request=adjusted_request,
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
    ) -> None:
        """策略启动前的强制检查。

        Raises:
            RiskRejectedError: 未启用止损、全局停止或配置非法。
        """
        config = await self.config_for(symbol)
        if not config.stop_loss_enabled:
            raise RiskRejectedError("未配置有效止损，策略不能启动")
        if not config.enable_trading:
            raise RiskRejectedError("系统交易开关未开启，策略不能启动")
        if config.global_stop:
            raise RiskRejectedError("全局停止新开仓期间不能启动策略")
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
        take_profit_price_value: Decimal | None = None,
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
            status=ProtectionStatus.PENDING,
            source=source,
            note=note,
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
        await self._repository.update_record_status(
            protection_id,
            str(record["status"]),
            reason="tightened",
            stop_loss_price=new_stop_price,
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


class StopLossMonitor:
    """本地可恢复止损监控。

    交易所原生止损不可用或无法确认时，Worker 用本监控作为兜底。
    监控循环不依赖 Agent；重启后从 ``risk_record`` 恢复 active 保护。
    """

    def __init__(
        self,
        engine: Any,
        risk: RiskManager,
        prices: PriceProvider,
    ) -> None:
        """绑定交易引擎、风控与价格来源。"""
        self._engine = engine
        self._risk = risk
        self._prices = prices
        self._protections: dict[str, StopProtection] = {}

    @property
    def protections(self) -> list[StopProtection]:
        """当前已加载的保护。"""
        return list(self._protections.values())

    async def restore(self) -> int:
        """从数据库恢复 active/pending 保护。"""
        items = await self._risk.active_protections()
        self._protections = {item.protection_id: item for item in items}
        if items:
            logger.info("risk.protections_restored", count=len(items))
        return len(items)

    async def check_once(self) -> list[str]:
        """检查一次所有保护，返回已触发平仓的保护 ID。

        触发后先记录事件，再调用统一交易引擎平仓；平仓失败时把保护标记为
        unknown，等待下一轮重试或人工处理。
        """
        triggered: list[str] = []
        for protection in list(self._protections.values()):
            if protection.status not in {ProtectionStatus.ACTIVE, ProtectionStatus.PENDING}:
                continue
            price = await self._prices.price(protection.symbol)
            if protection.should_trigger(price):
                await self._trigger(protection, price, "stop_loss")
                triggered.append(protection.protection_id)
            elif protection.should_take_profit(price):
                await self._trigger(protection, price, "take_profit")
                triggered.append(protection.protection_id)
        return triggered

    async def _trigger(
        self,
        protection: StopProtection,
        price: Decimal,
        reason: str,
    ) -> None:
        """执行止损/止盈并更新保护状态。"""
        positions = await self._engine.positions()
        position = next(
            (
                item
                for item in positions
                if item.symbol == protection.symbol
                and item.position_side.value == protection.position_side
            ),
            None,
        )
        if position is None or position.volume <= 0:
            await self._risk.mark_protection(
                protection.protection_id,
                ProtectionStatus.CLOSED,
                reason="持仓已不存在",
            )
            self._protections.pop(protection.protection_id, None)
            return

        await self._risk.mark_protection(
            protection.protection_id,
            ProtectionStatus.TRIGGERED,
            reason=f"{reason}@{price}",
        )
        try:
            await self._engine.close_position(
                symbol=protection.symbol,
                position_side=PositionSide(protection.position_side),
                volume=position.available or position.volume,
                strategy_id=protection.strategy_id,
                idempotency_key=f"stop_{protection.protection_id}_{reason}",
                reason=reason,
            )
        except Exception as exc:
            logger.exception(
                "risk.stop_close_failed",
                protection_id=protection.protection_id,
                error=str(exc),
            )
            await self._risk.mark_protection(
                protection.protection_id,
                ProtectionStatus.UNKNOWN,
                reason=f"{reason} 平仓失败: {exc}",
            )
            return
        self._protections.pop(protection.protection_id, None)


def _request_notional(request: OrderRequest) -> Decimal | None:
    """估算订单名义金额。"""
    if request.notional is not None:
        return request.notional
    if request.price is not None:
        return request.price * request.volume
    metadata_notional = request.metadata.get("notional")
    if metadata_notional is not None:
        return Decimal(str(metadata_notional))
    return None


def _grid_overall_stop(request: OrderRequest) -> Decimal | None:
    """读取网格开仓单携带的整体止损价。

    网格的止损是“策略净额”级别的概念：引擎不给每一层单独挂止损价，
    而是把 ``overall_stop_price`` 写进订单元数据，启动后由网格监控触发。
    风控必须按同一口径认可这份保护，否则会出现「预检通过、启动被拒」。
    """
    if not request.metadata.get("grid_order"):
        return None
    raw = request.metadata.get("grid_overall_stop_price")
    if raw is None or raw == "":
        return None
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return value if value > 0 else None


def _min_volume(request: OrderRequest) -> Decimal:
    """读取请求元数据里的最小下单量；缺失或非法时按 1 张处理。"""
    raw = request.metadata.get("min_volume")
    if raw is None:
        return Decimal("1")
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("1")
    return value if value > 0 else Decimal("1")


def _required_margin(request: OrderRequest, notional: Decimal, leverage: int) -> Decimal:
    """计算订单需要占用的保证金。

    网格开仓单只代表其中一格，但中性网格会在参考价上下同时挂单，买卖
    两侧都要占用保证金。调用方会把整网的双边保证金需求写进
    ``grid_required_margin``，这里优先采用，避免按单格低估一个数量级。
    """
    if leverage <= 0:
        return Decimal("0")
    raw = request.metadata.get("grid_required_margin")
    # 只有网格开仓单才认这份整网口径，避免普通订单被伪造的元数据带偏。
    if request.metadata.get("grid_order") and raw is not None and raw != "":
        try:
            value = Decimal(str(raw))
        except (InvalidOperation, TypeError, ValueError):
            value = None
        if value is not None and value > 0:
            return value
    return notional / Decimal(leverage)


def _adjustment_payload(request: OrderRequest, decision: RiskDecision) -> dict[str, Any]:
    """降额时补充审计字段，供风控记录回溯。"""
    adjusted = decision.adjusted_request
    if adjusted is None:
        return {}
    return {
        "order_volume_requested": str(request.volume),
        "order_volume_effective": str(adjusted.volume),
        "order_notional_requested": str(_request_notional(request)),
        "order_notional_effective": str(adjusted.notional),
    }


def _position_notional(position: PositionSnapshot) -> Decimal:
    """估算已有持仓名义金额。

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


def stop_distance_for_config(atr: Decimal, config: RiskConfig) -> Decimal:
    """按配置计算止损距离。"""
    return stop_distance(atr, config.atr_multiplier)


__all__ = [
    "PriceProvider",
    "RiskManager",
    "StopLossMonitor",
    "stop_distance_for_config",
]
