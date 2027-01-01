"""波段/多周期结构形态检测、共振打分与 13 项硬性入场闸门包。"""

from collections.abc import Sequence

from astra_trade.backend.modules.market.engine.setups.base import (
    SETUP_PRIORITY,
    Direction,
    SetupCandidate,
    SetupContext,
    SetupDetector,
    SetupType,
    align_tick,
    compute_net_rr,
    to_dec,
)
from astra_trade.backend.modules.market.engine.setups.breakout_retest import BreakoutRetestDetector
from astra_trade.backend.modules.market.engine.setups.gate import (
    ALL_GATE_CODES,
    DEFAULT_ENABLED_GATES,
    GateCheckItem,
    GateConfig,
    GateContext,
    GateResult,
    evaluate_gate,
    resolve_candidate_conflicts,
)
from astra_trade.backend.modules.market.engine.setups.gate_specs import (
    GATE_ORDER_BY_CODE,
    GATE_RULE_SPECS,
    GATE_SHARED_GLOBAL_KEYS,
    GATE_SPEC_MAP,
    ORDERED_GATE_CODES,
    GateParamSpec,
    GateRuleSpec,
    default_gate_params,
    get_gate_spec,
    validate_gate_params,
)
from astra_trade.backend.modules.market.engine.setups.range_reversion import RangeReversionDetector
from astra_trade.backend.modules.market.engine.setups.scorer import RuleScorer, Scorer, ScoreResult
from astra_trade.backend.modules.market.engine.setups.trend_pullback import TrendPullbackDetector


def build_default_detectors(enabled: Sequence[str] | None = None) -> list[SetupDetector]:
    """按启用名单构造默认形态检测器列表。"""
    catalog: dict[str, SetupDetector] = {
        "trend_pullback": TrendPullbackDetector(),
        "breakout_retest": BreakoutRetestDetector(),
        "range_reversion": RangeReversionDetector(),
    }
    if enabled is None:
        return list(catalog.values())
    wanted = [str(item).strip().lower() for item in enabled]
    return [catalog[name] for name in wanted if name in catalog]


__all__ = [
    "ALL_GATE_CODES",
    "DEFAULT_ENABLED_GATES",
    "GATE_ORDER_BY_CODE",
    "GATE_RULE_SPECS",
    "GATE_SHARED_GLOBAL_KEYS",
    "GATE_SPEC_MAP",
    "ORDERED_GATE_CODES",
    "SETUP_PRIORITY",
    "BreakoutRetestDetector",
    "Direction",
    "GateCheckItem",
    "GateConfig",
    "GateContext",
    "GateParamSpec",
    "GateResult",
    "GateRuleSpec",
    "RangeReversionDetector",
    "RuleScorer",
    "ScoreResult",
    "Scorer",
    "SetupCandidate",
    "SetupContext",
    "SetupDetector",
    "SetupType",
    "TrendPullbackDetector",
    "align_tick",
    "build_default_detectors",
    "compute_net_rr",
    "default_gate_params",
    "evaluate_gate",
    "get_gate_spec",
    "resolve_candidate_conflicts",
    "to_dec",
    "validate_gate_params",
]
