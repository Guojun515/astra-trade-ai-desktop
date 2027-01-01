"""入场闸门与形态展示常量（旧弹窗 ``AdvancedGatesDialog`` 已被独立闸门卡片替代并移除）。"""

from __future__ import annotations

DEFAULT_ENABLED_GATE_CODES: tuple[str, ...] = (
    "G0_SCORE",
    "G1_POSITION",
    "G2_EXTENSION",
    "G3_NET_RR",
    "G4_FEE_RATIO",
    "G5_STOP_WIDTH",
    "G6_HEADROOM",
    "G9_ANTI_REVENGE",
    "G10_PRICE_DRIFT",
    "G11_CORR_EXP",
    "G12_MIN_LOT_RISK",
)

GATE_LABELS: tuple[tuple[str, str], ...] = (
    ("G0_SCORE", "G0 最低共振评分"),
    ("G1_POSITION", "G1 区间位置防追高"),
    ("G2_EXTENSION", "G2 均线乖离与 RSI 防追"),
    ("G3_NET_RR", "G3 扣费净盈亏比"),
    ("G4_FEE_RATIO", "G4 手续费空间覆盖"),
    ("G5_STOP_WIDTH", "G5 止损宽度区间"),
    ("G6_HEADROOM", "G6 前方强阻力空间"),
    ("G7_CROWDING", "G7 资金费率拥挤度"),
    ("G8_NEWS_COOL", "G8 突发高危新闻冷却"),
    ("G9_ANTI_REVENGE", "G9 防报复/连亏熔断"),
    ("G10_PRICE_DRIFT", "G10 下单前价格漂移"),
    ("G11_CORR_EXP", "G11 同向并发敞口"),
    ("G12_MIN_LOT_RISK", "G12 最小张数风险上限"),
)

SETUP_OPTIONS: tuple[tuple[str, str], ...] = (
    ("trend_pullback", "S1 趋势回踩"),
    ("breakout_retest", "S2 突破回踩"),
    ("range_reversion", "S3 震荡回归"),
)

__all__ = [
    "DEFAULT_ENABLED_GATE_CODES",
    "GATE_LABELS",
    "SETUP_OPTIONS",
]
