"""测试用交易适配器与行情替身。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from decimal import Decimal
from typing import Any

from astra_trade.common.domain.errors import AdapterRejectedError, AdapterUnavailableError
from astra_trade.common.domain.trading import (
    AccountSnapshot,
    CancelOutcome,
    ExchangeOrder,
    OrderRequest,
    OrderStatus,
    PositionSnapshot,
)


class FakeMarketData:
    """可编排价格与 K 线的行情替身，供策略与模拟交易测试使用。"""

    def __init__(self, price: str = "1000", *, atr: str = "10") -> None:
        """初始化默认价格、ATR 与预设 K 线。"""
        self.default_price = Decimal(price)
        self.prices: dict[str, Decimal] = {}
        self.atr_value = Decimal(atr)
        self.bars: list[dict[str, object]] = []
        self.price_calls = 0

    def set_price(self, symbol: str, price: str) -> None:
        """覆盖指定交易对的价格。"""
        self.prices[symbol] = Decimal(price)

    async def price(self, symbol: str) -> Decimal:
        """返回指定交易对价格，未覆盖时用默认价。"""
        self.price_calls += 1
        return self.prices.get(symbol, self.default_price)

    async def atr(self, symbol: str, timeframe: str, period: int) -> Decimal:
        """返回固定 ATR。"""
        return self.atr_value

    async def ticker(self, symbol: str) -> dict[str, object]:
        """返回最小行情快照。"""
        return {"symbol": symbol, "last_price": str(await self.price(symbol))}

    async def tickers(self, symbols: Sequence[str] | None = None) -> dict[str, dict[str, object]]:
        """批量返回行情快照。"""
        codes = list(symbols) if symbols is not None else sorted(self.prices)
        return {code: await self.ticker(code) for code in codes}

    async def klines(self, symbol: str, timeframe: str, limit: int) -> list[dict[str, object]]:
        """返回预设 K 线的最后 ``limit`` 根。"""
        if limit <= 0:
            return []
        return [dict(item) for item in self.bars[-limit:]]


class FakeTradingAdapter:
    """可编排行为的交易适配器。"""

    def __init__(self) -> None:
        """初始化实例。"""
        self.placed: list[tuple[OrderRequest, str]] = []
        self.cancelled: list[dict[str, Any]] = []
        self.place_error: Exception | None = None
        self.place_status = OrderStatus.NEW
        self.cancel_outcome = CancelOutcome(succeeded=("ex-1",))
        self.cancel_error: Exception | None = None
        self.orders: dict[str, ExchangeOrder] = {}
        self.open_orders: list[ExchangeOrder] = []
        self.positions: list[PositionSnapshot] = []
        self.balance = AccountSnapshot(
            currency="USDT",
            equity=Decimal("1000"),
            available=Decimal("800"),
            margin=Decimal("200"),
            unrealized_pnl=Decimal("0"),
            updated_at_ms=1000,
        )
        self.order_handler: Callable[[str], ExchangeOrder] | None = None

    async def place_order(self, request: OrderRequest, *, client_order_id: str) -> ExchangeOrder:
        """记录并返回预设订单。"""
        if self.place_error is not None:
            raise self.place_error
        self.placed.append((request, client_order_id))
        exchange_id = f"ex-{len(self.placed)}"
        order = ExchangeOrder(
            exchange_order_id=exchange_id,
            status=self.place_status,
            volume=request.volume,
            filled_volume=Decimal("0"),
            avg_price=Decimal("0"),
            price=request.price,
            symbol=request.symbol,
            side=request.side,
            position_side=request.position_side,
            order_type=request.order_type,
            client_order_id=client_order_id,
            reduce_only=request.reduce_only,
        )
        self.orders[exchange_id] = order
        self.open_orders.append(order)
        return order

    async def cancel_order(
        self,
        *,
        symbol: str,
        order_id: str | None = None,
        client_order_id: str | None = None,
    ) -> CancelOutcome:
        """记录撤单并返回预设结果。"""
        if self.cancel_error is not None:
            raise self.cancel_error
        self.cancelled.append(
            {"symbol": symbol, "order_id": order_id, "client_order_id": client_order_id}
        )
        return self.cancel_outcome

    async def get_order(
        self,
        *,
        symbol: str,
        order_id: str | None = None,
        client_order_id: str | None = None,
    ) -> ExchangeOrder:
        """按订单 ID 返回预设订单。"""
        if self.order_handler is not None:
            return self.order_handler(order_id or client_order_id or "")
        if order_id is not None and order_id in self.orders:
            return self.orders[order_id]
        raise AdapterRejectedError(f"订单不存在: {order_id}")

    async def get_open_orders(self, *, symbol: str | None = None) -> list[ExchangeOrder]:
        """返回未完成订单。"""
        return list(self.open_orders)

    async def get_positions(self) -> list[PositionSnapshot]:
        """返回预设持仓。"""
        return list(self.positions)

    async def get_balance(self) -> AccountSnapshot:
        """返回预设余额。"""
        return self.balance


def rejected(message: str = "rejected") -> AdapterRejectedError:
    """构造交易所拒绝异常。"""
    return AdapterRejectedError(message)


def unavailable(message: str = "timeout") -> AdapterUnavailableError:
    """构造状态未知异常。"""
    return AdapterUnavailableError(message)
