"""Agent 通过 HTTP 调用 Trading Worker 的工具后端。

Agent 进程不直接访问交易所、SQLite 或交易引擎；所有工具请求都带内部令牌
发送到 Worker，由 Worker 统一执行风控与交易。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx

from astra_trade.libs.common.ipc.health import TOKEN_HEADER
from astra_trade.libs.common.tools import ToolError


class _RemoteHttpToolClient:
    """通过内部 HTTP ``POST /api/tools/{name}`` 调用远端工具的基础客户端。"""

    _service_label: str = "Remote"

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout_seconds: float = 10.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """创建远程工具 HTTP 客户端。

        Args:
            base_url: 目标服务 API 根地址，例如 ``http://127.0.0.1:8767``。
            token: 内部访问令牌。
            timeout_seconds: 请求超时。
            client: 可注入的 httpx 客户端。
        """
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout_seconds
        self._client = client

    async def _call_tool(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """POST 到目标服务工具接口。"""
        payload = dict(arguments)
        try:
            if self._client is not None:
                response = await self._client.post(
                    f"{self._base_url}/api/tools/{name}",
                    json=payload,
                    headers={TOKEN_HEADER: self._token},
                    timeout=self._timeout,
                )
            else:
                async with httpx.AsyncClient(
                    timeout=self._timeout,
                    trust_env=False,
                ) as client:
                    response = await client.post(
                        f"{self._base_url}/api/tools/{name}",
                        json=payload,
                        headers={TOKEN_HEADER: self._token},
                    )
        except httpx.HTTPError as exc:
            raise ToolError(f"{self._service_label} 不可用: {exc}") from exc
        if response.status_code >= 400:
            raise ToolError(
                f"{self._service_label} 工具 {name} 失败: {response.text[:500]}"
            )
        data = response.json()
        if not isinstance(data, dict):
            raise ToolError(f"{self._service_label} 工具 {name} 返回非对象")
        return data


class RemoteToolBackend(_RemoteHttpToolClient):
    """通过 Worker HTTP API 实现的 Remote ToolBackend。

    实现 `ToolBackend`。
    """

    _service_label = "Worker"

    async def get_market_data(self, symbol: str) -> dict[str, Any]:
        """获取实时行情。"""
        return await self._call_tool("get_market_data", {"symbol": symbol})

    async def get_account_scope(self) -> dict[str, Any]:
        """读取 Worker 当前主账户的交易所与账户标识。

        Returns:
            ``exchange_id`` / ``account_id`` / ``account_label``，
            用于给决策与日志留档归属。

        Raises:
            ToolError: Worker 不可用或返回异常。
        """
        url = f"{self._base_url}/api/status"
        try:
            if self._client is not None:
                response = await self._client.get(
                    url,
                    headers={TOKEN_HEADER: self._token},
                    timeout=self._timeout,
                )
            else:
                async with httpx.AsyncClient(timeout=self._timeout, trust_env=False) as client:
                    response = await client.get(url, headers={TOKEN_HEADER: self._token})
        except httpx.HTTPError as exc:
            raise ToolError(f"Worker 不可用: {exc}") from exc
        if response.status_code >= 400:
            raise ToolError(f"Worker 状态接口失败: {response.text[:200]}")
        data = response.json()
        if not isinstance(data, dict):
            raise ToolError("Worker 状态接口返回非对象")
        return _scope_from_status(data)

    async def get_kline(self, symbol: str, timeframe: str, limit: int) -> list[dict[str, Any]]:
        """获取 K 线。"""
        result = await self._call_tool(
            "get_kline", {"symbol": symbol, "timeframe": timeframe, "limit": limit}
        )
        items = result.get("items", [])
        return [item for item in items if isinstance(item, dict)]

    async def get_account_info(self) -> dict[str, Any]:
        """获取账户信息。"""
        return await self._call_tool("get_account_info", {})

    async def get_risk_config(self) -> dict[str, Any]:
        """获取风控配置。"""
        return await self._call_tool("get_risk_config", {})

    async def get_strategies(self) -> list[dict[str, Any]]:
        """获取策略监控状态。"""
        result = await self._call_tool("get_strategies", {})
        items = result.get("items", [])
        return [item for item in items if isinstance(item, dict)]

    async def check_strategy_risk(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """预检策略计划。"""
        return await self._call_tool("check_strategy_risk", params)

    async def get_position(self, symbol: str | None = None) -> list[dict[str, Any]]:
        """获取持仓。"""
        args = {"symbol": symbol} if symbol else {}
        result = await self._call_tool("get_position", args)
        items = result.get("items", [])
        return [item for item in items if isinstance(item, dict)]

    async def get_order(self, order_id: str) -> dict[str, Any] | None:
        """查询订单。"""
        result = await self._call_tool("get_order", {"order_id": order_id})
        order = result.get("order")
        return order if isinstance(order, dict) else None

    async def calculate_atr(self, symbol: str, timeframe: str, period: int) -> dict[str, Any]:
        """计算 ATR。"""
        return await self._call_tool(
            "calculate_atr", {"symbol": symbol, "timeframe": timeframe, "period": period}
        )

    async def calculate_grid(self, symbol: str, **params: Any) -> dict[str, Any]:
        """计算网格。"""
        payload = dict(params)
        payload.pop("symbol", None)
        return await self._call_tool("calculate_grid", {"symbol": symbol, **payload})

    async def get_derivatives_sentiment(self, symbol: str) -> dict[str, Any]:
        """获取衍生品情绪指标。"""
        return await self._call_tool("get_derivatives_sentiment", {"symbol": symbol})

    async def create_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """创建策略。"""
        return await self._call_tool("create_strategy", params)

    async def migrate_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """迁移未成交的 DIRECT 限价挂单策略。"""
        return await self._call_tool("migrate_strategy", params)

    async def update_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """调整策略。"""
        return await self._call_tool("update_strategy", params)

    async def edit_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """编辑未启动策略。"""
        return await self._call_tool("edit_strategy", params)

    async def stop_strategy(self, strategy_id: str) -> dict[str, Any]:
        """停止策略。"""
        return await self._call_tool("stop_strategy", {"strategy_id": strategy_id})

    async def execute_trade(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """请求交易。"""
        return await self._call_tool("execute_trade", params)

    async def close_position(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """请求平仓。"""
        return await self._call_tool("close_position", params)


class RemoteIntelBackend(_RemoteHttpToolClient):
    """通过 Intel HTTP API 实现的远端舆情工具后端（实现 ``IntelToolBackend``）。"""

    _service_label = "Intel"

    async def get_sentiment_snapshot(self, symbol: str) -> dict[str, Any]:
        """获取指定币种的聚合舆情快照。"""
        return await self._call_tool("get_sentiment_snapshot", {"symbol": symbol})

    async def get_sentiment_history(self, symbol: str, metric: str, window: str) -> dict[str, Any]:
        """获取情绪指标时间序列。"""
        return await self._call_tool(
            "get_sentiment_history",
            {"symbol": symbol, "metric": metric, "window": window},
        )

    async def get_news(
        self,
        *,
        symbol: str | None = None,
        since_hours: int = 6,
        min_importance: int = 0,
        lang: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """查询轻量新闻摘要列表。"""
        args: dict[str, Any] = {
            "since_hours": since_hours,
            "min_importance": min_importance,
            "limit": limit,
        }
        if symbol is not None:
            args["symbol"] = symbol
        if lang is not None:
            args["lang"] = lang
        return await self._call_tool("get_news", args)

    async def get_news_detail(self, item_id: str) -> dict[str, Any]:
        """按 ID 读取新闻详情。"""
        return await self._call_tool("get_news_detail", {"item_id": item_id})

    async def search_news(
        self,
        query: str,
        *,
        since_hours: int = 6,
        limit: int = 10,
    ) -> dict[str, Any]:
        """按需调用实时外部搜索。"""
        return await self._call_tool(
            "search_news",
            {"query": query, "since_hours": since_hours, "limit": limit},
        )


def _scope_from_status(status: Mapping[str, Any]) -> dict[str, Any]:
    """从 Worker 状态摘要中提取主账户归属。

    Args:
        status: Worker ``/api/status`` 返回的摘要（含 primary_* 与 accounts）。

    Returns:
        ``exchange_id`` / ``account_id`` / ``account_label``；未知时为空值。
    """
    try:
        exchange_id = int(status.get("primary_exchange_id") or 0)
        account_id = int(status.get("primary_account_id") or 0)
    except (TypeError, ValueError):
        exchange_id, account_id = 0, 0
    accounts = status.get("accounts")
    entry: Mapping[str, Any] = {}
    if isinstance(accounts, list):
        entry = next(
            (
                item
                for item in accounts
                if isinstance(item, Mapping) and int(item.get("account_id") or 0) == account_id
            ),
            {},
        )
    account_name = str(
        entry.get("account_name")
        or entry.get("account_code")
        or status.get("primary_account")
        or ""
    )
    exchange_no = str(entry.get("exchange_no") or "")
    label = " · ".join(part for part in (exchange_no, account_name) if part)
    return {"exchange_id": exchange_id, "account_id": account_id, "account_label": label}


__all__ = ["RemoteIntelBackend", "RemoteToolBackend"]
