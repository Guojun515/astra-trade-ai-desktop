"""进程内行情中继：桌面端订阅直接落到进程内行情总线。

中继不依赖业务模块类型，由装配层注入总线对象与订阅兴趣路由器工厂，
从而在 ``backend/infra/events/`` 内独立完成订阅转发、兴趣登记与断开清理。
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from typing import Any, Protocol, cast


class MarketRelayRouter(Protocol):
    """订阅兴趣路由器协议（由行情模块的 ``MarketInterestRouter`` 实现）。"""

    async def apply(self, message: Any) -> str | None:
        """处理一条订阅/退订消息，失败返回原因。"""
        ...

    async def rollback(self) -> None:
        """回滚该客户端登记过的全部订阅兴趣。"""
        ...


class InProcessMarketRelay:
    """进程内行情转发器：桌面端订阅直接落到行情总线。

    单后台模式下不再需要跨进程上游连接与重连，复用总线的引用计数订阅，
    并向网关提供 subscribe / apply_interest / drop_client / connected 接口。
    """

    def __init__(
        self,
        hub: Any,
        *,
        router_factory: Callable[[Any], MarketRelayRouter],
    ) -> None:
        """绑定行情总线与订阅兴趣路由器工厂。"""
        self._hub = hub
        self._router_factory = router_factory
        self._routers: dict[str, MarketRelayRouter] = {}

    def start(self) -> None:
        """启动（总线由交易运行时启动，这里无需额外任务）。"""
        return

    async def stop(self) -> None:
        """停止并回滚所有下游订阅兴趣。"""
        for router in list(self._routers.values()):
            with contextlib.suppress(Exception):
                await router.rollback()
        self._routers.clear()

    @property
    def connected(self) -> bool:
        """交易所行情连接是否健康。"""
        return not self._hub.stale

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        """注册一个下游桌面订阅队列。"""
        return cast("asyncio.Queue[dict[str, Any]]", self._hub.subscribe())

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """移除下游订阅队列。"""
        self._hub.unsubscribe(queue)

    async def apply_interest(self, client_id: str, message: Any) -> str | None:
        """处理下游订阅/退订消息；返回失败原因或 ``None``。"""
        if not isinstance(message, dict):
            return "消息不是 JSON 对象"
        router = self._routers.get(client_id)
        if router is None:
            router = self._router_factory(self._hub)
            self._routers[client_id] = router
        return await router.apply(message)

    async def drop_client(self, client_id: str) -> None:
        """下游断开时回滚其全部订阅兴趣。"""
        router = self._routers.pop(client_id, None)
        if router is not None:
            await router.rollback()


__all__ = ["InProcessMarketRelay", "MarketRelayRouter"]
