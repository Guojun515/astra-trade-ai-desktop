"""独立「信号配置」页面（账户级：扫盘参数、启用形态、13 项硬闸门与以损定仓）。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from astra_trade.common.utils.symbols import DEFAULT_EXCHANGE_SYMBOLS
from astra_trade.desktop.api.api_client import BackendApiClient
from astra_trade.desktop.components.common.combo import ComboBox
from astra_trade.desktop.components.common.forms import Field, FieldGrid
from astra_trade.desktop.components.common.loading import LoadingButton
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.tag_input import TagInput
from astra_trade.desktop.components.common.toast import show_toast
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.views.base import BasePage
from astra_trade.desktop.views.config.agent_config.advanced_gates_dialog import (
    DEFAULT_ENABLED_GATE_CODES,
    GATE_LABELS,
    SETUP_OPTIONS,
)
from astra_trade.desktop.views.config.signal_config.gate_row_card import GateRowCard

_PROFILE_TIMEFRAMES: dict[str, tuple[str, str, str]] = {
    "intraday": ("4h", "1h", "15m"),
    "swing": ("1d", "4h", "1h"),
    "position": ("1w", "1d", "4h"),
}

_PROFILE_DEFAULT_VALID_BARS: dict[str, int] = {
    "intraday": 4,
    "swing": 3,
    "position": 3,
}

_TIMEFRAME_OPTIONS: tuple[tuple[str, str], ...] = (
    ("15m", "15 分钟 (15m)"),
    ("30m", "30 分钟 (30m)"),
    ("1h", "1 小时 (1h)"),
    ("4h", "4 小时 (4h)"),
    ("1d", "1 天 (1d)"),
    ("1w", "1 周 (1w)"),
)

_TIMEFRAME_MINUTES: dict[str, int] = {
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "4h": 240,
    "1d": 1440,
    "1w": 10080,
}

_MODE_BADGE: dict[str, tuple[str, str]] = {
    "live": ("确定性直通 (live)", "success"),
    "off": ("已关闭 (off)", "warning"),
}

_CYCLE_PROFILE_ID: dict[str, str] = {
    "intraday": "builtin_intraday",
    "swing": "builtin_swing",
    "position": "builtin_position",
}

_CYCLE_LABEL: dict[str, str] = {
    "intraday": "日内",
    "swing": "波段",
    "position": "中长线",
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
        self._available_symbols: list[str] = []
        self._symbol_combo_items: list[str] | None = None
        self._profiles_by_cycle: dict[str, dict[str, Any]] = {}
        self._saved_profile: str = ""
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
            "按账户独立生效；须满足 触发周期 < 结构周期 ≤ 大势周期，保存后自动记忆到对应周期方案。",
            self,
        )
        grid = FieldGrid(columns=3, parent=self.scan_panel)

        self.mode_combo = ComboBox(self.scan_panel)
        self.mode_combo.setFixedHeight(36)
        self.mode_combo.addItem("已关闭 (off)", "off")
        self.mode_combo.addItem("确定性直通 (live)", "live")
        grid.add(Field("机会引擎模式", self.mode_combo, width=0, parent=self.scan_panel))

        self.profile_combo = ComboBox(self.scan_panel)
        self.profile_combo.setFixedHeight(36)
        self.profile_combo.addItem("日内 (intraday)", "intraday")
        self.profile_combo.addItem("波段 (swing)", "swing")
        self.profile_combo.addItem("中长线 (position)", "position")
        grid.add(
            Field(
                "扫盘周期预设",
                self.profile_combo,
                hint="切换自动载入方案并联动风控风格参数",
                width=0,
                parent=self.scan_panel,
            )
        )

        self.valid_bars_spin = QSpinBox(self.scan_panel)
        self.valid_bars_spin.setRange(1, 48)
        self.valid_bars_spin.setValue(3)
        self.valid_bars_spin.setSuffix(" 根")
        self.valid_bars_spin.setFixedHeight(36)
        self.valid_bars_field = Field(
            "信号有效根数",
            self.valid_bars_spin,
            hint="按触发周期计算",
            width=0,
            parent=self.scan_panel,
        )
        grid.add(self.valid_bars_field)

        self.trend_tf_combo = self._make_tf_combo()
        grid.add(
            Field(
                "大势周期 (Trend)",
                self.trend_tf_combo,
                hint="判断多空大方向，过滤逆势信号",
                width=0,
                parent=self.scan_panel,
            )
        )

        self.struct_tf_combo = self._make_tf_combo()
        grid.add(
            Field(
                "结构周期 (Structure)",
                self.struct_tf_combo,
                hint="识别支撑阻力、形态与止损 ATR",
                width=0,
                parent=self.scan_panel,
            )
        )

        self.trig_tf_combo = self._make_tf_combo()
        grid.add(
            Field(
                "触发周期 (Trigger)",
                self.trig_tf_combo,
                hint="收盘触发扫盘与精确入场确认",
                width=0,
                parent=self.scan_panel,
            )
        )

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

        self.fee_rate_spin = QDoubleSpinBox(self.scan_panel)
        self.fee_rate_spin.setRange(0.0, 0.5)
        self.fee_rate_spin.setDecimals(3)
        self.fee_rate_spin.setSingleStep(0.005)
        self.fee_rate_spin.setValue(0.04)
        self.fee_rate_spin.setSuffix(" %")
        self.fee_rate_spin.setFixedHeight(36)
        self.fee_rate_spin.setToolTip(
            "单边综合成本估算（往返按 2× 计算）；HTX VIP0 为 Maker 0.02% / Taker 0.05%，建议设 0.040%"
        )
        grid.add(
            Field(
                "单边综合费率",
                self.fee_rate_spin,
                hint="用于净 RR (G3) 与手续费磨损 (G4)",
                width=0,
                parent=self.scan_panel,
            )
        )
        self.scan_panel.add_widget(grid)

        hint_row = QHBoxLayout()
        hint_row.setContentsMargins(0, 0, 0, 0)
        self.status_hint = QLabel("修改后点击右上角「保存信号配置」生效", self.scan_panel)
        self.status_hint.setObjectName("Muted")
        hint_row.addWidget(self.status_hint, 1)
        self.restore_preset_btn = QPushButton("恢复当前周期默认", self.scan_panel)
        self.restore_preset_btn.setObjectName("Ghost")
        self.restore_preset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.restore_preset_btn.clicked.connect(self._restore_cycle_defaults)
        hint_row.addWidget(self.restore_preset_btn)
        self.scan_panel.add_layout(hint_row)
        self.content.addWidget(self.scan_panel)

        # 卡片 1.5：监控交易对（账户级：按当前账户独立配置）
        self.symbols_panel = Panel(
            "监控交易对",
            "按当前账户独立生效：用于 K 线收盘扫盘、手动研判；舆情打标/异动冷却取所有账户并集。修改后点击右上角「保存信号配置」生效。",
            self,
        )
        symbol_editor = QWidget(self.symbols_panel)
        symbol_layout = QVBoxLayout(symbol_editor)
        symbol_layout.setContentsMargins(0, 0, 0, 0)
        symbol_layout.setSpacing(6)
        self.symbols_input = TagInput(
            symbol_editor,
            empty_text="尚未选择监控交易对，请从下方添加",
            max_height=68,
        )
        self.symbols_input.setToolTip("当前账户监控币池；点击胶囊可移除，保存信号配置后生效")
        self.symbols_input.changed.connect(self._mark_dirty)
        symbol_layout.addWidget(self.symbols_input)

        symbol_row = QHBoxLayout()
        symbol_row.setContentsMargins(0, 0, 0, 0)
        symbol_row.setSpacing(8)
        self.symbol_combo = ComboBox(symbol_editor)
        self.symbol_combo.setMinimumWidth(200)
        self.symbol_combo.setFixedHeight(36)
        self.add_symbol_btn = QPushButton("添加", symbol_editor)
        self.add_symbol_btn.setFixedHeight(36)
        self.add_symbol_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_symbol_btn.clicked.connect(self._add_symbol)
        self.add_all_symbols_btn = QPushButton("全部添加", symbol_editor)
        self.add_all_symbols_btn.setObjectName("Ghost")
        self.add_all_symbols_btn.setFixedHeight(36)
        self.add_all_symbols_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_all_symbols_btn.clicked.connect(self._add_all_symbols)
        symbol_row.addWidget(self.symbol_combo, 1)
        symbol_row.addWidget(self.add_symbol_btn)
        symbol_row.addWidget(self.add_all_symbols_btn)
        symbol_layout.addLayout(symbol_row)
        self.symbols_panel.add_widget(symbol_editor)
        self.content.addWidget(self.symbols_panel)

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

        # 卡片 3：13 项硬性入场闸门（策略管理风格复合行卡片列表，按 #1..#13 排序）
        self.gates_panel = Panel(
            "硬性入场闸门（G0–G12）",
            "按重要程度 #1..#13 排序（P0 资金红线 → P1 成本期望 → P2 入场质量 → P3 环境与打分）；支持行内编辑私有参数与单条恢复默认，公共全局参数只读。",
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
        self.gate_params_btn = QPushButton("弹窗总览 (#1~#13)", self.gates_panel)
        self.gate_params_btn.setObjectName("Ghost")
        self.gate_params_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.gate_params_btn.clicked.connect(self._open_gate_rules_dialog)
        gates_toolbar.addWidget(recommended_btn)
        gates_toolbar.addWidget(select_all_btn)
        gates_toolbar.addWidget(self.gate_params_btn)
        gates_toolbar.addStretch(1)
        self.gates_panel.add_layout(gates_toolbar)

        self.gate_boxes: dict[str, QCheckBox] = {}
        self._gate_cards: dict[str, GateRowCard] = {}
        self._gates_data: list[dict[str, Any]] = []
        self.gate_list_container = QWidget(self.gates_panel)
        self._gate_list_layout = QVBoxLayout(self.gate_list_container)
        self._gate_list_layout.setContentsMargins(0, 4, 0, 4)
        self._gate_list_layout.setSpacing(8)
        # 初始使用本地元数据构建占位行，拉取服务端 /api/agent/gates 后原位刷新为完整参数卡片
        self._rebuild_gate_cards(
            [
                {
                    "gate_code": code,
                    "priority_order": idx + 1,
                    "tier": "P3",
                    "name": label.split(" ", 1)[1] if " " in label else label,
                    "description": "",
                    "enabled": code in DEFAULT_ENABLED_GATE_CODES,
                    "params": [],
                    "shared_globals": [],
                }
                for idx, (code, label) in enumerate(GATE_LABELS)
            ]
        )
        self.gates_panel.add_widget(self.gate_list_container)
        self.content.addWidget(self.gates_panel)
        self.content.addStretch(1)

        # 连接变更监听
        self.mode_combo.currentIndexChanged.connect(self._mark_dirty)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_changed)
        self.trend_tf_combo.currentIndexChanged.connect(self._mark_dirty)
        self.struct_tf_combo.currentIndexChanged.connect(self._mark_dirty)
        self.trig_tf_combo.currentIndexChanged.connect(self._on_trigger_or_bars_changed)
        self.valid_bars_spin.valueChanged.connect(self._on_trigger_or_bars_changed)
        self.min_score_spin.valueChanged.connect(self._mark_dirty)
        self.min_rr_spin.valueChanged.connect(self._mark_dirty)
        self.max_same_dir_spin.valueChanged.connect(self._mark_dirty)
        self.min_headroom_r_spin.valueChanged.connect(self._mark_dirty)
        self.risk_pct_spin.valueChanged.connect(self._mark_dirty)
        self.fee_rate_spin.valueChanged.connect(self._mark_dirty)

    def _make_tf_combo(self) -> ComboBox:
        cb = ComboBox(self.scan_panel)
        cb.setFixedHeight(36)
        for code, label in _TIMEFRAME_OPTIONS:
            cb.addItem(label, code)
        return cb

    def _update_valid_hint(self) -> None:
        trig = str(self.trig_tf_combo.currentData() or "1h")
        bars = int(self.valid_bars_spin.value())
        total_min = _TIMEFRAME_MINUTES.get(trig, 60) * bars
        if total_min >= 1440 and total_min % 1440 == 0:
            dur = f"{total_min // 1440} 天"
        elif total_min >= 60 and total_min % 60 == 0:
            dur = f"{total_min // 60} 小时"
        elif total_min >= 60:
            dur = f"{total_min / 60:.1f} 小时"
        else:
            dur = f"{total_min} 分钟"
        self.valid_bars_field.hint.setText(f"按触发周期计，约 {dur} 有效")

    def _on_trigger_or_bars_changed(self, *_args: Any) -> None:
        self._update_valid_hint()
        self._mark_dirty()

    def _restore_cycle_defaults(self) -> None:
        """恢复当前选中周期的出厂默认参数（填回表单并重置内置预设）。"""
        prof_key = str(self.profile_combo.currentData() or "swing")
        prof_id = _CYCLE_PROFILE_ID.get(prof_key)
        trend_tf, struct_tf, trig_tf = _PROFILE_TIMEFRAMES.get(prof_key, ("1d", "4h", "1h"))
        valid_bars = _PROFILE_DEFAULT_VALID_BARS.get(prof_key, 3)

        def _apply_local(setup_params: dict[str, Any]) -> None:
            merged = {
                **self._config,
                **setup_params,
                "mode": str(self.mode_combo.currentData() or self._config.get("mode") or "off"),
                "scan_profile": prof_key,
            }
            self._apply_form(merged)
            self._dirty = True
            self.status_hint.setText(
                f"已恢复「{_CYCLE_LABEL.get(prof_key, prof_key)}」出厂默认参数，点击「保存信号配置」生效"
            )

        if prof_id:
            res = self.context.call("reset_trading_profile", prof_id)
            if isinstance(res, dict) and isinstance(res.get("setup_params"), dict):
                self._profiles_by_cycle[prof_key] = res
                _apply_local(res["setup_params"])
                show_toast(
                    self,
                    f"已恢复「{_CYCLE_LABEL.get(prof_key, prof_key)}」默认方案",
                    self.context.theme.tokens,
                    level="success",
                )
                return
        _apply_local(
            {
                "trend_timeframe": trend_tf,
                "structure_timeframe": struct_tf,
                "trigger_timeframe": trig_tf,
                "signal_valid_bars": valid_bars,
            }
        )

    def _on_profile_changed(self, *_args: Any) -> None:
        """切换扫盘周期预设时自动载入该周期已保存的方案参数（含三层周期与有效根数）。"""
        if self._applying:
            return
        prof_key = str(self.profile_combo.currentData() or "swing")
        profile = self._profiles_by_cycle.get(prof_key)
        if profile is not None and isinstance(profile.get("setup_params"), dict):
            merged = {
                **self._config,
                **profile["setup_params"],
                "mode": str(self.mode_combo.currentData() or self._config.get("mode") or "off"),
                "scan_profile": prof_key,
            }
            self._apply_form(merged)
            self._dirty = True
            label = str(profile.get("name") or _CYCLE_LABEL.get(prof_key, prof_key))
            self.status_hint.setText(
                f"已载入「{label}」配置（修改后以保存为准），点击「保存信号配置」生效并同步风控风格参数"
            )
            return
        trend_tf, struct_tf, trig_tf = _PROFILE_TIMEFRAMES.get(prof_key, ("1d", "4h", "1h"))
        self._applying = True
        for combo, tf in (
            (self.trend_tf_combo, trend_tf),
            (self.struct_tf_combo, struct_tf),
            (self.trig_tf_combo, trig_tf),
        ):
            idx = combo.findData(tf)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        self.valid_bars_spin.setValue(_PROFILE_DEFAULT_VALID_BARS.get(prof_key, 3))
        self._update_valid_hint()
        self._applying = False
        self._mark_dirty()

    def _mark_dirty(self, *_args: Any) -> None:
        if self._applying:
            return
        self._dirty = True
        self.status_hint.setText("有未保存的修改：自动刷新不会覆盖表单，点击「保存信号配置」生效")

    @staticmethod
    def _normalized_symbols(symbols: list[Any]) -> list[str]:
        """去重并规范化交易对编码顺序。"""
        result: list[str] = []
        seen: set[str] = set()
        for item in symbols:
            text = str(item).strip().upper()
            if text and text not in seen:
                seen.add(text)
                result.append(text)
        return result

    def _extract_available_symbols(self, exchanges: list[dict[str, Any]]) -> list[str]:
        """从当前关联或默认交易所提取可选交易对，缺失时回退上下文或默认列表。"""
        selected = next(
            (
                item
                for item in exchanges
                if int(item.get("exchange_id") or 0) == self.context.exchange_id
            ),
            None,
        )
        if selected is None:
            selected = next((item for item in exchanges if item.get("is_default")), None)
        if selected is None and exchanges:
            selected = exchanges[0]
        raw = selected.get("symbols") if isinstance(selected, dict) else None
        candidates = self._normalized_symbols(raw if isinstance(raw, list) else [])
        if candidates:
            return candidates
        ctx_symbols = self._normalized_symbols(list(self.context.symbols))
        return ctx_symbols or list(DEFAULT_EXCHANGE_SYMBOLS)

    def _sync_symbol_combo(self) -> None:
        """同步交易对下拉可选项；列表未变时不重建，避免打断选择。"""
        if self._symbol_combo_items == self._available_symbols:
            return
        self._symbol_combo_items = list(self._available_symbols)
        self.symbol_combo.clear()
        self.symbol_combo.addItems(self._symbol_combo_items)
        has_items = bool(self._symbol_combo_items)
        self.symbol_combo.setEnabled(has_items)
        self.add_symbol_btn.setEnabled(has_items)
        self.add_all_symbols_btn.setEnabled(has_items)

    def _apply_symbols(self, raw_symbols: Any) -> None:
        """将账户级监控交易对写入胶囊控件。"""
        prev = self._applying
        self._applying = True
        try:
            values = self._normalized_symbols(raw_symbols if isinstance(raw_symbols, list) else [])
            available = set(self._available_symbols)
            invalid = {s for s in values if available and s not in available}
            self.symbols_input.set_values(values, invalid=invalid)
        finally:
            self._applying = prev

    def _add_symbol(self) -> None:
        """将下拉选中的交易对加入全局监控列表。"""
        symbol = self.symbol_combo.currentText().strip().upper()
        if not symbol:
            self.status_hint.setText("请选择要添加的交易对")
            return
        if self._available_symbols and symbol not in self._available_symbols:
            self.status_hint.setText("只能添加交易所已配置的交易对")
            return
        if not self.symbols_input.add_value(symbol):
            self.status_hint.setText(f"{symbol} 已在监控列表中")
            return
        self.status_hint.setText(f"已添加 {symbol}，点击右上角「保存信号配置」生效")

    def _add_all_symbols(self) -> None:
        """一键补齐当前交易所配置的全部交易对。"""
        added = 0
        for symbol in self._available_symbols:
            if self.symbols_input.add_value(symbol):
                added += 1
        if added > 0:
            self.status_hint.setText(f"已补齐 {added} 个交易对，点击右上角「保存信号配置」生效")
        else:
            self.status_hint.setText("全部可用交易对均已在监控列表中")

    def _rebuild_gate_cards(self, items: list[dict[str, Any]]) -> None:
        """按 ``priority_order`` 重绘策略管理风格的闸门复合行卡片列表。"""
        while self._gate_list_layout.count():
            child = self._gate_list_layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.deleteLater()
        self._gate_cards.clear()
        self.gate_boxes.clear()
        ordered = sorted(
            items,
            key=lambda x: (int(x.get("priority_order") or 999), str(x.get("gate_code") or "")),
        )
        self._gates_data = list(ordered)
        tokens = self.context.theme.tokens
        for item in ordered:
            card = GateRowCard(item, tokens, self.gate_list_container)
            card.toggled.connect(lambda _c, _e: self._mark_dirty())
            card.save_requested.connect(self._save_single_gate)
            card.reset_requested.connect(self._reset_single_gate)
            self._gate_list_layout.addWidget(card)
            self._gate_cards[card.gate_code] = card
            self.gate_boxes[card.gate_code] = card.checkbox

    def _save_single_gate(self, gate_code: str, payload: dict[str, Any]) -> None:
        """保存单条闸门的启停与私有参数至独立 ``gate_config`` 表。"""
        if self.context.client is None:
            return
        ex_id = int(self.context.exchange_id) or None
        acc_id = int(self.context.account_id) or None
        try:
            updated = self.context.client.update_gate(
                gate_code, payload, exchange_id=ex_id, account_id=acc_id
            )
        except Exception as exc:
            show_toast(self, f"保存闸门失败: {exc}", self.context.theme.tokens, level="error")
            return
        card = self._gate_cards.get(gate_code)
        if card is not None and isinstance(updated, dict):
            card.apply_item(updated)
        show_toast(self, f"已保存闸门 {gate_code}", self.context.theme.tokens, level="success")

    def _reset_single_gate(self, gate_code: str) -> None:
        """将单条闸门恢复出厂默认并刷新卡片。"""
        if self.context.client is None:
            return
        ex_id = int(self.context.exchange_id) or None
        acc_id = int(self.context.account_id) or None
        try:
            updated = self.context.client.reset_gate(
                gate_code, exchange_id=ex_id, account_id=acc_id
            )
        except Exception as exc:
            show_toast(self, f"恢复默认失败: {exc}", self.context.theme.tokens, level="error")
            return
        card = self._gate_cards.get(gate_code)
        if card is not None and isinstance(updated, dict):
            card.apply_item(updated)
        show_toast(
            self, f"已恢复闸门 {gate_code} 默认值", self.context.theme.tokens, level="success"
        )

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
        """按当前账户作用域读取 ``setup_config``、交易方案列表、13 项独立闸门与可用币种。"""
        ex_id = int(self.context.exchange_id) or None
        acc_id = int(self.context.account_id) or None
        cfg = client.setup_config(exchange_id=ex_id, account_id=acc_id)
        try:
            profiles = client.trading_profiles(account_id=acc_id)
        except Exception:
            profiles = {"items": [], "matched_profile_id": None}
        try:
            gates_resp = client.gates(exchange_id=ex_id, account_id=acc_id)
            gates_items = (
                list(gates_resp.get("items") or []) if isinstance(gates_resp, dict) else []
            )
        except Exception:
            gates_items = []
        try:
            exchanges = client.exchanges() if hasattr(client, "exchanges") else []
        except Exception:
            exchanges = []
        return {
            "config": cfg,
            "profiles": profiles,
            "gates": gates_items,
            "exchanges": exchanges,
        }

    def apply_data(self, data: Any) -> None:
        """回填信号配置表单（含账户级监控交易对）、交易方案条与策略风格闸门卡片列表。"""
        if not isinstance(data, dict):
            return
        gates_items: list[dict[str, Any]] = []
        if "config" in data and isinstance(data["config"], dict):
            cfg = data["config"]
            profiles = data.get("profiles")
            if isinstance(profiles, dict):
                self._profiles_by_cycle = {}
                for item in profiles.get("items") or []:
                    if not isinstance(item, dict):
                        continue
                    sp = item.get("setup_params")
                    cycle = str(sp.get("scan_profile") or "") if isinstance(sp, dict) else ""
                    if cycle and item.get("is_builtin"):
                        self._profiles_by_cycle[cycle] = item
            raw_gates = data.get("gates")
            if isinstance(raw_gates, list):
                gates_items = [g for g in raw_gates if isinstance(g, dict)]
            exchanges = [item for item in (data.get("exchanges") or []) if isinstance(item, dict)]
            if exchanges or not self._available_symbols:
                self._available_symbols = self._extract_available_symbols(exchanges)
                self._sync_symbol_combo()
        else:
            cfg = data
        self._config = dict(cfg)
        self._saved_profile = str(cfg.get("scan_profile") or "")
        mode = str(cfg.get("mode") or "off")
        badge_text, badge_tone = _MODE_BADGE.get(mode, (mode, "neutral"))
        self.mode_badge.set_status(badge_text, badge_tone)
        if not self._dirty:
            if gates_items:
                self._applying = True
                try:
                    self._rebuild_gate_cards(gates_items)
                finally:
                    self._applying = False
            self._apply_form(cfg)

    def _collect_setup_style_params(self) -> dict[str, Any]:
        """收集当前信号配置表单的风格参数（闸门统一按 ``gate_code`` 字典组织）。"""
        prof = str(self.profile_combo.currentData() or "swing")
        def_trend, def_struct, def_trig = _PROFILE_TIMEFRAMES.get(prof, ("1d", "4h", "1h"))
        trend_tf = str(self.trend_tf_combo.currentData() or def_trend)
        struct_tf = str(self.struct_tf_combo.currentData() or def_struct)
        trig_tf = str(self.trig_tf_combo.currentData() or def_trig)
        gates: dict[str, dict[str, Any]] = {
            code: {"enabled": cb.isChecked()} for code, cb in self.gate_boxes.items()
        }
        gates.setdefault("G0_SCORE", {})["params"] = {"min_score": int(self.min_score_spin.value())}
        gates.setdefault("G3_NET_RR", {})["params"] = {"min_rr": f"{self.min_rr_spin.value():.2f}"}
        gates.setdefault("G6_HEADROOM", {})["params"] = {
            "min_headroom_r": round(float(self.min_headroom_r_spin.value()), 2)
        }
        gates.setdefault("G11_CORR_EXP", {})["params"] = {
            "max_same_direction": int(self.max_same_dir_spin.value())
        }
        gates.setdefault("G12_MIN_LOT_RISK", {})["params"] = {
            "risk_per_trade_pct": f"{round(float(self.risk_pct_spin.value()) / 100.0, 4)}"
        }
        return {
            "scan_profile": prof,
            "trend_timeframe": trend_tf,
            "structure_timeframe": struct_tf,
            "trigger_timeframe": trig_tf,
            "signal_valid_bars": int(self.valid_bars_spin.value()),
            "enabled_setups": [code for code, cb in self.setup_boxes.items() if cb.isChecked()],
            "gates": gates,
        }

    def _apply_form(self, cfg: dict[str, Any]) -> None:
        self._applying = True
        mode = str(cfg.get("mode") or "off")
        m_idx = self.mode_combo.findData(mode)
        if m_idx >= 0:
            self.mode_combo.setCurrentIndex(m_idx)

        prof = str(cfg.get("scan_profile") or "swing")
        p_idx = self.profile_combo.findData(prof)
        if p_idx >= 0:
            self.profile_combo.setCurrentIndex(p_idx)

        def_trend, def_struct, def_trig = _PROFILE_TIMEFRAMES.get(prof, ("1d", "4h", "1h"))
        for combo, raw_tf, fallback_tf in (
            (self.trend_tf_combo, cfg.get("trend_timeframe"), def_trend),
            (self.struct_tf_combo, cfg.get("structure_timeframe"), def_struct),
            (self.trig_tf_combo, cfg.get("trigger_timeframe"), def_trig),
        ):
            idx = combo.findData(str(raw_tf or fallback_tf))
            if idx >= 0:
                combo.setCurrentIndex(idx)

        raw_bars = cfg.get("signal_valid_bars")
        self.valid_bars_spin.setValue(
            int(raw_bars)
            if raw_bars not in (None, "", 0)
            else _PROFILE_DEFAULT_VALID_BARS.get(prof, 3)
        )
        self._update_valid_hint()

        if cfg.get("min_score") is not None:
            self.min_score_spin.setValue(int(cfg["min_score"]))
        if cfg.get("min_rr") is not None:
            self.min_rr_spin.setValue(float(cfg["min_rr"]))
        if cfg.get("max_same_direction") is not None:
            self.max_same_dir_spin.setValue(int(cfg["max_same_direction"]))
        if cfg.get("fee_rate") is not None:
            try:
                self.fee_rate_spin.setValue(float(cfg["fee_rate"]) * 100.0)
            except (TypeError, ValueError):
                self.fee_rate_spin.setValue(0.04)
        else:
            self.fee_rate_spin.setValue(0.04)

        raw_ov = cfg.get("gate_overrides")
        ov = raw_ov if isinstance(raw_ov, dict) else {}
        headroom = ov.get("min_headroom_r")
        self.min_headroom_r_spin.setValue(float(headroom) if headroom not in (None, "") else 1.50)

        raw_rp = ov.get("risk_per_trade_pct", 0.01)
        try:
            self.risk_pct_spin.setValue(float(raw_rp) * 100.0)
        except (TypeError, ValueError):
            self.risk_pct_spin.setValue(1.0)

        raw_setups = cfg.get("enabled_setups")
        setup_set = (
            {str(s) for s in raw_setups}
            if isinstance(raw_setups, (list, tuple, set))
            else {"trend_pullback", "range_reversion"}
        )
        for code, cb in self.setup_boxes.items():
            cb.setChecked(code in setup_set)

        self._apply_symbols(cfg.get("symbols") or [])

        self.status_hint.setText("修改后点击右上角「保存信号配置」生效")
        self._dirty = False
        self._applying = False

    def reset_form(self) -> None:
        """放弃未保存编辑并恢复上次加载的配置。"""
        if self._config:
            self._apply_form(self._config)
            show_toast(self, "已恢复上次保存的配置", self.context.theme.tokens)

    def _open_gate_rules_dialog(self) -> None:
        """打开按重要程度排序的 13 项独立闸门规则与私有参数配置弹窗。"""
        from astra_trade.desktop.views.config.signal_config.gate_rules_dialog import (
            GateRulesDialog,
        )

        client = getattr(self.context, "client", None)
        if client is None or not hasattr(client, "gates"):
            show_toast(
                self, "当前连接不支持独立闸门配置接口", self.context.theme.tokens, level="error"
            )
            return
        ex_id = getattr(self.context, "exchange_id", None)
        acc_id = getattr(self.context, "account_id", None)
        try:
            payload = client.gates(exchange_id=ex_id, account_id=acc_id)
        except Exception as exc:
            show_toast(self, f"加载闸门列表失败: {exc}", self.context.theme.tokens, level="error")
            return
        items = payload.get("items") if isinstance(payload, dict) else []
        if not isinstance(items, list) or not items:
            show_toast(self, "未获取到闸门规则列表", self.context.theme.tokens, level="error")
            return

        def _save(code: str, body: dict[str, Any]) -> dict[str, Any]:
            try:
                updated = client.update_gate(code, body, exchange_id=ex_id, account_id=acc_id)
                if code in self.gate_boxes and isinstance(updated, dict):
                    self.gate_boxes[code].setChecked(bool(updated.get("enabled", True)))
                show_toast(self, f"已保存闸门 {code}", self.context.theme.tokens)
                return updated if isinstance(updated, dict) else {}
            except Exception as exc:
                show_toast(self, f"保存闸门失败: {exc}", self.context.theme.tokens, level="error")
                return {}

        def _reset(code: str) -> dict[str, Any]:
            try:
                updated = client.reset_gate(code, exchange_id=ex_id, account_id=acc_id)
                if code in self.gate_boxes and isinstance(updated, dict):
                    self.gate_boxes[code].setChecked(bool(updated.get("enabled", True)))
                show_toast(self, f"已恢复闸门 {code} 默认值", self.context.theme.tokens)
                return updated if isinstance(updated, dict) else {}
            except Exception as exc:
                show_toast(self, f"恢复默认失败: {exc}", self.context.theme.tokens, level="error")
                return {}

        dlg = GateRulesDialog(items, on_save_gate=_save, on_reset_gate=_reset, parent=self)
        dlg.exec()

    def save(self) -> None:
        """保存当前账户的机会信号与闸门配置。"""
        prof = str(self.profile_combo.currentData() or "swing")
        def_trend, def_struct, def_trig = _PROFILE_TIMEFRAMES.get(prof, ("1d", "4h", "1h"))
        trend_tf = str(self.trend_tf_combo.currentData() or def_trend)
        struct_tf = str(self.struct_tf_combo.currentData() or def_struct)
        trig_tf = str(self.trig_tf_combo.currentData() or def_trig)
        t_m = _TIMEFRAME_MINUTES.get(trig_tf, 60)
        s_m = _TIMEFRAME_MINUTES.get(struct_tf, 240)
        d_m = _TIMEFRAME_MINUTES.get(trend_tf, 1440)
        if not (t_m < s_m <= d_m):
            show_toast(
                self,
                "周期层级须满足：触发周期 < 结构周期 ≤ 大势周期",
                self.context.theme.tokens,
                level="error",
            )
            return
        enabled_setups = [code for code, cb in self.setup_boxes.items() if cb.isChecked()]
        symbols = self._normalized_symbols(self.symbols_input.values())
        if symbols and self._available_symbols:
            available = set(self._available_symbols)
            removed = [s for s in symbols if s not in available]
            if removed:
                msg = f"请先移除交易所中已不存在的交易对：{'、'.join(removed)}"
                self.status_hint.setText(msg)
                show_toast(self, msg, self.context.theme.tokens, level="warning")
                return

        payload: dict[str, Any] = {
            "mode": str(self.mode_combo.currentData() or "off"),
            "scan_profile": prof,
            "trend_timeframe": trend_tf,
            "structure_timeframe": struct_tf,
            "trigger_timeframe": trig_tf,
            "signal_valid_bars": int(self.valid_bars_spin.value()),
            "fee_rate": f"{self.fee_rate_spin.value() / 100.0:.6f}",
            "enabled_setups": enabled_setups,
            "symbols": symbols,
        }
        self.save_btn.set_loading(True)
        ex_id = int(self.context.exchange_id) or None
        acc_id = int(self.context.account_id) or None
        switched_cycle = bool(self._saved_profile and prof != self._saved_profile)
        style_params = self._collect_setup_style_params()
        prof_id = _CYCLE_PROFILE_ID.get(prof)

        def _save_all(client: BackendApiClient) -> dict[str, Any]:
            saved = client.update_setup_config(payload, exchange_id=ex_id, account_id=acc_id)
            synced_risk = False
            sync_error = ""
            # 闸门开关与私有参数统一写入独立 gate_config 表（单一真相源）
            if hasattr(client, "update_gate"):
                for gcode, gcfg in style_params.get("gates", {}).items():
                    try:
                        client.update_gate(gcode, gcfg, exchange_id=ex_id, account_id=acc_id)
                    except Exception as exc:
                        sync_error = str(exc)
            if prof_id:
                try:
                    # 1) 将用户对当前周期的修改写回对应方案，下次切回自动载入
                    client.update_trading_profile(prof_id, {"setup_params": style_params})
                    # 2) 若切换了周期，同步将目标周期的风控风格参数写入 risk_config（保留安全底线）
                    if switched_cycle:
                        prof_data = self._profiles_by_cycle.get(prof)
                        risk_params = (
                            prof_data.get("risk_params") if isinstance(prof_data, dict) else None
                        )
                        if isinstance(risk_params, dict) and risk_params:
                            client.update_risk_config(dict(risk_params), account_id=acc_id)
                            synced_risk = True
                except Exception as exc:
                    sync_error = str(exc)
            return {
                "config": saved,
                "synced_risk": synced_risk,
                "sync_error": sync_error,
            }

        def done(result: Any) -> None:
            self.save_btn.set_loading(False)
            synced_risk = False
            sync_error = ""
            cfg_res = result
            if isinstance(result, dict) and "config" in result:
                cfg_res = result["config"]
                synced_risk = bool(result.get("synced_risk"))
                sync_error = str(result.get("sync_error") or "")
            if isinstance(cfg_res, dict):
                self._config = dict(cfg_res)
                self._saved_profile = str(cfg_res.get("scan_profile") or prof)
                self._dirty = False
                self._apply_form(self._config)
                mode = str(self._config.get("mode") or "off")
                badge_text, badge_tone = _MODE_BADGE.get(mode, (mode, "neutral"))
                self.mode_badge.set_status(badge_text, badge_tone)
            if sync_error:
                show_toast(
                    self,
                    f"信号配置已保存，但风控/方案同步失败: {sync_error}",
                    self.context.theme.tokens,
                    level="warning",
                )
                return
            msg = (
                f"信号配置已保存，并已同步「{_CYCLE_LABEL.get(prof, prof)}」风控风格参数"
                if synced_risk
                else f"信号配置已保存并记忆到「{_CYCLE_LABEL.get(prof, prof)}」方案"
            )
            show_toast(self, msg, self.context.theme.tokens, level="success")

        def failed(message: str) -> None:
            self.save_btn.set_loading(False)
            show_toast(self, f"保存失败: {message}", self.context.theme.tokens, level="error")

        self.context.fetch_async(_save_all, done, failed)


__all__ = ["SignalConfigPage"]
