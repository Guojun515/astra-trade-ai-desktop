"""入场闸门列表复合行卡片（与策略管理 ``StrategyRowCard`` 同风格：浅灰摘要条 + 主体行）。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.styles.tokens import ThemeTokens

_TIER_COLORS: dict[str, str] = {
    "P0": "#DC2626",
    "P1": "#D97706",
    "P2": "#2563EB",
    "P3": "#64748B",
}


class GateRowCard(QFrame):
    """单条入场闸门（``#1..#13``）的复合行卡片，支持启停、行内私有参数编辑与重置。"""

    save_requested = Signal(str, dict)  # gate_code, payload
    reset_requested = Signal(str)  # gate_code
    toggled = Signal(str, bool)  # gate_code, enabled

    def __init__(
        self,
        item: dict[str, Any],
        tokens: ThemeTokens,
        parent: QWidget | None = None,
    ) -> None:
        """按闸门配置字典与当前主题令牌构造卡片。"""
        super().__init__(parent)
        self._item = dict(item)
        self.gate_code = str(item.get("gate_code") or "")
        self.tier = str(item.get("tier") or "P3")
        self.priority_order = int(item.get("priority_order") or 0)
        self.editors: dict[str, QSpinBox | QDoubleSpinBox] = {}
        self._suppress_toggle = False

        self.setObjectName("GateRowCard")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet(
            f"QFrame#GateRowCard {{ "
            f"background-color: {tokens.surface}; "
            f"border: 1px solid {tokens.border}; "
            f"border-radius: 6px; "
            f"}}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 顶部浅灰摘要条（28px，与 StrategyRowCard 一致）
        summary_bar = QFrame(self)
        summary_bar.setFixedHeight(30)
        summary_bar.setStyleSheet(
            f"background-color: {tokens.surface_alt}; "
            f"border-top-left-radius: 6px; border-top-right-radius: 6px; "
            f"border-bottom: 1px solid {tokens.border};"
        )
        s_layout = QHBoxLayout(summary_bar)
        s_layout.setContentsMargins(10, 0, 10, 0)
        s_layout.setSpacing(8)

        order_badge = QLabel(f"#{self.priority_order} {self.tier}", summary_bar)
        tier_bg = _TIER_COLORS.get(self.tier, "#64748B")
        order_badge.setStyleSheet(
            f"color: #FFFFFF; background-color: {tier_bg}; "
            "border-radius: 4px; padding: 1px 6px; font-size: 11px; font-weight: 600;"
        )
        s_layout.addWidget(order_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        name = str(item.get("name") or self.gate_code)
        title_lbl = QLabel(f"{name}", summary_bar)
        title_lbl.setStyleSheet(f"color: {tokens.text}; font-weight: 600; font-size: 13px;")
        s_layout.addWidget(title_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        code_lbl = QLabel(self.gate_code, summary_bar)
        code_lbl.setStyleSheet(f"color: {tokens.muted}; font-size: 11px;")
        s_layout.addWidget(code_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        self.status_badge = StatusBadge(parent=summary_bar)
        enabled = bool(item.get("enabled", True))
        self._sync_status_badge(enabled)
        s_layout.addWidget(self.status_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        s_layout.addStretch(1)

        self.shared_lbl: QLabel | None = None
        shared = item.get("shared_globals") or []
        if shared:
            parts = [
                f"{g.get('label', g.get('key'))}={g.get('value')}"
                for g in shared
                if isinstance(g, dict)
            ]
            self.shared_lbl = QLabel(f"全局共用 · 只读：{'，'.join(parts)}", summary_bar)
            self.shared_lbl.setStyleSheet(f"color: {tokens.muted}; font-size: 11px;")
            s_layout.addWidget(self.shared_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        root.addWidget(summary_bar)

        # 主体行：开关 + 说明 + 行内私有参数 + 操作按钮
        body = QWidget(self)
        b_layout = QHBoxLayout(body)
        b_layout.setContentsMargins(12, 8, 10, 8)
        b_layout.setSpacing(12)

        self.checkbox = QCheckBox("启用", body)
        self.checkbox.setChecked(enabled)
        self.checkbox.toggled.connect(self._on_toggled)
        b_layout.addWidget(self.checkbox, 0, Qt.AlignmentFlag.AlignVCenter)

        left_col = QVBoxLayout()
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(4)

        desc = str(item.get("description") or "").strip()
        if desc:
            desc_lbl = QLabel(desc, body)
            desc_lbl.setWordWrap(True)
            desc_lbl.setStyleSheet(f"color: {tokens.muted}; font-size: 12px;")
            left_col.addWidget(desc_lbl)

        params = item.get("params") or []
        if params:
            p_row = QHBoxLayout()
            p_row.setContentsMargins(0, 2, 0, 0)
            p_row.setSpacing(10)
            for p in params:
                if not isinstance(p, dict):
                    continue
                pkey = str(p.get("key") or "")
                plabel = str(p.get("label") or pkey)
                unit = str(p.get("unit") or "")
                ptype = str(p.get("param_type") or "float")
                min_v = float(p.get("min_value", 0))
                max_v = float(p.get("max_value", 1000))
                step_v = float(p.get("step", 0.1))
                raw_val = p.get("value", p.get("default", 0))
                lbl = QLabel(f"{plabel}:", body)
                lbl.setStyleSheet(f"color: {tokens.text}; font-size: 12px;")
                p_row.addWidget(lbl)
                if ptype == "int":
                    sp_i = QSpinBox(body)
                    sp_i.setRange(int(min_v), int(max_v))
                    sp_i.setSingleStep(max(1, int(step_v)))
                    sp_i.setValue(int(float(raw_val or 0)))
                    if unit:
                        sp_i.setSuffix(f" {unit}")
                    sp_i.setFixedHeight(28)
                    self.editors[pkey] = sp_i
                    p_row.addWidget(sp_i)
                else:
                    sp_f = QDoubleSpinBox(body)
                    sp_f.setDecimals(4 if ptype == "decimal" and step_v < 0.01 else 2)
                    sp_f.setRange(min_v, max_v)
                    sp_f.setSingleStep(step_v)
                    sp_f.setValue(float(raw_val or 0))
                    if unit:
                        sp_f.setSuffix(f" {unit}")
                    sp_f.setFixedHeight(28)
                    self.editors[pkey] = sp_f
                    p_row.addWidget(sp_f)
            p_row.addStretch(1)
            left_col.addLayout(p_row)

        b_layout.addLayout(left_col, 1)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.reset_btn = QPushButton("恢复默认", body)
        self.reset_btn.setObjectName("Ghost")
        self.reset_btn.setProperty("compact", "true")
        self.reset_btn.setFixedHeight(28)
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(lambda: self.reset_requested.emit(self.gate_code))

        self.save_btn = QPushButton("保存", body)
        self.save_btn.setObjectName("Primary")
        self.save_btn.setProperty("compact", "true")
        self.save_btn.setFixedHeight(28)
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.clicked.connect(self._on_save)

        actions.addWidget(self.reset_btn)
        actions.addWidget(self.save_btn)
        b_layout.addLayout(actions)

        root.addWidget(body)

    def _sync_status_badge(self, enabled: bool) -> None:
        self.status_badge.set_status(
            "已启用" if enabled else "已停用", "success" if enabled else "neutral"
        )

    def set_checked_quietly(self, enabled: bool) -> None:
        """静默更新复选框与状态徽标（不触发变更信号）。"""
        self._suppress_toggle = True
        try:
            self.checkbox.setChecked(enabled)
            self._sync_status_badge(enabled)
        finally:
            self._suppress_toggle = False

    def apply_item(self, item: dict[str, Any]) -> None:
        """使用服务端最新闸门数据刷新卡片显示与私有参数。"""
        self._item = dict(item)
        self.set_checked_quietly(bool(item.get("enabled", True)))
        shared = item.get("shared_globals") or []
        if self.shared_lbl is not None and shared:
            parts = [
                f"{g.get('label', g.get('key'))}={g.get('value')}"
                for g in shared
                if isinstance(g, dict)
            ]
            self.shared_lbl.setText(f"全局共用 · 只读：{'，'.join(parts)}")
        for p in item.get("params") or []:
            if not isinstance(p, dict):
                continue
            pkey = str(p.get("key") or "")
            editor = self.editors.get(pkey)
            if editor is None:
                continue
            val = p.get("value", p.get("default", 0))
            editor.blockSignals(True)
            if isinstance(editor, QSpinBox):
                editor.setValue(int(float(val or 0)))
            else:
                editor.setValue(float(val or 0))
            editor.blockSignals(False)

    def collect_payload(self) -> dict[str, Any]:
        """收集本条闸门的保存载荷（严格仅含启用状态与私有参数）。"""
        params: dict[str, Any] = {}
        for key, editor in self.editors.items():
            if isinstance(editor, QSpinBox):
                params[key] = int(editor.value())
            else:
                params[key] = round(float(editor.value()), 4)
        return {
            "enabled": self.checkbox.isChecked(),
            "params": params,
        }

    def _on_toggled(self, checked: bool) -> None:
        self._sync_status_badge(checked)
        if not self._suppress_toggle:
            self.toggled.emit(self.gate_code, checked)

    def _on_save(self) -> None:
        if not self.checkbox.isChecked() and self.tier == "P0":
            ans = QMessageBox.warning(
                self,
                "关闭资金红线闸门确认",
                f"「#{self.priority_order} {self.gate_code}」属于 P0 资金红线闸门。\n"
                "关闭后可能显著增加爆仓或连亏风险，确定继续保存吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
        self.save_requested.emit(self.gate_code, self.collect_payload())


__all__ = ["GateRowCard"]
