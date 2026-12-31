"""行情模块 HTTP API 响应 DTO（全显式强类型字段）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class MarketTickersResponse(BaseModel):
    """批量行情快照响应。"""

    model_config = ConfigDict(extra="ignore")

    tickers: dict[str, dict[str, Any]] = Field(default_factory=dict)


class MarketDerivativesResponse(BaseModel):
    """衍生品情绪指标与历史曲线响应。"""

    model_config = ConfigDict(extra="ignore")

    summary: dict[str, Any] = Field(default_factory=dict)
    series: list[dict[str, Any]] | None = None


class MarketContractDTO(BaseModel):
    """交易所合约规格视图。"""

    model_config = ConfigDict(extra="ignore")

    symbol: str = ""
    contract_size: str = "1"
    price_tick: str = "0.01"
    min_volume: str = "1"
    max_volume: str | None = None
    tradable: bool = True


class MarketQuoteResponse(BaseModel):
    """单合约行情与 K 线响应。"""

    model_config = ConfigDict(extra="ignore")

    ticker: dict[str, Any] = Field(default_factory=dict)
    klines: list[dict[str, Any]] = Field(default_factory=list)


__all__ = [
    "MarketContractDTO",
    "MarketDerivativesResponse",
    "MarketQuoteResponse",
    "MarketTickersResponse",
]
