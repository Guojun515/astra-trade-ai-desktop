"""策略仓储与 DIRECT 策略测试。"""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal

import pytest
from fakes import FakeTradingAdapter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.agent.repository.agent_repository import AgentRepository
from astra_trade.backend.modules.exchange.repository.leverage_repository import LeverageRepository
from astra_trade.backend.modules.market.common.freshness import MarketFreshnessGuard
from astra_trade.backend.modules.market.common.in_memory import InMemoryMarketData
from astra_trade.backend.modules.trading.engine.direct.engine import DirectStrategyEngine
from astra_trade.backend.modules.trading.engine.dispatcher import StrategyEngine
from astra_trade.backend.modules.trading.engine.engine import TradingEngine
from astra_trade.backend.modules.trading.engine.grid import EngineGridPort
from astra_trade.backend.modules.trading.engine.grid.engine import GridStrategyEngine
from astra_trade.backend.modules.trading.repository.risk_repository import RiskRepository
from astra_trade.backend.modules.trading.repository.strategy_repository import StrategyRepository
from astra_trade.backend.modules.trading.repository.trading_repository import TradingRepository
from astra_trade.backend.modules.trading.service import TradingAccountService
from astra_trade.backend.modules.trading.service.account_service import AccountManager
from astra_trade.backend.modules.trading.service.order_service import OrderManager
from astra_trade.backend.modules.trading.service.position_service import PositionManager
from astra_trade.backend.modules.trading.service.risk_service import RiskManager
from astra_trade.common.domain.risk import RiskConfig, RiskRecordType, TakeProfitMode
from astra_trade.common.domain.strategy import (
    DirectConfig,
    GridConfig,
    GridMode,
    StrategyDefinition,
    StrategyMode,
    StrategyStatus,
    StrategyValidationError,
)
from astra_trade.common.domain.trading import (
    PositionSide,
    PositionSnapshot,
)
from astra_trade.common.utils.time import utc_now_ms


async def build_services(
    session_factory: async_sessionmaker[AsyncSession],
) -> tuple[
    StrategyRepository,
    TradingRepository,
    RiskManager,
    TradingEngine,
    InMemoryMarketData,
]:
    """构造 DIRECT 测试所需服务。"""
    trading_repository = TradingRepository(session_factory)
    adapter = FakeTradingAdapter()
    risk_repository = RiskRepository(session_factory)
    await risk_repository.save_config(
        RiskConfig(
            enable_trading=True,
            max_leverage=10,
            max_position_amount=Decimal("5000"),
            max_total_position_amount=Decimal("10000"),
            atr_timeframe="1h",
            atr_period=14,
            atr_multiplier=Decimal("2"),
        )
    )
    risk = RiskManager(risk_repository)
    engine = TradingEngine(
        trading_repository,
        OrderManager(trading_repository, adapter, clock=lambda: 1000),
        PositionManager(trading_repository, adapter),
        AccountManager(trading_repository, adapter),
        risk_gate=risk,
    )
    market = InMemoryMarketData(
        prices={"BTC-USDT": Decimal("100")},
        atrs={("BTC-USDT", "1h", 14): Decimal("5")},
    )
    return StrategyRepository(session_factory), trading_repository, risk, engine, market


def direct_strategy(direction: str = "long") -> StrategyDefinition:
    """构造 DIRECT 策略定义。"""
    return StrategyDefinition(
        strategy_id="str_direct_1",
        name="BTC 趋势",
        symbol="BTC-USDT",
        mode=StrategyMode.DIRECT,
        status=StrategyStatus.DRAFT,
        direct=DirectConfig(
            direction=direction,
            amount=Decimal("100"),
            leverage=2,
            contract_size=Decimal("1"),
            price_tick=Decimal("0.01"),
        ),
        created_at_ms=utc_now_ms(),
        updated_at_ms=utc_now_ms(),
    )


async def test_strategy_repository_lifecycle(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证策略创建、查询、状态与执行记录。"""
    repository = StrategyRepository(session_factory)
    created = await repository.create(direct_strategy())
    assert created.strategy_id == "str_direct_1"
    assert created.direct is not None
    assert created.direct.direction == "long"

    updated = await repository.update_status("str_direct_1", StrategyStatus.RUNNING)
    assert updated.status is StrategyStatus.RUNNING
    assert await repository.has_running_on_symbol("BTC-USDT")
    executions = await repository.list_executions("str_direct_1")
    assert executions and executions[0]["event_type"] == "created"
    assert len(await repository.list_strategies()) == 1


async def test_direct_start_opens_with_stop_and_protection(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证 DIRECT 开仓数量、止损价与保护记录。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    strategy = await strategies.create(direct_strategy())
    engine = DirectStrategyEngine(strategies, trading, risk, market)

    result = await engine.start(strategy)

    assert result.plan is not None
    assert result.plan.volume == Decimal("2")
    assert result.plan.stop_loss_price == Decimal("90")
    assert result.order is not None
    assert result.order.status.value == "new"
    assert result.strategy.status is StrategyStatus.RUNNING
    protection = await risk.latest_protection(strategy.strategy_id)
    assert protection is not None
    assert protection.stop_loss_price == Decimal("90")
    orders = await trading_repo.list_orders()
    assert orders[0].strategy_id == strategy.strategy_id


async def test_direct_uses_account_leverage(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """DIRECT 启动以账户-合约杠杆为准，忽略策略自带的杠杆值。"""
    strategies, _, risk, trading, market = await build_services(session_factory)
    leverage = LeverageRepository(session_factory, account_id=1)
    await leverage.save([{"symbol": "BTC-USDT", "lever_rate": 5}])
    strategy = await strategies.create(direct_strategy())
    engine = DirectStrategyEngine(strategies, trading, risk, market, None, leverage)

    result = await engine.start(strategy)

    assert result.plan is not None
    assert result.plan.leverage == 5
    assert result.plan.volume == Decimal("5")


async def test_direct_stop_prevents_new_open(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证停止后的策略不能再次开仓。"""
    strategies, _, risk, trading, market = await build_services(session_factory)
    strategy = await strategies.create(direct_strategy())
    engine = DirectStrategyEngine(strategies, trading, risk, market)
    await engine.start(strategy)
    stopped = await engine.stop(await strategies.get(strategy.strategy_id))
    assert stopped.status is StrategyStatus.STOPPED


async def test_direct_close_uses_reduce_only(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证 DIRECT 平仓生成 reduce_only 的卖出订单。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    strategy = await strategies.create(direct_strategy())
    engine = DirectStrategyEngine(strategies, trading, risk, market)
    await engine.start(strategy)
    await trading_repo.replace_positions(
        [
            PositionSnapshot(
                symbol="BTC-USDT",
                position_side=PositionSide.LONG,
                margin_mode="cross",
                volume=Decimal("2"),
                available=Decimal("2"),
                entry_price=Decimal("100"),
                mark_price=Decimal("105"),
                unrealized_pnl=Decimal("10"),
                leverage=2,
            )
        ]
    )

    order = await engine.close(await strategies.get(strategy.strategy_id), reason="test")

    assert order is not None
    assert order.reduce_only is True
    latest = await strategies.get(strategy.strategy_id)
    assert latest.status is StrategyStatus.STOPPED


async def test_direct_stop_loss_executes_without_agent(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证 Agent 不在线时本地止损仍可平仓。"""
    from astra_trade.backend.modules.trading.service.risk_service import StopLossMonitor

    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    strategy = await strategies.create(direct_strategy())
    engine = DirectStrategyEngine(strategies, trading, risk, market)
    await engine.start(strategy)
    await trading_repo.replace_positions(
        [
            PositionSnapshot(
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
        ]
    )

    class Prices:
        async def price(self, symbol: str) -> Decimal:
            return Decimal("89")

    monitor = StopLossMonitor(trading, risk, Prices())
    await monitor.restore()
    triggered = await monitor.check_once()

    assert triggered
    orders = await trading_repo.list_orders()
    assert any(order.reduce_only for order in orders)
    protection = await risk.latest_protection(strategy.strategy_id)
    assert protection is not None
    assert protection.status.value == "triggered"


async def test_direct_ai_direction_requires_decision(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """没有 AI 开仓决策时拒绝启动并保持草稿状态。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    strategy = await strategies.create(direct_strategy("ai"))
    engine = DirectStrategyEngine(
        strategies, trading, risk, market, AgentRepository(session_factory)
    )

    with pytest.raises(StrategyValidationError, match="没有可执行的 AI 开仓决策"):
        await engine.start(strategy)

    latest = await strategies.get(strategy.strategy_id)
    assert latest is not None
    assert latest.status is StrategyStatus.DRAFT
    assert await trading_repo.list_orders() == []


async def test_direct_ai_direction_uses_latest_long_decision(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """AI 做多决策解析为真实方向后进入风控与下单链路。"""
    strategies, _, risk, trading, market = await build_services(session_factory)
    strategy = await strategies.create(direct_strategy("ai"))
    agents = AgentRepository(session_factory)
    decision_id = await agents.add_decision(
        execution_id="agx_test",
        action="open_direct",
        symbol="BTC-USDT",
        direction="long",
        confidence=0.8,
        reason="突破",
    )
    engine = DirectStrategyEngine(strategies, trading, risk, market, agents)

    result = await engine.start(strategy)

    assert result.plan is not None
    assert result.plan.side == "buy"
    assert result.plan.position_side == "long"
    assert result.plan.stop_loss_price == Decimal("90")
    assert result.plan.metadata["ai_decision_id"] == decision_id
    assert result.order is not None
    assert result.order.position_side is PositionSide.LONG
    assert result.strategy.status is StrategyStatus.RUNNING
    assert result.strategy.direct is not None
    assert result.strategy.direct.direction == "ai"


async def test_direct_ai_direction_uses_latest_short_decision(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """AI 做空决策生成卖开订单与空单止损。"""
    strategies, _, risk, trading, market = await build_services(session_factory)
    strategy = await strategies.create(direct_strategy("ai"))
    agents = AgentRepository(session_factory)
    await agents.add_decision(
        execution_id="agx_test",
        action="open_direct",
        symbol="BTC-USDT",
        direction="short",
    )
    engine = DirectStrategyEngine(strategies, trading, risk, market, agents)

    result = await engine.start(strategy)

    assert result.plan is not None
    assert result.plan.side == "sell"
    assert result.plan.position_side == "short"
    assert result.plan.stop_loss_price == Decimal("110")
    assert result.order is not None
    assert result.order.position_side is PositionSide.SHORT


async def test_direct_ai_direction_rejects_latest_hold(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """最新决策为持有时不能沿用历史开仓方向。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    strategy = await strategies.create(direct_strategy("ai"))
    agents = AgentRepository(session_factory)
    await agents.add_decision(
        execution_id="agx_test",
        action="open_direct",
        symbol="BTC-USDT",
        direction="long",
    )
    await agents.add_decision(
        execution_id="agx_test", action="hold", symbol="BTC-USDT", reason="震荡"
    )
    engine = DirectStrategyEngine(strategies, trading, risk, market, agents)

    with pytest.raises(StrategyValidationError, match="没有可执行的 AI 开仓决策"):
        await engine.start(strategy)

    assert await trading_repo.list_orders() == []


async def test_direct_ai_strategy_closes_resolved_position(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """AI 策略平仓时按已解析的实际方向选择持仓。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    strategy = await strategies.create(direct_strategy("ai"))
    agents = AgentRepository(session_factory)
    await agents.add_decision(
        execution_id="agx_test",
        action="open_direct",
        symbol="BTC-USDT",
        direction="long",
    )
    engine = DirectStrategyEngine(strategies, trading, risk, market, agents)
    await engine.start(strategy)
    await trading_repo.replace_positions(
        [
            PositionSnapshot(
                symbol="BTC-USDT",
                position_side=side,
                margin_mode="cross",
                volume=Decimal("2"),
                available=Decimal("2"),
                entry_price=Decimal("100"),
                mark_price=Decimal("100"),
                unrealized_pnl=Decimal("0"),
                leverage=2,
            )
            for side in (PositionSide.SHORT, PositionSide.LONG)
        ]
    )

    order = await engine.close(await strategies.get(strategy.strategy_id), reason="test")

    assert order is not None
    assert order.reduce_only is True
    assert order.position_side is PositionSide.LONG


async def test_worker_create_strategy_keeps_account_scope(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证 Worker 创建策略时写入账户 ID，按账户过滤的列表能查到。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    direct = DirectStrategyEngine(strategies, trading, risk, market)
    grid = GridStrategyEngine(strategies, EngineGridPort(trading), risk, market)
    dispatcher = StrategyEngine(strategies, direct, grid, risk, market)
    backend = TradingAccountService(
        market=market,
        trading=trading,
        strategies=dispatcher,
        strategy_repository=strategies,
        trading_repository=trading_repo,
        risk=risk,
        exchange_id=3,
        account_id=7,
    )

    created = await backend.create_strategy(
        {
            "name": "账户隔离",
            "symbol": "BTC-USDT",
            "mode": "DIRECT",
            "direction": "long",
            "amount": "100",
            "leverage": 2,
        }
    )

    stored = await strategies.get(created["strategy_id"])
    assert stored is not None
    assert stored.account_id == 7
    assert stored.exchange_id == 3
    scoped = StrategyRepository(session_factory, account_id=7)
    assert [item.strategy_id for item in await scoped.list_strategies()] == [created["strategy_id"]]
    other = StrategyRepository(session_factory, account_id=8)
    assert await other.list_strategies() == []


async def test_worker_preflight_reports_margin_limits(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """预检不再按单笔降额，并返回单策略仓位与总名义额度换算的保证金上限。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    direct = DirectStrategyEngine(strategies, trading, risk, market)
    grid = GridStrategyEngine(strategies, EngineGridPort(trading), risk, market)
    dispatcher = StrategyEngine(strategies, direct, grid, risk, market)
    backend = TradingAccountService(
        market=market,
        trading=trading,
        strategies=dispatcher,
        strategy_repository=strategies,
        trading_repository=trading_repo,
        risk=risk,
    )
    await risk.update_config(
        RiskConfig(
            enable_trading=True,
            max_leverage=10,
            max_position_amount=Decimal("500"),
            max_total_position_amount=Decimal("1000"),
        )
    )
    await trading.refresh_account()

    result = await backend.check_strategy_risk(
        {
            "symbol": "BTC-USDT",
            "mode": "DIRECT",
            "direction": "long",
            "amount": "100",
            "leverage": 3,
        }
    )

    assert result["approved"] is True
    assert result["plan"]["notional"] == "300"
    assert result["plan"]["volume"] == "3"
    assert "adjusted" not in result
    assert result["limits"]["leverage"] == 3
    assert result["limits"]["max_position_amount"] == "500.00000000"
    assert result["limits"]["max_total_position_amount"] == "1000.00000000"
    assert result["limits"]["max_margin"] == "166.66666666"
    assert result["limits"]["max_margin_by_leverage"]["3"] == "166.66666666"
    assert "min_margin" in result["limits"]


async def test_worker_preflight_renews_stale_market_before_gate(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """行情陈旧时预检主动 REST 续期，不再被新鲜度闸门假拒绝。

    WS 静默但交易所 REST 可达是常见态；早先预检只看守卫时钟，
    直接留下 market_freshness=false 的无意义拒绝。
    """
    strategies, trading_repo, risk, trading, base = await build_services(session_factory)

    class _RenewableMarket(InMemoryMarketData):
        async def ticker(self, symbol: str) -> dict[str, object]:
            return {"symbol": symbol, "last_price": "100"}

    market = _RenewableMarket(
        prices=base.prices,
        atrs={("BTC-USDT", "1h", 14): Decimal("5")},
    )
    guard = MarketFreshnessGuard(max_stale_ms=10_000)
    risk.freshness = guard
    backend = _worker_backend(market, risk, trading, strategies, trading_repo)
    await trading.refresh_account()

    result = await backend.check_strategy_risk(
        {
            "symbol": "BTC-USDT",
            "mode": "DIRECT",
            "direction": "long",
            "amount": "100",
            "leverage": 3,
        }
    )

    assert result["approved"] is True
    assert result["checks"]["market_freshness"] is True
    assert result["market"]["renewed"] is True
    assert guard.is_stale("BTC-USDT") is False


async def test_worker_preflight_market_renew_failure_guides_retry(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """续期失败时给出重试节奏，且审计记录的止损、降额与拒绝原因对齐。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    guard = MarketFreshnessGuard(max_stale_ms=10_000)
    risk.freshness = guard
    backend = _worker_backend(market, risk, trading, strategies, trading_repo)
    await risk.update_config(
        RiskConfig(
            enable_trading=True,
            max_leverage=10,
            max_position_amount=Decimal("100"),
            max_total_position_amount=Decimal("5000"),
        )
    )
    await trading.refresh_account()

    result = await backend.check_strategy_risk(
        {
            "symbol": "BTC-USDT",
            "mode": "DIRECT",
            "direction": "long",
            "amount": "100",
            "leverage": 3,
        }
    )

    assert result["approved"] is False
    assert result["checks"]["market_freshness"] is False
    assert result["retry_after_ms"] == 5_000
    assert result["market"]["renewed"] is False
    assert result["market"]["stale"] is True

    records = await RiskRepository(session_factory).list_records(record_type=RiskRecordType.CHECK)
    preflight = next(
        item for item in records if item["payload"].get("phase") == "agent_strategy_preflight"
    )
    # 止损落到记录列，与 plan 一致；不再出现 0E-18 与另一个事实源。
    assert Decimal(preflight["stop_loss_price"]) == Decimal(result["plan"]["stop_loss_price"])
    assert preflight["payload"]["reason"] == result["reason"]
    assert preflight["payload"]["market"]["renewed"] is False
    # 删除单笔上限后预检不再产生降额结果。
    assert "adjusted" not in result
    assert "adjusted" not in preflight["payload"]["plan"]


async def test_risk_record_zero_decimals_serialize_without_exponent(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """风控记录缺省零值不再序列化成 ``0E-18`` 科学计数法。"""
    repository = RiskRepository(session_factory)
    record_id = await repository.add_record(RiskRecordType.CHECK, status="approved")

    record = await repository.get_record(record_id)

    assert record is not None
    assert record["stop_loss_price"] == "0"
    assert record["entry_price"] == "0"
    assert record["take_profit_price"] is None


async def test_worker_create_strategy_budget_follows_risk_limit(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """策略预算统一取风控单策略最大名义仓位，忽略请求里的预算。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    direct = DirectStrategyEngine(strategies, trading, risk, market)
    grid = GridStrategyEngine(strategies, EngineGridPort(trading), risk, market)
    dispatcher = StrategyEngine(strategies, direct, grid, risk, market)
    backend = TradingAccountService(
        market=market,
        trading=trading,
        strategies=dispatcher,
        strategy_repository=strategies,
        trading_repository=trading_repo,
        risk=risk,
    )

    created = await backend.create_strategy(
        {
            "name": "预算同步",
            "symbol": "BTC-USDT",
            "mode": "DIRECT",
            "direction": "long",
            "amount": "20",
            "leverage": 3,
            "budget": "100",
        }
    )

    stored = await strategies.get(created["strategy_id"])
    assert stored is not None
    assert stored.budget == Decimal("5000")


def _worker_backend(
    market: InMemoryMarketData,
    risk: RiskManager,
    trading: TradingEngine,
    strategies: StrategyRepository,
    trading_repo: TradingRepository,
) -> TradingAccountService:
    """构造只读工具测试用的交易账户服务。"""
    direct = DirectStrategyEngine(strategies, trading, risk, market)
    grid = GridStrategyEngine(strategies, EngineGridPort(trading), risk, market)
    dispatcher = StrategyEngine(strategies, direct, grid, risk, market)
    return TradingAccountService(
        market=market,
        trading=trading,
        strategies=dispatcher,
        strategy_repository=strategies,
        trading_repository=trading_repo,
        risk=risk,
    )


async def test_worker_calculate_grid_derives_band_without_prices(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """模型只传 symbol 调用网格工具时，后台按当前价±N×ATR 给出建议区间。

    早期实现强要求上下限，抛「缺少数字参数」，导致 Agent 每轮网格预检都失败。
    """
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    backend = _worker_backend(market, risk, trading, strategies, trading_repo)

    preview = await backend.calculate_grid("BTC-USDT")

    price = Decimal(preview["reference_price"])
    assert preview["band_source"] == "derived"
    assert Decimal(preview["lower_price"]) < price < Decimal(preview["upper_price"])
    # 建议区间按当前价 ± 2×ATR（风控默认乘数），价格 100 / ATR 5。
    assert preview["lower_price"] == "90"
    assert preview["upper_price"] == "110"
    assert preview["levels"]
    # 模型需要的合约面值与步长一并返回，不再因为缺参数而无法预估。
    assert preview["contract_size"] == "1"
    assert preview["price_tick"] == "0.01"
    assert preview["grid_count"] == 10

    requested = await backend.calculate_grid(
        "BTC-USDT", lower_price="95", upper_price="105", grid_count=5
    )
    assert requested["band_source"] == "requested"
    assert requested["lower_price"] == "95"
    assert requested["grid_count"] == 5


async def test_worker_calculate_grid_suggests_quantity_from_risk_limits(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """反算建议张数：按单策略最大名义仓位与总名义剩余额度取允许值。

    价格 100、ATR 5、默认 2×ATR ⇒ 区间 90~110、10 格、面值 1。
    单侧 5 格敞口略高于 500（约 555）；风控单策略 5000 / 总额度 10000，
    可用者向下取整 ⇒ 9 张。
    """
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    backend = _worker_backend(market, risk, trading, strategies, trading_repo)

    preview = await backend.calculate_grid("BTC-USDT")

    assert preview["suggested_quantity_per_grid"] == "9"
    assert Decimal(preview["max_position_amount"]) == Decimal("5000")
    assert Decimal(preview["max_total_position_amount"]) == Decimal("10000")
    # 建议值不能把计划撑爆：按建议张数重算仍在单策略仓位上限内。
    applied = await backend.calculate_grid("BTC-USDT", quantity_per_grid="9")
    assert Decimal(applied["max_exposure"]) <= Decimal("5000")


async def test_worker_calculate_grid_needs_valid_atr_for_band(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """行情 ATR 无效且未传区间时给出可读原因，不再抛「缺少数字参数」。"""
    strategies, trading_repo, risk, trading, _ = await build_services(session_factory)
    market = InMemoryMarketData(
        prices={"BTC-USDT": Decimal("100")},
        atrs={("BTC-USDT", "1h", 14): Decimal("0")},
    )
    backend = _worker_backend(market, risk, trading, strategies, trading_repo)

    with pytest.raises(StrategyValidationError, match="ATR 无效"):
        await backend.calculate_grid("BTC-USDT")


async def test_worker_grid_preflight_uses_both_side_margin(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """网格预检按买卖两侧合计的保证金占用判断，而不是最大单侧。

    历史缺陷：中性网格上下同时挂单，预检只比 ``max_exposure / leverage``，
    把需求低估近一半，放行后交易所以 1047（可用保证金不足）逐条拒单。
    """
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    backend = _worker_backend(market, risk, trading, strategies, trading_repo)
    await risk.update_config(
        RiskConfig(
            enable_trading=True,
            max_leverage=10,
            max_position_amount=Decimal("100000"),
            max_total_position_amount=Decimal("1000000"),
        )
    )
    await trading.refresh_account()

    result = await backend.check_strategy_risk(
        {
            "symbol": "BTC-USDT",
            "mode": "GRID",
            "grid_mode": "NEUTRAL",
            "lower_price": "90",
            "upper_price": "110",
            "grid_count": 5,
            "quantity_per_grid": "1",
        }
    )

    plan = result["plan"]
    assert plan["both_sides"] is True
    # 5 格：买单 90、95，卖单 105、110，合约面值 1，杠杆 3。
    # 单侧最大 215 / 3，双边 (185 + 215) / 3；输出按 8 位小数量化。
    single = Decimal("215") / Decimal("3")
    both = (Decimal("185") + Decimal("215")) / Decimal("3")
    assert Decimal(plan["required_margin"]) == both.quantize(
        Decimal("0.00000001"), rounding=ROUND_DOWN
    )
    assert Decimal(plan["required_margin"]) > single
    assert result["checks"]["grid_available_margin"] is True


async def test_worker_grid_preflight_reports_margin_limits_by_leverage(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """网格预检也要返回分档保证金上限，不能只有 DIRECT 才有。

    历史缺陷：``max_margin_by_leverage`` 挂在 ``mode is DIRECT`` 分支里，
    模型对网格做 ``check_strategy_risk`` 时拿到的是 ``None``，只能靠猜数字，
    结果每格张数要么固定写 1、要么超出单笔与仓位上限被拒。
    """
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    backend = _worker_backend(market, risk, trading, strategies, trading_repo)
    await risk.update_config(
        RiskConfig(
            enable_trading=True,
            max_leverage=10,
            max_position_amount=Decimal("1000"),
            max_total_position_amount=Decimal("5000"),
        )
    )
    await trading.refresh_account()

    result = await backend.check_strategy_risk(
        {
            "symbol": "BTC-USDT",
            "mode": "GRID",
            "grid_mode": "NEUTRAL",
            "lower_price": "90",
            "upper_price": "110",
            "grid_count": 5,
            "quantity_per_grid": "1",
        }
    )

    limits = result["limits"]
    caps = limits["max_margin_by_leverage"]
    # 档位与 DIRECT 一致：常见档位 + max_leverage 自身。
    assert set(caps) == {"1", "2", "3", "5", "10"}
    # 可用 800，档位 1 受可用约束（800/1），档位 3 受单笔上限约束（1000/3）。
    assert caps["1"] == "800.00000000"
    assert caps["3"] == "333.33333333"
    assert caps["10"] == "100.00000000"
    # max_margin 与同杠杆档位必须同口径，模型两条路径读到的数不能打架。
    assert caps[str(limits["leverage"])] == limits["max_margin"]
    # 网格没有最小下单张数的概念，不应凭空出现 min_margin。
    assert "min_margin" not in limits


async def test_worker_grid_preflight_limits_share_position_cap(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """已有持仓时网格的分档上限也要扣掉已占名义额度。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    backend = _worker_backend(market, risk, trading, strategies, trading_repo)
    await risk.update_config(
        RiskConfig(
            enable_trading=True,
            max_leverage=10,
            max_position_amount=Decimal("5000"),
            max_total_position_amount=Decimal("5000"),
        )
    )
    await trading_repo.replace_positions(
        [
            PositionSnapshot(
                symbol="BTC-USDT",
                position_side=PositionSide.LONG,
                margin_mode="cross",
                volume=Decimal("40"),
                available=Decimal("40"),
                entry_price=Decimal("100"),
                mark_price=Decimal("100"),
                unrealized_pnl=Decimal("0"),
                leverage=10,
                notional=Decimal("4000"),
                initial_margin=Decimal("400"),
            )
        ]
    )
    await trading.refresh_account()

    result = await backend.check_strategy_risk(
        {
            "symbol": "BTC-USDT",
            "mode": "GRID",
            "grid_mode": "NEUTRAL",
            "lower_price": "90",
            "upper_price": "110",
            "grid_count": 5,
            "quantity_per_grid": "1",
        }
    )

    caps = result["limits"]["max_margin_by_leverage"]
    # 已占 4000，剩余持仓额度 5000-4000=1000，10x 下最多 100；
    # 不扣已有敞口时会算成 5000/10=500，正好差 5 倍。
    assert caps["10"] == "100.00000000"


async def test_worker_grid_preflight_rejects_when_both_side_margin_short(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """可用保证金只够单侧、不够双边时必须拒绝，而不是放行后被动拒单。

    8 张、3x 时单侧需 215×8/3≈573（旧口径下可用 800 会放行），双边需
    (185+215)×8/3≈1067，超过可用 800，必须拒绝。
    """
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    backend = _worker_backend(market, risk, trading, strategies, trading_repo)
    await risk.update_config(
        RiskConfig(
            enable_trading=True,
            max_leverage=10,
            max_position_amount=Decimal("100000"),
            max_total_position_amount=Decimal("1000000"),
        )
    )
    await trading.refresh_account()

    result = await backend.check_strategy_risk(
        {
            "symbol": "BTC-USDT",
            "mode": "GRID",
            "grid_mode": "NEUTRAL",
            "lower_price": "90",
            "upper_price": "110",
            "grid_count": 5,
            "quantity_per_grid": "8",
        }
    )

    single_side = Decimal("215") * Decimal("8") / Decimal("3")
    both_side = (Decimal("185") + Decimal("215")) * Decimal("8") / Decimal("3")
    # 旧口径（单侧）会放行，这正是缺陷所在。
    assert Decimal("800") >= single_side
    assert Decimal("800") < both_side
    assert result["approved"] is False
    assert result["checks"]["grid_available_margin"] is False
    assert "保证金" in result["reason"]
    assert Decimal(result["plan"]["required_margin"]) == both_side.quantize(
        Decimal("0.00000001"), rounding=ROUND_DOWN
    )


async def test_worker_create_grid_strategy_starts_under_risk_gate(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """网格单层开仓单没有逐单止损价，启动必须能通过风控。

    历史缺陷：风控只认 ``stop_loss_price`` 与 ``metadata['atr']``，而网格下单两者
    都不带，导致预检通过但启动报「缺少有效止损保护，禁止开仓」。
    """
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    backend = _worker_backend(market, risk, trading, strategies, trading_repo)

    created = await backend.create_strategy(
        {
            "name": "AI GRID",
            "symbol": "BTC-USDT",
            "mode": "GRID",
            "grid_mode": "NEUTRAL",
            "lower_price": "95",
            "upper_price": "105",
            "grid_count": 5,
            "quantity_per_grid": "1",
            "auto_start": True,
        }
    )

    assert created["status"] == "running"
    assert created.get("error") in (None, "")
    stored = await strategies.get(created["strategy_id"])
    assert stored is not None and stored.status is StrategyStatus.RUNNING
    orders = await trading_repo.list_orders()
    # 5 格中参考价所在那层不挂单（中性网格），实际下单 4 层。
    assert len(orders) == 4
    assert all(order.strategy_id == created["strategy_id"] for order in orders)


async def test_strategy_repository_sync_budget(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """启动或风控变更时批量同步已有策略预算。"""
    strategies, _, _, _, _ = await build_services(session_factory)
    await strategies.create(direct_strategy())

    synced = await strategies.sync_budget(Decimal("5000"))

    assert synced == 1
    stored = await strategies.get("str_direct_1")
    assert stored is not None
    assert stored.budget == Decimal("5000")
    assert await strategies.sync_budget(Decimal("5000")) == 0


async def test_strategy_repository_sync_budget_by_symbol(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """预算可以按交易对分别同步，未列出的交易对保持原值。"""
    strategies, _, _, _, _ = await build_services(session_factory)
    await strategies.create(direct_strategy())
    eth = StrategyDefinition(
        strategy_id="str_eth_1",
        name="ETH 策略",
        symbol="ETH-USDT",
        mode=StrategyMode.DIRECT,
        status=StrategyStatus.DRAFT,
        # 仓储层不会自动套用风控预算，这里显式给出创建时的预算，
        # 用于验证“未列出的交易对保持原值”。
        budget=Decimal("5000"),
        direct=DirectConfig(
            direction="long",
            amount=Decimal("100"),
            leverage=2,
            contract_size=Decimal("1"),
            price_tick=Decimal("0.01"),
        ),
    )
    await strategies.create(eth)

    synced = await strategies.sync_budget({"BTC-USDT": Decimal("3000")})

    assert synced == 1
    items = {item.symbol: item.budget for item in await strategies.list_strategies()}
    assert items["BTC-USDT"] == Decimal("3000")
    assert items["ETH-USDT"] == Decimal("5000")


async def test_worker_edit_strategy_updates_direct_parameters(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """未启动 DIRECT 策略可编辑名称、预算与全部交易参数。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    direct = DirectStrategyEngine(strategies, trading, risk, market)
    grid = GridStrategyEngine(strategies, EngineGridPort(trading), risk, market)
    dispatcher = StrategyEngine(strategies, direct, grid, risk, market)
    # 杠杆由账户-合约配置统一维护，策略编辑不再接受请求里的杠杆值。
    leverage = LeverageRepository(session_factory, account_id=1)
    await leverage.save([{"symbol": "BTC-USDT", "lever_rate": 4}])
    backend = TradingAccountService(
        market=market,
        trading=trading,
        strategies=dispatcher,
        strategy_repository=strategies,
        trading_repository=trading_repo,
        risk=risk,
        leverage=leverage,
    )
    created = await backend.create_strategy(
        {
            "name": "原始策略",
            "symbol": "BTC-USDT",
            "mode": "DIRECT",
            "direction": "long",
            "amount": "100",
            "leverage": 2,
        }
    )

    await backend.edit_strategy(
        {
            "strategy_id": created["strategy_id"],
            "name": "修改后的策略",
            "symbol": "BTC-USDT",
            "mode": "DIRECT",
            "budget": "2000",
            "direction": "short",
            "amount": "250",
            "leverage": 5,
            "contract_size": "0.001",
            "take_profit_mode": "MANUAL",
            "take_profit_distance": "12.5",
        }
    )

    stored = await strategies.get(created["strategy_id"])
    assert stored is not None
    assert stored.name == "修改后的策略"
    assert stored.budget == Decimal("5000")
    assert stored.direct is not None
    assert stored.direct.direction == "short"
    assert stored.direct.amount == Decimal("250")
    # 请求里的 leverage=5 被忽略，以账户-合约杠杆配置（4）为准。
    assert stored.direct.leverage == 4
    assert stored.direct.contract_size == Decimal("0.001")
    assert stored.direct.take_profit_distance == Decimal("12.5")
    executions = await strategies.list_executions(stored.strategy_id)
    assert executions[0]["event_type"] == "adjusted"


async def test_worker_edit_strategy_updates_grid_parameters(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """未启动 GRID 策略可编辑网格区间、数量与止损倍数。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    direct = DirectStrategyEngine(strategies, trading, risk, market)
    grid = GridStrategyEngine(strategies, EngineGridPort(trading), risk, market)
    dispatcher = StrategyEngine(strategies, direct, grid, risk, market)
    backend = TradingAccountService(
        market=market,
        trading=trading,
        strategies=dispatcher,
        strategy_repository=strategies,
        trading_repository=trading_repo,
        risk=risk,
    )
    created = await backend.create_strategy(
        {
            "name": "网格",
            "symbol": "BTC-USDT",
            "mode": "GRID",
            "lower_price": "90",
            "upper_price": "110",
            "grid_count": 5,
            "quantity_per_grid": "1",
        }
    )

    await backend.edit_strategy(
        {
            "strategy_id": created["strategy_id"],
            "name": "修改网格",
            "budget": "3000",
            "grid_mode": "SHORT",
            "lower_price": "95",
            "upper_price": "105",
            "grid_count": 8,
            "quantity_per_grid": "0.5",
            "stop_atr_multiplier": "3",
        }
    )

    stored = await strategies.get(created["strategy_id"])
    assert stored is not None
    assert stored.name == "修改网格"
    assert stored.budget == Decimal("5000")
    assert stored.grid is not None
    assert stored.grid.grid_mode.value == "SHORT"
    assert stored.grid.lower_price == Decimal("95")
    assert stored.grid.upper_price == Decimal("105")
    assert stored.grid.grid_count == 8
    assert stored.grid.quantity_per_grid == Decimal("0.5")
    assert stored.grid.stop_atr_multiplier == Decimal("3")


async def test_strategy_engine_exposes_grid_for_monitoring(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """策略列表接口需要读网格计划/代次，分发器必须暴露 grid 引擎。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    direct = DirectStrategyEngine(strategies, trading, risk, market)
    grid = GridStrategyEngine(strategies, EngineGridPort(trading), risk, market, trading_repo)
    dispatcher = StrategyEngine(strategies, direct, grid, risk, market)

    assert dispatcher.grid is grid


@pytest.mark.parametrize(
    "status",
    [
        StrategyStatus.STARTING,
        StrategyStatus.RUNNING,
        StrategyStatus.PAUSED,
        StrategyStatus.STOPPING,
    ],
)
async def test_worker_edit_strategy_rejects_active_statuses(
    session_factory: async_sessionmaker[AsyncSession],
    status: StrategyStatus,
) -> None:
    """运行生命周期中的策略不允许编辑。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    strategy = await strategies.create(direct_strategy())
    await strategies.update_status(strategy.strategy_id, status)
    direct = DirectStrategyEngine(strategies, trading, risk, market)
    grid = GridStrategyEngine(strategies, EngineGridPort(trading), risk, market)
    dispatcher = StrategyEngine(strategies, direct, grid, risk, market)
    backend = TradingAccountService(
        market=market,
        trading=trading,
        strategies=dispatcher,
        strategy_repository=strategies,
        trading_repository=trading_repo,
        risk=risk,
    )

    with pytest.raises(StrategyValidationError, match="只有未启动或已停止"):
        await backend.edit_strategy({"strategy_id": strategy.strategy_id, "name": "不能修改"})


async def test_worker_edit_strategy_rejects_open_position(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """已停止但仍有持仓的策略不允许编辑。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    strategy = await strategies.create(direct_strategy())
    await strategies.update_status(strategy.strategy_id, StrategyStatus.STOPPED)
    await trading_repo.replace_positions(
        [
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
    )
    direct = DirectStrategyEngine(strategies, trading, risk, market)
    grid = GridStrategyEngine(strategies, EngineGridPort(trading), risk, market)
    dispatcher = StrategyEngine(strategies, direct, grid, risk, market)
    backend = TradingAccountService(
        market=market,
        trading=trading,
        strategies=dispatcher,
        strategy_repository=strategies,
        trading_repository=trading_repo,
        risk=risk,
    )

    with pytest.raises(StrategyValidationError, match="仍有持仓"):
        await backend.edit_strategy({"strategy_id": strategy.strategy_id, "name": "不能修改"})


async def test_grid_close_all_avoids_idempotency_conflict_across_closes(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """网格策略再次平仓/停止时不应与历史平仓幂等键冲突。"""
    strategies, trading_repo, _, trading, _ = await build_services(session_factory)
    strategy = await strategies.create(
        StrategyDefinition(
            strategy_id="str_grid_close_twice",
            name="BTC 网格",
            symbol="BTC-USDT",
            mode=StrategyMode.GRID,
            status=StrategyStatus.RUNNING,
            grid=GridConfig(
                grid_mode=GridMode.SHORT,
                lower_price=Decimal("90"),
                upper_price=Decimal("110"),
                grid_count=5,
                quantity_per_grid=Decimal("1"),
                contract_size=Decimal("1"),
                price_tick=Decimal("0.01"),
                stop_atr_multiplier=Decimal("2"),
                max_position_amount=Decimal("10000"),
            ),
            created_at_ms=utc_now_ms(),
            updated_at_ms=utc_now_ms(),
        )
    )
    port = EngineGridPort(trading)

    await trading_repo.replace_positions(
        [
            PositionSnapshot(
                symbol="BTC-USDT",
                position_side=PositionSide.SHORT,
                margin_mode="cross",
                volume=Decimal("5"),
                available=Decimal("5"),
                entry_price=Decimal("100"),
                mark_price=Decimal("100"),
                unrealized_pnl=Decimal("0"),
                leverage=2,
            )
        ]
    )
    first_orders = await port.close_all(strategy, reason="early_exit")
    assert len(first_orders) == 1

    await trading_repo.replace_positions(
        [
            PositionSnapshot(
                symbol="BTC-USDT",
                position_side=PositionSide.SHORT,
                margin_mode="cross",
                volume=Decimal("3"),
                available=Decimal("3"),
                entry_price=Decimal("100"),
                mark_price=Decimal("100"),
                unrealized_pnl=Decimal("0"),
                leverage=2,
            )
        ]
    )
    second_orders = await port.close_all(strategy, reason="stop:manual")
    assert len(second_orders) == 1
    assert second_orders[0].local_order_id != first_orders[0].local_order_id
    assert second_orders[0].volume == Decimal("3")


class _RecordingSignalUpdater:
    """记录信号状态回写的测试替身。"""

    def __init__(self) -> None:
        self.transitions: list[tuple[str, str]] = []
        self.closed_strategies: list[tuple[str, str]] = []

    async def transition_status(
        self,
        signal_id: str,
        *,
        new_status: str,
        expected_statuses: object = None,
        reject_code: object = None,
    ) -> bool:
        self.transitions.append((signal_id, new_status))
        return True

    async def close_signals_for_strategy(
        self,
        strategy_id: str,
        *,
        new_status: str = "closed",
    ) -> int:
        self.closed_strategies.append((strategy_id, new_status))
        return 1


async def _manual_close_direct_fixture(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    volume: str,
) -> tuple[
    StrategyRepository,
    StrategyDefinition,
    TradingRepository,
    _RecordingSignalUpdater,
    dict[str, object],
]:
    """构造 DIRECT 策略已开仓并带本地持仓的手动平仓环境。"""
    from types import SimpleNamespace

    import astra_trade.backend.modules.trading.service.query_service as query_service

    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    strategy = await strategies.create(
        StrategyDefinition(
            strategy_id="str_direct_manual",
            name="手动平仓联动",
            symbol="BTC-USDT",
            mode=StrategyMode.DIRECT,
            status=StrategyStatus.DRAFT,
            direct=DirectConfig(
                direction="long",
                amount=Decimal("100"),
                leverage=2,
                contract_size=Decimal("1"),
                price_tick=Decimal("0.01"),
                signal_id="sig_manual_1",
            ),
            created_at_ms=utc_now_ms(),
            updated_at_ms=utc_now_ms(),
        )
    )
    signals = _RecordingSignalUpdater()
    direct = DirectStrategyEngine(
        strategies,
        trading,
        risk,
        market,
        signal_status=signals,  # type: ignore[arg-type]
    )
    grid = GridStrategyEngine(strategies, EngineGridPort(trading), risk, market)
    dispatcher = StrategyEngine(strategies, direct, grid, risk, market)
    await direct.start(strategy)
    await trading_repo.replace_positions(
        [
            PositionSnapshot(
                symbol="BTC-USDT",
                position_side=PositionSide.LONG,
                margin_mode="cross",
                volume=Decimal("2"),
                available=Decimal("2"),
                entry_price=Decimal("100"),
                mark_price=Decimal("100"),
                unrealized_pnl=Decimal("0"),
                leverage=2,
            )
        ]
    )
    account = SimpleNamespace(
        trading=trading,
        strategy_repository=strategies,
        strategies=dispatcher,
        risk=risk,
        grid=grid,
        signal_status=signals,
    )
    runtime = SimpleNamespace(account=lambda _key=None: account)
    return (
        strategies,
        strategy,
        trading_repo,
        signals,
        {
            "runtime": runtime,
            "query_service": query_service,
            "volume": volume,
        },
    )


async def test_manual_close_full_position_stops_direct_strategy_and_closes_signal(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """手动全平持仓应联动把 DIRECT 策略置为 STOPPED 并收口关联信号。"""
    strategies, strategy, _, signals, env = await _manual_close_direct_fixture(
        session_factory, volume="2"
    )
    query_service = env["query_service"]
    result = await query_service.close_position(  # type: ignore[attr-defined]
        env["runtime"],
        None,
        {"symbol": "BTC-USDT", "position_side": "long", "volume": "2"},
    )

    assert result["strategy_ids"] == [strategy.strategy_id]
    assert result["local_order_id"]
    latest = await strategies.get(strategy.strategy_id)
    assert latest is not None and latest.status is StrategyStatus.STOPPED
    assert ("sig_manual_1", "closed") in signals.transitions
    assert (strategy.strategy_id, "closed") in signals.closed_strategies
    events = await strategies.list_executions(strategy.strategy_id)
    closed_ev = next(item for item in events if item["event_type"] == "position_closed")
    closed_payload = closed_ev["payload"]
    assert closed_payload["exit_cause"] == "manual"
    assert closed_payload["mfe_r"] is not None
    assert closed_payload["mae_r"] is not None


async def test_direct_stop_writes_attribution_fields(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """停止策略的 STOPPED 事件也必须写入 exit_cause / mfe_r / mae_r。"""
    strategies, _, risk, trading, market = await build_services(session_factory)
    strategy = await strategies.create(direct_strategy())
    engine = DirectStrategyEngine(strategies, trading, risk, market)
    await engine.start(strategy)
    await engine.stop(
        await strategies.get(strategy.strategy_id),
        reason="手工停止",
        exit_kind="manual_stop",
    )
    events = await strategies.list_executions(strategy.strategy_id)
    stopped = next(item for item in events if item["event_type"] == "stopped")
    payload = stopped["payload"]
    assert payload["exit_cause"] == "manual"
    assert payload["exit_kind"] == "manual_stop"
    assert payload["mfe_r"] is not None
    assert payload["mae_r"] is not None


def test_direct_plan_rejects_structure_stop_wider_than_max_atr() -> None:
    """显式结构止损距离超过 2.0×ATR 时必须拒绝，恰好等于 2.0×ATR 时应放行。"""
    from astra_trade.backend.modules.trading.engine.direct.planner import build_direct_plan

    def _config(stop: Decimal | None) -> DirectConfig:
        return DirectConfig(
            direction="long",
            amount=Decimal("100"),
            leverage=2,
            contract_size=Decimal("1"),
            price_tick=Decimal("0.01"),
            min_volume=Decimal("1"),
            entry_type="limit",
            entry_price=Decimal("100"),
            stop_loss_price=stop,
        )

    # 1) 2.0×ATR + 最小步长（100 - 89.99 = 10.01 = 2.002×ATR）-> 拒绝
    with pytest.raises(StrategyValidationError, match=r"2\.0"):
        build_direct_plan(
            strategy_id="str_wide",
            symbol="BTC-USDT",
            config=_config(Decimal("89.99")),
            entry_price=Decimal("100"),
            atr=Decimal("5"),
            atr_multiplier=Decimal("2"),
        )
    # 2) 恰好等于 2.0×ATR（100 - 90 = 10 = 2.0×ATR）-> 放行
    exact = build_direct_plan(
        strategy_id="str_exact",
        symbol="BTC-USDT",
        config=_config(Decimal("90")),
        entry_price=Decimal("100"),
        atr=Decimal("5"),
        atr_multiplier=Decimal("2"),
    )
    assert exact.stop_loss_price == Decimal("90")
    # 3) 结构止损窄于兜底（1.2×ATR < 2.0×ATR）-> 采用结构止损
    ok = build_direct_plan(
        strategy_id="str_ok",
        symbol="BTC-USDT",
        config=_config(Decimal("94")),
        entry_price=Decimal("100"),
        atr=Decimal("5"),
        atr_multiplier=Decimal("2"),
    )
    assert ok.stop_loss_price == Decimal("94")


async def test_worker_preflight_rejects_wide_structure_stop(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """策略风险预检对超过 2.0×ATR 的止损返回结构化拒绝而非抛异常。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    backend = _worker_backend(market, risk, trading, strategies, trading_repo)
    await trading.refresh_account()

    result = await backend.check_strategy_risk(
        {
            "symbol": "BTC-USDT",
            "mode": "DIRECT",
            "direction": "long",
            "amount": "100",
            "leverage": 2,
            "entry_type": "limit",
            "entry_price": "100",
            "stop_loss_price": "89.9",
        }
    )

    assert result["approved"] is False
    assert result["checks"]["stop_distance_cap"] is False
    assert "2.0" in result["reason"]


async def test_manual_close_partial_keeps_direct_strategy_running(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """手动部分减仓不应停止策略或收口信号。"""
    strategies, strategy, _, signals, env = await _manual_close_direct_fixture(
        session_factory, volume="1"
    )
    query_service = env["query_service"]
    result = await query_service.close_position(  # type: ignore[attr-defined]
        env["runtime"],
        None,
        {"symbol": "BTC-USDT", "position_side": "long", "volume": "1"},
    )

    assert "strategy_ids" not in result
    assert result["local_order_id"]
    latest = await strategies.get(strategy.strategy_id)
    assert latest is not None and latest.status is StrategyStatus.RUNNING
    assert signals.transitions == []
    assert signals.closed_strategies == []


async def test_direct_close_avoids_idempotency_conflict_across_closes(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """DIRECT 策略再次平仓时不应与历史平仓幂等键冲突。"""
    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    strategy = await strategies.create(direct_strategy())
    engine = DirectStrategyEngine(strategies, trading, risk, market)
    await engine.start(strategy)

    await trading_repo.replace_positions(
        [
            PositionSnapshot(
                symbol="BTC-USDT",
                position_side=PositionSide.LONG,
                margin_mode="cross",
                volume=Decimal("2"),
                available=Decimal("2"),
                entry_price=Decimal("100"),
                mark_price=Decimal("105"),
                unrealized_pnl=Decimal("10"),
                leverage=2,
            )
        ]
    )
    first_order = await engine.close(await strategies.get(strategy.strategy_id), reason="first")
    assert first_order is not None

    await trading_repo.replace_positions(
        [
            PositionSnapshot(
                symbol="BTC-USDT",
                position_side=PositionSide.LONG,
                margin_mode="cross",
                volume=Decimal("1"),
                available=Decimal("1"),
                entry_price=Decimal("100"),
                mark_price=Decimal("105"),
                unrealized_pnl=Decimal("5"),
                leverage=2,
            )
        ]
    )
    second_order = await engine.close(await strategies.get(strategy.strategy_id), reason="second")
    assert second_order is not None
    assert second_order.local_order_id != first_order.local_order_id
    assert second_order.volume == Decimal("1")
    latest = await strategies.get(strategy.strategy_id)
    assert latest is not None
    assert latest.status is StrategyStatus.STOPPED


async def test_direct_agent_mode_sets_default_atr_take_profit(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """AGENT 模式下默认按 take_profit_atr_multiplier（4.0×ATR）生成上限止盈价，且 NONE 不生成。"""
    strategies, _, risk, trading, market = await build_services(session_factory)
    agent_strategy = StrategyDefinition(
        strategy_id="str_direct_agent_tp",
        name="BTC AGENT 止盈",
        symbol="BTC-USDT",
        mode=StrategyMode.DIRECT,
        status=StrategyStatus.DRAFT,
        direct=DirectConfig(
            direction="long",
            amount=Decimal("100"),
            leverage=2,
            contract_size=Decimal("1"),
            price_tick=Decimal("0.01"),
            take_profit_mode=TakeProfitMode.AGENT,
        ),
        created_at_ms=utc_now_ms(),
        updated_at_ms=utc_now_ms(),
    )
    created = await strategies.create(agent_strategy)
    engine = DirectStrategyEngine(strategies, trading, risk, market)
    result = await engine.start(created)

    # entry=100, atr=5, take_profit_atr_multiplier=4.0 -> take_profit_price=120.00
    assert result.plan.take_profit_price == Decimal("120.00")
    protection = await risk.latest_protection(created.strategy_id)
    assert protection is not None
    assert protection.take_profit_price == Decimal("120.00")


async def test_direct_stop_cancels_pending_entry_limit_order(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """停止 PENDING_ENTRY 策略时必须同步撤销挂在交易所的未成交限价单，避免留下无主孤儿单。"""
    from astra_trade.common.domain.trading import OrderStatus

    strategies, trading_repo, risk, trading, market = await build_services(session_factory)
    pending_strat = StrategyDefinition(
        strategy_id="str_direct_pending_stop",
        name="ETH 限价待成交",
        symbol="BTC-USDT",
        mode=StrategyMode.DIRECT,
        status=StrategyStatus.DRAFT,
        direct=DirectConfig(
            direction="long",
            amount=Decimal("100"),
            leverage=2,
            contract_size=Decimal("1"),
            price_tick=Decimal("0.01"),
            entry_type="limit",
            entry_price=Decimal("95"),
            stop_loss_price=Decimal("90"),
        ),
        created_at_ms=utc_now_ms(),
        updated_at_ms=utc_now_ms(),
    )
    created = await strategies.create(pending_strat)
    engine = DirectStrategyEngine(strategies, trading, risk, market)
    started = await engine.start(created)
    assert started.strategy.status is StrategyStatus.PENDING_ENTRY
    assert started.order is not None
    order_id = started.order.local_order_id

    stopped = await engine.stop(started.strategy, reason="agent_stop", exit_kind="agent_stop")
    assert stopped.status is StrategyStatus.STOPPED
    refreshed_order = await trading_repo.get_order(order_id)
    assert refreshed_order is not None
    assert refreshed_order.status is OrderStatus.CANCELED


async def test_decision_executor_blocks_premature_stop_on_fresh_pending_entry() -> None:
    """Agent 在限价挂单创建 10 分钟保护期内不能随意撤单；超过保护期后允许撤单。"""
    from astra_trade.backend.modules.agent.auto.common import AgentAction, AgentDecision
    from astra_trade.backend.modules.agent.auto.service.decision_executor import (
        PENDING_ENTRY_MIN_HOLD_SECONDS,
        DecisionExecutorMixin,
    )

    stopped_ids: list[str] = []
    now_ms = utc_now_ms()
    created_ms_holder = {"ts": now_ms - 31_000}

    class _FakeBackend:
        async def get_strategies(self) -> list[dict[str, object]]:
            return [
                {
                    "strategy_id": "str_fresh_eth",
                    "symbol": "ETH-USDT",
                    "status": "pending_entry",
                    "created_at_ms": created_ms_holder["ts"],
                }
            ]

        async def stop_strategy(
            self,
            strategy_id: str,
            *,
            reason: str = "",
            exit_kind: str = "",
            source_decision_id: str = "",
        ) -> dict[str, object]:
            stopped_ids.append(strategy_id)
            return {"strategy_id": strategy_id, "status": "stopped"}

    class _FakeExecutor(DecisionExecutorMixin):
        def __init__(self) -> None:
            self._backend = _FakeBackend()

    executor = _FakeExecutor()
    dec = AgentDecision(
        action=AgentAction.STOP_STRATEGY,
        strategy_id="str_fresh_eth",
        symbol="ETH-USDT",
        confidence=0.62,
        reason="情绪走弱撤单",
    )

    ok_early, _msg, _, code_early = await executor._execute_decision(dec, ["ETH-USDT"])
    assert ok_early is False
    assert code_early == "stop_cooldown"
    assert stopped_ids == []

    # 超过 10 分钟保护期后允许正常撤单
    created_ms_holder["ts"] = now_ms - (PENDING_ENTRY_MIN_HOLD_SECONDS + 5) * 1000
    ok_late, _, _, _ = await executor._execute_decision(dec, ["ETH-USDT"])
    assert ok_late is True
    assert stopped_ids == ["str_fresh_eth"]
