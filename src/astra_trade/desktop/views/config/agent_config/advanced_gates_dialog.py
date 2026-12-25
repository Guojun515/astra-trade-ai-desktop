"""高级入场闸门、形态与以损定仓配置弹窗（从 agent_config.py 拆分）。"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

DEFAULT_ENABLED_GATE_CODES: tuple[str, ...] = (
    "G0_SCORE",
    "G1_POSITION",
    "G2_EXTENSION",
    "G3_NET_RR",
    "G4_FEE_RATIO",
    "G5_STOP_WIDTH",
    "G6_HEADROOM",
    "G9_ANTI_REVENGE",
    "G11_CORR_EXP",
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


class AdvancedGatesDialog(QDialog):
    """可视化勾选 13 项入场硬闸门、启用形态与单笔以损定仓风险比例。"""

    def __init__(self, setup_config: dict[str, Any], parent: QWidget | None = None) -> None:
        """初始化高级闸门与定仓弹窗。"""
        super().__init__(parent)
        self.setWindowTitle("高级闸门、形态与以损定仓")
        self.resize(520, 420)

        existing_ov = setup_config.get("gate_overrides")
        self._overrides: dict[str, Any] = dict(existing_ov) if isinstance(existing_ov, dict) else {}
        raw_enabled = self._overrides.get("enabled_gates")
        enabled_set = (
            {str(x) for x in raw_enabled}
            if isinstance(raw_enabled, (list, tuple, set))
            else set(DEFAULT_ENABLED_GATE_CODES)
        )
        enabled_setups = set(
            setup_config.get("enabled_setups") or ["trend_pullback", "range_reversion"]
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        lbl_g = QLabel("启用的入场硬闸门（勾选生效，保存扫盘配置后落库）", self)
        lbl_g.setObjectName("SectionTitle")
        root.addWidget(lbl_g)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        self._gate_boxes: dict[str, QCheckBox] = {}
        for idx, (code, label) in enumerate(GATE_LABELS):
            cb = QCheckBox(label, self)
            cb.setChecked(code in enabled_set)
            self._gate_boxes[code] = cb
            grid.addWidget(cb, idx // 2, idx % 2)
        root.addLayout(grid)

        lbl_s = QLabel("启用的入场形态", self)
        lbl_s.setObjectName("SectionTitle")
        root.addWidget(lbl_s)
        s_row = QHBoxLayout()
        self._setup_boxes: dict[str, QCheckBox] = {}
        for code, title in SETUP_OPTIONS:
            cb = QCheckBox(title, self)
            cb.setChecked(code in enabled_setups)
            self._setup_boxes[code] = cb
            s_row.addWidget(cb)
        s_row.addStretch(1)
        root.addLayout(s_row)

        r_row = QHBoxLayout()
        r_row.addWidget(QLabel("单笔以损定仓风险比例（净值 %，0 为名义上限）", self))
        self._risk_pct_spin = QDoubleSpinBox(self)
        self._risk_pct_spin.setRange(0.0, 5.0)
        self._risk_pct_spin.setSingleStep(0.25)
        self._risk_pct_spin.setDecimals(2)
        self._risk_pct_spin.setSuffix(" %")
        raw_rp = self._overrides.get("risk_per_trade_pct", 0.01)
        try:
            self._risk_pct_spin.setValue(float(raw_rp) * 100.0)
        except (TypeError, ValueError):
            self._risk_pct_spin.setValue(1.0)
        r_row.addWidget(self._risk_pct_spin)
        root.addLayout(r_row)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

    def result_payload(self) -> tuple[dict[str, Any], list[str]]:
        """返回更新后的 ``(gate_overrides, enabled_setups)``。"""
        ov = dict(self._overrides)
        ov["enabled_gates"] = [code for code, cb in self._gate_boxes.items() if cb.isChecked()]
        ov["risk_per_trade_pct"] = round(self._risk_pct_spin.value() / 100.0, 4)
        setups = [code for code, cb in self._setup_boxes.items() if cb.isChecked()]
        return ov, setups


__all__ = [
    "DEFAULT_ENABLED_GATE_CODES",
    "GATE_LABELS",
    "SETUP_OPTIONS",
    "AdvancedGatesDialog",
]
