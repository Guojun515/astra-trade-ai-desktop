"""通用进程内工具注册表（支持 Pydantic 校验、风险级拦截、超时与截断）。"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from astra_trade.backend.modules.agent.tools.common.definition import (
    ToolDefinition,
    ToolError,
    ToolResult,
    risk_level_allowed,
)


def _truncate_output(data: dict[str, Any], max_chars: int) -> tuple[dict[str, Any], bool]:
    """当 JSON 输出超出字符上限时按安全文本截断。"""
    if max_chars <= 0:
        return data, False
    encoded = json.dumps(data, ensure_ascii=False, default=str)
    if len(encoded) <= max_chars:
        return data, False
    return {"truncated_preview": encoded[:max_chars], "original_length": len(encoded)}, True


class ToolRegistry:
    """注册并安全调用进程内工具。"""

    def __init__(self) -> None:
        """初始化空注册表。"""
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        """注册工具；重复注册会被拒绝。"""
        if tool.name in self._tools:
            raise ToolError(f"Tool duplicate registration: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> ToolDefinition:
        """获取工具定义。"""
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ToolError(f"Unknown tool: {name}") from exc

    def definitions(self) -> list[ToolDefinition]:
        """返回已注册的全部工具定义。"""
        return list(self._tools.values())

    def specs(self, *, write: bool | None = None, scope: str | None = None) -> list[dict[str, Any]]:
        """列出模型可读的工具规格。"""
        return [
            tool.spec()
            for tool in self._tools.values()
            if (write is None or tool.write is write)
            and (scope is None or scope in tool.enabled_for)
        ]

    def descriptors(self, *, write: bool | None = None) -> list[dict[str, Any]]:
        """列出包含风险注解与权限标记的完整工具描述。"""
        return [
            tool.descriptor()
            for tool in self._tools.values()
            if write is None or tool.write is write
        ]

    async def call(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        scope: str | None = None,
        max_risk_level: str | None = None,
    ) -> dict[str, Any]:
        """校验参数、风险级与超时后调用工具并返回 JSON 字典（兼容旧调用方）。"""
        tool = self.get(name)
        args = dict(arguments or {})
        if scope is not None and scope not in tool.enabled_for:
            raise ToolError(f"Tool {name} is not enabled for scope: {scope}")
        effective_max = max_risk_level or ("L1" if scope == "report" else None)
        if effective_max is not None and not risk_level_allowed(
            tool.risk_level or "L0", max_level=effective_max
        ):
            raise ToolError(
                f"Tool {name} risk_level {tool.risk_level} exceeds limit {effective_max}"
            )
        if tool.args_model is not None:
            try:
                parsed = tool.args_model.model_validate(args)
                args = parsed.model_dump(exclude_none=True)
            except ValidationError as exc:
                raise ToolError(f"Tool {name} invalid arguments: {exc}") from exc
        if tool.requires_strategy and not str(args.get("strategy_id") or "").strip():
            raise ToolError(f"Tool {name} requires strategy_id")
        try:
            timeout = max(0.1, float(tool.timeout_seconds))
            return await asyncio.wait_for(tool.handler(args), timeout=timeout)
        except TimeoutError as exc:
            raise ToolError(f"Tool {name} timed out after {tool.timeout_seconds}s") from exc
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(f"Tool {name} execution failed: {exc}") from exc

    async def call_envelope(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        scope: str | None = None,
        max_risk_level: str | None = None,
    ) -> ToolResult:
        """以统一 ``ToolResult`` 信封调用工具（含耗时与输出截断）。"""
        started = time.perf_counter()
        try:
            raw = await self.call(name, arguments, scope=scope, max_risk_level=max_risk_level)
            tool = self.get(name)
            data, truncated = _truncate_output(raw, tool.max_output_chars)
            elapsed = int((time.perf_counter() - started) * 1000.0)
            return ToolResult(ok=True, data=data, truncated=truncated, elapsed_ms=elapsed)
        except ToolError as exc:
            elapsed = int((time.perf_counter() - started) * 1000.0)
            return ToolResult(
                ok=False,
                error_code="TOOL_ERROR",
                error_message=str(exc),
                elapsed_ms=elapsed,
            )


__all__ = ["ToolRegistry"]
