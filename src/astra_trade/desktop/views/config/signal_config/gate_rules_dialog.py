"""独立入场闸门配置对话框（按 #1..#13 展示说明、只读公共参数、私有参数行内编辑与重置）。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

_TIER_COLORS: dict[str, str] = {
    "P0": "#DC2626",
    "P1": "#D97706",
    "P2": "#2563EB",
    "P3": "#64748B",
}


class GateRulesDialog(QDialog):
    """独立 ``gate_config`` 列表配置对话框。

    - 严格按 ``priority_order``（``#1..#13``）展示；
    - 公共全局参数（``fee_rate`` / ``risk_per_trade_pct``）仅只读显示；
    - 私有参数支持直接编辑保存或单条恢复默认；
    - 关闭 ``P0`` 资金红线项前弹二次确认。
    """

    def __init__(
        self,
        items: list[dict[str, Any]],
        *,
        on_save_gate: Callable[[str, dict[str, Any]], dict[str, Any]],
        on_reset_gate: Callable[[str], dict[str, Any]],
        parent: QWidget | None = None,
    ) -> None:
        """创建闸门列表配置对话框。"""
        super().__init__(parent)
        self.setWindowTitle("入场闸门规则与私有参数（按重要程度 #1..#13）")
        self.resize(860, 620)
        self._on_save_gate = on_save_gate
        self._on_reset_gate = on_reset_gate
        self._rows: dict[str, dict[str, Any]] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        hint = QLabel(
            "说明：P0 资金红线 -> P1 成本期望 -> P2 入场质量 -> P3 环境过滤与打分。"
            "标记「全局共用 · 只读」的参数须在信号/风控顶层修改，此处禁止更改。",
            self,
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        container = QWidget(scroll)
        list_layout = QVBoxLayout(container)
        list_layout.setContentsMargins(4, 4, 4, 4)
        list_layout.setSpacing(8)

        ordered = sorted(
            items,
            key=lambda x: (int(x.get("priority_order") or 999), str(x.get("gate_code") or "")),
        )
        for item in ordered:
            list_layout.addWidget(self._build_row(item, container))
        list_layout.addStretch(1)
        scroll.setWidget(container)
        root.addWidget(scroll, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton("关闭", self)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    def _build_row(self, item: dict[str, Any], parent: QWidget) -> QFrame:
        code = str(item.get("gate_code") or "")
        tier = str(item.get("tier") or "P3")
        order = int(item.get("priority_order") or 0)
        name = str(item.get("name") or code)
        desc = str(item.get("description") or "")

        card = QFrame(parent)
        card.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        header = QHBoxLayout()
        badge = QLabel(f"#{order} {tier}", card)
        color = _TIER_COLORS.get(tier, "#64748B")
        badge.setStyleSheet(
            f"color: white; background-color: {color}; border-radius: 4px; "
            "padding: 2px 6px; font-weight: bold;"
        )
        cb = QCheckBox(f"{name} ({code})", card)
        cb.setChecked(bool(item.get("enabled", True)))
        header.addWidget(badge)
        header.addWidget(cb)
        header.addStretch(1)

        reset_btn = QPushButton("恢复默认", card)
        save_btn = QPushButton("保存此项", card)
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        header.addWidget(reset_btn)
        header.addWidget(save_btn)
        layout.addLayout(header)

        desc_lbl = QLabel(desc, card)
        desc_lbl.setWordWrap(True)
        layout.addWidget(desc_lbl)

        shared = item.get("shared_globals") or []
        if shared:
            parts = [
                f"{g.get('label', g.get('key'))}={g.get('value')}"
                for g in shared
                if isinstance(g, dict)
            ]
            shared_lbl = QLabel(f"全局共用 · 只读：{'，'.join(parts)}", card)
            shared_lbl.setStyleSheet("color: #64748B; font-size: 12px;")
            layout.addWidget(shared_lbl)

        editors: dict[str, QSpinBox | QDoubleSpinBox] = {}
        params = item.get("params") or []
        if params:
            param_row = QHBoxLayout()
            param_row.setSpacing(12)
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
                val = p.get("value", p.get("default", 0))
                lbl = QLabel(f"{plabel}:", card)
                param_row.addWidget(lbl)
                if ptype == "int":
                    spin: QSpinBox | QDoubleSpinBox = QSpinBox(card)
                    spin.setRange(int(min_v), int(max_v))
                    spin.setSingleStep(max(1, int(step_v)))
                    spin.setValue(int(float(str(val))))
                    if unit:
                        spin.setSuffix(f" {unit}")
                else:
                    spin = QDoubleSpinBox(card)
                    spin.setRange(min_v, max_v)
                    spin.setDecimals(2)
                    spin.setSingleStep(step_v)
                    spin.setValue(float(str(val)))
                    if unit:
                        spin.setSuffix(f" {unit}")
                spin.setToolTip(str(p.get("help_text") or ""))
                editors[pkey] = spin
                param_row.addWidget(spin)
            param_row.addStretch(1)
            layout.addLayout(param_row)

        self._rows[code] = {"tier": tier, "checkbox": cb, "editors": editors}
        save_btn.clicked.connect(lambda _=False, c=code: self._handle_save(c))
        reset_btn.clicked.connect(lambda _=False, c=code: self._handle_reset(c))
        return card

    def _handle_save(self, code: str) -> None:
        state = self._rows[code]
        cb: QCheckBox = state["checkbox"]
        if state["tier"] == "P0" and not cb.isChecked():
            ans = QMessageBox.warning(
                self,
                "确认关闭 P0 资金红线",
                f"闸门 {code} 属于 P0 资金红线保护，关闭后将放大爆仓/连亏风险。确定关闭？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                cb.setChecked(True)
                return
        editors: dict[str, QSpinBox | QDoubleSpinBox] = state["editors"]
        params = {key: spin.value() for key, spin in editors.items()}
        updated = self._on_save_gate(code, {"enabled": cb.isChecked(), "params": params})
        if isinstance(updated, dict):
            self._apply_item_state(code, updated)

    def _handle_reset(self, code: str) -> None:
        updated = self._on_reset_gate(code)
        if isinstance(updated, dict):
            self._apply_item_state(code, updated)

    def _apply_item_state(self, code: str, item: dict[str, Any]) -> None:
        state = self._rows.get(code)
        if not state:
            return
        state["checkbox"].setChecked(bool(item.get("enabled", True)))
        by_key = {
            str(p.get("key")): p.get("value")
            for p in (item.get("params") or [])
            if isinstance(p, dict)
        }
        for key, spin in state["editors"].items():
            if key in by_key and by_key[key] is not None:
                if isinstance(spin, QSpinBox):
                    spin.setValue(int(float(str(by_key[key]))))
                else:
                    spin.setValue(float(str(by_key[key])))


__all__ = ["GateRulesDialog"]
