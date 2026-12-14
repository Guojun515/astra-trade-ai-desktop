"""Supervisor 调用子进程内部 API 的异步客户端。"""

from __future__ import annotations

from typing import Any

import httpx

from astra_trade.libs.common.ipc.health import TOKEN_HEADER


class InternalApiClient:
    """带内部令牌的 JSON API 客户端。"""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout_seconds: float = 3.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """创建客户端。

        ``trust_env=False`` 很重要：本机 127.0.0.1 请求不能走系统代理，
        否则可能被代理拦截为 502，并造成明显卡顿。
        """
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout_seconds
        self._client = client or httpx.AsyncClient(
            timeout=timeout_seconds,
            trust_env=False,
        )
        self._owns_client = client is None

    async def aclose(self) -> None:
        """关闭自建连接池。"""
        if self._owns_client:
            await self._client.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """发送请求并返回 JSON。

        Args:
            method: HTTP 方法。
            path: 子进程内部 API 路径。
            json: JSON 请求体。
            params: 查询参数。
            timeout: 本次请求超时秒数；缺省使用客户端默认值。
        """
        headers = {TOKEN_HEADER: self._token}
        response = await self._client.request(
            method,
            f"{self._base_url}{path}",
            json=json,
            params=params,
            headers=headers,
            timeout=self._timeout if timeout is None else timeout,
        )
        response.raise_for_status()
        if not response.content:
            return None
        return response.json()

    async def get(self, path: str, **params: Any) -> Any:
        """GET 请求。"""
        return await self.request("GET", path, params=params or None)

    async def post(self, path: str, json: Any = None) -> Any:
        """POST 请求。"""
        return await self.request("POST", path, json=json)

    async def put(self, path: str, json: Any = None) -> Any:
        """PUT 请求。"""
        return await self.request("PUT", path, json=json)


__all__ = ["InternalApiClient"]
