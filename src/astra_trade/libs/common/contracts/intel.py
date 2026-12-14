"""跨进程舆情与衍生品情绪契约 DTO。"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from astra_trade.libs.common.contracts.base import ContractModel


class NewsItemSummaryDTO(ContractModel):
    """轻量新闻事件摘要（不含长正文，供 Agent 上下文与工具列表返回）。"""

    item_id: str
    source_id: str
    lang: str = "zh"
    title: str
    ai_summary: str = ""
    url: str = ""
    symbols: list[str] = Field(default_factory=list)
    event_type: str = "general"
    sentiment: str = "0"
    importance: int = 1
    scored_by: str = "rule"
    published_at_ms: int = 0


class NewsDetailDTO(NewsItemSummaryDTO):
    """包含 3 天内完整原文的新闻详情 DTO。"""

    raw_content: str | None = None
    content_expired: bool = False


class SentimentSnapshotDTO(ContractModel):
    """单个币种的聚合舆情态势快照。"""

    symbol: str
    window_end_ms: int
    composite_score: str = "0"
    label: str = "中性"
    narrative: str = ""
    components: dict[str, Any] = Field(default_factory=dict)
    top_events: list[NewsItemSummaryDTO] = Field(default_factory=list)
    freshness: dict[str, str] = Field(default_factory=dict)


class DerivativeSentimentDTO(ContractModel):
    """单个币种的 HTX 衍生品情绪汇总。"""

    symbol: str
    funding_rate: str | None = None
    open_interest: str | None = None
    elite_account_ls: str | None = None
    elite_position_ls: str | None = None
    changes_24h: dict[str, str] = Field(default_factory=dict)
    percentiles_30d: dict[str, str] = Field(default_factory=dict)
    updated_at_ms: int = 0


__all__ = [
    "DerivativeSentimentDTO",
    "NewsDetailDTO",
    "NewsItemSummaryDTO",
    "SentimentSnapshotDTO",
]
