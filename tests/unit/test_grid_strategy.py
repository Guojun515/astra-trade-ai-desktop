"""网格计算与网格引擎测试。"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.market.common.in_memory import InMemoryMarketData
from astra_trade.backend.modules.trading.engine.grid import EngineGridPort, GridOrderRef
from astra_trade.backend.modules.trading.engine.grid.calculator import (
    calculate_grid,
    margin_requirement,
)
from astra_trade.backend.modules.trading.engine.grid.engine import GridStrategyEngine
from astra_trade.backend.modules.trading.repository.risk_repository import RiskRepository
from astra_trade.backend.modules.trading.repository.strategy_repository import StrategyRepository
from astra_trade.backend.modules.trading.repository.trading_repository import TradingRepository
from astra_trade.backend.modules.trading.service.risk_service import RiskManager
from astra_trade.common.domain.risk import RiskConfig
from astra_trade.common.domain.strategy import (
    GridConfig,
    GridMode,
    StrategyDefinition,
    StrategyMode,
    StrategyStatus,
)
from astra_trade.common.domain.trading import (
    OrderRequest,
    OrderSide,
    OrderSnapshot,
    OrderStatus,
    OrderType,
    PositionSide,
    PositionSnapshot,
    TimeInForce,
)
from astra_trade.common.utils.time import utc_now_ms


def grid_config(mode: GridMode = GridMode.NEUTRAL) -> GridConfig:
    """构造网格参数。"""
    return GridConfig(
        grid_mode=mode,
        lower_price=Decimal("90"),
        upper_price=Decimal("110"),
        grid_count=5,
        quantity_per_grid=Decimal("1"),
        contract_size=Decimal("1"),
        price_tick=Decimal("0.01"),
        stop_atr_multiplier=Decimal("2"),
        max_position_amount=Decimal("10000"),
    )


def test_neutral_grid_levels() -> None:
    """验证中性网格在参考价上下分别生成买卖格。"""
    plan = calculate_grid(grid_config(), reference_price=Decimal("100"), atr=Decimal("5"))
    assert plan.spacing == Decimal("5")
    assert [(level.price, level.side) for level in plan.levels] == [
        (Decimal("90"), "buy"),
        (Decimal("95"), "buy"),
        (Decimal("105"), "sell"),
        (Decimal("110"), "sell"),
    ]
    assert plan.overall_stop_price == Decimal("90")


def test_long_and_short_grid_levels() -> None:
    """验证做多/做空网格只生成单侧入场。"""
    long_plan = calculate_grid(
        grid_config(GridMode.LONG), reference_price=Decimal("100"), atr=Decimal("5")
    )
    assert all(level.side == "buy" for level in long_plan.levels)
    assert len(long_plan.levels) == 2

    short_plan = calculate_grid(
        grid_config(GridMode.SHORT), reference_price=Decimal("100"), atr=Decimal("5")
    )
    assert all(level.side == "sell" for level in short_plan.levels)
    assert len(short_plan.levels) == 2


def test_margin_requirement_neutral_grid_counts_both_sides() -> None:
    """中性网格两侧同时挂单，保证金需求必须按买卖合计而不是最大单侧。"""
    plan = calculate_grid(grid_config(), reference_price=Decimal("100"), atr=Decimal("5"))
    # 买单 90+95=185，卖单 105+110=215，合约面值 1。
    single = margin_requirement(plan.levels, Decimal("1"), 5, both_sides=False)
    both = margin_requirement(plan.levels, Decimal("1"), 5, both_sides=True)
    assert single == Decimal("215") / Decimal("5")
    assert both == (Decimal("185") + Decimal("215")) / Decimal("5")
    # 只按单侧估算会把需求低估近一半。
    assert both > single


def test_margin_requirement_single_side_for_directional_grid() -> None:
    """单向网格只有一侧挂单，两侧口径与单侧口径一致。"""
    plan = calculate_grid(
        grid_config(GridMode.LONG), reference_price=Decimal("100"), atr=Decimal("5")
    )
    single = margin_requirement(plan.levels, Decimal("1"), 5, both_sides=False)
    both = margin_requirement(plan.levels, Decimal("1"), 5, both_sides=True)
    assert single == both == plan.max_exposure / Decimal("5")


def test_margin_requirement_rejects_invalid_leverage() -> None:
    """杠杆非法时保证金需求按 0 处理，不抛异常。"""
    plan = calculate_grid(grid_config(), reference_price=Decimal("100"), atr=Decimal("5"))
    assert margin_requirement(plan.levels, Decimal("1"), 0) == Decimal("0")


def test_grid_budget_rejected() -> None:
    """验证网格敞口超过预算时拒绝。"""
    config = GridConfig(
        grid_mode=GridMode.LONG,
        lower_price=Decimal("90"),
        upper_price=Decimal("100"),
        grid_count=5,
        quantity_per_grid=Decimal("10"),
        max_position_amount=Decimal("100"),
    )
    try:
        calculate_grid(config, reference_price=Decimal("100"), atr=Decimal("5"))
    except Exception as exc:
        assert "预算" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("应拒绝超预算网格")


class FakeGridPort:
    """内存网格交易端口。"""

    def __init__(self) -> None:
        self.placed: list[tuple[GridOrderRef, str]] = []
        self.cancelled: list[str] = []
        self.closed: list[str] = []
        self._counter = 0

    async def place(
        self,
        strategy: StrategyDefinition,
        plan: object,
        level: object,
        *,
        purpose: str,
        idempotency_key: str,
    ) -> OrderSnapshot:
        self._counter += 1
        order = OrderSnapshot(
            local_order_id=f"grid_order_{self._counter}",
            exchange_order_id=f"ex_{self._counter}",
            idempotency_key=idempotency_key,
            client_order_id=f"c_{self._counter}",
            request_id="r",
            symbol=strategy.symbol,
            side=OrderSide.BUY if level.side == "buy" else OrderSide.SELL,
            position_side=PositionSide(level.position_side),
            order_type=OrderType.LIMIT,
            status=OrderStatus.NEW,
            price=level.price,
            volume=level.volume,
            filled_volume=Decimal("0"),
            avg_price=Decimal("0"),
            reduce_only=purpose == "exit",
            margin_mode="cross",
            time_in_force=TimeInForce.GTC,
            strategy_id=strategy.strategy_id,
            error_message=None,
            created_at_ms=1,
            updated_at_ms=1,
        )
        self.placed.append(
            (
                GridOrderRef(
                    local_order_id=order.local_order_id,
                    level_index=level.index,
                    purpose=purpose,
                    side=level.side,
                    price=level.price,
                    volume=level.volume,
                ),
                idempotency_key,
            )
        )
        return order

    async def cancel(self, local_order_id: str) -> OrderSnapshot:
        self.cancelled.append(local_order_id)
        return _empty_order(local_order_id)

    async def positions(self, symbol: str) -> list[PositionSnapshot]:
        return []

    async def close_all(self, strategy: StrategyDefinition, *, reason: str) -> list[OrderSnapshot]:
        self.closed.append(reason)
        return []


def _empty_order(local_order_id: str) -> OrderSnapshot:
    """构造撤单后的订单快照。"""
    return OrderSnapshot(
        local_order_id=local_order_id,
        exchange_order_id="",
        idempotency_key=local_order_id,
        client_order_id="",
        request_id="",
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        position_side=PositionSide.LONG,
        order_type=OrderType.LIMIT,
        status=OrderStatus.CANCELED,
        price=Decimal("1"),
        volume=Decimal("1"),
        filled_volume=Decimal("0"),
        avg_price=Decimal("0"),
        reduce_only=False,
        margin_mode="cross",
        time_in_force=TimeInForce.GTC,
        strategy_id=None,
        error_message=None,
        created_at_ms=1,
        updated_at_ms=1,
    )


async def build_grid(
    session_factory: async_sessionmaker[AsyncSession],
) -> tuple[StrategyRepository, GridStrategyEngine, FakeGridPort]:
    """构造网格测试服务。"""
    strategies = StrategyRepository(session_factory)
    risk_repository = RiskRepository(session_factory)
    await risk_repository.save_config(
        RiskConfig(
            enable_trading=True,
            max_position_amount=Decimal("10000"),
            max_total_position_amount=Decimal("10000"),
            atr_timeframe="1h",
            atr_period=14,
        )
    )
    risk = RiskManager(risk_repository)
    market = InMemoryMarketData(
        prices={"BTC-USDT": Decimal("100")},
        atrs={("BTC-USDT", "1h", 14): Decimal("5")},
    )
    port = FakeGridPort()
    order_repository = TradingRepository(session_factory)
    return (
        strategies,
        GridStrategyEngine(strategies, port, risk, market, order_repository),
        port,
    )


def grid_strategy(mode: GridMode = GridMode.NEUTRAL) -> StrategyDefinition:
    """构造网格策略定义。"""
    return StrategyDefinition(
        strategy_id="str_grid_1",
        name="BTC 网格",
        symbol="BTC-USDT",
        mode=StrategyMode.GRID,
        status=StrategyStatus.DRAFT,
        grid=grid_config(mode),
        created_at_ms=utc_now_ms(),
        updated_at_ms=utc_now_ms(),
    )


async def test_grid_start_places_orders_and_protection(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证启动后挂单、整体止损与运行状态。"""
    strategies, engine, port = await build_grid(session_factory)
    strategy = await strategies.create(grid_strategy())

    plan = await engine.start(strategy)

    assert len(port.placed) == 4
    assert len(engine.orders(strategy.strategy_id)) == 4
    assert plan.overall_stop_price == Decimal("90")
    latest = await strategies.get(strategy.strategy_id)
    assert latest is not None
    assert latest.status is StrategyStatus.RUNNING


async def test_grid_fill_replenishes_and_sets_take_profit(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证开仓成交只挂止盈，止盈成交后才在同格补开仓单。"""
    strategies, engine, port = await build_grid(session_factory)
    strategy = await strategies.create(grid_strategy())
    await engine.start(strategy)
    entry_order = engine.orders(strategy.strategy_id)[0]

    running = await strategies.get(strategy.strategy_id)
    assert running is not None
    exit_orders = await engine.on_filled(
        running,
        local_order_id=entry_order.local_order_id,
        fill_price=Decimal("90"),
    )

    assert len(exit_orders) == 1
    assert len(engine.orders(strategy.strategy_id)) == 4
    purposes = [item[0].purpose for item in port.placed]
    assert purposes.count("exit") == 1
    assert purposes.count("entry") == 4

    # 同一笔开仓成交重复回报必须幂等。
    assert (
        await engine.on_filled(
            running,
            local_order_id=entry_order.local_order_id,
            fill_price=Decimal("90"),
        )
        == []
    )
    assert len(port.placed) == 5

    # 止盈成交后才在原格补挂新的开仓单，每格始终最多 1 笔挂单。
    replenished = await engine.on_filled(
        running,
        local_order_id=exit_orders[0].local_order_id,
        fill_price=Decimal("95"),
    )
    assert len(replenished) == 1
    assert len(engine.orders(strategy.strategy_id)) == 4
    purposes = [item[0].purpose for item in port.placed]
    assert purposes.count("exit") == 1
    assert purposes.count("entry") == 5
    keys = [item[1] for item in port.placed]
    assert len(keys) == len(set(keys))


async def test_grid_exit_fill_skips_replenish_while_same_level_has_open_orders(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """同格仍有其他未完成挂单（如历史遗留多笔止盈）时不重复补开仓单。"""
    strategies, engine, port = await build_grid(session_factory)
    strategy = await strategies.create(grid_strategy())
    await engine.start(strategy)
    running = await strategies.get(strategy.strategy_id)
    assert running is not None
    # 模拟同一格同时存在两笔止盈挂单。
    engine._orders[strategy.strategy_id]["legacy_exit_1"] = GridOrderRef(
        local_order_id="legacy_exit_1",
        level_index=0,
        purpose="exit",
        side="sell",
        price=Decimal("95"),
        volume=Decimal("1"),
    )
    engine._orders[strategy.strategy_id]["legacy_exit_2"] = GridOrderRef(
        local_order_id="legacy_exit_2",
        level_index=0,
        purpose="exit",
        side="sell",
        price=Decimal("95"),
        volume=Decimal("1"),
    )
    # 先移掉该格初始 entry，只保留两笔 exit。
    initial_entry = next(
        item.local_order_id
        for item in engine.orders(strategy.strategy_id)
        if item.level_index == 0 and item.purpose == "entry"
    )
    engine._orders[strategy.strategy_id].pop(initial_entry)
    before = len(port.placed)

    first = await engine.on_filled(
        running, local_order_id="legacy_exit_1", fill_price=Decimal("95")
    )
    assert first == []
    assert len(port.placed) == before

    # 该格最后一笔止盈也成交后，才恢复补开仓单。
    second = await engine.on_filled(
        running, local_order_id="legacy_exit_2", fill_price=Decimal("95")
    )
    assert len(second) == 1
    assert port.placed[-1][0].purpose == "entry"
    assert port.placed[-1][0].level_index == 0


async def test_grid_restore_recovers_sparse_level_and_generation(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证重启后恢复完整计划、非连续 level 与订单代次。"""
    strategies, engine, _ = await build_grid(session_factory)
    strategy = await strategies.create(grid_strategy())
    await engine.start(strategy)
    trading = TradingRepository(session_factory)
    await trading.insert_order(
        OrderRequest(
            symbol="BTC-USDT",
            side=OrderSide.BUY,
            volume=Decimal("1"),
            order_type=OrderType.LIMIT,
            price=Decimal("110"),
            position_side=PositionSide.LONG,
            strategy_id=strategy.strategy_id,
        ),
        local_order_id="restored_order",
        request_id="request_restored",
        idempotency_key=f"grid_{strategy.strategy_id}_entry_4_3",
        client_order_id="client_restored",
        status=OrderStatus.NEW,
    )
    _, restored_engine, _ = await build_grid(session_factory)

    assert await restored_engine.restore(await strategies.get(strategy.strategy_id)) is True

    assert restored_engine.plans[strategy.strategy_id].levels[-1].index == 4
    orders = restored_engine.orders(strategy.strategy_id)
    assert len(orders) == 1
    assert orders[0].level_index == 4
    assert restored_engine.monitoring(strategy.strategy_id)["generation"] == 3


async def test_grid_restore_without_plan_marks_error_and_cancels(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证缺少计划时显式失败并撤销可识别的残留挂单。"""
    strategies, _, _ = await build_grid(session_factory)
    strategy = await strategies.create(grid_strategy())
    await strategies.update_status(strategy.strategy_id, StrategyStatus.RUNNING)
    trading = TradingRepository(session_factory)
    await trading.insert_order(
        OrderRequest(
            symbol="BTC-USDT",
            side=OrderSide.BUY,
            volume=Decimal("1"),
            order_type=OrderType.LIMIT,
            price=Decimal("90"),
            position_side=PositionSide.LONG,
            strategy_id=strategy.strategy_id,
        ),
        local_order_id="orphan_order",
        request_id="request_orphan",
        idempotency_key=f"grid_{strategy.strategy_id}_entry_0_1",
        client_order_id="client_orphan",
        status=OrderStatus.NEW,
    )
    _, engine, engine_port = await build_grid(session_factory)

    assert await engine.restore(await strategies.get(strategy.strategy_id)) is False

    assert engine_port.cancelled == ["orphan_order"]
    latest = await strategies.get(strategy.strategy_id)
    assert latest is not None and latest.status is StrategyStatus.ERROR
    events = await strategies.list_executions(strategy.strategy_id)
    assert events[0]["status"] == "restore_failed"


async def test_grid_port_keeps_overall_stop_out_of_order_request() -> None:
    """验证卖出网格单不会携带方向冲突的订单级止损价。"""
    strategy = grid_strategy()
    assert strategy.grid is not None
    plan = calculate_grid(strategy.grid, reference_price=Decimal("100"), atr=Decimal("5"))
    level = next(item for item in plan.levels if item.side == "sell")

    class CapturingTrading:
        async def open_position(self, request: OrderRequest) -> OrderSnapshot:
            assert request.stop_loss_price is None
            assert request.metadata["grid_overall_stop_price"] == "90"
            return _empty_order("order_1")

    await EngineGridPort(CapturingTrading()).place(  # type: ignore[arg-type]
        strategy, plan, level, purpose="entry", idempotency_key="grid_key"
    )


async def test_manual_close_full_grid_position_stops_grid_and_closes_signal(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """手动全平网格持仓应撤销挂单、停止策略并收口关联信号。"""
    from types import SimpleNamespace

    import astra_trade.backend.modules.trading.service.query_service as query_service
    from astra_trade.backend.modules.trading.engine.dispatcher import StrategyEngine

    strategies, engine, port = await build_grid(session_factory)

    class _Signals:
        def __init__(self) -> None:
            self.closed_strategies: list[tuple[str, str]] = []

        async def transition_status(self, *_args: object, **_kwargs: object) -> bool:
            return True

        async def close_signals_for_strategy(
            self, strategy_id: str, *, new_status: str = "closed"
        ) -> int:
            self.closed_strategies.append((strategy_id, new_status))
            return 1

    signals = _Signals()
    engine._signal_status = signals  # type: ignore[assignment]
    strategy = await strategies.create(grid_strategy(GridMode.LONG))
    await engine.start(strategy)

    class _TradingView:
        async def positions(self) -> list[PositionSnapshot]:
            return [
                PositionSnapshot(
                    symbol="BTC-USDT",
                    position_side=PositionSide.LONG,
                    margin_mode="cross",
                    volume=Decimal("1"),
                    available=Decimal("1"),
                    entry_price=Decimal("100"),
                    mark_price=Decimal("100"),
                    unrealized_pnl=Decimal("0"),
                    leverage=2,
                )
            ]

        async def close_position(self, **_kwargs: object) -> object:
            raise AssertionError("全平应走策略退出链路而非裸平仓单")

    dispatcher = StrategyEngine(strategies, None, engine, None, None)  # type: ignore[arg-type]
    account = SimpleNamespace(
        trading=_TradingView(),
        strategy_repository=strategies,
        strategies=dispatcher,
        risk=SimpleNamespace(),
        grid=engine,
        signal_status=signals,
    )
    runtime = SimpleNamespace(account=lambda _key=None: account)
    result = await query_service.close_position(  # type: ignore[attr-defined]
        runtime,
        None,
        {"symbol": "BTC-USDT", "position_side": "long", "volume": "1"},
    )

    assert result["strategy_ids"] == [strategy.strategy_id]
    assert "close:manual_ui" in port.closed
    assert port.cancelled
    latest = await strategies.get(strategy.strategy_id)
    assert latest is not None and latest.status is StrategyStatus.STOPPED
    assert (strategy.strategy_id, "closed") in signals.closed_strategies
    events = await strategies.list_executions(strategy.strategy_id)
    closed_ev = next(item for item in events if item["event_type"] == "position_closed")
    payload = closed_ev["payload"]
    assert payload["exit_cause"] == "manual"
    assert payload["mfe_r"] is not None
    assert payload["mae_r"] is not None


async def test_grid_overall_stop_cancels_and_exits(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证整体止损先撤单再平仓。"""
    strategies, engine, port = await build_grid(session_factory)
    strategy = await strategies.create(grid_strategy())
    await engine.start(strategy)

    triggered = await engine.check_overall_stop(
        await strategies.get(strategy.strategy_id), price=Decimal("80")
    )

    assert triggered is True
    assert len(port.cancelled) == 4
    assert port.closed
    latest = await strategies.get(strategy.strategy_id)
    assert latest is not None
    assert latest.status is StrategyStatus.STOPPED


async def test_neutral_grid_overall_stop_above_midpoint_uses_short_side(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """中性网格参考价高于区间中点时，整体止损方向与保护记录必须为 short。"""
    strategies = StrategyRepository(session_factory)
    risk_repository = RiskRepository(session_factory)
    await risk_repository.save_config(
        RiskConfig(
            enable_trading=True,
            max_position_amount=Decimal("10000"),
            max_total_position_amount=Decimal("10000"),
            atr_timeframe="1h",
            atr_period=14,
        )
    )
    risk = RiskManager(risk_repository)
    market = InMemoryMarketData(
        prices={"BTC-USDT": Decimal("101")},
        atrs={("BTC-USDT", "1h", 14): Decimal("5")},
    )
    port = FakeGridPort()
    engine = GridStrategyEngine(strategies, port, risk, market, TradingRepository(session_factory))
    strategy = await strategies.create(grid_strategy(GridMode.NEUTRAL))

    plan = await engine.start(strategy)
    running = await strategies.get(strategy.strategy_id)
    assert running is not None
    assert plan.overall_stop_price == Decimal("111")
    assert plan.stop_side == "short"

    protection = await risk.latest_protection(strategy.strategy_id)
    assert protection is not None
    assert protection.position_side == "short"

    # 现价低于上方止损价 111 时不能误触发；触及或上穿 111 时才止损退出。
    assert await engine.check_overall_stop(running, price=Decimal("100")) is False
    assert await engine.check_overall_stop(running, price=Decimal("111")) is True
    assert len(port.cancelled) == len(plan.levels) == 5
    assert port.closed
    latest = await strategies.get(strategy.strategy_id)
    assert latest is not None
    assert latest.status is StrategyStatus.STOPPED


async def test_grid_stop_and_exit_records_real_fill_pnl_and_fee(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """网格退出必须从 trade_fill 汇总真实手续费与盈亏，不再硬编码为 None。"""
    from dataclasses import replace

    from astra_trade.common.domain.trading import FillSnapshot

    strategies = StrategyRepository(session_factory)
    trading_repo = TradingRepository(session_factory)
    risk_repository = RiskRepository(session_factory)
    await risk_repository.save_config(
        RiskConfig(
            enable_trading=True,
            max_position_amount=Decimal("10000"),
            max_total_position_amount=Decimal("10000"),
            atr_timeframe="1h",
            atr_period=14,
        )
    )
    risk = RiskManager(risk_repository)
    market = InMemoryMarketData(
        prices={"BTC-USDT": Decimal("100")},
        atrs={("BTC-USDT", "1h", 14): Decimal("5")},
    )
    close_order_1 = replace(
        _empty_order("ord_grid_close_1"),
        status=OrderStatus.FILLED,
        avg_price=Decimal("92"),
        filled_volume=Decimal("1"),
    )
    close_order_2 = replace(
        _empty_order("ord_grid_close_2"),
        status=OrderStatus.FILLED,
        avg_price=Decimal("91"),
        filled_volume=Decimal("2"),
    )

    class _ClosingGridPort(FakeGridPort):
        async def close_all(
            self, strategy: StrategyDefinition, *, reason: str
        ) -> list[OrderSnapshot]:
            self.closed.append(reason)
            return [close_order_1, close_order_2]

    engine = GridStrategyEngine(strategies, _ClosingGridPort(), risk, market, trading_repo)
    strategy = await strategies.create(grid_strategy(GridMode.LONG))
    await engine.start(strategy)
    await trading_repo.insert_order(
        OrderRequest(
            symbol="BTC-USDT",
            side=OrderSide.SELL,
            volume=Decimal("1"),
            order_type=OrderType.MARKET,
            position_side=PositionSide.LONG,
            reduce_only=True,
            strategy_id=strategy.strategy_id,
            idempotency_key="grid_close_1",
        ),
        local_order_id="ord_grid_close_1",
        request_id="req_gc_1",
        idempotency_key="grid_close_1",
        client_order_id="gc1",
        now_ms=1000,
    )
    await trading_repo.insert_order(
        OrderRequest(
            symbol="BTC-USDT",
            side=OrderSide.SELL,
            volume=Decimal("2"),
            order_type=OrderType.MARKET,
            position_side=PositionSide.LONG,
            reduce_only=True,
            strategy_id=strategy.strategy_id,
            idempotency_key="grid_close_2",
        ),
        local_order_id="ord_grid_close_2",
        request_id="req_gc_2",
        idempotency_key="grid_close_2",
        client_order_id="gc2",
        now_ms=1001,
    )
    open_order = replace(
        _empty_order("ord_grid_open_1"),
        status=OrderStatus.FILLED,
        strategy_id=strategy.strategy_id,
        avg_price=Decimal("95"),
        filled_volume=Decimal("3"),
    )
    await trading_repo.insert_order(
        OrderRequest(
            symbol="BTC-USDT",
            side=OrderSide.BUY,
            volume=Decimal("3"),
            order_type=OrderType.LIMIT,
            price=Decimal("95"),
            position_side=PositionSide.LONG,
            strategy_id=strategy.strategy_id,
            idempotency_key="grid_open_1",
        ),
        local_order_id="ord_grid_open_1",
        request_id="req_go_1",
        idempotency_key="grid_open_1",
        client_order_id="go1",
        now_ms=900,
    )
    await trading_repo.add_fill(
        local_order_id="ord_grid_open_1",
        order=open_order,
        fill=FillSnapshot(
            exchange_trade_id="t_go_1",
            exchange_order_id="eo_go_1",
            symbol="BTC-USDT",
            side=OrderSide.BUY,
            position_side=PositionSide.LONG,
            price=Decimal("95"),
            volume=Decimal("3"),
            fee=Decimal("0.1"),
            fee_currency="USDT",
            realized_pnl=Decimal("0"),
            strategy_id=strategy.strategy_id,
            created_at_ms=900,
        ),
    )
    await trading_repo.add_fill(
        local_order_id="ord_grid_close_1",
        order=replace(close_order_1, strategy_id=strategy.strategy_id),
        fill=FillSnapshot(
            exchange_trade_id="t_gc_1",
            exchange_order_id="eo_gc_1",
            symbol="BTC-USDT",
            side=OrderSide.SELL,
            position_side=PositionSide.LONG,
            price=Decimal("92"),
            volume=Decimal("1"),
            fee=Decimal("0.15"),
            fee_currency="USDT",
            realized_pnl=Decimal("-1.2"),
            strategy_id=strategy.strategy_id,
            created_at_ms=1000,
        ),
    )
    await trading_repo.add_fill(
        local_order_id="ord_grid_close_2",
        order=replace(close_order_2, strategy_id=strategy.strategy_id),
        fill=FillSnapshot(
            exchange_trade_id="t_gc_2",
            exchange_order_id="eo_gc_2",
            symbol="BTC-USDT",
            side=OrderSide.SELL,
            position_side=PositionSide.LONG,
            price=Decimal("91"),
            volume=Decimal("2"),
            fee=Decimal("0.25"),
            fee_currency="USDT",
            realized_pnl=Decimal("-2.8"),
            strategy_id=strategy.strategy_id,
            created_at_ms=1001,
        ),
    )

    await engine.stop_and_exit(strategy, reason="grid_overall_stop@91")

    events = await strategies.list_executions(strategy.strategy_id)
    closed_ev = next(item for item in events if item["event_type"] == "position_closed")
    pl = closed_ev["payload"]
    # 离场单口径：仅汇总平仓单 ord_grid_close_1 与 ord_grid_close_2。
    assert pl["fee"] == "0.4"
    assert pl["fee_currency"] == "USDT"
    assert pl["realized_pnl"] == "-4"
    assert pl["realized_pnl_net"] == "-4.4"
    # 策略全生命周期口径：包含开仓手续费 0.1。
    assert pl["total_fee"] == "0.5"
    assert pl["net_pnl"] == "-4.5"
    assert pl["exit_qty"] == "3"
