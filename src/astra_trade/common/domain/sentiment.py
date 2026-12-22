"""舆情与衍生品情绪纯领域值对象。"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any


class DerivativeMetricType(StrEnum):
    """交易所衍生品情绪指标编码。"""

    FUNDING_RATE = "funding_rate"
    OPEN_INTEREST = "open_interest"
    ELITE_ACCOUNT_LS = "elite_account_ls"
    ELITE_POSITION_LS = "elite_position_ls"


class SentimentLabel(StrEnum):
    """综合情绪分对应的语义标签。"""

    EXTREME_FEAR = "极度恐惧"
    FEAR = "恐惧"
    NEUTRAL = "中性"
    GREED = "贪婪"
    EXTREME_GREED = "极度贪婪"


def label_from_score(score: Decimal) -> str:
    """将 ``[-1, 1]`` 区间的综合情绪分映射为中文情绪标签。"""
    if score <= Decimal("-0.6"):
        return SentimentLabel.EXTREME_FEAR.value
    if score <= Decimal("-0.2"):
        return SentimentLabel.FEAR.value
    if score < Decimal("0.2"):
        return SentimentLabel.NEUTRAL.value
    if score < Decimal("0.6"):
        return SentimentLabel.GREED.value
    return SentimentLabel.EXTREME_GREED.value


@dataclass(frozen=True, slots=True)
class DerivativeMetricPoint:
    """单条衍生品情绪指标采样点。"""

    exchange_id: int
    symbol: str
    metric: str
    period: str
    value: Decimal
    ts_ms: int


@dataclass(frozen=True, slots=True)
class SentimentSourceConfig:
    """主库保存的舆情数据源配置（包含解密后的可选 API Key）。"""

    source_id: str
    provider: str
    kind: str
    enabled: bool = True
    interval_seconds: int = 120
    api_key: str = ""
    api_key_hint: str = ""
    options: dict[str, Any] = field(default_factory=dict)
    monthly_budget: int = 0
    daily_budget: int = 0
    retention_raw_days: int = 3
    retention_summary_days: int = 30


__all__ = [
    "DerivativeMetricPoint",
    "DerivativeMetricType",
    "SentimentLabel",
    "SentimentSourceConfig",
    "label_from_score",
]
