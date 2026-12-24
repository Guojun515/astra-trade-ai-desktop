"""进程内工具服务：汇总工具规格、调用与写操作白名单校验。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from astra_trade.backend.modules.agent.common import is_allowed_write_execution
from astra_trade.backend.modules.agent.tools.common import ToolDefinition, ToolError, ToolRegistry


class ToolService:
    """对 :class:`ToolRegistry` 的统一封装，供 Agent 与后续对话模式复用。"""

    def __init__(self, registry: ToolRegistry) -> None:
        """绑定工具注册表。"""
        self._registry = registry

    @property
    def registry(self) -> ToolRegistry:
        """返回底层工具注册表。"""
        return self._registry

    def _is_visible(self, tool: ToolDefinition, *, consumer: str | None) -> bool:
        """判断工具对指定消费方是否可见（``deny`` 与未授权消费方一律不可见）。"""
        if tool.policy == "deny":
            return False
        return consumer is None or consumer in tool.enabled_for

    def specs(
        self,
        *,
        write: bool | None = None,
        consumer: str | None = None,
    ) -> list[dict[str, Any]]:
        """列出模型可读的工具规格，可按 ``write`` 与消费方（``auto / chat``）过滤。"""
        items: list[dict[str, Any]] = []
        for tool in self._registry.definitions():
            if write is not None and tool.write is not write:
                continue
            if not self._is_visible(tool, consumer=consumer):
                continue
            items.append(tool.spec())
        return items

    def descriptors(
        self,
        *,
        write: bool | None = None,
        consumer: str | None = None,
    ) -> list[dict[str, Any]]:
        """列出完整工具描述元数据，可按 ``write`` 与消费方过滤。"""
        items: list[dict[str, Any]] = []
        for tool in self._registry.definitions():
            if write is not None and tool.write is not write:
                continue
            if not self._is_visible(tool, consumer=consumer):
                continue
            items.append(tool.descriptor())
        return items

    def get(self, name: str) -> ToolDefinition:
        """按名称返回工具定义。"""
        return self._registry.get(name)

    async def call(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        consumer: str | None = None,
        allow_ask: bool = False,
    ) -> dict[str, Any]:
        """调用工具，并在执行前强制校验消费方隔离、策略档位、信任边界与写白名单。

        Args:
            name: 工具唯一名称。
            arguments: 工具调用参数。
            consumer: 消费方标识（如 ``auto`` / ``chat``）；传入时校验 ``enabled_for``。
            allow_ask: 是否已获得人工确认（仅 ``policy == "ask"`` 时生效）。

        Raises:
            ToolError: 消费方无权、策略拒绝、未确认、外部工具越权写入或未列入白名单。
        """
        tool = self._registry.get(name)
        if consumer is not None and consumer not in tool.enabled_for:
            raise ToolError(f"工具 {name} 未对消费方 {consumer} 开放")
        if tool.policy == "deny":
            raise ToolError(f"工具 {name} 已被策略禁止执行")
        if tool.policy == "ask" and not allow_ask:
            raise ToolError(f"工具 {name} 策略为 ask，必须经人工确认后方可执行")
        if tool.write and tool.trust != "builtin":
            raise ToolError(f"外部工具 {name} 禁止执行写操作")
        if tool.write and not is_allowed_write_execution(name):
            raise ToolError(f"工具 {name} 未列入 Agent 本地写操作白名单，拒绝执行")
        return await self._registry.call(name, arguments)


__all__ = ["ToolService"]
