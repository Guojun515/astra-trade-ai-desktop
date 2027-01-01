"""舆情模块 HTTP API 请求与响应 DTO（全显式强类型字段）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class IntelSourceDTO(BaseModel):
    """舆情数据源配置视图（API Key 仅返回脱敏掩码）。"""

    model_config = ConfigDict(extra="ignore")

    source_id: str = ""
    provider: str = "rss"
    kind: str = "news"
    enabled: bool = True
    interval_seconds: int = 120
    api_key_hint: str = ""
    options: dict[str, Any] = Field(default_factory=dict)
    monthly_budget: int = 0
    daily_budget: int = 0
    retention_raw_days: int = 3
    retention_summary_days: int = 30


class IntelSourceUpdateRequest(BaseModel):
    """更新舆情数据源配置请求体。"""

    model_config = ConfigDict(extra="ignore")

    provider: str | None = None
    kind: str | None = None
    enabled: bool | None = None
    interval_seconds: int | None = None
    poll_interval_seconds: int | None = None
    api_key: str | None = None
    options: dict[str, Any] | None = None
    monthly_budget: int | None = None
    daily_budget: int | None = None
    retention_raw_days: int | None = None
    retention_summary_days: int | None = None


class IntelNewsListResponse(BaseModel):
    """新闻摘要列表响应（不可用时优雅降级 ``available=False``）。"""

    model_config = ConfigDict(extra="ignore")

    available: bool = False
    items: list[dict[str, Any]] = Field(default_factory=list)


class IntelNewsDetailResponse(BaseModel):
    """单条新闻详情响应。"""

    model_config = ConfigDict(extra="ignore")

    item_id: str | None = None
    source_id: str | None = None
    lang: str | None = None
    title: str | None = None
    ai_summary: str | None = None
    url: str | None = None
    symbols: list[str] = Field(default_factory=list)
    event_type: str | None = None
    sentiment: str | None = None
    importance: int | None = None
    scored_by: str | None = None
    published_at_ms: int | None = None
    raw_content: str | None = None
    content_expired: bool | None = None
    error: str | None = None


class IntelSnapshotResponse(BaseModel):
    """多币种舆情快照响应。"""

    model_config = ConfigDict(extra="ignore")

    available: bool = False
    items: dict[str, Any] = Field(default_factory=dict)


class IntelHistoryResponse(BaseModel):
    """情绪指标历史序列响应。"""

    model_config = ConfigDict(extra="ignore")

    available: bool = False
    symbol: str = ""
    metric: str = ""
    window: str = ""
    items: list[dict[str, Any]] = Field(default_factory=list)


__all__ = [
    "IntelHistoryResponse",
    "IntelNewsDetailResponse",
    "IntelNewsListResponse",
    "IntelSnapshotResponse",
    "IntelSourceDTO",
    "IntelSourceUpdateRequest",
]
