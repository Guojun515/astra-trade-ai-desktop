"""恐惧贪婪指数（Fear & Greed Index）免费适配器。

支持：
1. Alternative.me（免 Key，免费公开 API，UI 展示需注明来源）；
2. CoinMarketCap v3（用户填写免费 Basic Key 后启用）。
"""

from __future__ import annotations

from decimal import Decimal

import httpx

from astra_trade.backend.modules.intel.adapters.base import FetchResult, RawMetricPoint
from astra_trade.common.utils.time import utc_now_ms


class AlternativeFngProvider:
    """Alternative.me 加密货币恐惧贪婪指数适配器。"""

    provider_name = "alternative_fng"

    def __init__(
        self,
        source_id: str = "alternative_fng",
        *,
        limit: int = 30,
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        """初始化 Alternative.me 适配器。"""
        self._source_id = source_id
        self._limit = max(1, min(limit, 365))
        self._client = client
        self._timeout = timeout_seconds

    async def fetch(self, *, cursor: str | None = None) -> FetchResult:
        """拉取最近 ``limit`` 天的 F&G 日频数据。"""
        url = f"https://api.alternative.me/fng/?limit={self._limit}"
        if self._client is not None:
            resp = await self._client.get(url, timeout=self._timeout)
        else:
            async with httpx.AsyncClient(timeout=self._timeout, trust_env=False) as client:
                resp = await client.get(url)
        resp.raise_for_status()
        payload = resp.json()
        raw_items = payload.get("data") or []
        metrics: list[RawMetricPoint] = []
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            val_str = str(entry.get("value") or "").strip()
            ts_sec_str = str(entry.get("timestamp") or "").strip()
            if not val_str:
                continue
            ts_ms = int(ts_sec_str) * 1000 if ts_sec_str.isdigit() else utc_now_ms()
            metrics.append(
                RawMetricPoint(
                    source_id=self._source_id,
                    symbol="MARKET",
                    metric="fng",
                    period="1d",
                    value=Decimal(val_str),
                    ts_ms=ts_ms,
                )
            )
        return FetchResult(metrics=tuple(metrics))


class CmcFngProvider:
    """CoinMarketCap v3 恐惧贪婪指数适配器（需免费 Basic Key）。"""

    provider_name = "cmc_fng"

    def __init__(
        self,
        api_key: str,
        *,
        source_id: str = "cmc_fng",
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        """初始化 CMC F&G 适配器。"""
        self._api_key = api_key.strip()
        self._source_id = source_id
        self._client = client
        self._timeout = timeout_seconds

    async def fetch(self, *, cursor: str | None = None) -> FetchResult:
        """拉取 CMC 最新恐惧贪婪指数；未配 Key 时直接返回空。"""
        if not self._api_key:
            return FetchResult()
        url = "https://pro-api.coinmarketcap.com/v3/fear-and-greed/latest"
        headers = {"X-CMC_PRO_API_KEY": self._api_key}
        if self._client is not None:
            resp = await self._client.get(url, headers=headers, timeout=self._timeout)
        else:
            async with httpx.AsyncClient(timeout=self._timeout, trust_env=False) as client:
                resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        payload = resp.json()
        data = payload.get("data")
        if not isinstance(data, dict) or data.get("value") is None:
            return FetchResult()
        ts_ms = utc_now_ms()
        return FetchResult(
            metrics=(
                RawMetricPoint(
                    source_id=self._source_id,
                    symbol="MARKET",
                    metric="cmc_fng",
                    period="1d",
                    value=Decimal(str(data["value"])),
                    ts_ms=ts_ms,
                ),
            )
        )


__all__ = ["AlternativeFngProvider", "CmcFngProvider"]
