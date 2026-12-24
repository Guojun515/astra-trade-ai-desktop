"""风控检查、止损保护与监控测试。"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.trading.repository.risk_repository import RiskRepository
from astra_trade.backend.modules.trading.service.risk_service import RiskManager, StopLossMonitor
from astra_trade.common.domain.errors import RiskRejectedError
from astra_trade.common.domain.risk import (
    ProtectionSource,
    ProtectionStatus,
    RiskConfig,
    RiskConfigError,
    RiskRecordType,
    TakeProfitMode,
)
from astra_trade.common.domain.trading import (
    AccountSnapshot,
    OrderRequest,
    OrderSide,
    OrderType,
    PositionSide,
    PositionSnapshot,
)


def open_request(**overrides: object) -> OrderRequest:
    """构造带止损的开仓请求。"""
    data: dict[str, object] = {
        "symbol": "BTC-USDT",
        "side": OrderSide.BUY,
        "volume": Decimal("2"),
        "order_type": OrderType.MARKET,
        "position_side": PositionSide.LONG,
        "strategy_id": "str_1",
        "idempotency_key": "open-1",
        "stop_loss_price": Decimal("90"),
        "price": None,
        "leverage": 2,
        "notional": Decimal("200"),
    }
    data.update(overrides)
    return OrderRequest(**data)  # type: ignore[arg-type]


def account(available: str = "1000") -> AccountSnapshot:
    """构造账户快照。"""
    return AccountSnapshot(
        currency="USDT",
        equity=Decimal("2000"),
        available=Decimal(available),
        margin=Decimal("200"),
        unrealized_pnl=Decimal("0"),
        updated_at_ms=1,
    )


async def build(
    session_factory: async_sessionmaker[AsyncSession],
    **config: object,
) -> tuple[RiskRepository, RiskManager]:
    """构造启用交易的风控管理器。"""
    repository = RiskRepository(session_factory)
    defaults: dict[str, object] = {
        "enable_trading": True,
        "max_leverage": 10,
        "max_position_amount": Decimal("1000"),
        "max_total_position_amount": Decimal("5000"),
        "atr_multiplier": Decimal("2"),
    }
    defaults.update(config)
    await repository.save_config(RiskConfig(**defaults))  # type: ignore[arg-type]
    return repository, RiskManager(repository)


async def test_disabled_trading_rejects(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证系统交易开关关闭时拒绝开仓。"""
    repository = RiskRepository(session_factory)
    risk = RiskManager(repository)
    decision = await risk.evaluate(open_request(), account=account(), positions=[])
    assert decision.approved is False
    assert "交易开关" in decision.reason


async def test_global_stop_allows_reduce_only(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证全局停止拒绝开仓，但允许减仓。"""
    _, risk = await build(session_factory, global_stop=True)
    rejected = await risk.evaluate(open_request(), account=account(), positions=[])
    assert rejected.approved is False
    assert "全局停止" in rejected.reason

    reduce = open_request(reduce_only=True, stop_loss_price=None, notional=Decimal("10"))
    decision = await risk.evaluate(reduce, account=account(), positions=[])
    assert decision.approved is True


async def test_open_requires_stop_loss_and_strategy(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证缺少止损或策略绑定时拒绝开仓。"""
    _, risk = await build(session_factory)
    no_stop = open_request(stop_loss_price=None, notional=Decimal("200"))
    decision = await risk.evaluate(no_stop, account=account(), positions=[])
    assert decision.approved is False
    assert "止损" in decision.reason

    no_strategy = open_request(strategy_id=None, notional=Decimal("200"))
    decision = await risk.evaluate(no_strategy, account=account(), positions=[])
    assert decision.approved is False
    assert "策略" in decision.reason


def _grid_open_metadata(stop_price: object = "90") -> dict[str, object]:
    """构造网格开仓单元数据，与 ``EngineGridPort.place`` 保持一致。"""
    return {
        "grid_order": True,
        "grid_overall_stop_price": stop_price,
        "grid_mode": "NEUTRAL",
        "grid_level": 3,
    }


async def test_grid_order_uses_overall_stop_as_protection(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """网格单层订单没有逐单止损价，必须认可整体止损元数据。

    网格引擎只在启动后监控 ``overall_stop_price``，不会给每一层写
    ``stop_loss_price``；若风控不认这份口径，就会出现「预检通过、启动被拒」。
    """
    _, risk = await build(session_factory)
    decision = await risk.evaluate(
        open_request(stop_loss_price=None, metadata=_grid_open_metadata()),
        account=account(),
        positions=[],
    )
    assert decision.approved is True
    assert dict(decision.checks)["stop_loss_configured"] is True


async def test_grid_metadata_cannot_bypass_stop_check(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """非法止损元数据或非网格订单不能绕过止损检查。"""
    _, risk = await build(session_factory)
    for bad_stop in ("", "0", "-1", "abc", None):
        decision = await risk.evaluate(
            open_request(stop_loss_price=None, metadata=_grid_open_metadata(bad_stop)),
            account=account(),
            positions=[],
        )
        assert decision.approved is False
        assert "止损" in decision.reason

    not_grid = open_request(
        stop_loss_price=None,
        metadata={"grid_overall_stop_price": "90"},
    )
    decision = await risk.evaluate(not_grid, account=account(), positions=[])
    assert decision.approved is False
    assert "止损" in decision.reason


async def test_grid_order_uses_both_side_margin_requirement(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """网格单层订单的保证金按整网双边需求校验，而不是只看这一格。

    中性网格在参考价上下同时挂单，买卖两侧都要占用保证金；若只按单格
    ``notional / leverage`` 校验，预检会放行一个账户根本承接不了的网格，
    随后交易所按 1047（可用保证金不足）逐条拒单。
    """
    _, risk = await build(session_factory)
    metadata = {
        **_grid_open_metadata(),
        # 单格名义 200 / 2x = 100 保证金，账户可用 150 本可通过；
        # 但整网双边需要 400，必须拒绝。
        "grid_required_margin": "400",
    }
    decision = await risk.evaluate(
        open_request(metadata=metadata),
        account=account("150"),
        positions=[],
    )
    assert decision.approved is False
    assert dict(decision.checks)["available_margin"] is False
    assert "400" in decision.reason


async def test_grid_order_approved_when_both_side_margin_fits(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """整网双边保证金在可用额度内时正常放行。"""
    _, risk = await build(session_factory)
    decision = await risk.evaluate(
        open_request(metadata={**_grid_open_metadata(), "grid_required_margin": "120"}),
        account=account("150"),
        positions=[],
    )
    assert decision.approved is True
    assert dict(decision.checks)["available_margin"] is True


async def test_non_grid_order_ignores_grid_margin_metadata(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """非网格订单没有整网概念，仍按自身名义金额计算保证金。"""
    _, risk = await build(session_factory)
    decision = await risk.evaluate(
        open_request(metadata={"grid_required_margin": "999999"}),
        account=account("150"),
        positions=[],
    )
    # 单笔 200 / 2x = 100 <= 150，放行。
    assert decision.approved is True


async def test_limits_leverage_order_position_and_margin(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证杠杆、单策略仓位、总名义额度与保证金限制；单笔不再降额。"""
    _, risk = await build(
        session_factory,
        max_leverage=3,
        max_position_amount=Decimal("300"),
        max_total_position_amount=Decimal("500"),
    )
    too_much_leverage = await risk.evaluate(
        open_request(leverage=5), account=account(), positions=[]
    )
    assert too_much_leverage.approved is False
    assert "杠杆" in too_much_leverage.reason

    # 不再有单笔上限：只要不超过单策略最大名义仓位即可直接放行。
    approved = await risk.evaluate(
        open_request(notional=Decimal("280")), account=account(), positions=[]
    )
    assert approved.approved is True
    assert approved.adjusted_request is None

    position = PositionSnapshot(
        symbol="BTC-USDT",
        position_side=PositionSide.LONG,
        margin_mode="cross",
        volume=Decimal("4"),
        available=Decimal("4"),
        entry_price=Decimal("100"),
        mark_price=Decimal("100"),
        unrealized_pnl=Decimal("0"),
        leverage=3,
    )
    over_position = await risk.evaluate(
        open_request(notional=Decimal("200")),
        account=account(),
        positions=[position],
    )
    assert over_position.approved is False
    assert "持仓金额" in over_position.reason

    low_margin = await risk.evaluate(
        open_request(notional=Decimal("200")),
        account=account("10"),
        positions=[],
    )
    assert low_margin.approved is False
    assert "保证金" in low_margin.reason


async def test_reverse_probe_config_round_trip(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """反向研判配置可落库并回读。"""
    repository = RiskRepository(session_factory)
    saved = await repository.save_config(
        RiskConfig(
            enable_trading=True,
            reverse_probe_enabled=True,
            reverse_min_confidence=Decimal("0.75"),
            reverse_cooldown_seconds=600,
        )
    )

    assert saved.reverse_probe_enabled is True
    assert saved.reverse_min_confidence == Decimal("0.75")
    assert saved.reverse_cooldown_seconds == 600

    loaded = await repository.get_config()
    assert loaded.reverse_probe_enabled is True
    assert loaded.reverse_min_confidence == Decimal("0.75")
    assert loaded.reverse_cooldown_seconds == 600


def test_reverse_probe_config_mapping_and_validation() -> None:
    """反向研判字段支持字典往返，越界值被拒绝。"""
    config = RiskConfig.from_mapping(
        {
            "reverse_probe_enabled": "true",
            "reverse_min_confidence": "0.8",
            "reverse_cooldown_seconds": "120",
        }
    )

    assert config.reverse_probe_enabled is True
    assert config.reverse_min_confidence == Decimal("0.8")
    assert config.reverse_cooldown_seconds == 120

    payload = config.to_dict()
    assert payload["reverse_probe_enabled"] is True
    assert payload["reverse_min_confidence"] == "0.8"
    assert payload["reverse_cooldown_seconds"] == 120

    with pytest.raises(RiskConfigError):
        RiskConfig(reverse_min_confidence=Decimal("1.5"))
    with pytest.raises(RiskConfigError):
        RiskConfig(reverse_cooldown_seconds=-1)


async def test_symbol_override_applies_to_same_symbol_only(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """币种覆盖只影响该交易对的单策略最大名义仓位。"""
    repository, risk = await build(session_factory)
    await repository.save_override("BTC-USDT", {"max_position_amount": "100"})

    btc = await risk.evaluate(
        open_request(notional=Decimal("200")), account=account(), positions=[]
    )
    eth = await risk.evaluate(
        open_request(symbol="ETH-USDT", notional=Decimal("200")),
        account=account(),
        positions=[],
    )

    assert btc.approved is False
    assert "100" in btc.reason
    assert eth.approved is True
    assert eth.adjusted_request is None


async def test_total_notional_cap_counts_all_symbols(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """总名义额度按账户全部币种持仓合计校验。"""
    _, risk = await build(
        session_factory,
        max_position_amount=Decimal("300"),
        max_total_position_amount=Decimal("500"),
    )
    eth_position = PositionSnapshot(
        symbol="ETH-USDT",
        position_side=PositionSide.LONG,
        margin_mode="cross",
        volume=Decimal("3"),
        available=Decimal("3"),
        entry_price=Decimal("100"),
        mark_price=Decimal("100"),
        unrealized_pnl=Decimal("0"),
        leverage=3,
    )

    rejected = await risk.evaluate(
        open_request(notional=Decimal("250")),
        account=account(),
        positions=[eth_position],
    )
    assert rejected.approved is False
    assert "总名义额度" in rejected.reason

    approved = await risk.evaluate(
        open_request(notional=Decimal("150")),
        account=account(),
        positions=[eth_position],
    )
    assert approved.approved is True


async def test_order_not_capped_by_single_order_limit(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """已删除单笔下单上限：大额单笔只要不超单策略仓位与总额度即直接放行。"""
    _, risk = await build(session_factory)

    decision = await risk.evaluate(
        open_request(volume=Decimal("8"), notional=Decimal("800")),
        account=account(),
        positions=[],
    )
    assert decision.approved is True
    assert decision.adjusted_request is None
    checks = dict(decision.checks)
    assert "max_order_amount" not in checks
    assert checks["max_position_amount"] is True
    assert checks["max_total_position_amount"] is True

    effective = await risk.check(
        open_request(volume=Decimal("8"), notional=Decimal("800")),
        account=account(),
        positions=[],
    )
    assert effective.volume == Decimal("8")
    assert effective.notional == Decimal("800")


async def test_symbol_override_atr_used_by_protection(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """止损保护按币种覆盖的 ATR 倍数计算。"""
    repository, risk = await build(session_factory)
    await repository.save_override("BTC-USDT", {"atr_multiplier": "3"})

    protection = await risk.create_protection(
        strategy_id="str_1",
        symbol="BTC-USDT",
        position_side="long",
        entry_price=Decimal("100"),
        atr=Decimal("5"),
    )

    assert protection.atr_multiplier == Decimal("3")
    assert protection.stop_loss_price == Decimal("85")


async def test_approved_request_records_check(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证通过后写入风控记录。"""
    repository, risk = await build(session_factory)
    await risk.check(open_request(), account=account(), positions=[])
    records = await repository.list_records(record_type=RiskRecordType.CHECK)
    assert records and records[0]["status"] == "approved"


async def test_update_config_cannot_disable_stop_loss(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证运行风控不能关闭强制止损。"""
    _, risk = await build(session_factory)
    current = await risk.config()
    with pytest.raises(RiskRejectedError):
        await risk.update_config(current.with_changes(stop_loss_enabled=False))


async def test_create_and_tighten_protection(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证止损保护计算与只收紧不放宽。"""
    repository, risk = await build(
        session_factory,
        take_profit_mode=TakeProfitMode.MANUAL,
        take_profit=Decimal("20"),
    )
    protection = await risk.create_protection(
        strategy_id="str_1",
        symbol="BTC-USDT",
        position_side="long",
        entry_price=Decimal("100"),
        atr=Decimal("5"),
        take_profit_price_value=Decimal("120"),
        source=ProtectionSource.LOCAL,
    )
    assert protection.stop_loss_price == Decimal("90")
    assert protection.take_profit_price == Decimal("120")
    await risk.confirm_protection(protection.protection_id)
    active = await repository.active_protections()
    assert len(active) == 1
    assert active[0].status is ProtectionStatus.ACTIVE

    await risk.tighten_stop(protection.protection_id, Decimal("95"))
    record = await repository.get_record(protection.protection_id)
    assert record is not None
    assert Decimal(str(record["stop_loss_price"])) == Decimal("95")

    with pytest.raises(RiskRejectedError):
        await risk.tighten_stop(protection.protection_id, Decimal("89"))


async def test_protection_does_not_apply_global_take_profit(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """人工策略未传止盈价时，不自动套用风控管理的固定止盈。"""
    _, risk = await build(
        session_factory,
        take_profit_mode=TakeProfitMode.MANUAL,
        take_profit=Decimal("20"),
    )
    protection = await risk.create_protection(
        strategy_id="str_1",
        symbol="BTC-USDT",
        position_side="long",
        entry_price=Decimal("100"),
        atr=Decimal("5"),
    )
    assert protection.take_profit_price is None


class FakeEngine:
    """止损监控测试用交易引擎。"""

    def __init__(self, position: PositionSnapshot) -> None:
        self._position = position
        self.closed: list[dict[str, object]] = []

    async def positions(self) -> list[PositionSnapshot]:
        return [self._position]

    async def close_position(self, **kwargs: object) -> object:
        self.closed.append(kwargs)
        return object()


class FakePrices:
    """固定价格来源。"""

    def __init__(self, price: Decimal) -> None:
        self.value = price

    async def price(self, symbol: str) -> Decimal:
        return self.value


async def test_stop_loss_monitor_triggers_close(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证价格触发后执行平仓并更新保护状态。"""
    repository, risk = await build(session_factory)
    protection = await risk.create_protection(
        strategy_id="str_1",
        symbol="BTC-USDT",
        position_side="long",
        entry_price=Decimal("100"),
        atr=Decimal("5"),
    )
    await risk.confirm_protection(protection.protection_id)
    position = PositionSnapshot(
        symbol="BTC-USDT",
        position_side=PositionSide.LONG,
        margin_mode="cross",
        volume=Decimal("2"),
        available=Decimal("2"),
        entry_price=Decimal("100"),
        mark_price=Decimal("89"),
        unrealized_pnl=Decimal("-22"),
        leverage=2,
    )
    engine = FakeEngine(position)
    monitor = StopLossMonitor(engine, risk, FakePrices(Decimal("89")))
    await monitor.restore()

    triggered = await monitor.check_once()

    assert triggered == [protection.protection_id]
    assert engine.closed
    assert engine.closed[0]["idempotency_key"]
    record = await repository.get_record(protection.protection_id)
    assert record is not None
    assert record["status"] == ProtectionStatus.TRIGGERED.value


async def test_active_strategies_count_toward_total_cap(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """未成交的在运行策略同样占用总名义额度，但同策略内部订单不重复计数。"""
    _, risk = await build(
        session_factory,
        max_position_amount=Decimal("1000"),
        max_total_position_amount=Decimal("1500"),
    )
    active_eth = {
        "strategy_id": "str_eth",
        "symbol": "ETH-USDT",
        "status": "running",
        "notional": "1000",
    }

    rejected = await risk.evaluate(
        open_request(symbol="BTC-USDT", volume=Decimal("6"), notional=Decimal("600")),
        account=account(available=Decimal("5000")),
        positions=[],
        active_strategies=[active_eth],
    )
    assert rejected.approved is False
    assert dict(rejected.checks)["max_total_position_amount"] is False

    own_order = await risk.evaluate(
        open_request(
            symbol="ETH-USDT",
            strategy_id="str_eth",
            volume=Decimal("4"),
            notional=Decimal("400"),
        ),
        account=account(available=Decimal("5000")),
        positions=[],
        active_strategies=[active_eth],
    )
    assert own_order.approved is True


async def test_guard_strategy_start_rejects_when_active_strategies_exceed_total_cap(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """启动策略时在运行策略总占用超过总名义上限应被拒绝。"""
    _, risk = await build(
        session_factory,
        max_position_amount=Decimal("1000"),
        max_total_position_amount=Decimal("1500"),
    )
    active_eth = {
        "strategy_id": "str_eth",
        "symbol": "ETH-USDT",
        "status": "running",
        "notional": "1000",
    }

    with pytest.raises(RiskRejectedError, match="总名义上限"):
        await risk.guard_strategy_start(
            strategy_id="str_btc",
            symbol="BTC-USDT",
            position_side="long",
            strategy_notional=Decimal("600"),
            active_strategies=[active_eth],
        )


async def test_stop_loss_monitor_breakeven_and_trailing_long(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """多单浮盈达标后自动移至保本位、随高点追踪锁利、回撤不放宽并在回落触及时平仓。"""
    repository, risk = await build(
        session_factory,
        trailing_stop_enabled=True,
        breakeven_trigger_atr=Decimal("1.0"),
        breakeven_fee_buffer=Decimal("0.001"),
        trailing_stop_atr=Decimal("1.0"),
    )
    protection = await risk.create_protection(
        strategy_id="str_trail_long",
        symbol="BTC-USDT",
        position_side="long",
        entry_price=Decimal("100"),
        atr=Decimal("2"),
        atr_multiplier=Decimal("2"),
        note="direct initial protection",
    )
    await risk.confirm_protection(protection.protection_id)

    position = PositionSnapshot(
        symbol="BTC-USDT",
        position_side=PositionSide.LONG,
        margin_mode="cross",
        volume=Decimal("2"),
        available=Decimal("2"),
        entry_price=Decimal("100"),
        mark_price=Decimal("101"),
        unrealized_pnl=Decimal("2"),
        leverage=2,
    )
    engine = FakeEngine(position)
    prices = FakePrices(Decimal("101"))
    monitor = StopLossMonitor(engine, risk, prices)

    # 1. 未达 1.0 * ATR（102）：止损保持 96，且 check_once 自动同步新建保护。
    assert await monitor.check_once() == []
    latest = await risk.latest_protection("str_trail_long")
    assert latest is not None and latest.stop_loss_price == Decimal("96")

    # 2. 达到 102：触发保本，止损收紧到 100 * 1.001 = 100.1。
    prices.value = Decimal("102")
    assert await monitor.check_once() == []
    latest = await risk.latest_protection("str_trail_long")
    assert latest is not None
    assert abs(latest.stop_loss_price - Decimal("100.1")) < Decimal("1e-9")

    # 3. 冲高到 106：移动追踪止损上移至 106 - 2 = 104。
    prices.value = Decimal("106")
    assert await monitor.check_once() == []
    latest = await risk.latest_protection("str_trail_long")
    assert latest is not None and latest.stop_loss_price == Decimal("104")

    # 4. 小幅回落到 105：止损只收紧不放宽，仍维持 104。
    prices.value = Decimal("105")
    assert await monitor.check_once() == []
    latest = await risk.latest_protection("str_trail_long")
    assert latest is not None and latest.stop_loss_price == Decimal("104")

    # 5. 跌破 104：本地触发止损平仓并锁定盈利。
    prices.value = Decimal("104")
    triggered = await monitor.check_once()
    assert triggered == [protection.protection_id]
    assert len(engine.closed) == 1
    record = await repository.get_record(protection.protection_id)
    assert record is not None and record["status"] == ProtectionStatus.TRIGGERED.value


async def test_stop_loss_monitor_trailing_short_and_skips_grid(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """空单浮盈同样触发保本与下移追踪；网格整体止损记录不做保本收紧。"""
    _, risk = await build(
        session_factory,
        trailing_stop_enabled=True,
        breakeven_trigger_atr=Decimal("1.0"),
        breakeven_fee_buffer=Decimal("0.001"),
        trailing_stop_atr=Decimal("1.0"),
    )
    short_prot = await risk.create_protection(
        strategy_id="str_trail_short",
        symbol="ETH-USDT",
        position_side="short",
        entry_price=Decimal("100"),
        atr=Decimal("2"),
        atr_multiplier=Decimal("2"),
        note="direct initial protection",
    )
    await risk.confirm_protection(short_prot.protection_id)

    grid_prot = await risk.create_protection(
        strategy_id="str_grid_skip",
        symbol="SOL-USDT",
        position_side="long",
        entry_price=Decimal("100"),
        atr=Decimal("2"),
        atr_multiplier=Decimal("2"),
        note="grid overall stop",
    )
    await risk.confirm_protection(grid_prot.protection_id, note="网格整体止损（本地监控）")

    class SymbolPrices:
        async def price(self, symbol: str) -> Decimal:
            return Decimal("95") if symbol == "ETH-USDT" else Decimal("105")

    engine = FakeEngine(
        PositionSnapshot(
            symbol="ETH-USDT",
            position_side=PositionSide.SHORT,
            margin_mode="cross",
            volume=Decimal("1"),
            available=Decimal("1"),
            entry_price=Decimal("100"),
            mark_price=Decimal("95"),
            unrealized_pnl=Decimal("5"),
            leverage=2,
        )
    )
    monitor = StopLossMonitor(engine, risk, SymbolPrices())
    assert await monitor.check_once() == []

    latest_short = await risk.latest_protection("str_trail_short")
    assert latest_short is not None and latest_short.stop_loss_price == Decimal("97")

    latest_grid = await risk.latest_protection("str_grid_skip")
    assert latest_grid is not None and latest_grid.stop_loss_price == Decimal("96")


async def test_risk_config_trailing_stop_roundtrip(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """保本与移动追踪止损配置可正确持久化并读取。"""
    repository, _ = await build(
        session_factory,
        trailing_stop_enabled=False,
        breakeven_trigger_atr=Decimal("1.5"),
        breakeven_fee_buffer=Decimal("0.002"),
        trailing_stop_atr=Decimal("0.8"),
    )
    loaded = await repository.get_config()
    assert loaded.trailing_stop_enabled is False
    assert abs(loaded.breakeven_trigger_atr - Decimal("1.5")) < Decimal("1e-9")
    assert abs(loaded.breakeven_fee_buffer - Decimal("0.002")) < Decimal("1e-9")
    assert abs(loaded.trailing_stop_atr - Decimal("0.8")) < Decimal("1e-9")
    assert abs((loaded.take_profit_atr_multiplier or Decimal("0")) - Decimal("4.0")) < Decimal(
        "1e-9"
    )
