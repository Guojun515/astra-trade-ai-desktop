"""订单管理器。

核心保证：
1. 幂等：相同幂等键只会产生一笔交易所订单；
2. 状态机：订单状态只能按允许的方向流转；
3. 未知状态保护：提交结果不明确时标记 ``UNKNOWN``，禁止自动重试；
4. 事件持久化：每次状态变化都写入交易事件。
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from decimal import Decimal

import structlog

from astra_trade.backend.modules.trading.adapters import TradingAdapter
from astra_trade.backend.modules.trading.repository import TradingRepository
from astra_trade.common.domain.errors import (
    AdapterRejectedError,
    AdapterUnavailableError,
    IdempotencyConflict,
)
from astra_trade.common.domain.trading import (
    ExchangeOrder,
    FillSnapshot,
    OrderRequest,
    OrderSnapshot,
    OrderStatus,
    OrderType,
    TradeEventType,
    ensure_transition,
)
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

Clock = Callable[[], int]

# HTX 要求 client_order_id 落在有符号 64 位正整数范围内。
_MAX_CLIENT_ORDER_ID = 9_223_372_036_854_775_807


def _numeric_client_order_id(now_ms: int) -> str:
    """生成满足 HTX ``[1, 9223372036854775807]`` 约束的客户端订单 ID。

    Args:
        now_ms: 当前 UTC 毫秒时间戳。

    Returns:
        毫秒时间戳拼接 3 位随机后缀（共 16 位）的十进制字符串；
        同一毫秒内最多 1000 个随机值，足够避开碰撞。

    Note:
        毫秒时间戳是 13 位，直接拼接 9 位随机数会得到 22 位整数，
        超出 HTX 的 19 位上限导致下单被拒；因此后缀只取 3 位，
        并额外做一次范围夹紧兜底。
    """
    value = now_ms * 1000 + uuid.uuid4().int % 1000
    return str(max(1, min(value, _MAX_CLIENT_ORDER_ID)))


def _request_matches(snapshot: OrderSnapshot, request: OrderRequest) -> bool:
    """判断已存在订单是否与本次请求语义一致。"""
    if snapshot.symbol != request.symbol:
        return False
    if snapshot.side != request.side:
        return False
    if snapshot.position_side != request.position_side:
        return False
    if snapshot.order_type != request.order_type:
        return False
    if snapshot.volume != request.volume:
        return False
    if snapshot.reduce_only != request.reduce_only:
        return False
    if snapshot.margin_mode != request.margin_mode:
        return False
    return snapshot.price == request.price


class OrderManager:
    """订单创建、撤销、同步与成交归集。"""

    def __init__(
        self,
        repository: TradingRepository,
        adapter: TradingAdapter,
        *,
        clock: Clock = utc_now_ms,
    ) -> None:
        """绑定仓储、适配器与可注入时钟。"""
        self._repository = repository
        self._adapter = adapter
        self._clock = clock

    async def set_leverage(
        self,
        *,
        symbol: str,
        leverage: int,
        margin_mode: str = "cross",
        position_side: str = "both",
    ) -> None:
        """设置交易所杠杆；适配器不支持时无操作。"""
        setter = getattr(self._adapter, "set_leverage", None)
        if setter is None:
            return
        await setter(
            symbol=symbol,
            leverage=leverage,
            margin_mode=margin_mode,
            position_side=position_side,
        )

    async def ensure_leverage(
        self,
        *,
        symbol: str,
        leverage: int,
        margin_mode: str = "cross",
        position_side: str = "both",
    ) -> bool:
        """确保交易所杠杆等于目标值。

        先读取交易所当前杠杆，一致时不重复写入；读取失败时退化为直接写入，
        避免只读接口异常阻塞开仓前的杠杆设置。

        Returns:
            是否真正向交易所下发了一次写入。
        """
        getter = getattr(self._adapter, "get_leverage", None)
        if getter is not None:
            try:
                current = await getter(
                    symbol=symbol,
                    margin_mode=margin_mode,
                    position_side=position_side,
                )
            except Exception as exc:
                logger.warning("order.read_leverage_failed", symbol=symbol, error=str(exc))
                current = None
            if current is not None and current == leverage:
                return False
        await self.set_leverage(
            symbol=symbol,
            leverage=leverage,
            margin_mode=margin_mode,
            position_side=position_side,
        )
        return True

    async def submit(self, request: OrderRequest) -> OrderSnapshot:
        """幂等提交订单。

        返回本地订单快照。交易所明确拒绝时状态为 ``REJECTED``；
        网络或协议异常导致结果未知时状态为 ``UNKNOWN``。
        """
        idempotency_key = request.idempotency_key or request.client_order_id
        if not idempotency_key:
            idempotency_key = f"idem_{uuid.uuid4().hex}"

        existing = await self._repository.find_by_idempotency_key(idempotency_key)
        if existing is not None and existing.status is OrderStatus.REJECTED:
            # 交易所明确拒绝不算“提交成功”：派生一次性新键，允许策略重试，
            # 否则固定幂等键（如 direct_open_<策略>）会永久卡在上一笔拒单上。
            idempotency_key = f"{idempotency_key}#{uuid.uuid4().hex[:8]}"
            existing = None
        if existing is not None:
            if not _request_matches(existing, request):
                raise IdempotencyConflict(f"幂等键 {idempotency_key} 已用于不同的下单请求")
            logger.info(
                "order.idempotent_hit",
                local_order_id=existing.local_order_id,
                status=existing.status.value,
            )
            return existing

        now_ms = self._clock()
        local_order_id = f"ord_{uuid.uuid4().hex}"
        client_order_id = request.client_order_id or _numeric_client_order_id(now_ms)
        snapshot = await self._repository.insert_order(
            request,
            local_order_id=local_order_id,
            request_id=f"req_{uuid.uuid4().hex}",
            idempotency_key=idempotency_key,
            client_order_id=client_order_id,
            now_ms=now_ms,
        )
        # 并发情况下另一个协程可能先插入同一幂等键。
        if snapshot.local_order_id != local_order_id:
            return snapshot

        await self._repository.append_event(
            TradeEventType.ORDER_CREATED.value,
            {
                "symbol": request.symbol,
                "side": request.side.value,
                "volume": str(request.volume),
                "price": str(request.price) if request.price is not None else None,
                "order_type": request.order_type.value,
            },
            local_order_id=local_order_id,
            now_ms=now_ms,
        )

        try:
            exchange_order = await self._adapter.place_order(
                request, client_order_id=client_order_id
            )
        except AdapterRejectedError as exc:
            updated = await self._repository.update_order(
                local_order_id,
                status=OrderStatus.REJECTED,
                error_message=str(exc),
                submitted_at_ms=now_ms,
                now_ms=self._clock(),
            )
            await self._append_status_event(updated, TradeEventType.ORDER_REJECTED, detail=str(exc))
            return updated
        except (AdapterUnavailableError, TimeoutError, OSError) as exc:
            updated = await self._repository.update_order(
                local_order_id,
                status=OrderStatus.UNKNOWN,
                error_message=str(exc),
                submitted_at_ms=now_ms,
                now_ms=self._clock(),
            )
            await self._append_status_event(updated, TradeEventType.ORDER_UNKNOWN, detail=str(exc))
            logger.warning(
                "order.submit_unknown",
                local_order_id=local_order_id,
                error=str(exc),
            )
            return updated

        return await self.apply_exchange_order(local_order_id, exchange_order)

    async def apply_exchange_order(
        self, local_order_id: str, exchange_order: ExchangeOrder
    ) -> OrderSnapshot:
        """把交易所订单快照合并进本地订单。

        快照与本地状态完全一致（状态、成交量、成交价、交易所单号均无变化）
        时直接返回，不写库也不追加事件，避免轮询周期把未成交挂单反复
        刷成重复的“订单已受理”日志。
        """
        current = await self._require(local_order_id)
        if (
            current.status is not OrderStatus.UNKNOWN
            and exchange_order.updated_at_ms > 0
            and current.updated_at_ms > 0
            and exchange_order.updated_at_ms < current.updated_at_ms
        ):
            logger.debug(
                "order.stale_snapshot_ignored",
                local_order_id=local_order_id,
                incoming_ms=exchange_order.updated_at_ms,
                current_ms=current.updated_at_ms,
            )
            return current
        target = exchange_order.status
        ensure_transition(current.status, target)
        # 交易所快照缺失成交数据（0 值）时保留本地成交值，避免把已确认的价量清零。
        filled_volume: Decimal | None = exchange_order.filled_volume
        if current.filled_volume > 0 and filled_volume == 0:
            filled_volume = None
        avg_price: Decimal | None = exchange_order.avg_price
        if current.avg_price > 0 and avg_price == 0:
            avg_price = None
        if (
            current.status is target
            and (filled_volume is None or filled_volume == current.filled_volume)
            and (avg_price is None or avg_price == current.avg_price)
            and (
                not exchange_order.exchange_order_id
                or exchange_order.exchange_order_id == current.exchange_order_id
            )
        ):
            logger.debug(
                "order.snapshot_unchanged",
                local_order_id=local_order_id,
                status=target.value,
            )
            return current
        clear_error = current.status is OrderStatus.UNKNOWN and target not in {
            OrderStatus.UNKNOWN,
            OrderStatus.REJECTED,
        }
        updated = (
            await self._repository.update_order(
                local_order_id,
                status=target,
                exchange_order_id=exchange_order.exchange_order_id or None,
                filled_volume=filled_volume,
                avg_price=avg_price,
                error_message=None,
                submitted_at_ms=current.submitted_at_ms or self._clock(),
                now_ms=self._clock(),
            )
            if clear_error
            else await self._repository.update_order(
                local_order_id,
                status=target,
                exchange_order_id=exchange_order.exchange_order_id or None,
                filled_volume=filled_volume,
                avg_price=avg_price,
                submitted_at_ms=current.submitted_at_ms or self._clock(),
                now_ms=self._clock(),
            )
        )
        await self._append_status_event(updated, _event_for_status(target))
        return updated

    async def apply_fill(self, local_order_id: str, fill: FillSnapshot) -> bool:
        """写入成交并更新订单累计成交量。

        返回 False 表示该成交已处理过（交易所成交 ID 重复）。
        """
        order = await self._require(local_order_id)
        inserted = await self._repository.add_fill(
            local_order_id=local_order_id, order=order, fill=fill
        )
        if not inserted:
            return False

        fills = await self._repository.list_fills(local_order_id)
        total_volume = sum((item.volume for item in fills), Decimal("0"))
        turnover = sum((item.price * item.volume for item in fills), Decimal("0"))
        avg_price = turnover / total_volume if total_volume > 0 else Decimal("0")
        status = (
            OrderStatus.FILLED if total_volume >= order.volume else OrderStatus.PARTIALLY_FILLED
        )
        ensure_transition(order.status, status)
        updated = await self._repository.update_order(
            local_order_id,
            status=status,
            filled_volume=total_volume,
            avg_price=avg_price,
            now_ms=self._clock(),
        )
        event_type = (
            TradeEventType.ORDER_FILLED
            if status is OrderStatus.FILLED
            else TradeEventType.ORDER_PARTIALLY_FILLED
        )
        await self._append_status_event(
            updated,
            event_type,
            detail={"trade_id": fill.exchange_trade_id, "volume": str(fill.volume)},
        )
        return True

    async def persist_fills(self, order: OrderSnapshot) -> int:
        """从适配器拉取订单成交明细并按 ``exchange_trade_id`` 幂等落库，返回本次新增笔数。

        Note:
            不能因为本地已存在任意一条成交就直接返回 0，否则部分成交后续的成交明细
            会被永久漏记。去重由 ``trade_fill`` 的 ``exchange_trade_id`` 唯一约束完成，
            仅当已存在真实逐笔成交时跳过 ``ord-`` 开头的汇总回退行，避免重复计数。
        """
        loader = getattr(self._adapter, "get_fills", None)
        if loader is None or not order.exchange_order_id:
            return 0
        try:
            fills = await loader(symbol=order.symbol, order_id=order.exchange_order_id)
        except Exception as exc:
            logger.warning(
                "order.fill_sync_failed",
                local_order_id=order.local_order_id,
                error=str(exc),
            )
            return 0
        if not fills:
            return 0
        existing = await self._repository.list_fills(order.local_order_id)
        has_real_fill = any(not item.exchange_trade_id.startswith("ord-") for item in existing)
        inserted = 0
        for fill in fills:
            if has_real_fill and fill.exchange_trade_id.startswith("ord-"):
                continue
            try:
                if await self._repository.add_fill(
                    local_order_id=order.local_order_id, order=order, fill=fill
                ):
                    inserted += 1
                    if not fill.exchange_trade_id.startswith("ord-"):
                        has_real_fill = True
            except Exception:
                logger.exception(
                    "order.fill_persist_failed",
                    local_order_id=order.local_order_id,
                )
        return inserted

    async def sync_order(self, local_order_id: str) -> OrderSnapshot:
        """从交易所同步单个订单。"""
        order = await self._require(local_order_id)
        if order.status.is_terminal:
            return order
        exchange_order = await self._adapter.get_order(
            symbol=order.symbol,
            order_id=order.exchange_order_id or None,
            client_order_id=order.client_order_id,
        )
        return await self.apply_exchange_order(local_order_id, exchange_order)

    async def cancel(self, local_order_id: str) -> OrderSnapshot:
        """撤销订单；对终态订单调用是幂等的。"""
        order = await self._require(local_order_id)
        if order.status.is_terminal:
            return order

        # 尚未提交到交易所：直接本地取消，避免产生无意义的远程调用。
        if order.status is OrderStatus.PENDING_NEW and not order.exchange_order_id:
            updated = await self._repository.update_order(
                local_order_id,
                status=OrderStatus.CANCELED,
                now_ms=self._clock(),
            )
            await self._append_status_event(updated, TradeEventType.ORDER_CANCELED)
            return updated

        if order.status is not OrderStatus.CANCEL_PENDING:
            ensure_transition(order.status, OrderStatus.CANCEL_PENDING)
            await self._repository.update_order(
                local_order_id,
                status=OrderStatus.CANCEL_PENDING,
                now_ms=self._clock(),
            )

        try:
            outcome = await self._adapter.cancel_order(
                symbol=order.symbol,
                order_id=order.exchange_order_id or None,
                client_order_id=order.client_order_id,
            )
        except AdapterRejectedError as exc:
            # 撤单被拒绝通常意味着订单已经终结，交给同步逻辑确认。
            logger.warning(
                "order.cancel_rejected",
                local_order_id=local_order_id,
                error=str(exc),
            )
            return await self._mark_unknown(local_order_id, str(exc))
        except (AdapterUnavailableError, TimeoutError, OSError) as exc:
            return await self._mark_unknown(local_order_id, str(exc))

        if not outcome.succeeded:
            message = "; ".join(outcome.messages) or "交易所未确认撤单"
            return await self._mark_unknown(local_order_id, message)

        target = OrderStatus.PARTIALLY_CANCELED if order.filled_volume > 0 else OrderStatus.CANCELED
        ensure_transition(OrderStatus.CANCEL_PENDING, target)
        updated = await self._repository.update_order(
            local_order_id,
            status=target,
            now_ms=self._clock(),
        )
        await self._append_status_event(updated, TradeEventType.ORDER_CANCELED)
        return updated

    async def reconcile_open_orders(self) -> list[OrderSnapshot]:
        """用交易所未完成订单恢复本地订单状态。"""
        local_open = await self._repository.list_open_orders()
        exchange_orders = await self._adapter.get_open_orders()
        by_exchange_id = {
            order.exchange_order_id: order for order in exchange_orders if order.exchange_order_id
        }
        by_client_id = {
            order.client_order_id: order for order in exchange_orders if order.client_order_id
        }
        updated: list[OrderSnapshot] = []
        matched: set[str] = set()
        for local in local_open:
            remote = by_exchange_id.get(local.exchange_order_id)
            if remote is None and local.client_order_id:
                remote = by_client_id.get(local.client_order_id)
            if remote is None:
                # 不在未完成列表里时，先查单笔订单确认是否已在离线期间成交或撤销。
                resolved = await self._verify_missing_open_order(local)
                if resolved is not None:
                    updated.append(resolved)
                    continue
                # 无法确认已终结：状态不明确，禁止再次提交。
                if local.status is not OrderStatus.UNKNOWN:
                    updated.append(
                        await self._mark_unknown(local.local_order_id, "交易所无此未完成订单")
                    )
                else:
                    updated.append(local)
                continue
            matched.add(remote.exchange_order_id)
            updated.append(await self.apply_exchange_order(local.local_order_id, remote))

        # 交易所存在、但本地没有记录的订单：按客户端订单 ID 恢复，避免丢失仓位。
        for remote in exchange_orders:
            if remote.exchange_order_id in matched:
                continue
            imported = await self._import_exchange_order(remote)
            if imported is not None:
                updated.append(imported)
        return updated

    async def _verify_missing_open_order(self, local: OrderSnapshot) -> OrderSnapshot | None:
        """核实未出现在挂单列表中的本地订单是否已进入终态。

        Args:
            local: 本地仍记录为未完成的订单快照。

        Returns:
            若交易所明确返回终态（已成交/已撤销/已拒绝），合并并返回最新快照；
            查询失败或交易所仍报非终态（与未完成列表矛盾）时返回 ``None``。
        """
        if not local.exchange_order_id and not local.client_order_id:
            return None
        try:
            detail = await self._adapter.get_order(
                symbol=local.symbol,
                order_id=local.exchange_order_id or None,
                client_order_id=local.client_order_id or None,
            )
        except Exception as exc:
            logger.warning(
                "order.reconcile_verify_failed",
                local_order_id=local.local_order_id,
                exchange_order_id=local.exchange_order_id,
                error=str(exc),
            )
            return None
        if not detail.status.is_terminal:
            return None
        return await self.apply_exchange_order(local.local_order_id, detail)

    async def _import_exchange_order(self, remote: ExchangeOrder) -> OrderSnapshot | None:
        """把本地缺失的交易所订单恢复为本地订单。"""
        if not remote.exchange_order_id or remote.status.is_terminal:
            return None
        if not remote.symbol or remote.volume <= 0:
            logger.warning(
                "order.reconcile_unimportable",
                exchange_order_id=remote.exchange_order_id,
            )
            return None

        key = remote.client_order_id or f"imported_{remote.exchange_order_id}"
        existing = await self._repository.find_by_idempotency_key(key)
        if existing is not None:
            if existing.status.is_terminal:
                return existing
            return await self.apply_exchange_order(existing.local_order_id, remote)

        price = None if remote.order_type is OrderType.MARKET else remote.price
        if remote.order_type is not OrderType.MARKET and (price is None or price <= 0):
            logger.warning(
                "order.reconcile_missing_price",
                exchange_order_id=remote.exchange_order_id,
            )
            return None
        request = OrderRequest(
            symbol=remote.symbol,
            side=remote.side,
            volume=remote.volume,
            order_type=remote.order_type,
            position_side=remote.position_side,
            price=price,
            reduce_only=remote.reduce_only,
            idempotency_key=key,
            client_order_id=remote.client_order_id or None,
        )
        local_order_id = f"ord_imp_{uuid.uuid4().hex}"
        snapshot = await self._repository.insert_order(
            request,
            local_order_id=local_order_id,
            request_id="reconcile",
            idempotency_key=key,
            client_order_id=remote.client_order_id or _numeric_client_order_id(self._clock()),
            now_ms=self._clock(),
        )
        if snapshot.local_order_id != local_order_id:
            return snapshot
        return await self.apply_exchange_order(local_order_id, remote)

    async def _mark_unknown(self, local_order_id: str, detail: str) -> OrderSnapshot:
        """把订单标记为状态未知，等待对账。

        Args:
            local_order_id: 本地订单 ID。
            detail: 进入未知状态的原因。

        Returns:
            更新后的订单快照。
        """
        current = await self._require(local_order_id)
        if current.status is OrderStatus.UNKNOWN:
            return current
        ensure_transition(current.status, OrderStatus.UNKNOWN)
        updated = await self._repository.update_order(
            local_order_id,
            status=OrderStatus.UNKNOWN,
            error_message=detail,
            now_ms=self._clock(),
        )
        await self._append_status_event(updated, TradeEventType.ORDER_UNKNOWN, detail=detail)
        return updated

    async def _require(self, local_order_id: str) -> OrderSnapshot:
        """读取订单，不存在时抛出异常。

        Args:
            local_order_id: 本地订单 ID。

        Returns:
            订单快照。

        Raises:
            KeyError: 订单不存在。
        """
        order = await self._repository.get_order(local_order_id)
        if order is None:
            raise KeyError(f"订单不存在: {local_order_id}")
        return order

    async def _append_status_event(
        self,
        order: OrderSnapshot,
        event_type: TradeEventType,
        *,
        detail: object = None,
    ) -> None:
        """追加订单状态事件。

        Args:
            order: 订单快照。
            event_type: 事件类型。
            detail: 可选的补充信息。
        """
        payload: dict[str, object] = {
            "symbol": order.symbol,
            "status": order.status.value,
            "filled_volume": str(order.filled_volume),
            "avg_price": str(order.avg_price),
        }
        if detail is not None:
            payload["detail"] = detail
        await self._repository.append_event(
            event_type.value,
            payload,
            local_order_id=order.local_order_id,
            now_ms=self._clock(),
        )


def _event_for_status(status: OrderStatus) -> TradeEventType:
    """根据订单状态选择对应的事件类型。

    Args:
        status: 订单状态。

    Returns:
        应记录的成交/订单事件类型。
    """
    if status is OrderStatus.FILLED:
        return TradeEventType.ORDER_FILLED
    if status is OrderStatus.PARTIALLY_FILLED:
        return TradeEventType.ORDER_PARTIALLY_FILLED
    if status is OrderStatus.REJECTED:
        return TradeEventType.ORDER_REJECTED
    if status is OrderStatus.UNKNOWN:
        return TradeEventType.ORDER_UNKNOWN
    if status in {OrderStatus.CANCELED, OrderStatus.PARTIALLY_CANCELED}:
        return TradeEventType.ORDER_CANCELED
    return TradeEventType.ORDER_ACCEPTED


__all__ = ["OrderManager"]
