"""按需实时新闻搜索适配器（Tavily / Exa），带 15 分钟 TTL 缓存与免费额度硬上限。"""

from __future__ import annotations

import time
from typing import Any

import httpx

from astra_trade.apps.intel.providers.base import BudgetExhaustedError
from astra_trade.libs.storage.intel.repositories import IntelRepository


class _SearchTTLCache:
    """简单的按查询词内存 TTL 缓存（默认 15 分钟）。"""

    def __init__(self, ttl_seconds: float = 900.0) -> None:
        self._ttl = max(10.0, float(ttl_seconds))
        self._entries: dict[str, tuple[float, list[dict[str, Any]]]] = {}

    def get(self, key: str) -> list[dict[str, Any]] | None:
        item = self._entries.get(key)
        if item is None:
            return None
        expires_at, data = item
        if time.monotonic() >= expires_at:
            self._entries.pop(key, None)
            return None
        return list(data)

    def set(self, key: str, value: list[dict[str, Any]]) -> None:
        self._entries[key] = (time.monotonic() + self._ttl, list(value))


class FreeSearchService:
    """封装 Tavily / Exa 按需搜索，执行自然月硬上限校验与缓存。"""

    def __init__(
        self,
        intel_repository: IntelRepository,
        *,
        provider: str,
        source_id: str,
        api_key: str,
        monthly_budget: int = 1000,
        cache_ttl_seconds: float = 900.0,
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 12.0,
    ) -> None:
        """初始化受预算控制的搜索服务。"""
        self._repo = intel_repository
        self._provider = provider.lower()
        self._source_id = source_id
        self._api_key = api_key.strip()
        self._monthly_budget = max(0, int(monthly_budget))
        self._cache = _SearchTTLCache(cache_ttl_seconds)
        self._client = client
        self._timeout = timeout_seconds

    async def search(
        self,
        query: str,
        *,
        since_hours: int = 24,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """执行搜索：优先命中缓存；否则先查月度预算再发起外部请求。"""
        if not self._api_key:
            raise BudgetExhaustedError("未配置搜索 API Key")
        cache_key = f"{self._provider}:{query.strip().lower()}:{since_hours}:{limit}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        used = await self._repo.monthly_cost_units(self._source_id)
        if self._monthly_budget > 0 and used >= self._monthly_budget:
            raise BudgetExhaustedError(
                f"{self._provider} 本月免费额度已用尽 ({used}/{self._monthly_budget})"
            )

        if self._provider == "tavily":
            items = await self._search_tavily(query, limit=limit)
        elif self._provider == "exa":
            items = await self._search_exa(query, limit=limit)
        else:
            raise ValueError(f"不支持的搜索供应商: {self._provider}")

        await self._repo.add_fetch_log(
            self._source_id,
            status="ok",
            items_count=len(items),
            cost_units=1,
        )
        self._cache.set(cache_key, items)
        return items

    async def _search_tavily(self, query: str, *, limit: int) -> list[dict[str, Any]]:
        """调用 Tavily Search API（Basic search = 1 credit）。"""
        url = "https://api.tavily.com/search"
        body = {
            "api_key": self._api_key,
            "query": query,
            "topic": "news",
            "search_depth": "basic",
            "max_results": limit,
        }
        if self._client is not None:
            resp = await self._client.post(url, json=body, timeout=self._timeout)
        else:
            async with httpx.AsyncClient(timeout=self._timeout, trust_env=False) as client:
                resp = await client.post(url, json=body)
        resp.raise_for_status()
        results = resp.json().get("results") or []
        return [
            {
                "title": str(r.get("title") or ""),
                "url": str(r.get("url") or ""),
                "snippet": str(r.get("content") or "")[:400],
                "published_date": str(r.get("published_date") or ""),
            }
            for r in results
            if isinstance(r, dict)
        ]

    async def _search_exa(self, query: str, *, limit: int) -> list[dict[str, Any]]:
        """调用 Exa Search API（Lite）。"""
        url = "https://api.exa.ai/search"
        headers = {"x-api-key": self._api_key, "Content-Type": "application/json"}
        body = {
            "query": query,
            "numResults": limit,
            "type": "auto",
            "contents": {"text": {"maxCharacters": 400}},
        }
        if self._client is not None:
            resp = await self._client.post(url, headers=headers, json=body, timeout=self._timeout)
        else:
            async with httpx.AsyncClient(timeout=self._timeout, trust_env=False) as client:
                resp = await client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        results = resp.json().get("results") or []
        return [
            {
                "title": str(r.get("title") or ""),
                "url": str(r.get("url") or ""),
                "snippet": str(r.get("text") or "")[:400],
                "published_date": str(r.get("publishedDate") or ""),
            }
            for r in results
            if isinstance(r, dict)
        ]


__all__ = ["FreeSearchService"]
