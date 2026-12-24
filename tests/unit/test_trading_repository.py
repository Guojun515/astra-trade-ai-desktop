"""交易仓储测试（临时 SQLite，不需要交易所）。"""

from __future__ import annotations

from decimal import Decimal

from astra_trade.backend.modules.trading.repository.trading_repository import TradingRepository
from astra_trade.common.domain.trading import (
    AccountSnapshot,
    FillSnapshot,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
    PositionSnapshot,
    TradeEventType,
)


def limit_request(key: str = "idem-1") -> OrderRequest:
    """构造一笔用于仓储测试的限价订单请求。"""
    return OrderRequest(
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        volume=Decimal("2"),
        order_type=OrderType.LIMIT,
        price=Decimal("100"),
        idempotency_key=key,
        client_order_id="10001",
    )


async def insert(repository: TradingRepository, key: str = "idem-1"):
    """向仓储插入一笔订单并返回快照。"""
    request = limit_request(key)
    return await repository.insert_order(
        request,
        local_order_id=f"ord-{key}",
        request_id=f"req-{key}",
        idempotency_key=key,
        client_order_id=request.client_order_id or "10001",
    )


async def test_insert_order_is_idempotent(repository: TradingRepository) -> None:
    """验证相同幂等键重复插入不会产生重复订单。"""
    first = await insert(repository)
    second = await insert(repository)
    assert first.local_order_id == second.local_order_id
    assert first.status is OrderStatus.PENDING_NEW
    assert len(await repository.list_orders()) == 1


async def test_update_order(repository: TradingRepository) -> None:
    """验证订单更新会写入状态、成交与交易所订单号，并可按交易所订单号查询。"""
    order = await insert(repository)
    updated = await repository.update_order(
        order.local_order_id,
        status=OrderStatus.NEW,
        exchange_order_id="999",
        filled_volume=Decimal("1"),
        avg_price=Decimal("99.5"),
        submitted_at_ms=100,
    )
    assert updated.status is OrderStatus.NEW
    assert updated.exchange_order_id == "999"
    assert updated.filled_volume == Decimal("1")
    assert updated.avg_price == Decimal("99.5")
    assert updated.submitted_at_ms == 100

    by_exchange = await repository.find_by_exchange_order_id("999")
    assert by_exchange is not None
    assert by_exchange.local_order_id == order.local_order_id


async def test_open_orders(repository: TradingRepository) -> None:
    """验证未完成订单列表会排除已撤单订单。"""
    order = await insert(repository)
    assert len(await repository.list_open_orders()) == 1
    await repository.update_order(order.local_order_id, status=OrderStatus.CANCELED)
    assert await repository.list_open_orders() == []


async def test_fill_deduplication(repository: TradingRepository) -> None:
    """验证相同成交 ID 只写入一次，重复写入返回 False。"""
    order = await insert(repository)
    fill = FillSnapshot(
        exchange_trade_id="trade-1",
        exchange_order_id="999",
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        position_side=PositionSide.BOTH,
        price=Decimal("100"),
        volume=Decimal("1"),
        created_at_ms=1000,
    )
    assert await repository.add_fill(local_order_id=order.local_order_id, order=order, fill=fill)
    assert not await repository.add_fill(
        local_order_id=order.local_order_id, order=order, fill=fill
    )
    fills = await repository.list_fills(order.local_order_id)
    assert len(fills) == 1
    assert fills[0].price == Decimal("100")


async def test_fee_totals_by_order(repository: TradingRepository) -> None:
    """按订单汇总成交手续费，无成交或空入参不报错。"""
    first = await insert(repository, key="idem-1")
    second = await insert(repository, key="idem-2")

    def fill(trade_id: str, fee: str, created_at: int) -> FillSnapshot:
        return FillSnapshot(
            exchange_trade_id=trade_id,
            exchange_order_id="999",
            symbol="BTC-USDT",
            side=OrderSide.BUY,
            position_side=PositionSide.BOTH,
            price=Decimal("100"),
            volume=Decimal("1"),
            fee=Decimal(fee),
            created_at_ms=created_at,
        )

    order_obj = first
    assert await repository.add_fill(
        local_order_id=first.local_order_id, order=order_obj, fill=fill("trade-1", "0.1", 1000)
    )
    assert await repository.add_fill(
        local_order_id=first.local_order_id, order=order_obj, fill=fill("trade-2", "0.2", 1001)
    )
    assert await repository.add_fill(
        local_order_id=second.local_order_id, order=second, fill=fill("trade-3", "0.05", 1002)
    )

    totals = await repository.fee_totals_by_order(
        [first.local_order_id, second.local_order_id, "missing-order"]
    )
    # 仓储用 clean_decimal 清理 Numeric 存储尾差，可直接精确比较。
    assert totals[first.local_order_id] == Decimal("0.3")
    assert totals[second.local_order_id] == Decimal("0.05")
    assert "missing-order" not in totals
    assert await repository.fee_totals_by_order([]) == {}


async def test_list_fills_since_filters_by_time(repository: TradingRepository) -> None:
    """盈亏分析只统计区间内的成交。"""
    order = await insert(repository)
    for trade_id, created_at in (("trade-old", 500), ("trade-new", 5000)):
        await repository.add_fill(
            local_order_id=order.local_order_id,
            order=order,
            fill=FillSnapshot(
                exchange_trade_id=trade_id,
                exchange_order_id="999",
                symbol="BTC-USDT",
                side=OrderSide.SELL,
                position_side=PositionSide.BOTH,
                price=Decimal("100"),
                volume=Decimal("1"),
                realized_pnl=Decimal("5"),
                fee=Decimal("0.1"),
                created_at_ms=created_at,
            ),
        )

    recent = await repository.list_fills_since(1000)
    assert [item.exchange_trade_id for item in recent] == ["trade-new"]
    assert recent[0].realized_pnl == Decimal("5")
    assert len(await repository.list_fills_since(0)) == 2


async def test_realized_pnl_totals_ignore_deposits(repository: TradingRepository) -> None:
    """累计盈亏汇总成交口径，充入本金不会污染结果。"""
    order = await insert(repository)
    # 初始本金 1000，充入后权益变成 1500：权益差值会误报 +500 盈亏。
    await repository.add_account_snapshot(
        AccountSnapshot(
            currency="USDT",
            equity=Decimal("1500"),
            available=Decimal("1500"),
            margin=Decimal("0"),
            unrealized_pnl=Decimal("0"),
            updated_at_ms=2000,
        )
    )
    for trade_id, created_at, realized, fee in (
        ("trade-a", 500, "10", "0.5"),
        ("trade-b", 5000, "-4", "0.3"),
    ):
        await repository.add_fill(
            local_order_id=order.local_order_id,
            order=order,
            fill=FillSnapshot(
                exchange_trade_id=trade_id,
                exchange_order_id="999",
                symbol="BTC-USDT",
                side=OrderSide.SELL,
                position_side=PositionSide.BOTH,
                price=Decimal("100"),
                volume=Decimal("1"),
                realized_pnl=Decimal(realized),
                fee=Decimal(fee),
                created_at_ms=created_at,
            ),
        )

    realized, fees, count = await repository.realized_pnl_totals()
    assert (realized, fees, count) == (Decimal("6"), Decimal("0.8"), 2)
    # 区间过滤同样生效，且不受本金影响。
    assert await repository.realized_pnl_totals(1000) == (Decimal("-4"), Decimal("0.3"), 1)
    # 没有成交时返回全 0，便于上层区分「无成交」与「盈亏为 0」。
    assert await repository.realized_pnl_totals(10_000) == (Decimal("0"), Decimal("0"), 0)


async def test_positions_replace(repository: TradingRepository) -> None:
    """验证持仓快照整体替换，空列表可清空持仓。"""
    position = PositionSnapshot(
        symbol="BTC-USDT",
        position_side=PositionSide.LONG,
        margin_mode="cross",
        volume=Decimal("1"),
        available=Decimal("1"),
        entry_price=Decimal("100"),
        mark_price=Decimal("101"),
        unrealized_pnl=Decimal("1"),
        leverage=10,
        liquidation_price=Decimal("90"),
        notional=Decimal("1000"),
        initial_margin=Decimal("100"),
        profit_rate=Decimal("0.01"),
        margin_rate=Decimal("0.005"),
        updated_at_ms=1000,
    )
    await repository.replace_positions([position])
    stored = await repository.list_positions()
    assert len(stored) == 1
    assert stored[0].entry_price == Decimal("100")
    assert stored[0].liquidation_price == Decimal("90")
    # 交易所口径字段需要往返一致，供持仓表与风控展示。
    assert stored[0].notional == Decimal("1000")
    assert stored[0].initial_margin == Decimal("100")
    assert stored[0].profit_rate == Decimal("0.01")
    assert stored[0].margin_rate == Decimal("0.005")

    await repository.replace_positions([])
    assert await repository.list_positions() == []


async def test_account_snapshot(repository: TradingRepository) -> None:
    """验证账户快照写入后能读取最新一条。"""
    account = AccountSnapshot(
        currency="USDT",
        equity=Decimal("1000"),
        available=Decimal("800"),
        margin=Decimal("200"),
        unrealized_pnl=Decimal("5"),
        updated_at_ms=1000,
    )
    await repository.add_account_snapshot(account)
    latest = await repository.latest_account()
    assert latest is not None
    assert latest.equity == Decimal("1000")
    assert latest.available == Decimal("800")


async def test_account_baseline_ignores_zero_equity(repository: TradingRepository) -> None:
    """权益为 0 的异常快照不作为盈亏基线。"""
    for equity, updated_at in (("0", 1000), ("50", 2000)):
        await repository.add_account_snapshot(
            AccountSnapshot(
                currency="USDT",
                equity=Decimal(equity),
                available=Decimal(equity),
                margin=Decimal("0"),
                unrealized_pnl=Decimal("0"),
                updated_at_ms=updated_at,
            )
        )
    assert await repository.first_account_equity() == Decimal("50")
    assert await repository.account_equity_at_or_before(3000) == Decimal("50")
    # 早于首笔有效快照的时间点没有可用基线。
    assert await repository.account_equity_at_or_before(1500) is None


async def test_events(repository: TradingRepository) -> None:
    """验证交易事件写入后可携带订单 ID 与负载查询。"""
    event_id = await repository.append_event(
        TradeEventType.ORDER_CREATED.value,
        {"symbol": "BTC-USDT"},
        local_order_id="ord-1",
        now_ms=1000,
    )
    assert event_id.startswith("evt_")
    events = await repository.list_events(local_order_id="ord-1")
    assert len(events) == 1
    assert events[0]["event_type"] == "order_created"
    assert events[0]["payload"]["symbol"] == "BTC-USDT"


async def test_list_orders_pending_fills(repository: TradingRepository) -> None:
    """已成交但未写成交明细的订单才会被列出，补录后不再出现。"""
    order = await insert(repository, key="fill-1")
    await repository.update_order(
        order.local_order_id,
        status=OrderStatus.FILLED,
        exchange_order_id="999",
        filled_volume=Decimal("2"),
        avg_price=Decimal("100"),
    )

    pending = await repository.list_orders_pending_fills(since_ms=0)

    assert [item.local_order_id for item in pending] == [order.local_order_id]
    await repository.add_fill(
        local_order_id=order.local_order_id,
        order=pending[0],
        fill=FillSnapshot(
            exchange_trade_id="t1",
            exchange_order_id="999",
            symbol="BTC-USDT",
            side=OrderSide.BUY,
            position_side=PositionSide.BOTH,
            price=Decimal("100"),
            volume=Decimal("2"),
        ),
    )
    assert await repository.list_orders_pending_fills(since_ms=0) == []
