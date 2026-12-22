"""HTX 交易适配器映射测试（不需要网络与凭证）。"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from astra_trade.backend.modules.exchange.adapters.htx.common.errors import (
    HtxApiError,
    HtxTransportError,
)
from astra_trade.backend.modules.exchange.adapters.htx.common.models import (
    HtxAccountBalance,
    HtxCancelResult,
    HtxFill,
    HtxLeverage,
    HtxOrder,
    HtxOrderDetail,
    HtxPlaceOrderResult,
    HtxPosition,
)
from astra_trade.backend.modules.exchange.adapters.htx.trading.perp import HtxPerpAdapter
from astra_trade.common.domain.errors import AdapterRejectedError, AdapterUnavailableError
from astra_trade.common.domain.trading import (
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
)


def make_adapter() -> tuple[HtxPerpAdapter, AsyncMock]:
    """创建绑定伪 REST 客户端的适配器，便于断言底层调用。"""
    client = AsyncMock()
    return HtxPerpAdapter(client), client


def order_request() -> OrderRequest:
    """构造一笔用于映射测试的限价做多订单。"""
    return OrderRequest(
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        volume=Decimal("2"),
        order_type=OrderType.LIMIT,
        price=Decimal("100"),
        position_side=PositionSide.LONG,
        idempotency_key="idem-1",
        client_order_id="10001",
    )


def htx_order() -> HtxOrder:
    """构造一笔已成交的 HTX 订单快照。"""
    return HtxOrder.from_api(
        {
            "order_id": "999",
            "client_order_id": "10001",
            "contract_code": "BTC-USDT",
            "side": "buy",
            "position_side": "long",
            "type": "limit",
            "state": "filled",
            "margin_mode": "cross",
            "price": "100",
            "volume": "2",
            "trade_volume": "2",
            "trade_avg_price": "100",
            "trade_turnover": "200",
            "fee": "-0.1",
            "profit": "0",
            "reduce_only": False,
            "time_in_force": "gtc",
            "created_time": 1000,
            "updated_time": 1001,
        }
    )


async def test_place_order_mapping() -> None:
    """验证下单参数映射与交易所订单号回填。"""
    adapter, client = make_adapter()
    client.place_order.return_value = HtxPlaceOrderResult(order_id="999", client_order_id="10001")

    result = await adapter.place_order(order_request(), client_order_id="10001")

    assert result.exchange_order_id == "999"
    assert result.status is OrderStatus.NEW
    kwargs = client.place_order.await_args.kwargs
    assert kwargs["contract_code"] == "BTC-USDT"
    assert kwargs["side"] == "buy"
    assert kwargs["order_type"] == "limit"
    assert kwargs["volume"] == Decimal("2")
    assert kwargs["price"] == Decimal("100")
    assert kwargs["position_side"] == "long"
    assert kwargs["client_order_id"] == "10001"
    assert kwargs["reduce_only"] is False


async def test_place_market_order_uses_opponent_price_and_local_stop() -> None:
    """市价开仓只指定对手价，不随单发送原生 TP/SL（HTX 会返回 1069）。"""
    adapter, client = make_adapter()
    client.place_order.return_value = HtxPlaceOrderResult(order_id="999", client_order_id="10001")
    request = OrderRequest(
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        volume=Decimal("1"),
        order_type=OrderType.MARKET,
        position_side=PositionSide.LONG,
        stop_loss_price=Decimal("49555.0"),
        idempotency_key="idem-market",
    )

    await adapter.place_order(request, client_order_id="10001")

    kwargs = client.place_order.await_args.kwargs
    assert kwargs["price_match"] == "opponent"
    assert kwargs["price"] is None
    assert kwargs["sl_trigger_price"] is None
    assert kwargs["tp_trigger_price"] is None


async def test_place_order_rejected() -> None:
    """验证交易所业务拒绝会转换为 AdapterRejectedError。"""
    adapter, client = make_adapter()
    client.place_order.side_effect = HtxApiError("1030", "insufficient margin")

    with pytest.raises(AdapterRejectedError):
        await adapter.place_order(order_request(), client_order_id="10001")


async def test_place_order_transport_unknown() -> None:
    """验证网络异常会转换为 AdapterUnavailableError。"""
    adapter, client = make_adapter()
    client.place_order.side_effect = HtxTransportError("timeout")

    with pytest.raises(AdapterUnavailableError):
        await adapter.place_order(order_request(), client_order_id="10001")


async def test_get_order_mapping() -> None:
    """验证 HTX 订单状态、成交与价格字段映射。"""
    adapter, client = make_adapter()
    client.get_order.return_value = htx_order()

    result = await adapter.get_order(symbol="BTC-USDT", order_id="999")

    assert result.status is OrderStatus.FILLED
    assert result.filled_volume == Decimal("2")
    assert result.avg_price == Decimal("100")
    assert result.price == Decimal("100")
    client.get_order.assert_awaited_once_with("BTC-USDT", order_id="999", client_order_id=None)


async def test_cancel_order_mapping() -> None:
    """验证撤单成功结果能映射为统一撤单结果。"""
    adapter, client = make_adapter()
    client.cancel_order.return_value = HtxCancelResult.from_api(
        {"order_id": "999", "client_order_id": "10001"}
    )

    outcome = await adapter.cancel_order(symbol="BTC-USDT", order_id="999", client_order_id="10001")

    assert outcome.ok
    assert outcome.succeeded == ("999",)


async def test_positions_mapping() -> None:
    """验证 HTX 持仓字段与持仓方向映射。"""
    adapter, client = make_adapter()
    client.get_positions.return_value = [
        HtxPosition.from_api(
            {
                "contract_code": "BTC-USDT",
                "position_side": "long",
                "direction": "buy",
                "margin_mode": "cross",
                "open_avg_price": "100",
                "volume": "1",
                "available": "1",
                "lever_rate": 10,
                "liquidation_price": "90",
                "initial_margin": "10",
                "maintenance_margin": "1",
                "profit_unreal": "1",
                "profit_rate": "0.01",
                "margin_rate": "0.1",
                "last_price": "101",
                "mark_price": "101",
            }
        )
    ]

    positions = await adapter.get_positions()

    assert len(positions) == 1
    assert positions[0].symbol == "BTC-USDT"
    assert positions[0].position_side is PositionSide.LONG
    assert positions[0].mark_price == Decimal("101")
    assert positions[0].liquidation_price == Decimal("90")
    # 持仓量与保证金沿用交易所口径：名义价值 = 保证金 × 杠杆。
    assert positions[0].notional == Decimal("100")
    assert positions[0].initial_margin == Decimal("10")
    assert positions[0].profit_rate == Decimal("0.01")
    assert positions[0].margin_rate == Decimal("0.1")


async def test_balance_mapping() -> None:
    """验证账户余额映射：可用资金取「权益 - 已占用保证金」。

    交易所返回的 ``available_margin`` / 明细 ``available`` 在已持仓账户上等于
    权益，不能当作可用资金，否则会把下单能力高估一个数量级。
    """
    adapter, client = make_adapter()
    client.get_balance.return_value = HtxAccountBalance.from_api(
        {
            "state": "normal",
            "equity": "1000",
            "available_margin": "1000",
            "profit_unreal": "5",
            "initial_margin": "200",
            "maintenance_margin": "10",
            "created_time": 1000,
            "updated_time": 1001,
            "details": [{"currency": "USDT", "available": "1000"}],
        }
    )

    account = await adapter.get_balance()

    assert account.currency == "USDT"
    assert account.equity == Decimal("1000")
    # 真实可用 = 权益 - 初始保证金，而不是交易所给的 1000。
    assert account.available == Decimal("800")
    assert account.margin == Decimal("200")
    assert account.updated_at_ms == 1001


async def test_balance_available_never_exceeds_equity_when_margin_used() -> None:
    """已有持仓占用保证金时，可用资金必须严格小于权益。"""
    adapter, client = make_adapter()
    client.get_balance.return_value = HtxAccountBalance.from_api(
        {
            "state": "normal",
            "equity": "104.101291730899510161",
            "available_margin": "104.101291730899510161",
            "profit_unreal": "0",
            "initial_margin": "95.8877",
            "maintenance_margin": "9.5",
            "created_time": 1000,
            "updated_time": 1001,
            "details": [
                {"currency": "USDT", "available": "104.101291730899510161"},
            ],
        }
    )

    account = await adapter.get_balance()

    # 线上真实案例：权益 104.10、占用 95.89，真实可用只有 8.21。
    assert account.available < account.equity
    assert account.available == account.equity - Decimal("95.8877")


async def test_get_leverages_reads_once_and_keeps_max() -> None:
    """批量读取杠杆只发一次请求，双向持仓取较大值。"""
    adapter, client = make_adapter()
    client.get_leverage = AsyncMock(
        return_value=[
            HtxLeverage(
                contract_code="BTC-USDT",
                margin_mode="cross",
                position_side="long",
                lever_rate=5,
            ),
            HtxLeverage(
                contract_code="BTC-USDT",
                margin_mode="cross",
                position_side="short",
                lever_rate=8,
            ),
            HtxLeverage(
                contract_code="ETH-USDT",
                margin_mode="cross",
                position_side="both",
                lever_rate=3,
            ),
        ]
    )

    rates = await adapter.get_leverages(margin_mode="cross")

    assert rates == {"BTC-USDT": 8, "ETH-USDT": 3}
    assert client.get_leverage.await_count == 1


async def test_get_fills_maps_order_details() -> None:
    """成交明细从订单详情映射为统一快照。"""
    adapter, client = make_adapter()
    client.get_order_details = AsyncMock(
        return_value=HtxOrderDetail(
            order=htx_order(),
            fills=(
                HtxFill.from_api(
                    {
                        "trade_id": "t-1",
                        "order_id": "999",
                        "contract_code": "BTC-USDT",
                        "side": "buy",
                        "position_side": "long",
                        "role": "taker",
                        "trade_price": "100",
                        "trade_volume": "2",
                        "trade_turnover": "200",
                        "trade_fee": "0.5",
                        "profit": "2",
                        "fee_currency": "USDT",
                        "created_time": 1700000000000,
                    }
                ),
            ),
            total_page=1,
            current_page=1,
            total_size=1,
        )
    )

    fills = await adapter.get_fills(symbol="BTC-USDT", order_id="999")

    assert len(fills) == 1
    assert fills[0].exchange_trade_id == "t-1"
    assert fills[0].volume == Decimal("2")
    assert fills[0].fee == Decimal("0.5")
    assert fills[0].realized_pnl == Decimal("2")
    assert fills[0].created_at_ms == 1700000000000


async def test_get_fills_falls_back_to_order_summary() -> None:
    """订单详情不可用时回退为订单级成交汇总。"""
    adapter, client = make_adapter()
    client.get_order_details = AsyncMock(side_effect=RuntimeError("empty data"))
    client.get_order = AsyncMock(return_value=htx_order())

    fills = await adapter.get_fills(symbol="BTC-USDT", order_id="999")

    assert len(fills) == 1
    assert fills[0].exchange_trade_id == "ord-999"
    assert fills[0].volume == Decimal("2")
    assert fills[0].fee == Decimal("-0.1")
    assert fills[0].created_at_ms == 1001


async def test_get_open_orders_paginates_all_pages() -> None:
    """挂单超过单页上限 100 时继续按游标翻页并去重。"""
    adapter, client = make_adapter()

    def make_htx_open(idx: int) -> HtxOrder:
        return HtxOrder.from_api(
            {
                "id": str(10_000 - idx),
                "order_id": f"ord-{idx}",
                "client_order_id": f"c-{idx}",
                "contract_code": "DOGE-USDT",
                "side": "buy",
                "position_side": "long",
                "type": "limit",
                "state": "new",
                "margin_mode": "cross",
                "price": "0.046",
                "volume": "1",
                "trade_volume": "0",
                "trade_avg_price": "0",
                "trade_turnover": "0",
                "fee": "0",
                "profit": "0",
                "reduce_only": False,
                "time_in_force": "gtc",
                "created_time": 1000,
                "updated_time": 1001,
            }
        )

    page1 = [make_htx_open(i) for i in range(100)]
    page2 = [make_htx_open(99), make_htx_open(100), make_htx_open(101)]
    client.get_open_orders = AsyncMock(side_effect=[page1, page2])

    orders = await adapter.get_open_orders(symbol="DOGE-USDT")

    assert len(orders) == 102
    assert orders[0].exchange_order_id == "ord-0"
    assert orders[-1].exchange_order_id == "ord-101"
    assert client.get_open_orders.await_count == 2
    first_call = client.get_open_orders.await_args_list[0].kwargs
    second_call = client.get_open_orders.await_args_list[1].kwargs
    assert first_call == {"contract_code": "DOGE-USDT", "limit": 100}
    assert second_call == {
        "contract_code": "DOGE-USDT",
        "offset": 9901,
        "limit": 100,
        "direct": "next",
    }
