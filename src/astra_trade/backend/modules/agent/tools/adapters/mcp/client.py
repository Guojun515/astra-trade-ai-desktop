"""MCP Client 外部工具适配器：stdio / Streamable HTTP、空闲回收、崩溃熔断与命名空间。"""

from __future__ import annotations

import contextlib
import hashlib
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from astra_trade.backend.modules.agent.tools.common import (
    CircuitOpenError,
    ExternalToolError,
    external_tool_name,
    truncate_tool_payload,
)


@dataclass(slots=True)
class McpSourceConfig:
    """单个 MCP 服务连接配置。"""

    source_id: str
    transport: str = "stdio"  # stdio / streamable_http
    command: tuple[str, ...] = ()
    endpoint: str = ""
    env: dict[str, str] | None = None
    headers: dict[str, str] | None = None
    idle_ttl_seconds: float = 300.0
    failure_threshold: int = 3
    cooldown_seconds: float = 30.0
    max_result_chars: int = 12_000


def _tool_desc_hash(name: str, description: str, schema: Mapping[str, Any]) -> str:
    raw = json.dumps(
        {"name": name, "description": description, "parameters": dict(schema)},
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def should_reset_grant_policy(old_hash: str, new_hash: str) -> bool:
    """工具描述指纹变化时必须将授权档位重置为 ``ask``，防止工具投毒替换。"""
    return bool(old_hash) and old_hash != new_hash


class McpToolAdapter:
    """实现 ``ToolSourceAdapter`` 协议的 MCP 客户端封装。

    - 所有发现的工具统一命名为 ``mcp__{source}__{tool}``；
    - 固定标记 ``trust="external"`` 与 ``untrusted=True``；
    - 连续失败触发熔断保护，避免子进程异常影响后台事件循环与扫盘；
    - 支持通过 ``session_factory`` 注入假会话进行确定性单测。
    """

    def __init__(
        self,
        config: McpSourceConfig,
        *,
        session_factory: Callable[[McpSourceConfig], Any] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        """创建 MCP 适配器实例。"""
        self.config = config
        self._session_factory = session_factory
        self._clock = clock or time.monotonic
        self._session: Any = None
        self._last_used: float = 0.0
        self._consecutive_failures: int = 0
        self._circuit_open_until: float = 0.0

    def _check_circuit(self) -> None:
        now = self._clock()
        if self._circuit_open_until > now:
            remain = max(1, int(self._circuit_open_until - now))
            raise CircuitOpenError(
                f"MCP 工具源 {self.config.source_id} 处于熔断冷却中（剩余 {remain}s）"
            )

    def _record_success(self) -> None:
        self._consecutive_failures = 0
        self._circuit_open_until = 0.0
        self._last_used = self._clock()

    def _record_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= max(1, self.config.failure_threshold):
            self._circuit_open_until = self._clock() + self.config.cooldown_seconds

    async def _ensure_session(self) -> Any:
        now = self._clock()
        if (
            self._session is not None
            and self.config.idle_ttl_seconds > 0
            and self._last_used > 0
            and now - self._last_used > self.config.idle_ttl_seconds
        ):
            await self.aclose()
        if self._session is not None:
            return self._session
        if self._session_factory is not None:
            self._session = self._session_factory(self.config)
            if hasattr(self._session, "initialize"):
                await self._session.initialize()
            return self._session
        raise ExternalToolError(
            f"MCP 工具源 {self.config.source_id} ({self.config.transport}) 尚未建立运行时连接"
        )

    async def list_tools(self) -> list[dict[str, Any]]:
        """拉取 MCP 工具清单并转为统一命名空间描述。"""
        self._check_circuit()
        try:
            session = await self._ensure_session()
            resp = await session.list_tools()
            raw_tools = getattr(resp, "tools", None)
            if raw_tools is None and isinstance(resp, Mapping):
                raw_tools = resp.get("tools", [])
            result: list[dict[str, Any]] = []
            for item in raw_tools or []:
                orig_name = str(
                    item.get("name") if isinstance(item, Mapping) else getattr(item, "name", "")
                ).strip()
                if not orig_name:
                    continue
                desc = str(
                    item.get("description")
                    if isinstance(item, Mapping)
                    else getattr(item, "description", "")
                )
                raw_schema = (
                    item.get("inputSchema") or item.get("parameters")
                    if isinstance(item, Mapping)
                    else getattr(item, "inputSchema", None)
                )
                schema = dict(raw_schema) if isinstance(raw_schema, Mapping) else {}
                full_name = external_tool_name("mcp", self.config.source_id, orig_name)
                result.append(
                    {
                        "name": full_name,
                        "original_name": orig_name,
                        "source_id": self.config.source_id,
                        "description": desc,
                        "parameters": schema,
                        "trust": "external",
                        "risk_level": "L0",
                        "enabled_for": ["chat"],
                        "policy": "ask",
                        "description_hash": _tool_desc_hash(full_name, desc, schema),
                    }
                )
            self._record_success()
            return result
        except CircuitOpenError:
            raise
        except Exception as exc:
            self._record_failure()
            raise ExternalToolError(
                f"MCP list_tools 失败 ({self.config.source_id}): {exc}"
            ) from exc

    async def call(self, name: str, args: Mapping[str, Any]) -> dict[str, Any]:
        """调用单个 MCP 工具并强制标记 ``untrusted=True`` 与结果截断。"""
        self._check_circuit()
        try:
            session = await self._ensure_session()
            raw_res = await session.call_tool(name, dict(args))
            payload = (
                dict(raw_res)
                if isinstance(raw_res, Mapping)
                else {"content": str(getattr(raw_res, "content", raw_res))}
            )
            payload.setdefault("untrusted", True)
            payload.setdefault("source", f"mcp:{self.config.source_id}")
            self._record_success()
            return truncate_tool_payload(payload, max_chars=self.config.max_result_chars)
        except CircuitOpenError:
            raise
        except Exception as exc:
            self._record_failure()
            raise ExternalToolError(
                f"MCP call 失败 ({self.config.source_id}/{name}): {exc}"
            ) from exc

    async def test_connection(self) -> dict[str, Any]:
        """测试连通性并返回发现的工具数量。"""
        try:
            tools = await self.list_tools()
            return {"ok": True, "source_id": self.config.source_id, "tool_count": len(tools)}
        except ExternalToolError as exc:
            return {"ok": False, "source_id": self.config.source_id, "error": str(exc)}

    async def aclose(self) -> None:
        """幂等关闭底层会话。"""
        session = self._session
        self._session = None
        if session is not None and hasattr(session, "aclose"):
            with contextlib.suppress(Exception):
                await session.aclose()


__all__ = ["McpSourceConfig", "McpToolAdapter", "should_reset_grant_policy"]
