"""舆情模块 HTTP API 请求与响应 DTO。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class IntelSourceDTO(BaseModel):
    """舆情数据源配置视图（API Key 仅返回脱敏掩码）。"""

    model_config = ConfigDict(extra="allow")

    source_id: str = ""
    enabled: bool = True


class IntelSourceUpdateRequest(BaseModel):
    """更新舆情数据源配置请求体。"""

    model_config = ConfigDict(extra="allow")

    enabled: bool | None = None
    api_key: str | None = None
    poll_interval_seconds: int | None = None


class IntelNewsListResponse(BaseModel):
    """新闻摘要列表响应（不可用时优雅降级 ``available=False``）。"""

    model_config = ConfigDict(extra="allow")

    available: bool = False
    items: list[dict[str, Any]] = Field(default_factory=list)


class IntelNewsDetailResponse(BaseModel):
    """单条新闻详情响应。"""

    model_config = ConfigDict(extra="allow")


class IntelSnapshotResponse(BaseModel):
    """多币种舆情快照响应。"""

    model_config = ConfigDict(extra="allow")

    available: bool = False
    items: dict[str, Any] = Field(default_factory=dict)


class IntelHistoryResponse(BaseModel):
    """情绪指标历史序列响应。"""

    model_config = ConfigDict(extra="allow")

    available: bool = False
    items: list[dict[str, Any]] = Field(default_factory=list)


__all__ = [
    "IntelHistoryResponse",
    "IntelNewsDetailResponse",
    "IntelNewsListResponse",
    "IntelSnapshotResponse",
    "IntelSourceDTO",
    "IntelSourceUpdateRequest",
]
