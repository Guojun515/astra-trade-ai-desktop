"""HTX REST 订单查询、下单、撤单与平仓混入。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from typing import TYPE_CHECKING, Any

import structlog

from astra_trade.backend.modules.exchange.adapters.htx.client.rest_market import _compact
from astra_trade.backend.modules.exchange.adapters.htx.common import (
    HtxApiError,
    HtxCancelResult,
    HtxConfig,
    HtxContract,
    HtxOrder,
    HtxOrderDetail,
    HtxPlaceOrderResult,
    HtxProtocolError,
    HtxSymbolCache,
    HtxValidationError,
    RateLimitKind,
    as_int,
    as_mapping,
    as_sequence,
    to_decimal,
)

logger = structlog.get_logger(__name__)


def _decimal_text(value: Decimal | int | str | None) -> str | None:
    """把数值转换为请求体中的文本形式。"""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _normalize_trigger_price(
    rule: HtxContract,
    value: Decimal | int | str | None,
    *,
    side: str,
    is_stop: bool,
) -> Decimal | None:
    """把止盈/止损触发价对齐到合约最小价格变动单位。"""
    if value is None:
        return None
    price = to_decimal(value, field="trigger_price")
    up = (side == "sell") if is_stop else (side == "buy")
    normalized = rule.normalize_price(price, rounding=ROUND_UP if up else ROUND_DOWN)
    if normalized <= 0:
        raise HtxValidationError("止损/止盈触发价低于最小价格变动单位")
    return normalized


def _client_order_id(value: str | int | None) -> str | None:
    """校验 client_order_id 范围 [1, 9223372036854775807]。"""
    if value is None:
        return None
    try:
        number = int(str(value))
    except ValueError as exc:
        raise HtxValidationError("client_order_id 必须是整数") from exc
    if not 1 <= number <= 9223372036854775807:
        raise HtxValidationError("client_order_id 必须在 [1, 9223372036854775807] 之间")
    return str(number)


def _validate_trigger_type(value: str | None, field: str) -> None:
    """校验止盈止损触发类型。"""
    if value is None:
        return
    if value not in {"market", "limit", "optimal_5", "optimal_10", "optimal_20"}:
        raise HtxValidationError(
            f"{field} 必须是 market、limit、optimal_5、optimal_10 或 optimal_20"
        )


def _validate_trigger_price_type(value: str | None, field: str) -> None:
    """校验止盈止损触发价格类型。"""
    if value is None:
        return
    if value not in {"last", "mark"}:
        raise HtxValidationError(f"{field} 必须是 last 或 mark")


class HtxRestTradeMixin:
    """为 ``HtxRestClient`` 提供订单查询、下单、撤单与平仓能力。"""

    if TYPE_CHECKING:
        config: HtxConfig
        _symbols: HtxSymbolCache

        async def _request_json(
            self,
            method: str,
            path: str,
            *,
            params: Mapping[str, object] | None = None,
            body: Mapping[str, object] | None = None,
            private: bool = False,
            kind: RateLimitKind | None = None,
            retryable: bool | None = None,
        ) -> Mapping[str, Any]: ...
        def _require_trading(self) -> None: ...

    async def get_open_orders(
        self,
        *,
        contract_code: str | None = None,
        margin_mode: str | None = None,
        order_id: str | None = None,
        client_order_id: str | None = None,
        offset: int | None = None,
        limit: int | None = None,
        direct: str | None = None,
    ) -> list[HtxOrder]:
        """查询未完成订单。"""
        params = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode,
                "order_id": order_id,
                "client_order_id": client_order_id,
                "from": offset,
                "limit": limit,
                "direct": direct,
            }
        )
        payload = await self._request_json(
            "GET", "/v5/trade/order/opens", params=params, private=True, kind="read"
        )
        return [HtxOrder.from_api(as_mapping(item)) for item in as_sequence(payload.get("data"))]

    async def get_order_history(
        self,
        *,
        contract_code: str,
        margin_mode: str | None = None,
        state: str | None = None,
        order_type: str | None = None,
        price_match: str | None = None,
        start_time: int | None = None,
        end_time: int | None = None,
        offset: int | None = None,
        limit: int | None = None,
        direct: str | None = None,
    ) -> list[HtxOrder]:
        """查询历史订单。"""
        params = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode or self.config.margin_mode,
                "state": state,
                "type": order_type,
                "price_match": price_match,
                "start_time": start_time,
                "end_time": end_time,
                "from": offset,
                "limit": limit,
                "direct": direct,
            }
        )
        payload = await self._request_json(
            "GET", "/v5/trade/order/history", params=params, private=True, kind="read"
        )
        return [HtxOrder.from_api(as_mapping(item)) for item in as_sequence(payload.get("data"))]

    async def get_order(
        self,
        contract_code: str,
        *,
        order_id: str | None = None,
        client_order_id: str | None = None,
        margin_mode: str | None = None,
    ) -> HtxOrder:
        """查询单个订单。"""
        if not order_id and not client_order_id:
            raise HtxValidationError("order_id 与 client_order_id 至少提供一个")
        params = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode,
                "order_id": order_id,
                "client_order_id": client_order_id,
            }
        )
        payload = await self._request_json(
            "GET", "/v5/trade/order", params=params, private=True, kind="read"
        )
        data = as_mapping(payload.get("data"))
        if not data:
            raise HtxProtocolError(f"HTX 订单接口返回空数据: {order_id or client_order_id}")
        return HtxOrder.from_api(data)

    async def get_order_details(
        self,
        *,
        contract_code: str | None = None,
        order_id: str | None = None,
        start_time: int | None = None,
        end_time: int | None = None,
        offset: int | None = None,
        limit: int | None = None,
        direct: str | None = None,
    ) -> HtxOrderDetail:
        """查询订单及其成交明细（仅最近 3 天）。"""
        params = _compact(
            {
                "contract_code": contract_code,
                "order_id": order_id,
                "start_time": start_time,
                "end_time": end_time,
                "from": offset,
                "limit": limit,
                "direct": direct,
            }
        )
        payload = await self._request_json(
            "GET", "/v5/trade/order/details", params=params, private=True, kind="read"
        )
        raw = payload.get("data")
        if isinstance(raw, list):
            raw = raw[0] if raw else None
        data = as_mapping(raw)
        if not data:
            raise HtxProtocolError("HTX 订单详情接口返回空数据")
        return HtxOrderDetail.from_api(data)

    async def place_order(
        self,
        *,
        contract_code: str,
        side: str,
        order_type: str,
        volume: Decimal | int | str,
        margin_mode: str | None = None,
        position_side: str | None = None,
        price: Decimal | int | str | None = None,
        price_match: str | None = None,
        client_order_id: str | int | None = None,
        reduce_only: bool = False,
        time_in_force: str | None = None,
        tp_trigger_price: Decimal | int | str | None = None,
        tp_order_price: Decimal | int | str | None = None,
        tp_type: str | None = None,
        tp_trigger_price_type: str | None = None,
        sl_trigger_price: Decimal | int | str | None = None,
        sl_order_price: Decimal | int | str | None = None,
        sl_type: str | None = None,
        sl_trigger_price_type: str | None = None,
        price_protect: bool | None = None,
        self_match_prevent: str | None = None,
        contract: HtxContract | None = None,
    ) -> HtxPlaceOrderResult:
        """提交单个订单。"""
        self._require_trading()
        side = side.lower()
        order_type = order_type.lower()
        if side not in {"buy", "sell"}:
            raise HtxValidationError("side 必须是 buy 或 sell")
        if order_type not in {"market", "limit", "post_only"}:
            raise HtxValidationError("type 必须是 market、limit 或 post_only")
        if position_side is not None and position_side not in {"long", "short", "both"}:
            raise HtxValidationError("position_side 必须是 long、short 或 both")
        if price_match is not None and price is not None:
            raise HtxValidationError("price_match 与 price 互斥")
        if price_match is not None and price_match not in {
            "opponent",
            "optimal_5",
            "optimal_10",
            "optimal_20",
        }:
            raise HtxValidationError(
                "price_match 必须是 opponent、optimal_5、optimal_10 或 optimal_20"
            )
        if time_in_force is not None and time_in_force not in {"fok", "ioc", "gtc", "rpi"}:
            raise HtxValidationError("time_in_force 必须是 fok、ioc、gtc 或 rpi")
        if self_match_prevent is not None and self_match_prevent not in {
            "cancel_taker",
            "cancel_maker",
            "cancel_both",
        }:
            raise HtxValidationError(
                "self_match_prevent 必须是 cancel_taker、cancel_maker 或 cancel_both"
            )
        _validate_trigger_type(tp_type, "tp_type")
        _validate_trigger_type(sl_type, "sl_type")
        _validate_trigger_price_type(tp_trigger_price_type, "tp_trigger_price_type")
        _validate_trigger_price_type(sl_trigger_price_type, "sl_trigger_price_type")

        parsed_volume = to_decimal(volume, field="volume")
        parsed_price = to_decimal(price, field="price") if price is not None else None
        rule = contract or self._symbols.get(contract_code)
        if rule is not None:
            parsed_price, parsed_volume = rule.validate_order(
                order_type=order_type,
                price=parsed_price,
                volume=parsed_volume,
            )
        else:
            if parsed_volume <= 0:
                raise HtxValidationError("下单数量必须大于 0")
            if order_type == "market":
                if parsed_price is not None:
                    raise HtxValidationError("市价单不能指定价格")
            else:
                if parsed_price is None:
                    raise HtxValidationError(f"{order_type} 订单必须指定价格")
                if parsed_price <= 0:
                    raise HtxValidationError("价格必须大于 0")

        normalized_client_id = _client_order_id(client_order_id)
        if rule is not None:
            sl_trigger_price = _normalize_trigger_price(
                rule, sl_trigger_price, side=side, is_stop=True
            )
            tp_trigger_price = _normalize_trigger_price(
                rule, tp_trigger_price, side=side, is_stop=False
            )
        if sl_trigger_price is not None and sl_order_price is None and sl_type is None:
            sl_type = "market"
        if tp_trigger_price is not None and tp_order_price is None and tp_type is None:
            tp_type = "market"
        body = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode or self.config.margin_mode,
                "position_side": position_side,
                "side": side,
                "type": order_type,
                "price_match": price_match,
                "client_order_id": normalized_client_id,
                "price": _decimal_text(parsed_price),
                "volume": _decimal_text(parsed_volume),
                "reduce_only": 1 if reduce_only else 0,
                "time_in_force": time_in_force,
                "tp_trigger_price": _decimal_text(tp_trigger_price),
                "tp_order_price": _decimal_text(tp_order_price),
                "tp_type": tp_type,
                "tp_trigger_price_type": tp_trigger_price_type,
                "sl_trigger_price": _decimal_text(sl_trigger_price),
                "sl_order_price": _decimal_text(sl_order_price),
                "sl_type": sl_type,
                "sl_trigger_price_type": sl_trigger_price_type,
                "price_protect": price_protect,
                "self_match_prevent": self_match_prevent,
            }
        )
        try:
            payload = await self._request_json(
                "POST", "/v5/trade/order", body=body, private=True, kind="trade"
            )
        except HtxApiError as exc:
            logger.warning("htx_order_rejected", body=body, error=str(exc))
            raise
        return HtxPlaceOrderResult.from_api(as_mapping(payload.get("data")))

    async def cancel_order(
        self,
        *,
        contract_code: str,
        order_id: str | None = None,
        client_order_id: str | None = None,
    ) -> HtxCancelResult:
        """撤销单个订单。"""
        self._require_trading()
        if not order_id and not client_order_id:
            raise HtxValidationError("order_id 与 client_order_id 至少提供一个")
        body = _compact(
            {
                "contract_code": contract_code,
                "order_id": order_id,
                "client_order_id": client_order_id,
            }
        )
        payload = await self._request_json(
            "POST", "/v5/trade/cancel_order", body=body, private=True, kind="trade"
        )
        return HtxCancelResult.from_api(payload.get("data"))

    async def cancel_batch_orders(
        self,
        *,
        contract_code: str,
        order_ids: Sequence[str] | None = None,
        client_order_ids: Sequence[str] | None = None,
    ) -> HtxCancelResult:
        """批量撤单，单次最多 10 个订单。"""
        self._require_trading()
        if not order_ids and not client_order_ids:
            raise HtxValidationError("order_ids 与 client_order_ids 至少提供一个")
        if len(order_ids or ()) + len(client_order_ids or ()) > 10:
            raise HtxValidationError("批量撤单单次最多 10 个订单")
        body = _compact(
            {
                "contract_code": contract_code,
                "order_id": list(order_ids) if order_ids else None,
                "client_order_id": list(client_order_ids) if client_order_ids else None,
            }
        )
        payload = await self._request_json(
            "POST", "/v5/trade/cancel_batch_orders", body=body, private=True, kind="trade"
        )
        return HtxCancelResult.from_api(payload.get("data"))

    async def cancel_all_orders(
        self,
        *,
        contract_code: str | None = None,
        side: str | None = None,
        position_side: str | None = None,
    ) -> HtxCancelResult:
        """撤销所有未完成订单。"""
        self._require_trading()
        if side is not None and side not in {"buy", "sell"}:
            raise HtxValidationError("side 必须是 buy 或 sell")
        if position_side is not None and position_side not in {"long", "short", "both"}:
            raise HtxValidationError("position_side 必须是 long、short 或 both")
        body = _compact(
            {
                "contract_code": contract_code,
                "side": side,
                "position_side": position_side,
            }
        )
        payload = await self._request_json(
            "POST", "/v5/trade/cancel_all_orders", body=body, private=True, kind="trade"
        )
        return HtxCancelResult.from_api(payload.get("data"))

    async def cancel_after(
        self, *, on_off: bool, timeout_seconds: int | None = None
    ) -> dict[str, int]:
        """设置自动撤单（Dead Man's Switch）。"""
        self._require_trading()
        if timeout_seconds is not None and timeout_seconds <= 0:
            raise HtxValidationError("timeout_seconds 必须大于 0")
        body = _compact(
            {
                "on_off": "1" if on_off else "0",
                "time_out": timeout_seconds,
            }
        )
        payload = await self._request_json(
            "POST", "/v5/trade/cancel-after", body=body, private=True, kind="trade"
        )
        data = as_mapping(payload.get("data"))
        return {
            "current_time": as_int(data.get("current_time")),
            "trigger_time": as_int(data.get("trigger_time")),
        }

    async def close_position(
        self,
        *,
        contract_code: str,
        position_side: str = "both",
        margin_mode: str | None = None,
        client_order_id: str | int | None = None,
    ) -> HtxPlaceOrderResult:
        """市价全平某个方向的持仓。"""
        self._require_trading()
        if position_side not in {"long", "short", "both"}:
            raise HtxValidationError("position_side 必须是 long、short 或 both")
        body = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode or self.config.margin_mode,
                "position_side": position_side,
                "client_order_id": _client_order_id(client_order_id),
            }
        )
        payload = await self._request_json(
            "POST", "/v5/trade/position", body=body, private=True, kind="trade"
        )
        return HtxPlaceOrderResult.from_api(as_mapping(payload.get("data")))


__all__ = ["HtxRestTradeMixin"]
