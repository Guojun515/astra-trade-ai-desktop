"""HTX USDT 本位永续合约交易适配器。

职责：把统一交易请求转换为 HTX V5 私有接口调用，并把响应映射回
``trading.domain`` 中的交易所无关模型。底层签名、限频与精度校验
由 ``exchange.htx`` 的客户端层负责，本层不重复实现。
"""

from __future__ import annotations

from decimal import Decimal

import structlog

from astra_trade.backend.modules.exchange.adapters.htx.client import HtxRestClient
from astra_trade.backend.modules.exchange.adapters.htx.common import (
    HtxAccountBalance,
    HtxApiError,
    HtxCancelResult,
    HtxConfigError,
    HtxFill,
    HtxOrder,
    HtxPosition,
    HtxProtocolError,
    HtxRateLimitError,
    HtxTradingDisabledError,
    HtxTransportError,
    HtxValidationError,
)
from astra_trade.common.domain.errors import AdapterRejectedError, AdapterUnavailableError
from astra_trade.common.domain.trading import (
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

logger = structlog.get_logger(__name__)

# HTX 可能返回的取消状态别名。
_STATUS_ALIASES = {
    "cancelled": OrderStatus.CANCELED,
    "partially_cancelled": OrderStatus.PARTIALLY_CANCELED,
    "partial_canceled": OrderStatus.PARTIALLY_CANCELED,
    "partial_cancelled": OrderStatus.PARTIALLY_CANCELED,
}


def _status(value: str) -> OrderStatus:
    """把 HTX 状态文本转换为统一订单状态。

    Args:
        value: HTX 原始状态。

    Returns:
        统一订单状态；无法识别时返回 ``UNKNOWN``。
    """
    if value in _STATUS_ALIASES:
        return _STATUS_ALIASES[value]
    try:
        return OrderStatus(value)
    except ValueError:
        return OrderStatus.UNKNOWN


def _side(value: str) -> OrderSide:
    """把 HTX 买卖方向转换为统一枚举。

    Args:
        value: HTX 原始方向。

    Returns:
        统一买卖方向；无法识别时回退为 ``BUY``。
    """
    try:
        return OrderSide(value)
    except ValueError:
        return OrderSide.BUY


def _position_side(value: str) -> PositionSide:
    """把 HTX 持仓方向转换为统一枚举。

    Args:
        value: HTX 原始持仓方向。

    Returns:
        统一持仓方向；无法识别时回退为 ``BOTH``。
    """
    try:
        return PositionSide(value)
    except ValueError:
        return PositionSide.BOTH


def _order_type(value: str) -> OrderType:
    """把 HTX 订单类型转换为统一枚举。

    Args:
        value: HTX 原始订单类型。

    Returns:
        统一订单类型；无法识别时回退为 ``LIMIT``。
    """
    try:
        return OrderType(value)
    except ValueError:
        return OrderType.LIMIT


# HTX /v5/trade/order/opens 默认仅返回 10 条，单页上限为 100；
# 对账必须翻页拉全量，避免超过 10 笔挂单时把其余挂单误判为未知状态。
_OPEN_ORDERS_PAGE_LIMIT = 100
_OPEN_ORDERS_MAX_PAGES = 20


def _next_open_order_cursor(order: HtxOrder) -> int | None:
    """从 HTX 订单记录提取下一页 ``from`` 游标。"""
    raw_cursor = order.raw.get("id") or order.order_id
    if raw_cursor is None:
        return None
    try:
        cursor = int(str(raw_cursor).strip())
    except ValueError:
        return None
    return cursor if cursor > 0 else None


class HtxPerpAdapter:
    """HTX USDT 本位永续合约适配器。"""

    def __init__(
        self,
        client: HtxRestClient,
        *,
        exchange_id: int = 0,
        account_id: int = 0,
    ) -> None:
        """绑定底层 REST 客户端与账户主键。"""
        self._client = client
        self.exchange_id = exchange_id
        self.account_id = account_id

    async def place_order(self, request: OrderRequest, *, client_order_id: str) -> ExchangeOrder:
        """提交订单。网络异常会转换为“状态未知”。

        Note:
            HTX 对市价开仓单同时携带止盈止损触发价会返回 1069 Invalid price；
            强制止损由本地 StopLossMonitor 执行，因此市价单不随单发送原生
            TP/SL，只指定对手价成交。
        """
        is_market = request.order_type is OrderType.MARKET
        has_partial_tp = bool(request.metadata.get("target2_price"))
        try:
            result = await self._client.place_order(
                contract_code=request.symbol,
                side=request.side.value,
                order_type=request.order_type.value,
                volume=request.volume,
                margin_mode=request.margin_mode,
                position_side=request.position_side.value,
                price=request.price,
                price_match="opponent" if is_market else None,
                client_order_id=client_order_id,
                reduce_only=request.reduce_only,
                time_in_force=request.time_in_force.value,
                # 启用 T1/T2 分批止盈时不在入场单附带 100% T1 止盈，避免抢跑本地 50% 分批平仓。
                tp_trigger_price=None
                if (is_market or has_partial_tp)
                else request.take_profit_price,
                tp_order_price=None
                if (is_market or has_partial_tp)
                else request.take_profit_limit_price,
                sl_trigger_price=None if is_market else request.stop_loss_price,
                sl_order_price=None if is_market else request.stop_loss_limit_price,
            )
        except (HtxValidationError, HtxTradingDisabledError, HtxConfigError) as exc:
            raise AdapterRejectedError(str(exc)) from exc
        except HtxRateLimitError as exc:
            raise AdapterUnavailableError(str(exc)) from exc
        except HtxApiError as exc:
            raise AdapterRejectedError(str(exc)) from exc
        except (HtxTransportError, HtxProtocolError) as exc:
            raise AdapterUnavailableError(str(exc)) from exc
        return ExchangeOrder(
            exchange_order_id=result.order_id,
            status=OrderStatus.NEW,
            volume=request.volume,
            filled_volume=Decimal("0"),
            avg_price=Decimal("0"),
            price=request.price,
            raw={"client_order_id": result.client_order_id},
            symbol=request.symbol,
            side=request.side,
            position_side=request.position_side,
            order_type=request.order_type,
            client_order_id=client_order_id,
            reduce_only=request.reduce_only,
        )

    async def place_stop_order(
        self,
        *,
        symbol: str,
        position_side: PositionSide,
        volume: Decimal,
        stop_price: Decimal,
        client_order_id: str,
        margin_mode: str | None = None,
        trigger_price_type: str = "mark",
    ) -> ExchangeOrder:
        """在交易所端挂 ``reduce_only`` 原生条件止损保护单（常规停机重启不撤销）。

        Note:
            绝不能发送 ``order_type="limit", price=stop_price``——多单止损卖出价低于现价、
            空单止损买入价高于现价，普通限价单会立即跨盘口以市价成交！
            此处使用 ``order_type="market"``（不传 ``price``）配合 ``sl_trigger_price``、
            ``sl_type="market"`` 与 ``sl_trigger_price_type``（默认 ``mark`` 标记价防插针），
            并透传账户实际 ``margin_mode``。
            另据 ``docs/HTX接口说明.md`` §4.3，``HtxRestClient`` 当前仅对接 ``/v5/trade/order``，
            尚未实现独立条件触发单端点；若 HTX 服务端拒绝不带开仓腿的 ``sl_trigger_price``
            组合（例如返回 ``1069 Invalid price``），会抛出 ``AdapterRejectedError``，
            由上层 ``StopLossMonitor`` 记录告警并继续以本地止损监控兜底。
        """
        close_side = OrderSide.SELL if position_side is PositionSide.LONG else OrderSide.BUY
        effective_margin_mode = margin_mode or self._client.config.margin_mode
        try:
            result = await self._client.place_order(
                contract_code=symbol,
                side=close_side.value,
                order_type="market",
                volume=volume,
                margin_mode=effective_margin_mode,
                position_side=position_side.value,
                price=None,
                client_order_id=client_order_id,
                reduce_only=True,
                sl_trigger_price=stop_price,
                sl_type="market",
                sl_trigger_price_type=trigger_price_type,
            )
        except (HtxValidationError, HtxTradingDisabledError, HtxConfigError) as exc:
            raise AdapterRejectedError(str(exc)) from exc
        except HtxRateLimitError as exc:
            raise AdapterUnavailableError(str(exc)) from exc
        except HtxApiError as exc:
            raise AdapterRejectedError(str(exc)) from exc
        except (HtxTransportError, HtxProtocolError) as exc:
            raise AdapterUnavailableError(str(exc)) from exc
        return ExchangeOrder(
            exchange_order_id=result.order_id,
            status=OrderStatus.NEW,
            volume=volume,
            filled_volume=Decimal("0"),
            avg_price=Decimal("0"),
            price=None,
            raw={
                "client_order_id": result.client_order_id,
                "native_stop": True,
                "stop_price": str(stop_price),
                "sl_trigger_price_type": trigger_price_type,
                "margin_mode": effective_margin_mode,
            },
            symbol=symbol,
            side=close_side,
            position_side=position_side,
            order_type=OrderType.MARKET,
            client_order_id=client_order_id,
            reduce_only=True,
        )

    async def cancel_order(
        self,
        *,
        symbol: str,
        order_id: str | None = None,
        client_order_id: str | None = None,
    ) -> CancelOutcome:
        """撤销订单。"""
        try:
            result = await self._client.cancel_order(
                contract_code=symbol,
                order_id=order_id,
                client_order_id=client_order_id,
            )
        except (HtxValidationError, HtxTradingDisabledError) as exc:
            raise AdapterRejectedError(str(exc)) from exc
        return _cancel_outcome(result)

    async def get_order(
        self,
        *,
        symbol: str,
        order_id: str | None = None,
        client_order_id: str | None = None,
    ) -> ExchangeOrder:
        """查询订单。"""
        order = await self._client.get_order(
            symbol, order_id=order_id, client_order_id=client_order_id
        )
        return self._to_exchange_order(order)

    async def get_open_orders(self, *, symbol: str | None = None) -> list[ExchangeOrder]:
        """分页拉取全部未完成订单。"""
        collected: list[ExchangeOrder] = []
        seen: set[str] = set()
        cursor: int | None = None
        for _ in range(_OPEN_ORDERS_MAX_PAGES):
            if cursor is None:
                page = await self._client.get_open_orders(
                    contract_code=symbol,
                    limit=_OPEN_ORDERS_PAGE_LIMIT,
                )
            else:
                page = await self._client.get_open_orders(
                    contract_code=symbol,
                    offset=cursor,
                    limit=_OPEN_ORDERS_PAGE_LIMIT,
                    direct="next",
                )
            added = 0
            for order in page:
                key = order.order_id or order.client_order_id
                if key and key in seen:
                    continue
                if key:
                    seen.add(key)
                collected.append(self._to_exchange_order(order))
                added += 1
            if len(page) < _OPEN_ORDERS_PAGE_LIMIT or added == 0:
                break
            next_cursor = _next_open_order_cursor(page[-1])
            if next_cursor is None or next_cursor == cursor:
                break
            cursor = next_cursor
        return collected

    async def get_fills(self, *, symbol: str, order_id: str) -> list[FillSnapshot]:
        """读取某订单的成交明细。

        优先用订单详情接口拿逐笔成交；该接口不可用（返回空或报错）时
        回退为订单级成交汇总（成交均价 × 成交量 + 手续费/盈亏）。

        Args:
            symbol: 合约代码。
            order_id: 交易所订单 ID。

        Returns:
            统一成交快照列表。
        """
        try:
            detail = await self._client.get_order_details(contract_code=symbol, order_id=order_id)
        except Exception as exc:
            logger.warning(
                "htx.order_details_failed", symbol=symbol, order_id=order_id, error=str(exc)
            )
            detail = None
        if detail is not None:
            fills = [
                FillSnapshot(
                    exchange_trade_id=item.trade_id,
                    exchange_order_id=item.order_id or order_id,
                    symbol=item.contract_code or symbol,
                    side=_side(item.side),
                    position_side=_position_side(item.position_side),
                    price=item.trade_price,
                    volume=item.trade_volume,
                    fee=item.trade_fee,
                    fee_currency=item.fee_currency,
                    realized_pnl=item.profit,
                    created_at_ms=item.created_time_ms,
                    exchange_id=self.exchange_id,
                    account_id=self.account_id,
                )
                for item in detail.fills
                if item.trade_id
            ]
            if fills:
                return fills
        # 回退：订单本身已带成交汇总，足以支撑盈亏分析。
        order = await self._client.get_order(symbol, order_id=order_id)
        if order.trade_volume <= 0:
            return []
        return [
            FillSnapshot(
                exchange_trade_id=f"ord-{order.order_id or order_id}",
                exchange_order_id=order.order_id or order_id,
                symbol=order.contract_code or symbol,
                side=_side(order.side),
                position_side=_position_side(order.position_side),
                price=order.trade_avg_price,
                volume=order.trade_volume,
                fee=order.fee,
                realized_pnl=order.profit,
                created_at_ms=order.updated_time_ms or order.created_time_ms,
                exchange_id=self.exchange_id,
                account_id=self.account_id,
            )
        ]

    async def get_positions(self) -> list[PositionSnapshot]:
        """查询当前持仓。"""
        positions = await self._client.get_positions()
        return [self._to_position(position) for position in positions]

    async def get_balance(self) -> AccountSnapshot:
        """查询统一账户余额（USDT 计价）。"""
        balance = await self._client.get_balance()
        return AccountSnapshot(
            currency="USDT",
            equity=balance.equity,
            available=balance.free_margin(),
            margin=balance.initial_margin,
            unrealized_pnl=balance.profit_unreal,
            updated_at_ms=balance.updated_time_ms,
            exchange_id=self.exchange_id,
            account_id=self.account_id,
        )

    async def get_leverages(self, *, margin_mode: str = "cross") -> dict[str, int]:
        """批量读取全部合约杠杆：一次请求返回 ``{合约: 杠杆}``。

        杠杆设置页需要回显“交易所当前值”，逐个合约查询会把等待时间
        放大到 N 次请求；这里复用不带 ``contract_code`` 的查询一次拿全。
        """
        items = await self._client.get_leverage(margin_mode=margin_mode)
        result: dict[str, int] = {}
        for item in items:
            code = item.contract_code
            if not code or item.lever_rate <= 0:
                continue
            # 双向持仓会对多空各返回一行，展示用较大值。
            if item.lever_rate > result.get(code, 0):
                result[code] = item.lever_rate
        return result

    async def get_leverage(
        self,
        *,
        symbol: str,
        margin_mode: str = "cross",
        position_side: str = "both",
    ) -> int | None:
        """读取合约在交易所的当前杠杆；查不到时返回 None。"""
        items = await self._client.get_leverage(
            contract_code=symbol,
            margin_mode=margin_mode,
            position_side=position_side,
        )
        for item in items:
            if item.lever_rate > 0:
                return item.lever_rate
        return None

    async def set_leverage(
        self,
        *,
        symbol: str,
        leverage: int,
        margin_mode: str = "cross",
        position_side: str = "both",
    ) -> None:
        """设置合约杠杆。"""
        await self._client.set_leverage(
            contract_code=symbol,
            lever_rate=leverage,
            margin_mode=margin_mode,
            position_side=position_side,
        )

    def _to_account(self, balance: HtxAccountBalance) -> AccountSnapshot:
        """把 HTX 账户余额模型转换为统一账户快照。"""
        return AccountSnapshot(
            currency="USDT",
            equity=balance.equity,
            available=balance.free_margin(),
            margin=balance.initial_margin,
            unrealized_pnl=balance.profit_unreal,
            updated_at_ms=balance.updated_time_ms,
            exchange_id=self.exchange_id,
            account_id=self.account_id,
        )

    def _to_fill(
        self, item: HtxFill, *, fallback_symbol: str = "", fallback_order_id: str = ""
    ) -> FillSnapshot:
        """把 HTX 成交记录转换为统一成交快照。"""
        return FillSnapshot(
            exchange_trade_id=item.trade_id,
            exchange_order_id=item.order_id or fallback_order_id,
            symbol=item.contract_code or fallback_symbol,
            side=_side(item.side),
            position_side=_position_side(item.position_side),
            price=item.trade_price,
            volume=item.trade_volume,
            fee=item.trade_fee,
            fee_currency=item.fee_currency,
            realized_pnl=item.profit,
            created_at_ms=item.created_time_ms,
            exchange_id=self.exchange_id,
            account_id=self.account_id,
        )

    @staticmethod
    def _to_exchange_order(order: HtxOrder) -> ExchangeOrder:
        """把 HTX 订单快照转换为统一交易所订单。

        Args:
            order: HTX 订单快照。

        Returns:
            统一交易所订单。
        """
        return ExchangeOrder(
            exchange_order_id=order.order_id,
            status=_status(order.state),
            volume=order.volume,
            filled_volume=order.trade_volume,
            avg_price=order.trade_avg_price,
            price=order.price,
            raw=dict(order.raw),
            symbol=order.contract_code,
            side=_side(order.side),
            position_side=_position_side(order.position_side),
            order_type=_order_type(order.order_type),
            client_order_id=order.client_order_id,
            reduce_only=order.reduce_only,
            updated_at_ms=order.updated_time_ms or order.created_time_ms,
        )

    def _to_position(self, position: HtxPosition) -> PositionSnapshot:
        """把 HTX 持仓转换为统一持仓快照。

        Args:
            position: HTX 持仓。

        Returns:
            统一持仓快照；名义价值、保证金、收益率、保证金率均沿用交易所口径。
        """
        mark_price = position.mark_price or position.last_price or Decimal("0")
        notional = abs(position.initial_margin * Decimal(position.lever_rate))
        if notional <= 0:
            notional = abs(mark_price * position.volume)
        return PositionSnapshot(
            symbol=position.contract_code,
            position_side=_position_side(position.position_side),
            margin_mode=position.margin_mode or "cross",
            volume=position.volume,
            available=position.available,
            entry_price=position.open_avg_price,
            mark_price=mark_price,
            unrealized_pnl=position.profit_unreal,
            leverage=position.lever_rate,
            liquidation_price=position.liquidation_price,
            direction=position.direction,
            notional=notional,
            initial_margin=position.initial_margin,
            profit_rate=position.profit_rate,
            margin_rate=position.margin_rate,
            exchange_id=self.exchange_id,
            account_id=self.account_id,
        )


def _cancel_outcome(result: HtxCancelResult) -> CancelOutcome:
    """把 HTX 撤单结果转换为统一撤单结果。

    Args:
        result: HTX 撤单结果。

    Returns:
        统一撤单结果。
    """
    return CancelOutcome(
        succeeded=result.successes,
        failed=tuple(failure.order_id for failure in result.failures),
        messages=tuple(failure.message for failure in result.failures if failure.message),
    )


__all__ = ["HtxPerpAdapter"]
