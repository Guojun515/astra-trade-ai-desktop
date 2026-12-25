"""独立「信号配置」页面（账户级：扫盘参数、启用形态、13 项硬闸门与以损定仓）。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QWidget,
)

from astra_trade.desktop.api.api_client import BackendApiClient
from astra_trade.desktop.components.common.combo import ComboBox
from astra_trade.desktop.components.common.forms import Field, FieldGrid
from astra_trade.desktop.components.common.loading import LoadingButton
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.toast import show_toast
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.views.base import BasePage
from astra_trade.desktop.views.config.agent_config.advanced_gates_dialog import (
    DEFAULT_ENABLED_GATE_CODES,
    GATE_LABELS,
    SETUP_OPTIONS,
)

_PROFILE_TIMEFRAMES: dict[str, tuple[str, str, str]] = {
    "intraday": ("4h", "1h", "15m"),
    "swing": ("1d", "4h", "1h"),
    "position": ("1w", "1d", "4h"),
}

_MODE_BADGE: dict[str, tuple[str, str]] = {
    "live": ("实盘复核 (live)", "success"),
    "shadow": ("影子观察 (shadow)", "info"),
    "off": ("已关闭 (off)", "warning"),
}


class SignalConfigPage(BasePage):
    """账户级机会信号与硬性入场闸门配置页。"""

    account_scoped = True
    requires_account = True

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建信号配置页面。"""
        super().__init__(
            "信号配置",
            "管理当前账户的机会引擎模式、扫盘周期、启用形态、13 项硬闸门与以损定仓比例。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._config: dict[str, Any] = {}
        self._applying = False
        self._dirty = False

        # 页头操作区
        self.mode_badge = StatusBadge("加载中…", "neutral", self, dot=True)
        self.goto_signals_btn = QPushButton("查看信号流水 →", self)
        self.goto_signals_btn.setObjectName("Ghost")
        self.goto_signals_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.goto_signals_btn.clicked.connect(lambda: self.navigation_requested.emit("signals"))

        self.refresh_btn = LoadingButton("刷新", self, color=tokens.muted)
        self.refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_btn.setIcon(make_icon("refresh", tokens.muted, size=15))
        self.refresh_btn.setIconSize(QSize(15, 15))
        self.refresh_btn.clicked.connect(self._refresh_with_loading)
        self.register_refresh_button(self.refresh_btn)

        self.reset_btn = QPushButton("重置", self)
        self.reset_btn.setObjectName("Ghost")
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(self.reset_form)

        self.save_btn = LoadingButton("保存信号配置", self, color=tokens.on_accent)
        self.save_btn.setObjectName("Primary")
        self.save_btn.setFixedWidth(138)
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.clicked.connect(self.save)

        self.add_header_action(self.mode_badge)
        self.add_header_action(self.goto_signals_btn)
        self.add_header_action(self.refresh_btn)
        self.add_header_action(self.reset_btn)
        self.add_header_action(self.save_btn)

        # 卡片 1：扫盘与准入参数
        self.scan_panel = Panel(
            "扫盘与准入参数",
            "按当前账户独立生效；不同账户可分别配置日内/波段周期与风险预算。",
            self,
        )
        grid = FieldGrid(columns=3, parent=self.scan_panel)

        self.mode_combo = ComboBox(self.scan_panel)
        self.mode_combo.setFixedHeight(36)
        self.mode_combo.addItem("影子观察 (shadow)", "shadow")
        self.mode_combo.addItem("实盘复核 (live)", "live")
        self.mode_combo.addItem("关闭 (off)", "off")
        grid.add(Field("机会引擎模式", self.mode_combo, width=0, parent=self.scan_panel))

        self.profile_combo = ComboBox(self.scan_panel)
        self.profile_combo.setFixedHeight(36)
        self.profile_combo.addItem("波段 (1d/4h/1h)", "swing")
        self.profile_combo.addItem("日内 (4h/1h/15m)", "intraday")
        self.profile_combo.addItem("中长线 (1w/1d/4h)", "position")
        grid.add(Field("扫盘周期预设", self.profile_combo, width=0, parent=self.scan_panel))

        self.min_score_spin = QSpinBox(self.scan_panel)
        self.min_score_spin.setRange(0, 100)
        self.min_score_spin.setValue(60)
        self.min_score_spin.setFixedHeight(36)
        grid.add(Field("最低准入评分 (G0)", self.min_score_spin, width=0, parent=self.scan_panel))

        self.min_rr_spin = QDoubleSpinBox(self.scan_panel)
        self.min_rr_spin.setRange(1.0, 10.0)
        self.min_rr_spin.setDecimals(2)
        self.min_rr_spin.setSingleStep(0.1)
        self.min_rr_spin.setValue(1.5)
        self.min_rr_spin.setFixedHeight(36)
        grid.add(Field("最低扣费净 RR (G3)", self.min_rr_spin, width=0, parent=self.scan_panel))

        self.max_same_dir_spin = QSpinBox(self.scan_panel)
        self.max_same_dir_spin.setRange(1, 10)
        self.max_same_dir_spin.setValue(2)
        self.max_same_dir_spin.setFixedHeight(36)
        grid.add(
            Field("同向并发上限 (G11)", self.max_same_dir_spin, width=0, parent=self.scan_panel)
        )

        self.min_headroom_r_spin = QDoubleSpinBox(self.scan_panel)
        self.min_headroom_r_spin.setRange(0.5, 5.0)
        self.min_headroom_r_spin.setDecimals(2)
        self.min_headroom_r_spin.setSingleStep(0.1)
        self.min_headroom_r_spin.setValue(1.5)
        self.min_headroom_r_spin.setSuffix(" R")
        self.min_headroom_r_spin.setFixedHeight(36)
        grid.add(
            Field("前方结构空间 (G6)", self.min_headroom_r_spin, width=0, parent=self.scan_panel)
        )

        self.risk_pct_spin = QDoubleSpinBox(self.scan_panel)
        self.risk_pct_spin.setRange(0.0, 5.0)
        self.risk_pct_spin.setDecimals(2)
        self.risk_pct_spin.setSingleStep(0.25)
        self.risk_pct_spin.setValue(1.0)
        self.risk_pct_spin.setSuffix(" %")
        self.risk_pct_spin.setFixedHeight(36)
        self.risk_pct_spin.setToolTip("按单笔止损距离反推张数；设为 0% 时退回按名义上限开仓")
        grid.add(
            Field(
                "单笔以损定仓比例",
                self.risk_pct_spin,
                hint="净值 %，设为 0% 则使用名义上限",
                width=0,
                parent=self.scan_panel,
            )
        )
        self.scan_panel.add_widget(grid)

        self.status_hint = QLabel("修改后点击右上角「保存信号配置」生效", self.scan_panel)
        self.status_hint.setObjectName("Muted")
        self.scan_panel.add_widget(self.status_hint)
        self.content.addWidget(self.scan_panel)

        # 卡片 2：启用入场形态
        self.setups_panel = Panel(
            "启用的入场形态",
            "历史回测显示 S2 突破回踩在缺乏持仓量（OI）确认时假突破较多，建议默认仅启用 S1 与 S3。",
            self,
        )
        setup_row = QHBoxLayout()
        setup_row.setContentsMargins(0, 4, 0, 4)
        setup_row.setSpacing(24)
        self.setup_boxes: dict[str, QCheckBox] = {}
        for code, title in SETUP_OPTIONS:
            cb = QCheckBox(title, self.setups_panel)
            cb.toggled.connect(self._mark_dirty)
            self.setup_boxes[code] = cb
            setup_row.addWidget(cb)
        setup_row.addStretch(1)
        self.setups_panel.add_layout(setup_row)
        self.content.addWidget(self.setups_panel)

        # 卡片 3：13 项硬性入场闸门
        self.gates_panel = Panel(
            "硬性入场闸门（G0–G12）",
            "勾选即在扫描初筛与下单前复检生效；建议默认开启 G0/G1/G2/G3/G4/G5/G6/G9/G11 防追高与防报复。",
            self,
        )
        gates_toolbar = QHBoxLayout()
        gates_toolbar.setContentsMargins(0, 0, 0, 0)
        gates_toolbar.setSpacing(8)
        recommended_btn = QPushButton("应用推荐组合", self.gates_panel)
        recommended_btn.setObjectName("Ghost")
        recommended_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        recommended_btn.clicked.connect(self._apply_recommended_gates)
        select_all_btn = QPushButton("全选", self.gates_panel)
        select_all_btn.setObjectName("Ghost")
        select_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        select_all_btn.clicked.connect(lambda: self._set_all_gates(True))
        gates_toolbar.addWidget(recommended_btn)
        gates_toolbar.addWidget(select_all_btn)
        gates_toolbar.addStretch(1)
        self.gates_panel.add_layout(gates_toolbar)

        gate_grid = QGridLayout()
        gate_grid.setContentsMargins(0, 4, 0, 4)
        gate_grid.setHorizontalSpacing(24)
        gate_grid.setVerticalSpacing(10)
        self.gate_boxes: dict[str, QCheckBox] = {}
        for idx, (code, label) in enumerate(GATE_LABELS):
            cb = QCheckBox(label, self.gates_panel)
            cb.toggled.connect(self._mark_dirty)
            self.gate_boxes[code] = cb
            gate_grid.addWidget(cb, idx // 3, idx % 3)
        self.gates_panel.add_layout(gate_grid)
        self.content.addWidget(self.gates_panel)
        self.content.addStretch(1)

        # 连接变更监听
        self.mode_combo.currentIndexChanged.connect(self._mark_dirty)
        self.profile_combo.currentIndexChanged.connect(self._mark_dirty)
        self.min_score_spin.valueChanged.connect(self._mark_dirty)
        self.min_rr_spin.valueChanged.connect(self._mark_dirty)
        self.max_same_dir_spin.valueChanged.connect(self._mark_dirty)
        self.min_headroom_r_spin.valueChanged.connect(self._mark_dirty)
        self.risk_pct_spin.valueChanged.connect(self._mark_dirty)

    def _mark_dirty(self, *_args: Any) -> None:
        if self._applying:
            return
        self._dirty = True
        self.status_hint.setText("有未保存的修改：自动刷新不会覆盖表单，点击「保存信号配置」生效")

    def _apply_recommended_gates(self) -> None:
        recommended = set(DEFAULT_ENABLED_GATE_CODES)
        for code, cb in self.gate_boxes.items():
            cb.setChecked(code in recommended)

    def _set_all_gates(self, checked: bool) -> None:
        for cb in self.gate_boxes.values():
            cb.setChecked(checked)

    def on_account_scope_changed(self) -> None:
        """切换顶部交易账户时清空未保存脏标记并重新拉取该账户配置。"""
        self._dirty = False
        self._config = {}
        self.refresh(force=True)

    def fetch_data(self, client: BackendApiClient) -> dict[str, Any]:
        """按当前账户作用域读取 ``setup_config``。"""
        ex_id = int(self.context.exchange_id) or None
        acc_id = int(self.context.account_id) or None
        return client.setup_config(exchange_id=ex_id, account_id=acc_id)

    def apply_data(self, data: Any) -> None:
        """回填信号配置表单；有未保存修改时保留用户当前编辑。"""
        if not isinstance(data, dict):
            return
        self._config = dict(data)
        mode = str(data.get("mode") or "shadow")
        badge_text, badge_tone = _MODE_BADGE.get(mode, (mode, "neutral"))
        self.mode_badge.set_status(badge_text, badge_tone)
        if not self._dirty:
            self._apply_form(data)

    def _apply_form(self, cfg: dict[str, Any]) -> None:
        self._applying = True
        mode = str(cfg.get("mode") or "shadow")
        m_idx = self.mode_combo.findData(mode)
        if m_idx >= 0:
            self.mode_combo.setCurrentIndex(m_idx)

        prof = str(cfg.get("scan_profile") or "swing")
        p_idx = self.profile_combo.findData(prof)
        if p_idx >= 0:
            self.profile_combo.setCurrentIndex(p_idx)

        if cfg.get("min_score") is not None:
            self.min_score_spin.setValue(int(cfg["min_score"]))
        if cfg.get("min_rr") is not None:
            self.min_rr_spin.setValue(float(cfg["min_rr"]))
        if cfg.get("max_same_direction") is not None:
            self.max_same_dir_spin.setValue(int(cfg["max_same_direction"]))

        raw_ov = cfg.get("gate_overrides")
        ov = raw_ov if isinstance(raw_ov, dict) else {}
        headroom = ov.get("min_headroom_r")
        self.min_headroom_r_spin.setValue(float(headroom) if headroom not in (None, "") else 1.50)

        raw_rp = ov.get("risk_per_trade_pct", 0.01)
        try:
            self.risk_pct_spin.setValue(float(raw_rp) * 100.0)
        except (TypeError, ValueError):
            self.risk_pct_spin.setValue(1.0)

        raw_enabled = ov.get("enabled_gates")
        enabled_set = (
            {str(code) for code in raw_enabled}
            if isinstance(raw_enabled, (list, tuple, set))
            else set(DEFAULT_ENABLED_GATE_CODES)
        )
        for code, cb in self.gate_boxes.items():
            cb.setChecked(code in enabled_set)

        raw_setups = cfg.get("enabled_setups")
        setup_set = (
            {str(s) for s in raw_setups}
            if isinstance(raw_setups, (list, tuple, set))
            else {"trend_pullback", "range_reversion"}
        )
        for code, cb in self.setup_boxes.items():
            cb.setChecked(code in setup_set)

        self.status_hint.setText("修改后点击右上角「保存信号配置」生效")
        self._dirty = False
        self._applying = False

    def reset_form(self) -> None:
        """放弃未保存编辑并恢复上次加载的配置。"""
        if self._config:
            self._apply_form(self._config)
            show_toast(self, "已恢复上次保存的配置", self.context.theme.tokens)

    def save(self) -> None:
        """保存当前账户的机会信号与闸门配置。"""
        prof = str(self.profile_combo.currentData() or "swing")
        trend_tf, struct_tf, trig_tf = _PROFILE_TIMEFRAMES.get(prof, ("1d", "4h", "1h"))
        existing_ov = self._config.get("gate_overrides")
        merged_ov = dict(existing_ov) if isinstance(existing_ov, dict) else {}
        merged_ov["min_headroom_r"] = round(float(self.min_headroom_r_spin.value()), 2)
        merged_ov["risk_per_trade_pct"] = round(float(self.risk_pct_spin.value()) / 100.0, 4)
        merged_ov["enabled_gates"] = [code for code, cb in self.gate_boxes.items() if cb.isChecked()]

        enabled_setups = [code for code, cb in self.setup_boxes.items() if cb.isChecked()]
        payload: dict[str, Any] = {
            "mode": str(self.mode_combo.currentData() or "shadow"),
            "scan_profile": prof,
            "trend_timeframe": trend_tf,
            "structure_timeframe": struct_tf,
            "trigger_timeframe": trig_tf,
            "min_score": int(self.min_score_spin.value()),
            "min_rr": f"{self.min_rr_spin.value():.2f}",
            "max_same_direction": int(self.max_same_dir_spin.value()),
            "enabled_setups": enabled_setups,
            "gate_overrides": merged_ov,
        }
        self.save_btn.set_loading(True)
        ex_id = int(self.context.exchange_id) or None
        acc_id = int(self.context.account_id) or None

        def done(result: Any) -> None:
            self.save_btn.set_loading(False)
            if isinstance(result, dict):
                self._config = dict(result)
                self._dirty = False
                self._apply_form(self._config)
                mode = str(self._config.get("mode") or "shadow")
                badge_text, badge_tone = _MODE_BADGE.get(mode, (mode, "neutral"))
                self.mode_badge.set_status(badge_text, badge_tone)
            show_toast(self, "信号配置已保存", self.context.theme.tokens, level="success")

        def failed(message: str) -> None:
            self.save_btn.set_loading(False)
            show_toast(self, f"保存失败: {message}", self.context.theme.tokens, level="error")

        self.context.fetch_async(
            lambda client: client.update_setup_config(
                payload, exchange_id=ex_id, account_id=acc_id
            ),
            done,
            failed,
        )


__all__ = ["SignalConfigPage"]
