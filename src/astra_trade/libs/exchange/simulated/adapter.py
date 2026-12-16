"""模拟交易适配器：完全本地撮合，不访问交易所的私有接口。

模拟交易所（``exchange_info.demo``）下的账户不签名、不调用私有 REST，
下单、撤单、持仓、余额全部由本适配器在本地实现；行情由交易所公共行情
注入（与实盘账户同一份价格），因此模拟成交价与真实市场价格一致：

* 市价单按当前市场价立即全部成交；
* 限价单价格穿越后成交，未穿越时保持挂单，由 :meth:`poll_fills` 周期撮合；
* 只减仓单严格按持仓数量校验，数量不足直接拒绝；
* 余额 = 虚拟资金 + 已实现盈亏 + 未实现盈亏，保证金按名义价值 / 杠杆估算。

订单、持仓、杠杆与已实现盈亏会写入 JSON 状态文件，Worker 重启后仍能继续
对账；状态文件缺失时本地订单在启动对账中会被标记为未知，与真实交易所
丢单时的处理一致。
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.domain.errors import AdapterRejectedError
from astra_trade.libs.domain.trading import (
    AccountSnapshot,
    CancelOutcome,
    ExchangeOrder,
    FillSnapshot,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
    PositionSnapshot,
)
from astra_trade.libs.market.ports import MarketDataPort
from astra_trade.libs.storage.models.exchange import ExchangeAccount

logger = structlog.get_logger(__name__)

_ZERO = Decimal("0")
_ONE = Decimal("1")
# 参考 HTX U本位永续合约标准费率（VIP 0）：Maker 0.02%，Taker 0.05%。
_DEFAULT_MAKER_FEE_RATE = Decimal("0.0002")
_DEFAULT_TAKER_FEE_RATE = Decimal("0.0005")
_FEE_STEP = Decimal("0.00000001")


def _contract_size_of(source: Any) -> Decimal:
    """从订单请求或状态字典读取合约面值；缺失或非法时按 1 张=1 币处理。

    线性合约的名义价值 = 张数 × 合约面值 × 价格，模拟盘必须与交易所口径一致，
    否则 BTC-USDT（面值 0.001）等合约的持仓量、保证金、盈亏会被放大 1/面值 倍。
    """
    raw = source.get("contract_size") if isinstance(source, Mapping) else None
    if raw is None:
        return _ONE
    try:
        value = Decimal(str(raw))
    except (ArithmeticError, TypeError, ValueError):
        return _ONE
    return value if value > 0 else _ONE


@dataclass
class _SimulatedOrder:
    """本地订单状态。"""

    exchange_order_id: str
    client_order_id: str
    symbol: str
    side: OrderSide
    position_side: PositionSide
    order_type: OrderType
    volume: Decimal
    price: Decimal | None
    reduce_only: bool
    contract_size: Decimal = _ONE
    status: OrderStatus = OrderStatus.NEW
    filled_volume: Decimal = _ZERO
    avg_price: Decimal = _ZERO
    fee: Decimal = _ZERO
    realized_pnl: Decimal = _ZERO
    created_at_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        """序列化为 JSON 友好的字典。"""
        return {
            "exchange_order_id": self.exchange_order_id,
            "client_order_id": self.client_order_id,
            "symbol": self.symbol,
            "side": self.side.value,
            "position_side": self.position_side.value,
            "order_type": self.order_type.value,
            "volume": str(self.volume),
            "price": str(self.price) if self.price is not None else None,
            "reduce_only": self.reduce_only,
            "contract_size": str(self.contract_size),
            "status": self.status.value,
            "filled_volume": str(self.filled_volume),
            "avg_price": str(self.avg_price),
            "fee": str(self.fee),
            "realized_pnl": str(self.realized_pnl),
            "created_at_ms": self.created_at_ms,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> _SimulatedOrder:
        """从状态文件恢复订单。"""
        price = data.get("price")
        return cls(
            exchange_order_id=str(data["exchange_order_id"]),
            client_order_id=str(data.get("client_order_id") or ""),
            symbol=str(data["symbol"]),
            side=OrderSide(str(data["side"])),
            position_side=PositionSide(str(data.get("position_side") or "both")),
            order_type=OrderType(str(data.get("order_type") or "limit")),
            volume=Decimal(str(data["volume"])),
            price=Decimal(str(price)) if price is not None else None,
            reduce_only=bool(data.get("reduce_only")),
            contract_size=_contract_size_of(data),
            status=OrderStatus(str(data.get("status") or "new")),
            filled_volume=Decimal(str(data.get("filled_volume") or "0")),
            avg_price=Decimal(str(data.get("avg_price") or "0")),
            fee=Decimal(str(data.get("fee") or "0")),
            realized_pnl=Decimal(str(data.get("realized_pnl") or "0")),
            created_at_ms=int(data.get("created_at_ms") or 0),
        )


@dataclass
class _SimulatedPosition:
    """本地持仓状态。"""

    symbol: str
    position_side: PositionSide
    volume: Decimal
    entry_price: Decimal
    leverage: int = 1
    contract_size: Decimal = _ONE

    def to_dict(self) -> dict[str, Any]:
        """序列化为 JSON 友好的字典。"""
        return {
            "symbol": self.symbol,
            "position_side": self.position_side.value,
            "volume": str(self.volume),
            "entry_price": str(self.entry_price),
            "leverage": self.leverage,
            "contract_size": str(self.contract_size),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> _SimulatedPosition:
        """从状态文件恢复持仓。"""
        return cls(
            symbol=str(data["symbol"]),
            position_side=PositionSide(str(data["position_side"])),
            volume=Decimal(str(data["volume"])),
            entry_price=Decimal(str(data["entry_price"])),
            leverage=int(data.get("leverage") or 1),
            contract_size=_contract_size_of(data),
        )


class SimulatedTradingAdapter:
    """模拟交易所的本地交易适配器。

    Args:
        market: 交易所公共行情，用于取价与计算浮动盈亏。
        session_factory: 数据库会话工厂，用于读取虚拟资金。
        account_id: 账户主键。
        exchange_id: 所属交易所主键，写入余额与持仓快照。
        currency: 结算币种，默认 USDT。
        state_path: 状态文件路径；为空时只在内存中保存。
        trading_enabled: 是否允许新开仓；关闭时仍允许只减仓单，避免无法平仓。

    Note:
        该类实现 :class:`astra_trade.libs.trading.adapters.base.TradingAdapter`，
        但完全不持有 HTTP/WS 客户端，因此模拟账户不会产生任何私有接口请求。
    """

    def __init__(
        self,
        market: MarketDataPort,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        account_id: int,
        exchange_id: int = 0,
        currency: str = "USDT",
        state_path: Path | None = None,
        trading_enabled: bool = True,
    ) -> None:
        """保存依赖并恢复上次运行状态。"""
        self._market = market
        self._session_factory = session_factory
        self._account_id = account_id
        self._exchange_id = exchange_id
        self._currency = currency
        self._state_path = state_path
        self._trading_enabled = trading_enabled
        self._orders: dict[str, _SimulatedOrder] = {}
        self._positions: dict[tuple[str, str], _SimulatedPosition] = {}
        self._leverage: dict[str, int] = {}
        self._realized_pnl = _ZERO
        self._fees = _ZERO
        self._maker_fee_rate = _DEFAULT_MAKER_FEE_RATE
        self._taker_fee_rate = _DEFAULT_TAKER_FEE_RATE
        self._load_state()

    # ------------------------------------------------------------------
    # 下单与撤单
    # ------------------------------------------------------------------
    async def place_order(self, request: OrderRequest, *, client_order_id: str) -> ExchangeOrder:
        """提交订单：市价立即成交，限价穿越即成交，其余保持挂单。"""
        if not self._trading_enabled and not request.reduce_only:
            raise AdapterRejectedError("模拟账户未开启「允许交易」，请在交易所管理中启用后再下单")
        side = self._resolve_side(request)
        if request.reduce_only:
            self._require_reducible(request.symbol, side, request.volume)

        order = _SimulatedOrder(
            exchange_order_id=f"sim-{uuid.uuid4().hex[:24]}",
            client_order_id=client_order_id,
            symbol=request.symbol,
            side=request.side,
            position_side=request.position_side,
            order_type=request.order_type,
            volume=request.volume,
            price=request.price,
            reduce_only=request.reduce_only,
            contract_size=_contract_size_of(request.metadata),
            created_at_ms=utc_now_ms(),
        )
        price = await self._market.price(order.symbol)
        if order.order_type is OrderType.MARKET:
            self._fill(order, price)
        elif order.order_type is OrderType.LIMIT and self._crossed(order, price):
            self._fill(order, order.price or price)
        # POST_ONLY 与未穿越的限价单：保持 NEW，等待 poll_fills 撮合。
        self._orders[order.exchange_order_id] = order
        self._save_state()
        return _to_exchange_order(order)

    async def cancel_order(
        self,
        *,
        symbol: str,
        order_id: str | None = None,
        client_order_id: str | None = None,
    ) -> CancelOutcome:
        """撤销本地挂单；终态订单按幂等成功处理。"""
        order = self._find(symbol=symbol, order_id=order_id, client_order_id=client_order_id)
        if order is None:
            return CancelOutcome(
                failed=(order_id or client_order_id or symbol,),
                messages=("模拟账户不存在该订单",),
            )
        if order.status.is_terminal:
            return CancelOutcome(succeeded=(order.exchange_order_id,))
        order.status = OrderStatus.CANCELED
        self._save_state()
        return CancelOutcome(succeeded=(order.exchange_order_id,))

    async def get_order(
        self,
        *,
        symbol: str,
        order_id: str | None = None,
        client_order_id: str | None = None,
    ) -> ExchangeOrder:
        """查询单个本地订单。"""
        order = self._find(symbol=symbol, order_id=order_id, client_order_id=client_order_id)
        if order is None:
            raise AdapterRejectedError(f"模拟账户不存在该订单: {order_id or client_order_id}")
        return _to_exchange_order(order)

    async def get_open_orders(self, *, symbol: str | None = None) -> list[ExchangeOrder]:
        """查询未完成的本地订单。"""
        return [
            _to_exchange_order(order)
            for order in self._orders.values()
            if order.status.is_open and (symbol is None or order.symbol == symbol)
        ]

    async def get_fills(self, *, symbol: str, order_id: str) -> list[FillSnapshot]:
        """读取本地订单的成交明细；模拟盘每个订单记一笔完整成交。"""
        order = self._orders.get(order_id)
        if order is None or order.filled_volume <= 0:
            return []
        if symbol and order.symbol != symbol:
            return []
        return [
            FillSnapshot(
                exchange_trade_id=f"sim-{order.exchange_order_id}",
                exchange_order_id=order.exchange_order_id,
                symbol=order.symbol,
                side=order.side,
                position_side=self._resolve_side(order),
                price=order.avg_price,
                volume=order.filled_volume,
                fee=order.fee,
                realized_pnl=order.realized_pnl,
                created_at_ms=order.created_at_ms or utc_now_ms(),
                exchange_id=self._exchange_id,
                account_id=self._account_id,
            )
        ]

    # ------------------------------------------------------------------
    # 持仓与余额
    # ------------------------------------------------------------------
    async def get_positions(self) -> list[PositionSnapshot]:
        """按当前市场价计算持仓与浮动盈亏。"""
        result: list[PositionSnapshot] = []
        for position in self._positions.values():
            mark = await self._market.price(position.symbol)
            direction = (
                Decimal("1") if position.position_side is PositionSide.LONG else Decimal("-1")
            )
            unrealized = (
                (mark - position.entry_price) * position.volume * position.contract_size * direction
            )
            notional = mark * position.volume * position.contract_size
            margin = notional / Decimal(position.leverage) if position.leverage > 0 else notional
            result.append(
                PositionSnapshot(
                    symbol=position.symbol,
                    position_side=position.position_side,
                    margin_mode="cross",
                    volume=position.volume,
                    available=position.volume,
                    entry_price=position.entry_price,
                    mark_price=mark,
                    unrealized_pnl=unrealized,
                    leverage=position.leverage,
                    direction="buy" if position.position_side is PositionSide.LONG else "sell",
                    notional=notional,
                    initial_margin=margin,
                    profit_rate=unrealized / margin if margin > 0 else _ZERO,
                    exchange_id=self._exchange_id,
                    account_id=self._account_id,
                )
            )
        return result

    async def get_balance(self) -> AccountSnapshot:
        """用虚拟资金与本地持仓推导余额快照。"""
        deposit = await self._simulated_deposit()
        positions = await self.get_positions()
        unrealized = sum((item.unrealized_pnl for item in positions), _ZERO)
        margin = sum((self._margin_of(item) for item in positions), _ZERO)
        equity = deposit + self._realized_pnl - self._fees + unrealized
        return AccountSnapshot(
            currency=self._currency,
            equity=equity,
            available=max(equity - margin, _ZERO),
            margin=margin,
            unrealized_pnl=unrealized,
            updated_at_ms=utc_now_ms(),
            exchange_id=self._exchange_id,
            account_id=self._account_id,
        )

    async def get_leverages(self, *, margin_mode: str = "cross") -> dict[str, int]:
        """批量读取本地记录的杠杆。"""
        return dict(self._leverage)

    async def get_leverage(
        self,
        *,
        symbol: str,
        margin_mode: str = "cross",
        position_side: str = "both",
    ) -> int | None:
        """读取本地记录的杠杆；未设置过时返回 None。"""
        return self._leverage.get(symbol)

    async def set_leverage(
        self,
        *,
        symbol: str,
        leverage: int,
        margin_mode: str = "cross",
        position_side: str = "both",
    ) -> None:
        """记录交易对杠杆；模拟账户不校验保证金模式。"""
        if leverage <= 0:
            raise AdapterRejectedError("杠杆必须大于 0")
        self._leverage[symbol] = leverage
        for position in self._positions.values():
            if position.symbol == symbol:
                position.leverage = leverage
        self._save_state()

    # ------------------------------------------------------------------
    # 周期撮合
    # ------------------------------------------------------------------
    async def poll_fills(self) -> list[ExchangeOrder]:
        """撮合价格已穿越的挂单，返回状态发生变化的订单。

        Worker 每轮循环调用一次；返回的订单由账户运行时写回本地订单库，
        从而触发持仓刷新与交易事件，与真实交易所的成交回报等价。
        """
        changed: list[ExchangeOrder] = []
        for order in list(self._orders.values()):
            if order.status is not OrderStatus.NEW:
                continue
            price = await self._market.price(order.symbol)
            if not self._crossed(order, price):
                continue
            try:
                self._fill(order, order.price or price, is_maker=True)
            except AdapterRejectedError as exc:
                order.status = OrderStatus.REJECTED
                logger.warning(
                    "simulated.order_rejected_on_fill",
                    account_id=self._account_id,
                    exchange_order_id=order.exchange_order_id,
                    error=str(exc),
                )
            changed.append(_to_exchange_order(order))
        if changed:
            self._save_state()
        return changed

    # ------------------------------------------------------------------
    # 内部实现
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_side(order: OrderRequest | _SimulatedOrder) -> PositionSide:
        """推导订单实际影响的持仓方向。

        单向持仓模式（``position_side=both``）下按买卖方向与是否只减仓判断：
        只减仓时卖出平多、买入平空；开仓时买入做多、卖出做空。
        """
        if order.position_side is not PositionSide.BOTH:
            return order.position_side
        if order.reduce_only:
            return PositionSide.LONG if order.side is OrderSide.SELL else PositionSide.SHORT
        return PositionSide.LONG if order.side is OrderSide.BUY else PositionSide.SHORT

    @staticmethod
    def _crossed(order: _SimulatedOrder, price: Decimal) -> bool:
        """判断限价单是否已被当前价格穿越。"""
        if order.price is None:
            return False
        if order.side is OrderSide.BUY:
            return price <= order.price
        return price >= order.price

    def _require_reducible(self, symbol: str, side: PositionSide, volume: Decimal) -> None:
        """校验只减仓单不会超过持仓数量。"""
        position = self._positions.get((symbol, side.value))
        if position is None or position.volume <= 0:
            raise AdapterRejectedError(f"模拟账户没有可平的 {symbol} {side.value} 持仓")
        if volume > position.volume:
            raise AdapterRejectedError(
                f"模拟账户可平数量不足：持仓 {position.volume}，请求 {volume}"
            )

    def _fill(self, order: _SimulatedOrder, price: Decimal, *, is_maker: bool = False) -> None:
        """按给定价格把订单剩余数量全部成交，并按 HTX 标准费率计提手续费。"""
        side = self._resolve_side(order)
        realized = _ZERO
        contract_size = order.contract_size
        if order.reduce_only:
            realized, contract_size = self._reduce_position(
                order.symbol, side, order.volume, price
            )
        else:
            self._increase_position(order.symbol, side, order.volume, price, contract_size)
        rate = self._maker_fee_rate if is_maker else self._taker_fee_rate
        fee = (price * order.volume * contract_size * rate).quantize(_FEE_STEP)
        self._fees += fee
        order.filled_volume = order.volume
        order.avg_price = price
        order.fee = fee
        order.realized_pnl = realized
        order.status = OrderStatus.FILLED

    def _increase_position(
        self,
        symbol: str,
        side: PositionSide,
        volume: Decimal,
        price: Decimal,
        contract_size: Decimal,
    ) -> None:
        """开仓或加仓：按加权平均更新开仓均价。"""
        key = (symbol, side.value)
        position = self._positions.get(key)
        leverage = self._leverage.get(symbol, 1)
        if position is None:
            self._positions[key] = _SimulatedPosition(
                symbol=symbol,
                position_side=side,
                volume=volume,
                entry_price=price,
                leverage=leverage,
                contract_size=contract_size,
            )
            return
        total = position.volume + volume
        position.entry_price = (position.entry_price * position.volume + price * volume) / total
        position.volume = total
        position.leverage = leverage
        position.contract_size = contract_size

    def _reduce_position(
        self, symbol: str, side: PositionSide, volume: Decimal, price: Decimal
    ) -> tuple[Decimal, Decimal]:
        """平仓：扣减持仓数量并累计已实现盈亏，返回 ``(本次盈亏, 合约面值)``。"""
        self._require_reducible(symbol, side, volume)
        key = (symbol, side.value)
        position = self._positions[key]
        direction = Decimal("1") if side is PositionSide.LONG else Decimal("-1")
        pnl = (price - position.entry_price) * volume * position.contract_size * direction
        self._realized_pnl += pnl
        position.volume -= volume
        if position.volume <= 0:
            self._positions.pop(key, None)
        return pnl, position.contract_size

    def _find(
        self,
        *,
        symbol: str,
        order_id: str | None,
        client_order_id: str | None,
    ) -> _SimulatedOrder | None:
        """按交易所订单 ID 或客户端订单 ID 查找本地订单。"""
        for order in self._orders.values():
            if order_id and order.exchange_order_id == order_id:
                return order
            if client_order_id and order.client_order_id == client_order_id:
                return order
        logger.debug("simulated.order_not_found", account_id=self._account_id, symbol=symbol)
        return None

    async def _simulated_deposit(self) -> Decimal:
        """读取账户虚拟资金；账户不存在时按 0 处理。"""
        async with self._session_factory() as session:
            row = await session.get(ExchangeAccount, self._account_id)
            if row is None:
                logger.warning("simulated.account_missing", account_id=self._account_id)
                return _ZERO
            return row.demo_balance or _ZERO

    @staticmethod
    def _margin_of(position: PositionSnapshot) -> Decimal:
        """按持仓名义价值与杠杆估算占用保证金。"""
        if not position.is_open:
            return _ZERO
        notional = position.notional
        if notional <= 0:
            notional = position.volume * position.mark_price
        leverage = position.leverage if position.leverage > 0 else 1
        return notional / Decimal(leverage)

    # ------------------------------------------------------------------
    # 状态持久化
    # ------------------------------------------------------------------
    def _load_state(self) -> None:
        """从状态文件恢复订单、持仓、杠杆与已实现盈亏。"""
        if self._state_path is None:
            return
        try:
            payload = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(payload, dict):
            return
        for item in payload.get("orders") or []:
            if not isinstance(item, dict):
                continue
            try:
                order = _SimulatedOrder.from_dict(item)
            except (KeyError, ValueError, ArithmeticError):
                continue
            self._orders[order.exchange_order_id] = order
        for item in payload.get("positions") or []:
            if not isinstance(item, dict):
                continue
            try:
                position = _SimulatedPosition.from_dict(item)
            except (KeyError, ValueError, ArithmeticError):
                continue
            self._positions[(position.symbol, position.position_side.value)] = position
        raw_leverage = payload.get("leverage")
        if isinstance(raw_leverage, dict):
            for symbol, value in raw_leverage.items():
                try:
                    self._leverage[str(symbol)] = int(value)
                except (TypeError, ValueError):
                    continue
        try:
            self._realized_pnl = Decimal(str(payload.get("realized_pnl") or "0"))
        except ArithmeticError:
            self._realized_pnl = _ZERO
        try:
            self._fees = Decimal(str(payload.get("fees") or "0"))
        except ArithmeticError:
            self._fees = _ZERO

    def _save_state(self) -> None:
        """把当前状态写入状态文件；写失败不影响交易。"""
        if self._state_path is None:
            return
        payload = {
            "account_id": self._account_id,
            "exchange_id": self._exchange_id,
            "realized_pnl": str(self._realized_pnl),
            "fees": str(self._fees),
            "leverage": dict(self._leverage),
            "orders": [order.to_dict() for order in self._orders.values()],
            "positions": [position.to_dict() for position in self._positions.values()],
        }
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            self._state_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError as exc:
            logger.warning(
                "simulated.state_save_failed",
                account_id=self._account_id,
                path=str(self._state_path),
                error=str(exc),
            )


def _to_exchange_order(order: _SimulatedOrder) -> ExchangeOrder:
    """把本地订单转换为统一的交易所订单快照。"""
    return ExchangeOrder(
        exchange_order_id=order.exchange_order_id,
        status=order.status,
        volume=order.volume,
        filled_volume=order.filled_volume,
        avg_price=order.avg_price,
        price=order.price,
        raw={"simulated": True},
        symbol=order.symbol,
        side=order.side,
        position_side=order.position_side,
        order_type=order.order_type,
        client_order_id=order.client_order_id,
        reduce_only=order.reduce_only,
    )


__all__ = ["SimulatedTradingAdapter"]
