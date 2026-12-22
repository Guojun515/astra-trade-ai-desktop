"""模拟交易适配器测试：本地撮合、余额推导与状态持久化。"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fakes import FakeMarketData
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.security.secrets import SecretBox, generate_fernet_key
from astra_trade.backend.modules.exchange.adapters.simulated.trading import SimulatedTradingAdapter
from astra_trade.backend.modules.exchange.repository.exchange_repository import ExchangeRepository
from astra_trade.common.domain.errors import AdapterRejectedError
from astra_trade.common.domain.trading import (
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
)

SYMBOL = "BTC-USDT"


def _repository(session_factory: async_sessionmaker[AsyncSession]) -> ExchangeRepository:
    """构造带临时密钥的交易所仓储。"""
    return ExchangeRepository(session_factory, secret_box=SecretBox(generate_fernet_key()))


async def _simulated_account(
    session_factory: async_sessionmaker[AsyncSession], *, balance: str = "1000"
) -> tuple[int, int]:
    """创建模拟交易所与合约账户，返回 ``(exchange_id, account_id)``。"""
    repository = _repository(session_factory)
    exchange = await repository.save_exchange(exchange_code="htx", demo=True)
    account = await repository.save_account(exchange_id=exchange.id, demo_balance=balance)
    return exchange.id, account.id


def _adapter(
    market: Any,
    session_factory: async_sessionmaker[AsyncSession],
    *,
    account_id: int,
    **kwargs: Any,
) -> SimulatedTradingAdapter:
    """构造模拟交易适配器（虚拟资金由交易所服务层读取）。"""
    from astra_trade.backend.modules.exchange.service import demo_balance_provider

    return SimulatedTradingAdapter(
        market,
        demo_balance_provider(session_factory, account_id),
        account_id=account_id,
        **kwargs,
    )


def _market_order(side: OrderSide, volume: str, *, reduce_only: bool = False) -> OrderRequest:
    """构造市价单请求。"""
    return OrderRequest(
        symbol=SYMBOL,
        side=side,
        volume=Decimal(volume),
        order_type=OrderType.MARKET,
        reduce_only=reduce_only,
        idempotency_key=f"{side.value}-{volume}-{reduce_only}",
    )


def _limit_buy(price: str, volume: str = "1") -> OrderRequest:
    """构造限价买单请求。"""
    return OrderRequest(
        symbol=SYMBOL,
        side=OrderSide.BUY,
        volume=Decimal(volume),
        order_type=OrderType.LIMIT,
        price=Decimal(price),
        idempotency_key=f"limit-{price}",
    )


async def test_market_order_fills_at_current_price(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """市价单立即按模拟价成交，余额按杠杆扣减保证金。"""
    exchange_id, account_id = await _simulated_account(session_factory)
    adapter = _adapter(
        FakeMarketData("1000"), session_factory, account_id=account_id, exchange_id=exchange_id
    )
    await adapter.set_leverage(symbol=SYMBOL, leverage=10)

    order = await adapter.place_order(_market_order(OrderSide.BUY, "1"), client_order_id="client-1")
    assert order.status is OrderStatus.FILLED
    assert order.filled_volume == Decimal("1")
    assert order.avg_price == Decimal("1000")
    assert order.client_order_id == "client-1"
    assert order.raw["simulated"] is True

    positions = await adapter.get_positions()
    assert len(positions) == 1
    assert positions[0].position_side is PositionSide.LONG
    assert positions[0].direction == "buy"
    assert positions[0].entry_price == Decimal("1000")
    assert positions[0].unrealized_pnl == Decimal("0")

    snapshot = await adapter.get_balance()
    # 市价 Taker 手续费 = 1000 × 1 × 0.05% = 0.5 USDT。
    assert snapshot.equity == Decimal("999.50000000")
    assert snapshot.margin == Decimal("100")
    assert snapshot.available == Decimal("899.50000000")
    assert snapshot.account_id == account_id
    assert snapshot.exchange_id == exchange_id


async def test_contract_size_scales_notional_and_pnl(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """模拟盘名义价值、保证金与盈亏必须乘以合约面值（BTC-USDT 0.001）。"""
    _, account_id = await _simulated_account(session_factory, balance="1000")
    market = FakeMarketData("1000")
    adapter = _adapter(market, session_factory, account_id=account_id)
    await adapter.set_leverage(symbol=SYMBOL, leverage=10)

    await adapter.place_order(
        OrderRequest(
            symbol=SYMBOL,
            side=OrderSide.BUY,
            volume=Decimal("10"),
            order_type=OrderType.MARKET,
            idempotency_key="cs-open",
            metadata={"contract_size": "0.001"},
        ),
        client_order_id="cs-open",
    )

    positions = await adapter.get_positions()
    assert positions[0].volume == Decimal("10")
    # 名义 = 1000 × 10 × 0.001 = 10；保证金 = 10 / 10 = 1（旧逻辑漏乘面值会得 10000/1000）。
    assert positions[0].notional == Decimal("10")
    assert positions[0].initial_margin == Decimal("1")

    market.set_price(SYMBOL, "1100")
    positions = await adapter.get_positions()
    # 浮盈 = (1100 - 1000) × 10 × 0.001 = 1。
    assert positions[0].unrealized_pnl == Decimal("1")
    assert (await adapter.get_balance()).margin == Decimal("1.1")

    # 平仓用持仓已存的合约面值，即使减仓单未带 contract_size 也应正确。
    await adapter.place_order(
        OrderRequest(
            symbol=SYMBOL,
            side=OrderSide.SELL,
            volume=Decimal("10"),
            order_type=OrderType.MARKET,
            position_side=PositionSide.LONG,
            reduce_only=True,
            idempotency_key="cs-close",
        ),
        client_order_id="cs-close",
    )
    assert await adapter.get_positions() == []
    # 已实现 = (1100 - 1000) × 10 × 0.001 = 1；
    # 开仓 Taker 手续费 = 10 × 0.05% = 0.005，平仓 = 11 × 0.05% = 0.0055。
    assert (await adapter.get_balance()).equity == Decimal("1000.98950000")


async def test_limit_order_waits_until_price_crosses(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """限价单先挂单，价格穿越后由 poll_fills 撮合。"""
    _, account_id = await _simulated_account(session_factory)
    market = FakeMarketData("1000")
    adapter = _adapter(market, session_factory, account_id=account_id)

    order = await adapter.place_order(_limit_buy("900"), client_order_id="client-2")
    assert order.status is OrderStatus.NEW
    open_ids = [item.exchange_order_id for item in await adapter.get_open_orders()]
    assert open_ids == [order.exchange_order_id]
    assert await adapter.poll_fills() == []

    market.set_price(SYMBOL, "890")
    changed = await adapter.poll_fills()
    assert [item.status for item in changed] == [OrderStatus.FILLED]

    fetched = await adapter.get_order(symbol=SYMBOL, order_id=order.exchange_order_id)
    assert fetched.status is OrderStatus.FILLED
    assert fetched.avg_price == Decimal("900")
    assert await adapter.get_open_orders() == []


async def test_cancel_order_is_idempotent(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """撤单成功；重复撤单与终态订单按幂等成功处理。"""
    _, account_id = await _simulated_account(session_factory)
    adapter = _adapter(FakeMarketData(), session_factory, account_id=account_id)
    order = await adapter.place_order(_limit_buy("900"), client_order_id="client-3")

    first = await adapter.cancel_order(symbol=SYMBOL, order_id=order.exchange_order_id)
    assert first.ok is True
    assert first.succeeded == (order.exchange_order_id,)

    second = await adapter.cancel_order(symbol=SYMBOL, client_order_id="client-3")
    assert second.succeeded == (order.exchange_order_id,)

    missing = await adapter.cancel_order(symbol=SYMBOL, order_id="unknown")
    assert missing.succeeded == ()
    assert missing.failed == ("unknown",)
    assert missing.messages == ("模拟账户不存在该订单",)


async def test_get_order_rejects_unknown_order(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """查询不存在的订单抛出适配器拒绝错误。"""
    _, account_id = await _simulated_account(session_factory)
    adapter = _adapter(FakeMarketData(), session_factory, account_id=account_id)
    with pytest.raises(AdapterRejectedError):
        await adapter.get_order(symbol=SYMBOL, order_id="missing")


async def test_reduce_only_requires_matching_position(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """只减仓单必须对应持仓，且数量不能超过持仓。"""
    _, account_id = await _simulated_account(session_factory)
    market = FakeMarketData("1000")
    adapter = _adapter(market, session_factory, account_id=account_id)

    with pytest.raises(AdapterRejectedError):
        await adapter.place_order(
            _market_order(OrderSide.SELL, "1", reduce_only=True), client_order_id="no-position"
        )

    await adapter.place_order(_market_order(OrderSide.BUY, "2"), client_order_id="open")
    with pytest.raises(AdapterRejectedError):
        await adapter.place_order(
            _market_order(OrderSide.SELL, "3", reduce_only=True), client_order_id="too-much"
        )

    market.set_price(SYMBOL, "1100")
    closed = await adapter.place_order(
        _market_order(OrderSide.SELL, "2", reduce_only=True), client_order_id="close"
    )
    assert closed.status is OrderStatus.FILLED
    assert await adapter.get_positions() == []

    snapshot = await adapter.get_balance()
    # 已实现盈亏 = (1100 - 1000) × 2 = 200；
    # Taker 手续费 = 2000 × 0.05% + 2200 × 0.05% = 1.0 + 1.1 = 2.1。
    assert snapshot.equity == Decimal("1197.90000000")
    assert snapshot.margin == Decimal("0")
    assert snapshot.available == Decimal("1197.90000000")


async def test_increase_position_averages_entry_price(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """同向加仓按成交量加权更新开仓均价。"""
    _, account_id = await _simulated_account(session_factory)
    market = FakeMarketData("1000")
    adapter = _adapter(market, session_factory, account_id=account_id)

    await adapter.place_order(_market_order(OrderSide.BUY, "1"), client_order_id="first")
    market.set_price(SYMBOL, "1200")
    await adapter.place_order(_market_order(OrderSide.BUY, "1"), client_order_id="second")

    positions = await adapter.get_positions()
    assert positions[0].volume == Decimal("2")
    assert positions[0].entry_price == Decimal("1100")
    assert positions[0].unrealized_pnl == Decimal("200")


async def test_sell_without_position_opens_short(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """单向持仓模式下卖出开仓即建立空头持仓。"""
    _, account_id = await _simulated_account(session_factory)
    adapter = _adapter(FakeMarketData("1000"), session_factory, account_id=account_id)

    await adapter.place_order(_market_order(OrderSide.SELL, "1"), client_order_id="short")

    positions = await adapter.get_positions()
    assert positions[0].position_side is PositionSide.SHORT
    assert positions[0].direction == "sell"


async def test_state_file_restores_positions_and_respects_trading_switch(
    session_factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    """状态文件跨实例恢复；关闭「允许交易」后只允许减仓。"""
    _, account_id = await _simulated_account(session_factory)
    state_path = tmp_path / "demo" / f"account_{account_id}.json"
    market = FakeMarketData("1000")

    enabled = _adapter(market, session_factory, account_id=account_id, state_path=state_path)
    await enabled.place_order(_market_order(OrderSide.BUY, "1"), client_order_id="open-1")
    assert state_path.exists()

    readonly = _adapter(
        market,
        session_factory,
        account_id=account_id,
        state_path=state_path,
        trading_enabled=False,
    )
    positions = await readonly.get_positions()
    assert [item.volume for item in positions] == [Decimal("1")]

    with pytest.raises(AdapterRejectedError):
        await readonly.place_order(_market_order(OrderSide.BUY, "1"), client_order_id="blocked")

    closed = await readonly.place_order(
        _market_order(OrderSide.SELL, "1", reduce_only=True), client_order_id="close"
    )
    assert closed.status is OrderStatus.FILLED
    assert await readonly.get_positions() == []


async def test_set_leverage_rejects_non_positive(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """杠杆必须为正整数。"""
    _, account_id = await _simulated_account(session_factory)
    adapter = _adapter(FakeMarketData(), session_factory, account_id=account_id)
    with pytest.raises(AdapterRejectedError):
        await adapter.set_leverage(symbol=SYMBOL, leverage=0)


async def test_balance_reads_simulated_deposit_from_database(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """充入虚拟资金后无需重建适配器即可生效。"""
    repository = _repository(session_factory)
    exchange = await repository.save_exchange(exchange_code="htx", demo=True)
    account = await repository.save_account(exchange_id=exchange.id, demo_balance="100")
    adapter = _adapter(
        FakeMarketData(), session_factory, account_id=account.id, exchange_id=exchange.id
    )

    assert (await adapter.get_balance()).equity == Decimal("100")
    await repository.deposit_demo_funds(account.id, "900")
    refreshed = await adapter.get_balance()
    assert refreshed.equity == Decimal("1000")
    assert refreshed.margin == Decimal("0")
    assert refreshed.available == Decimal("1000")


async def test_balance_returns_zero_for_missing_account(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """账户不存在时回退为 0，避免余额整体不可读。"""
    adapter = _adapter(FakeMarketData(), session_factory, account_id=404)
    snapshot = await adapter.get_balance()
    assert snapshot.equity == Decimal("0")
    assert snapshot.available == Decimal("0")


async def test_get_fills_derives_from_filled_order(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """模拟盘成交明细由订单推导，平仓订单带已实现盈亏。"""
    _, account_id = await _simulated_account(session_factory)
    market = FakeMarketData("1000")
    adapter = _adapter(market, session_factory, account_id=account_id)

    opened = await adapter.place_order(_market_order(OrderSide.BUY, "1"), client_order_id="open")
    open_fills = await adapter.get_fills(symbol=SYMBOL, order_id=opened.exchange_order_id)
    assert len(open_fills) == 1
    assert open_fills[0].volume == Decimal("1")
    assert open_fills[0].fee == Decimal("0.50000000")
    assert open_fills[0].realized_pnl == Decimal("0")

    market.set_price(SYMBOL, "1100")
    closed = await adapter.place_order(
        _market_order(OrderSide.SELL, "1", reduce_only=True), client_order_id="close"
    )
    closed_fills = await adapter.get_fills(symbol=SYMBOL, order_id=closed.exchange_order_id)

    assert len(closed_fills) == 1
    assert closed_fills[0].fee == Decimal("0.55000000")
    assert closed_fills[0].realized_pnl == Decimal("100")
    assert closed_fills[0].price == Decimal("1100")


async def test_maker_limit_fill_charges_maker_fee_and_persists(
    session_factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    """挂单等待成交按 HTX Maker 0.02% 计费，并在重启恢复后保留已扣手续费。"""
    _, account_id = await _simulated_account(session_factory, balance="1000")
    state_path = tmp_path / "demo" / f"account_{account_id}.json"
    market = FakeMarketData("1000")
    adapter = _adapter(market, session_factory, account_id=account_id, state_path=state_path)

    order = await adapter.place_order(_limit_buy("900", "2"), client_order_id="maker-1")
    assert order.status is OrderStatus.NEW

    market.set_price(SYMBOL, "890")
    await adapter.poll_fills()
    market.set_price(SYMBOL, "900")
    fills = await adapter.get_fills(symbol=SYMBOL, order_id=order.exchange_order_id)
    # Maker 手续费 = 900 × 2 × 0.02% = 0.36 USDT。
    assert fills[0].fee == Decimal("0.36000000")
    assert (await adapter.get_balance()).equity == Decimal("999.64000000")

    reloaded = _adapter(market, session_factory, account_id=account_id, state_path=state_path)
    assert (await reloaded.get_balance()).equity == Decimal("999.64000000")
