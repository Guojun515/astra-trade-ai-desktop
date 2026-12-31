"""进程内工具服务：汇总工具规格、风险级/作用域隔离调用与写操作保护。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from astra_trade.backend.modules.agent.tools.common import (
    ToolDefinition,
    ToolError,
    ToolRegistry,
    risk_level_allowed,
)


class ToolService:
    """对 :class:`ToolRegistry` 的统一封装，供 ``chat`` 与 ``report`` 复用。"""

    def __init__(self, registry: ToolRegistry) -> None:
        """绑定工具注册表。"""
        self._registry = registry

    @property
    def registry(self) -> ToolRegistry:
        """返回底层工具注册表。"""
        return self._registry

    def _is_visible(self, tool: ToolDefinition, *, scope: str | None) -> bool:
        """判断工具对指定作用域是否可见（``deny`` 与未授权作用域一律不可见）。"""
        if tool.policy == "deny":
            return False
        if scope == "report" and not risk_level_allowed(tool.risk_level, max_level="L1"):
            return False
        return scope is None or scope in tool.enabled_for

    def specs(
        self,
        *,
        max_risk_level: str | None = None,
        scope: str | None = None,
    ) -> list[dict[str, Any]]:
        """列出模型可读的工具规格，可按风险等级上限与作用域（``chat / report``）过滤。"""
        items: list[dict[str, Any]] = []
        for tool in self._registry.definitions():
            if max_risk_level is not None and not risk_level_allowed(
                tool.risk_level, max_level=max_risk_level
            ):
                continue
            if not self._is_visible(tool, scope=scope):
                continue
            items.append(tool.spec())
        return items

    def descriptors(
        self,
        *,
        max_risk_level: str | None = None,
        scope: str | None = None,
    ) -> list[dict[str, Any]]:
        """列出完整工具描述元数据，可按风险等级上限与作用域过滤。"""
        items: list[dict[str, Any]] = []
        for tool in self._registry.definitions():
            if max_risk_level is not None and not risk_level_allowed(
                tool.risk_level, max_level=max_risk_level
            ):
                continue
            if not self._is_visible(tool, scope=scope):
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
        scope: str | None = None,
        max_risk_level: str | None = None,
        allow_ask: bool = False,
    ) -> dict[str, Any]:
        """调用工具并校验作用域、策略档位、外部写入禁令与超时截断。

        Raises:
            ToolError: 作用域无权、风险级越限、策略拒绝、未确认或执行失败。
        """
        tool = self._registry.get(name)
        if scope is not None and scope not in tool.enabled_for:
            raise ToolError(f"工具 {name} 未对作用域 {scope} 开放")
        effective_max = max_risk_level or ("L1" if scope == "report" else None)
        if effective_max is not None and not risk_level_allowed(
            tool.risk_level, max_level=effective_max
        ):
            raise ToolError(f"工具 {name} 风险等级 {tool.risk_level} 超出上限 {effective_max}")
        if tool.policy == "deny":
            raise ToolError(f"工具 {name} 已被策略禁止执行")
        if tool.policy == "ask" and not allow_ask:
            raise ToolError(f"工具 {name} 策略为 ask，必须经人工确认后方可执行")
        if tool.risk_level == "L2" and tool.trust != "builtin":
            raise ToolError(f"外部工具 {name} 禁止执行写操作")
        result = await self._registry.call(
            name, arguments, scope=scope, max_risk_level=effective_max
        )
        if not result.ok:
            raise ToolError(result.error_message or f"工具 {name} 执行失败")
        return result.data if isinstance(result.data, dict) else {"value": result.data}


__all__ = ["ToolService"]
