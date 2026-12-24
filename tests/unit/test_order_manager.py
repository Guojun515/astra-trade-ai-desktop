"""订单管理器测试（临时 SQLite + 伪适配器）。"""

from __future__ import annotations

from decimal import Decimal

import pytest
from fakes import FakeTradingAdapter, rejected, unavailable

from astra_trade.backend.modules.trading.repository.trading_repository import TradingRepository
from astra_trade.backend.modules.trading.service.order_service import OrderManager
from astra_trade.common.domain.errors import IdempotencyConflict
from astra_trade.common.domain.trading import (
    ExchangeOrder,
    FillSnapshot,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
)


def market_request(key: str | None = "idem-1", volume: str = "2") -> OrderRequest:
    """构造一笔用于订单管理器测试的市价单请求。"""
    return OrderRequest(
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        volume=Decimal(volume),
        order_type=OrderType.MARKET,
        idempotency_key=key,
    )


def test_numeric_client_order_id_within_htx_range() -> None:
    """客户端订单 ID 必须落在 HTX 允许的 64 位正整数范围内。"""
    from astra_trade.backend.modules.trading.service.order_service import _numeric_client_order_id

    limit = 9_223_372_036_854_775_807
    for now_ms in (0, 1000, 1_765_336_950_199, 4_102_444_800_000):
        value = int(_numeric_client_order_id(now_ms))
        assert 1 <= value <= limit
        assert len(str(value)) <= 19
    # 同一毫秒连续生成不会退化成同一个值（随机后缀 3 位）。
    values = {_numeric_client_order_id(1_765_336_950_199) for _ in range(20)}
    assert len(values) > 1


async def test_submit_order(repository: TradingRepository) -> None:
    """验证提交订单会回填交易所订单号并记录创建/接受事件。"""
    adapter = FakeTradingAdapter()
    manager = OrderManager(repository, adapter, clock=lambda: 1000)

    order = await manager.submit(market_request())

    assert order.status is OrderStatus.NEW
    assert order.exchange_order_id == "ex-1"
    assert order.submitted_at_ms == 1000
    assert len(adapter.placed) == 1
    # 下单用的客户端订单 ID 必须能通过交易所的范围校验。
    assert adapter.placed[0][1] == order.client_order_id
    assert 1 <= int(order.client_order_id) <= 9_223_372_036_854_775_807
    events = await repository.list_events(local_order_id=order.local_order_id)
    event_types = [event["event_type"] for event in events]
    assert "order_created" in event_types
    assert "order_accepted" in event_types


async def test_submit_is_idempotent(repository: TradingRepository) -> None:
    """验证相同幂等键重复提交只调用一次适配器。"""
    adapter = FakeTradingAdapter()
    manager = OrderManager(repository, adapter, clock=lambda: 1000)

    first = await manager.submit(market_request())
    second = await manager.submit(market_request())

    assert first.local_order_id == second.local_order_id
    assert len(adapter.placed) == 1


async def test_idempotency_conflict(repository: TradingRepository) -> None:
    """验证同一幂等键对应不同请求时抛出冲突。"""
    adapter = FakeTradingAdapter()
    manager = OrderManager(repository, adapter, clock=lambda: 1000)
    await manager.submit(market_request())

    with pytest.raises(IdempotencyConflict):
        await manager.submit(market_request(volume="3"))


async def test_submit_rejected(repository: TradingRepository) -> None:
    """验证适配器拒绝后订单进入 REJECTED 并保留错误信息。"""
    adapter = FakeTradingAdapter()
    adapter.place_error = rejected("insufficient margin")
    manager = OrderManager(repository, adapter, clock=lambda: 1000)

    order = await manager.submit(market_request())

    assert order.status is OrderStatus.REJECTED
    assert order.error_message == "insufficient margin"


async def test_rejected_order_does_not_block_retry(
    repository: TradingRepository,
) -> None:
    """被交易所拒绝的订单不应阻塞策略重试（幂等键派生新值）。"""
    adapter = FakeTradingAdapter()
    adapter.place_error = rejected("client_order_id 不合法")
    manager = OrderManager(repository, adapter, clock=lambda: 1000)
    first = await manager.submit(market_request())
    assert first.status is OrderStatus.REJECTED

    adapter.place_error = None
    second = await manager.submit(market_request())

    assert second.local_order_id != first.local_order_id
    assert second.status is OrderStatus.NEW
    assert len(adapter.placed) == 1


async def test_submit_unknown_when_adapter_unavailable(
    repository: TradingRepository,
) -> None:
    """验证适配器不可用时订单标记为 UNKNOWN。"""
    adapter = FakeTradingAdapter()
    adapter.place_error = unavailable("timeout")
    manager = OrderManager(repository, adapter, clock=lambda: 1000)

    order = await manager.submit(market_request())

    assert order.status is OrderStatus.UNKNOWN
    assert order.is_uncertain


async def test_cancel_order(repository: TradingRepository) -> None:
    """验证撤单会调用适配器并更新订单状态。"""
    adapter = FakeTradingAdapter()
    manager = OrderManager(repository, adapter, clock=lambda: 1000)
    order = await manager.submit(market_request())

    cancelled = await manager.cancel(order.local_order_id)

    assert cancelled.status is OrderStatus.CANCELED
    assert adapter.cancelled[0]["order_id"] == "ex-1"
    assert adapter.cancelled[0]["client_order_id"] == order.client_order_id


async def test_cancel_pending_before_submit_is_local(
    repository: TradingRepository,
) -> None:
    """验证尚未提交的本地订单可直接本地撤销。"""
    adapter = FakeTradingAdapter()
    request = market_request()
    pending = await repository.insert_order(
        request,
        local_order_id="ord-local",
        request_id="req-local",
        idempotency_key="idem-local",
        client_order_id="10001",
    )
    manager = OrderManager(repository, adapter, clock=lambda: 1000)

    cancelled = await manager.cancel(pending.local_order_id)

    assert cancelled.status is OrderStatus.CANCELED
    assert adapter.cancelled == []


async def test_cancel_unknown_when_adapter_fails(
    repository: TradingRepository,
) -> None:
    """验证撤单通信失败后订单标记为 UNKNOWN。"""
    adapter = FakeTradingAdapter()
    adapter.cancel_error = unavailable("timeout")
    manager = OrderManager(repository, adapter, clock=lambda: 1000)
    order = await manager.submit(market_request())

    cancelled = await manager.cancel(order.local_order_id)

    assert cancelled.status is OrderStatus.UNKNOWN


async def test_apply_fill_is_idempotent(repository: TradingRepository) -> None:
    """验证成交累计、状态推进与重复成交去重。"""
    adapter = FakeTradingAdapter()
    manager = OrderManager(repository, adapter, clock=lambda: 1000)
    order = await manager.submit(market_request(volume="2"))

    first = FillSnapshot(
        exchange_trade_id="trade-1",
        exchange_order_id=order.exchange_order_id,
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        position_side=PositionSide.BOTH,
        price=Decimal("100"),
        volume=Decimal("1"),
        created_at_ms=1000,
    )
    second = FillSnapshot(
        exchange_trade_id="trade-2",
        exchange_order_id=order.exchange_order_id,
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        position_side=PositionSide.BOTH,
        price=Decimal("102"),
        volume=Decimal("1"),
        created_at_ms=1001,
    )

    assert await manager.apply_fill(order.local_order_id, first)
    partially = await repository.get_order(order.local_order_id)
    assert partially is not None
    assert partially.status is OrderStatus.PARTIALLY_FILLED
    assert partially.filled_volume == Decimal("1")

    assert await manager.apply_fill(order.local_order_id, second)
    filled = await repository.get_order(order.local_order_id)
    assert filled is not None
    assert filled.status is OrderStatus.FILLED
    assert filled.filled_volume == Decimal("2")
    assert filled.avg_price == Decimal("101")

    assert not await manager.apply_fill(order.local_order_id, first)


async def test_reconcile_open_orders_marks_missing_unknown(
    repository: TradingRepository,
) -> None:
    """验证交易所缺失的本地未完成订单会被标记为 UNKNOWN。"""
    adapter = FakeTradingAdapter()
    manager = OrderManager(repository, adapter, clock=lambda: 1000)
    order = await manager.submit(market_request())
    adapter.open_orders.clear()

    reconciled = await manager.reconcile_open_orders()

    assert len(reconciled) == 1
    assert reconciled[0].local_order_id == order.local_order_id
    assert reconciled[0].status is OrderStatus.UNKNOWN


async def test_reconcile_imports_unknown_exchange_order(
    repository: TradingRepository,
) -> None:
    """测试从交易所恢复本地缺失的订单。"""
    from astra_trade.common.domain.trading import ExchangeOrder, OrderSide, PositionSide

    adapter = FakeTradingAdapter()
    adapter.open_orders.append(
        ExchangeOrder(
            exchange_order_id="ex-remote",
            status=OrderStatus.NEW,
            volume=Decimal("2"),
            price=Decimal("100"),
            symbol="BTC-USDT",
            side=OrderSide.SELL,
            position_side=PositionSide.LONG,
            order_type=OrderType.LIMIT,
            client_order_id="555",
        )
    )
    manager = OrderManager(repository, adapter, clock=lambda: 1000)

    reconciled = await manager.reconcile_open_orders()

    assert len(reconciled) == 1
    imported = reconciled[0]
    assert imported.exchange_order_id == "ex-remote"
    assert imported.symbol == "BTC-USDT"
    assert imported.side is OrderSide.SELL
    assert imported.status is OrderStatus.NEW
    stored = await repository.find_by_idempotency_key("555")
    assert stored is not None
    assert stored.local_order_id == imported.local_order_id


async def test_reconcile_resolves_missing_open_order_when_terminal(
    repository: TradingRepository,
) -> None:
    """本地活跃单在重启期间已成交或已撤单时，对账应查询单笔订单并直接收敛为终态。"""
    from astra_trade.common.domain.trading import ExchangeOrder

    adapter = FakeTradingAdapter()
    manager = OrderManager(repository, adapter, clock=lambda: 1000)
    order = await manager.submit(market_request())
    adapter.open_orders.clear()
    adapter.orders[order.exchange_order_id] = ExchangeOrder(
        exchange_order_id=order.exchange_order_id,
        status=OrderStatus.FILLED,
        volume=Decimal("2"),
        filled_volume=Decimal("2"),
        avg_price=Decimal("100"),
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        position_side=PositionSide.BOTH,
        order_type=OrderType.MARKET,
        client_order_id=order.client_order_id,
    )

    reconciled = await manager.reconcile_open_orders()

    assert len(reconciled) == 1
    assert reconciled[0].status is OrderStatus.FILLED
    assert reconciled[0].filled_volume == Decimal("2")
    assert reconciled[0].is_uncertain is False


async def test_reconcile_clears_error_message_when_unknown_recovers(
    repository: TradingRepository,
) -> None:
    """UNKNOWN 订单重新在交易所挂单列表确认后，应恢复为 NEW 并清除旧错误信息。"""
    adapter = FakeTradingAdapter()
    manager = OrderManager(repository, adapter, clock=lambda: 1000)
    await manager.submit(market_request())
    saved_open = list(adapter.open_orders)
    adapter.open_orders.clear()

    first = await manager.reconcile_open_orders()
    assert first[0].status is OrderStatus.UNKNOWN
    assert first[0].error_message == "交易所无此未完成订单"

    adapter.open_orders = saved_open
    recovered = await manager.reconcile_open_orders()
    assert recovered[0].status is OrderStatus.NEW
    assert recovered[0].error_message is None


async def test_apply_exchange_order_keeps_local_fill_precision(
    repository: TradingRepository,
) -> None:
    """交易所快照缺失成交数据（0 值）时不应把本地已确认的价量清零。"""
    adapter = FakeTradingAdapter()
    manager = OrderManager(repository, adapter, clock=lambda: 1000)
    order = await manager.submit(market_request(volume="2"))
    await manager.apply_fill(
        order.local_order_id,
        FillSnapshot(
            exchange_trade_id="trade-1",
            exchange_order_id=order.exchange_order_id,
            symbol="BTC-USDT",
            side=OrderSide.BUY,
            position_side=PositionSide.BOTH,
            price=Decimal("0.046540"),
            volume=Decimal("1"),
            created_at_ms=1001,
        ),
    )

    degraded = ExchangeOrder(
        exchange_order_id=order.exchange_order_id or "ex-1",
        status=OrderStatus.FILLED,
        volume=Decimal("2"),
        filled_volume=Decimal("0"),
        avg_price=Decimal("0"),
        symbol="BTC-USDT",
    )
    merged = await manager.apply_exchange_order(order.local_order_id, degraded)

    assert merged.status is OrderStatus.FILLED
    assert merged.filled_volume == Decimal("1")
    # Numeric(38,18) 往返会产生微小尾差，按 6 位小数比较。
    assert merged.avg_price.quantize(Decimal("0.000001")) == Decimal("0.046540")
    persisted = await repository.get_order(order.local_order_id)
    assert persisted is not None
    assert persisted.filled_volume == Decimal("1")
    assert persisted.avg_price.quantize(Decimal("0.000001")) == Decimal("0.046540")


async def test_apply_exchange_order_still_accepts_real_fills(
    repository: TradingRepository,
) -> None:
    """交易所返回真实成交值时正常写入，保护逻辑不误伤。"""
    adapter = FakeTradingAdapter()
    manager = OrderManager(repository, adapter, clock=lambda: 1000)
    order = await manager.submit(market_request(volume="2"))

    snapshot = ExchangeOrder(
        exchange_order_id=order.exchange_order_id or "ex-1",
        status=OrderStatus.FILLED,
        volume=Decimal("2"),
        filled_volume=Decimal("2"),
        avg_price=Decimal("0.046540"),
        symbol="BTC-USDT",
    )
    merged = await manager.apply_exchange_order(order.local_order_id, snapshot)

    assert merged.status is OrderStatus.FILLED
    assert merged.filled_volume == Decimal("2")
    assert merged.avg_price == Decimal("0.046540")


async def test_apply_exchange_order_skips_noop_pending_snapshot(
    repository: TradingRepository,
) -> None:
    """轮询重复应用同一未成交快照时不应重复追加“订单已受理”事件。"""
    adapter = FakeTradingAdapter()
    manager = OrderManager(repository, adapter, clock=lambda: 1000)
    order = await manager.submit(market_request(volume="2"))

    pending = ExchangeOrder(
        exchange_order_id=order.exchange_order_id or "ex-1",
        status=OrderStatus.NEW,
        volume=Decimal("2"),
        filled_volume=Decimal("0"),
        avg_price=Decimal("0"),
        symbol="BTC-USDT",
    )
    for _ in range(5):
        merged = await manager.apply_exchange_order(order.local_order_id, pending)
        assert merged.status is OrderStatus.NEW

    async def count_events() -> tuple[int, int]:
        events = await repository.list_events(local_order_id=order.local_order_id)
        types = [item["event_type"] for item in events]
        return types.count("order_accepted"), types.count("order_filled")

    accepted_count, filled_count = await count_events()
    assert accepted_count == 1
    assert filled_count == 0

    # 之后真实成交仍然必须触发 order_filled 事件。
    await manager.apply_fill(
        order.local_order_id,
        FillSnapshot(
            exchange_trade_id="trade-1",
            exchange_order_id=order.exchange_order_id or "ex-1",
            symbol="BTC-USDT",
            side=OrderSide.BUY,
            position_side=PositionSide.BOTH,
            price=Decimal("100"),
            volume=Decimal("2"),
            created_at_ms=1001,
        ),
    )
    accepted_count, filled_count = await count_events()
    assert accepted_count == 1
    assert filled_count == 1


async def test_status_events_carry_symbol(repository: TradingRepository) -> None:
    """订单状态事件负载应携带交易对，便于日志页筛选与展示。"""
    adapter = FakeTradingAdapter()
    manager = OrderManager(repository, adapter, clock=lambda: 1000)
    order = await manager.submit(market_request())

    events = await repository.list_events(local_order_id=order.local_order_id)
    status_events = [item for item in events if item["event_type"] != "order_created"]
    assert status_events
    for item in status_events:
        assert item["payload"]["symbol"] == "BTC-USDT"
        assert item["symbol"] == "BTC-USDT"
