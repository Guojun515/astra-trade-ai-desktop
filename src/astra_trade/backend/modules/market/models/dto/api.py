"""行情模块 HTTP API 响应 DTO。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class MarketTickersResponse(BaseModel):
    """批量行情快照响应。"""

    tickers: dict[str, dict[str, Any]] = Field(default_factory=dict)


class MarketDerivativesResponse(BaseModel):
    """衍生品情绪指标与历史曲线响应。"""

    model_config = ConfigDict(extra="allow")


class MarketContractDTO(BaseModel):
    """交易所合约规格视图。"""

    model_config = ConfigDict(extra="allow")


class MarketQuoteResponse(BaseModel):
    """单合约行情与 K 线响应。"""

    model_config = ConfigDict(extra="allow")


__all__ = [
    "MarketContractDTO",
    "MarketDerivativesResponse",
    "MarketQuoteResponse",
    "MarketTickersResponse",
]
