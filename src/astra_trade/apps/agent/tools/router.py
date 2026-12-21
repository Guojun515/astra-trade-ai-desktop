"""多后端远程工具发现与路由调用器。

从已启用的业务服务（如 ``worker``、``intel``）的 ``GET /api/tools`` 动态拉取
工具描述，按工具名称路由至对应服务的 ``POST /api/tools/{name}``，并在本地
强制执行写操作白名单校验。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx
import structlog

from astra_trade.apps.agent.tools.write_whitelist import (
    is_allowed_write_execution,
    is_write_tool,
)
from astra_trade.libs.common.contracts.tools import ToolCatalogResponse, ToolSpecDTO
from astra_trade.libs.common.ipc.health import TOKEN_HEADER
from astra_trade.libs.common.tools import ToolError

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class RemoteToolRoute:
    """单个远程工具的路由表项。"""

    service: str
    base_url: str
    token: str
    spec: ToolSpecDTO
    effective_write: bool

    @property
    def write(self) -> bool:
        """兼容 ``ToolDefinition.write`` 接口。"""
        return self.effective_write


class RemoteToolRouter:
    """跨多后台服务的统一工具发现与路由调用器。

    提供与 :class:`ToolRegistry` 兼容的 ``specs()`` 与 ``call()`` 接口，
    可直接注入 ``LangGraphAgentWorkflow``。
    """

    def __init__(
        self,
        *,
        timeout_seconds: float = 10.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """初始化空路由器。"""
        self._timeout = timeout_seconds
        self._client = client
        self._routes: dict[str, RemoteToolRoute] = {}

    def register_remote_tool(
        self,
        service: str,
        base_url: str,
        token: str,
        spec: ToolSpecDTO,
    ) -> None:
        """注册单个远程工具路由。

        Raises:
            ToolError: 同名工具被不同或相同服务重复注册。
        """
        if spec.name in self._routes:
            existing = self._routes[spec.name]
            raise ToolError(
                f"工具名冲突: {spec.name} 已由 {existing.service} 注册，无法再次注册到 {service}"
            )
        effective_write = is_write_tool(spec.name, remote_write=spec.write)
        self._routes[spec.name] = RemoteToolRoute(
            service=service,
            base_url=base_url.rstrip("/"),
            token=token,
            spec=spec,
            effective_write=effective_write,
        )

    async def discover_service(
        self,
        service: str,
        base_url: str,
        token: str,
        *,
        optional: bool = False,
    ) -> int:
        """从指定服务的 ``GET /api/tools`` 发现并注册工具。

        Args:
            service: 服务逻辑名，如 ``worker`` / ``intel``。
            base_url: 服务 HTTP 根地址。
            token: 内部访问令牌。
            optional: 为 True 时，服务不可达仅记录告警并跳过，不抛出异常。

        Returns:
            本次成功注册的工具数量。
        """
        url = f"{base_url.rstrip('/')}/api/tools"
        try:
            response = await self._request("GET", url, token=token)
        except ToolError as exc:
            if optional:
                logger.warning("agent.tools_discover_skipped", service=service, error=str(exc))
                return 0
            raise
        catalog = ToolCatalogResponse.model_validate(response)
        for item in catalog.tools:
            self.register_remote_tool(service, base_url, token, item)
        return len(catalog.tools)

    def specs(self, *, write: bool | None = None) -> list[dict[str, Any]]:
        """列出模型可读的工具规格，按 ``write`` 过滤。"""
        items: list[dict[str, Any]] = []
        for route in self._routes.values():
            if write is not None and route.effective_write is not write:
                continue
            items.append(
                {
                    "name": route.spec.name,
                    "description": route.spec.description,
                    "parameters": dict(route.spec.parameters),
                }
            )
        return items

    def route_for(self, name: str) -> RemoteToolRoute:
        """查询工具对应的路由表项。"""
        try:
            return self._routes[name]
        except KeyError as exc:
            raise ToolError(f"Unknown tool: {name}") from exc

    def get(self, name: str) -> RemoteToolRoute:
        """兼容 ``ToolRegistry.get()`` 接口，供工作流检查写权限。"""
        return self.route_for(name)

    async def call(self, name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """按工具名称路由至对应服务执行调用。"""
        route = self.route_for(name)
        if route.effective_write and not is_allowed_write_execution(name):
            raise ToolError(f"工具 {name} 未列入 Agent 本地写操作白名单，拒绝执行")
        args = dict(arguments or {})
        if route.spec.requires_strategy and not str(args.get("strategy_id") or "").strip():
            raise ToolError(f"Tool {name} requires strategy_id")
        url = f"{route.base_url}/api/tools/{name}"
        return await self._request("POST", url, token=route.token, json_body=args)

    async def _request(
        self,
        method: str,
        url: str,
        *,
        token: str,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """发送带内部令牌的 HTTP 请求。"""
        headers = {TOKEN_HEADER: token}
        try:
            if self._client is not None:
                response = await self._client.request(
                    method,
                    url,
                    json=json_body,
                    headers=headers,
                    timeout=self._timeout,
                )
            else:
                async with httpx.AsyncClient(timeout=self._timeout, trust_env=False) as client:
                    response = await client.request(
                        method,
                        url,
                        json=json_body,
                        headers=headers,
                    )
        except httpx.HTTPError as exc:
            raise ToolError(f"工具服务不可用 ({url}): {exc}") from exc
        if response.status_code >= 400:
            raise ToolError(f"工具请求失败 ({response.status_code}): {response.text[:500]}")
        data = response.json()
        if not isinstance(data, dict):
            raise ToolError(f"工具服务返回非 JSON 对象: {url}")
        return data


__all__ = ["RemoteToolRoute", "RemoteToolRouter"]
