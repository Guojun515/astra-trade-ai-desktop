"""波段/多周期形态检测基础模型、协议与扣费净盈亏比计算。"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from typing import Any, Literal, Protocol

from astra_trade.libs.common.money import clean_decimal
from astra_trade.libs.market.features.bundle import DataBundle
from astra_trade.libs.market.features.profile import DEFAULT_SCAN_PROFILE, ScanProfile
from astra_trade.libs.market.features.regime import MarketRegime
from astra_trade.libs.market.features.vector import FeatureVector

SetupType = Literal["trend_pullback", "breakout_retest", "range_reversion"]
Direction = Literal["long", "short"]

# 同分冲突消解优先级：主力趋势回踩 > 突破回踩 > 震荡边缘回归。
SETUP_PRIORITY: dict[str, int] = {
    "trend_pullback": 3,
    "breakout_retest": 2,
    "range_reversion": 1,
}


def to_dec(value: float | Decimal, *, digits: int = 8) -> Decimal:
    """将浮点数安全规范为有限小数位的 Decimal。"""
    if isinstance(value, Decimal):
        return clean_decimal(value)
    return clean_decimal(Decimal(f"{value:.{digits}f}"))


def align_tick(value: Decimal, tick: Decimal | None, *, up: bool) -> Decimal:
    """按价格步长对齐价格；未提供 tick 时保持原值。"""
    if tick is None or tick <= 0:
        return clean_decimal(value)
    step = clean_decimal(tick)
    units = (value / step).to_integral_value(rounding=ROUND_UP if up else ROUND_DOWN)
    return clean_decimal((units * step).quantize(step))


def compute_net_rr(
    *,
    entry: Decimal,
    stop: Decimal,
    target: Decimal,
    direction: Direction,
    fee_rate: Decimal = Decimal("0.0006"),
) -> Decimal:
    """计算扣除双边手续费与滑点预估后的净盈亏比。

    单边综合成本为 ``fee_rate``，有效盈利扣去入场与目标处双边成本，
    有效风险加上入场与止损处双边成本。
    """
    if entry <= 0 or stop <= 0 or target <= 0:
        return Decimal("0")
    if direction == "long":
        raw_reward = target - entry
        raw_risk = entry - stop
    else:
        raw_reward = entry - target
        raw_risk = stop - entry
    if raw_risk <= 0 or raw_reward <= 0:
        return Decimal("0")
    net_reward = raw_reward - fee_rate * (entry + target)
    net_risk = raw_risk + fee_rate * (entry + stop)
    if net_reward <= 0 or net_risk <= 0:
        return Decimal("0")
    return (net_reward / net_risk).quantize(Decimal("0.0001"), rounding=ROUND_DOWN)


@dataclass(frozen=True, slots=True)
class SetupContext:
    """形态检测器只读输入上下文。"""

    symbol: str
    bundle: DataBundle
    features: FeatureVector
    regime: MarketRegime
    profile: ScanProfile = DEFAULT_SCAN_PROFILE
    fee_rate: Decimal = Decimal("0.0006")
    now_ms: int = 0
    price_tick: Decimal | None = None
    digest_whitelist: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class SetupCandidate:
    """规则引擎产出的标准化候选交易机会。"""

    signal_id: str
    dedup_key: str
    symbol: str
    setup_type: SetupType
    direction: Direction
    regime: MarketRegime
    entry_low: Decimal
    entry_high: Decimal
    suggested_entry: Decimal
    stop_price: Decimal
    target1: Decimal
    target2: Decimal | None
    rr_t1: Decimal
    score: int = 0
    score_breakdown: dict[str, int] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    features_digest: dict[str, Any] = field(default_factory=dict)
    anchor_open_time_ms: int = 0
    created_at_ms: int = 0
    valid_until_ms: int = 0

    def with_score(self, score: int, breakdown: dict[str, int]) -> SetupCandidate:
        """返回带最新打分与拆解明细的副本。"""
        return replace(self, score=score, score_breakdown=dict(breakdown))

    def to_dict(self) -> dict[str, Any]:
        """转为适合 LLM 上下文与持久化落库的字典。"""
        return {
            "signal_id": self.signal_id,
            "dedup_key": self.dedup_key,
            "symbol": self.symbol,
            "setup_type": self.setup_type,
            "direction": self.direction,
            "regime": self.regime.value,
            "score": self.score,
            "score_breakdown": dict(self.score_breakdown),
            "entry_low": str(clean_decimal(self.entry_low)),
            "entry_high": str(clean_decimal(self.entry_high)),
            "suggested_entry": str(clean_decimal(self.suggested_entry)),
            "stop_price": str(clean_decimal(self.stop_price)),
            "target1": str(clean_decimal(self.target1)),
            "target2": str(clean_decimal(self.target2)) if self.target2 is not None else None,
            "rr_t1": str(clean_decimal(self.rr_t1)),
            "reasons": list(self.reasons),
            "features_digest": dict(self.features_digest),
            "anchor_open_time_ms": self.anchor_open_time_ms,
            "created_at_ms": self.created_at_ms,
            "valid_until_ms": self.valid_until_ms,
        }


class SetupDetector(Protocol):
    """波段/多周期形态检测器统一协议。"""

    setup_type: SetupType

    def required_features(self, profile: ScanProfile) -> frozenset[str]:
        """声明当前形态在指定 ScanProfile 下所需的特征键集合。"""
        ...

    def detect(self, ctx: SetupContext) -> SetupCandidate | None:
        """检测是否命中形态，未命中返回 None。"""
        ...


__all__ = [
    "SETUP_PRIORITY",
    "Direction",
    "SetupCandidate",
    "SetupContext",
    "SetupDetector",
    "SetupType",
    "align_tick",
    "compute_net_rr",
    "to_dec",
]
