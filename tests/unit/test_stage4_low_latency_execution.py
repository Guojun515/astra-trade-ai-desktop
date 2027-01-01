"""阶段 4 单测：私有 WS 重连对账、WS 止损读价、原生保护单只紧不松、K线闭合事件、批量写库与 post_only。"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from astra_trade.backend.infra.db import Base
from astra_trade.backend.modules.agent.auto.job.bar_scheduler import (
    BarCloseScheduler,
    next_bar_close_ms,
)
from astra_trade.backend.modules.exchange.adapters.htx.common import HtxOrder
from astra_trade.backend.modules.exchange.adapters.htx.trading.provider import (
    HtxLiveTradingSession,
)
from astra_trade.backend.modules.market.job.market_stream import MarketStreamHub
from astra_trade.backend.modules.market.models.entity import MarketKline  # noqa: F401
from astra_trade.backend.modules.market.repository.market_repository import MarketKlineRepository
from astra_trade.backend.modules.trading.job.stop_loss_monitor import StopLossMonitor
from astra_trade.common.domain.account import ExchangeAccountConfig, ExchangeConfig
from astra_trade.common.domain.risk import StopProtection
from astra_trade.common.domain.trading import (
    ExchangeOrder,
    ExecutionPolicy,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
    TimeInForce,
)
from astra_trade.common.utils.time import utc_now_ms


class _FakePrivateWs:
    """模拟 HTX 私有 WS 客户端（可注入消息与重连计数）。"""

    def __init__(self, messages: list[Any]) -> None:
        self._messages = messages
        self.connected = False
        self.reconnect_count = 0
        self.subscribed: list[str] = []

    async def start(self) -> None:
        self.connected = True

    async def stop(self) -> None:
        self.connected = False

    async def subscribe_account(self) -> None:
        self.subscribed.append("account")

    async def subscribe_positions(self) -> None:
        self.subscribed.append("positions")

    async def subscribe_orders(self) -> None:
        self.subscribed.append("orders")

    async def subscribe_fills(self) -> None:
        self.subscribed.append("trade")

    async def messages(self) -> Any:
        for msg in self._messages:
            if isinstance(msg, str) and msg == "RECONNECT":
                self.reconnect_count += 1
                continue
            yield msg


@pytest.mark.asyncio
async def test_htx_private_ws_buffers_orders_and_flags_reconnect() -> None:
    """私有 WS 收到订单推送应进入 poll_fills 队列，断线重连后置位对账标志。"""
    from astra_trade.backend.modules.exchange.adapters.htx.client.ws import HtxWsMessage

    class _FakeRest:
        async def aclose(self) -> None:
            return None

    class _FakeAdapter:
        @staticmethod
        def _to_exchange_order(order: HtxOrder) -> ExchangeOrder:
            return ExchangeOrder(
                exchange_order_id=order.order_id,
                status=OrderStatus.FILLED,
                volume=order.volume,
                filled_volume=order.volume,
                avg_price=order.price or Decimal("100"),
                price=order.price,
                symbol=order.contract_code,
                side=OrderSide.BUY,
                position_side=PositionSide.LONG,
                order_type=OrderType.LIMIT,
            )

    order_msg = HtxWsMessage(
        kind="orders",
        orders=(
            HtxOrder(
                order_id="ord_ws_1",
                client_order_id="12345",
                contract_code="BTC-USDT",
                side="buy",
                position_side="long",
                order_type="limit",
                state="filled",
                margin_mode="cross",
                price=Decimal("50000"),
                volume=Decimal("1"),
                trade_volume=Decimal("1"),
                trade_avg_price=Decimal("50000"),
                trade_turnover=Decimal("50000"),
                fee=Decimal("0"),
                profit=Decimal("0"),
                reduce_only=False,
                time_in_force="gtc",
                created_time_ms=1000,
                updated_time_ms=1000,
                raw={},
            ),
        ),
    )
    fake_ws = _FakePrivateWs(["RECONNECT", order_msg])
    cfg = ExchangeAccountConfig(
        exchange=ExchangeConfig(
            exchange_code="htx",
            exchange_no="htx-1",
            exchange_name="HTX",
            rest_host="https://api.btcgateway.pro",
            api_key="k",
            api_secret="s",
        ),
        account_code="acc1",
        account_name="acc1",
        account_type="futures",
    )
    session = HtxLiveTradingSession(
        cfg,
        _FakeAdapter(),  # type: ignore[arg-type]
        _FakeRest(),  # type: ignore[arg-type]
        ws_client_factory=lambda: fake_ws,  # type: ignore[arg-type,return-value]
    )
    await session.start_private_stream()
    await asyncio.sleep(0.05)

    assert set(fake_ws.subscribed) == {"account", "positions", "orders", "trade"}
    assert session.consume_reconcile_flag() is True
    assert session.consume_reconcile_flag() is False

    polled = await session.poll_fills()
    assert len(polled) == 1
    assert polled[0].exchange_order_id == "ord_ws_1"
    await session.aclose()


@pytest.mark.asyncio
async def test_stop_loss_monitor_ws_price_fallback_and_native_stop_tighten_only() -> None:
    """止损监控优先读未超期 WS 价格，超期回退 REST；原生保护单严格只紧不松。"""
    rest_calls = 0

    class _FakePrices:
        async def price(self, symbol: str) -> Decimal:
            nonlocal rest_calls
            rest_calls += 1
            return Decimal("99")

    monitor = StopLossMonitor(
        engine=None,
        risk=None,  # type: ignore[arg-type]
        prices=_FakePrices(),
    )
    now = utc_now_ms()
    monitor.set_ws_price_provider(lambda sym: (Decimal("101.5"), now), max_stale_ms=5_000)
    assert await monitor._latest_price("BTC-USDT") == Decimal("101.5")
    assert rest_calls == 0

    # 超期 >5s 必须自动回退 REST
    monitor.set_ws_price_provider(lambda sym: (Decimal("101.5"), now - 10_000), max_stale_ms=5_000)
    assert await monitor._latest_price("BTC-USDT") == Decimal("99")
    assert rest_calls == 1

    # 原生保护单只紧不松验证
    placed: list[Decimal] = []

    class _FakeAdapter:
        async def place_stop_order(self, **kwargs: Any) -> Any:
            placed.append(kwargs["stop_price"])

            class _Res:
                exchange_order_id = f"sl_{len(placed)}"

            return _Res()

    prot = StopProtection(
        protection_id="p1",
        strategy_id="s1",
        symbol="BTC-USDT",
        position_side="long",
        entry_price=Decimal("100"),
        atr=Decimal("2"),
        atr_timeframe="1h",
        atr_period=14,
        atr_multiplier=Decimal("2"),
        stop_loss_price=Decimal("95"),
        take_profit_price=Decimal("110"),
    )
    oid1 = await monitor.ensure_native_stop(prot, Decimal("1"), adapter=_FakeAdapter())
    assert oid1 == "sl_1"
    assert placed == [Decimal("95")]

    # 更松的止损（多单下调到 93）必须跳过
    looser = StopProtection(
        protection_id="p1",
        strategy_id="s1",
        symbol="BTC-USDT",
        position_side="long",
        entry_price=Decimal("100"),
        atr=Decimal("2"),
        atr_timeframe="1h",
        atr_period=14,
        atr_multiplier=Decimal("2"),
        stop_loss_price=Decimal("93"),
        take_profit_price=Decimal("110"),
    )
    oid_same = await monitor.ensure_native_stop(looser, Decimal("1"), adapter=_FakeAdapter())
    assert oid_same == "sl_1"
    assert placed == [Decimal("95")]

    # 更紧的止损（多单上调到 98）允许更新
    tighter = StopProtection(
        protection_id="p1",
        strategy_id="s1",
        symbol="BTC-USDT",
        position_side="long",
        entry_price=Decimal("100"),
        atr=Decimal("2"),
        atr_timeframe="1h",
        atr_period=14,
        atr_multiplier=Decimal("2"),
        stop_loss_price=Decimal("98"),
        take_profit_price=Decimal("110"),
    )
    oid2 = await monitor.ensure_native_stop(tighter, Decimal("1"), adapter=_FakeAdapter())
    assert oid2 == "sl_2"
    assert placed == [Decimal("95"), Decimal("98")]


@pytest.mark.asyncio
async def test_bar_close_event_wakes_scheduler_and_default_delay_is_low() -> None:
    """MarketStreamHub 闭合事件应即时通知并唤醒 BarCloseScheduler；默认延迟为 2s。"""
    assert next_bar_close_ms(1_700_000_000_000, 900_000) % 900_000 == 2_000 or (
        next_bar_close_ms(0, 900_000) == 2_000
    )

    hub = MarketStreamHub()
    seen: list[dict[str, Any]] = []

    class _FakeRepo:
        pass

    async def _scope() -> dict[str, Any]:
        return {"exchange_id": 0, "account_id": 0}

    sched = BarCloseScheduler(
        scanner=None,  # type: ignore[arg-type]
        signal_repository=_FakeRepo(),  # type: ignore[arg-type]
        symbols_provider=lambda: ["BTC-USDT"],
        scope_provider=_scope,
    )
    hub.add_bar_closed_listener(seen.append)
    hub.add_bar_closed_listener(sched.notify_bar_closed)

    hub._closed_bars.append({"symbol": "BTC-USDT", "timeframe": "15min", "open_time_ms": 1000})
    hub._flush_once()

    assert len(seen) == 1
    assert sched._bar_wake_event.is_set() is True


@pytest.mark.asyncio
async def test_batched_kline_upsert_and_execution_policy_post_only() -> None:
    """验证批量 K 线 upsert 跨 50 条分批写入正确性，以及 ExecutionPolicy 转换 post_only。"""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, expire_on_commit=False)
    repo = MarketKlineRepository(sf)

    bars = [
        {
            "exchange": "htx",
            "symbol": "BTC-USDT",
            "timeframe": "1min",
            "open_time_ms": 1_700_000_000_000 + i * 60_000,
            "open": "50000",
            "high": "50100",
            "low": "49900",
            "close": str(50000 + i),
            "volume": "10",
            "closed": True,
            "source": "ws",
        }
        for i in range(65)
    ]
    await repo.upsert_many(bars)
    loaded = await repo.load_range(
        "BTC-USDT",
        "1min",
        start_ms=1_700_000_000_000,
        end_ms=1_700_000_000_000 + 70 * 60_000,
        limit=100,
    )
    assert len(loaded) == 65
    # 幂等覆写
    bars[0]["close"] = "50999"
    await repo.upsert_many([bars[0]])
    loaded2 = await repo.load_range(
        "BTC-USDT",
        "1min",
        start_ms=1_700_000_000_000,
        end_ms=1_700_000_000_000,
        limit=1,
    )
    assert Decimal(str(loaded2[0]["close"])) == Decimal("50999")
    await engine.dispose()

    limit_req = OrderRequest(
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        position_side=PositionSide.LONG,
        order_type=OrderType.LIMIT,
        volume=Decimal("1"),
        price=Decimal("50000"),
        margin_mode="cross",
        time_in_force=TimeInForce.GTC,
    )
    policy = ExecutionPolicy(mode="post_only", post_only_timeout_ms=10_000, on_timeout="cancel")
    applied = policy.apply(limit_req)
    assert applied.order_type is OrderType.POST_ONLY
    assert applied.metadata["execution_policy"]["on_timeout"] == "cancel"

    mkt_req = OrderRequest(
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        position_side=PositionSide.LONG,
        order_type=OrderType.MARKET,
        volume=Decimal("1"),
        price=None,
        margin_mode="cross",
        time_in_force=TimeInForce.IOC,
    )
    assert policy.apply(mkt_req).order_type is OrderType.MARKET
