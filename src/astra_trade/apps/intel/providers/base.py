"""舆情外部数据源适配器协议与标准化结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol


class BudgetExhaustedError(RuntimeError):
    """搜索或外部数据源达到免费额度上限。"""


@dataclass(frozen=True, slots=True)
class RawNewsItem:
    """外部快讯/文章适配器的标准输出条目。"""

    source_id: str
    external_id: str
    lang: str
    title: str
    raw_content: str
    url: str
    published_at_ms: int


@dataclass(frozen=True, slots=True)
class RawMetricPoint:
    """外部市场情绪指标的标准输出采样。"""

    source_id: str
    symbol: str
    metric: str
    period: str
    value: Decimal
    ts_ms: int


@dataclass(frozen=True, slots=True)
class FetchResult:
    """单次数据源拉取结果。"""

    items: tuple[RawNewsItem, ...] = ()
    metrics: tuple[RawMetricPoint, ...] = ()
    next_cursor: str | None = None
    cost_units: int = 0
    extra_state: dict[str, str] = field(default_factory=dict)


class SentimentProvider(Protocol):
    """舆情数据源适配器协议。"""

    provider_name: str

    async def fetch(
        self,
        *,
        cursor: str | None = None,
    ) -> FetchResult:
        """拉取一次增量数据。"""
        ...


__all__ = [
    "BudgetExhaustedError",
    "FetchResult",
    "RawMetricPoint",
    "RawNewsItem",
    "SentimentProvider",
]
