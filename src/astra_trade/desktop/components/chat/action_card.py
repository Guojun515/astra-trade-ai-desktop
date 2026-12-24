"""对话提案确认卡片组件（ActionCard）：支持倒计时、外部内容警示、Diff 方向与实盘确认短语。"""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

_ACTION_STATUS_LABELS: dict[str, str] = {
    "pending": "待确认",
    "confirmed": "已确认",
    "executing": "执行中",
    "succeeded": "已执行",
    "failed": "执行失败",
    "rejected": "已拒绝",
    "expired": "已失效",
    "superseded": "已替换",
    "unknown": "状态未知",
}


class ActionCard(QFrame):
    """L1–L3 写操作提案卡片（确认必须由 UI 人工点击发起）。"""

    confirm_requested = Signal(
        str, str, str, bool
    )  # action_id, payload_hash, phrase, allow_session
    reject_requested = Signal(str, str)  # action_id, reason

    def __init__(self, action: dict[str, Any], parent: QWidget | None = None) -> None:
        """创建提案确认卡片。"""
        super().__init__(parent)
        self.setObjectName("SubCard")
        self._action_id = str(action.get("action_id") or "")
        self._payload_hash = str(action.get("payload_hash") or "")
        self._risk_level = str(action.get("risk_level") or "L2")
        self._trade_env = str(action.get("trade_env") or "demo")
        self._status = str(action.get("status") or "pending")

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        title = QLabel(
            f"写操作提案 · {action.get('action_type') or 'action'}",
            self,
        )
        title.setObjectName("CardTitle")
        level_badge = QLabel(self._risk_level, self)
        level_badge.setObjectName("DangerPill" if self._risk_level == "L3" else "MetaPill")
        header.addWidget(title)
        header.addWidget(level_badge)
        if self._trade_env == "live":
            live_badge = QLabel("实盘", self)
            live_badge.setObjectName("DangerPill")
            header.addWidget(live_badge)
        header.addStretch(1)
        self.status_label = QLabel(_ACTION_STATUS_LABELS.get(self._status, self._status), self)
        self.status_label.setObjectName("Muted")
        header.addWidget(self.status_label)
        root.addLayout(header)

        if action.get("external_context"):
            warn = QLabel(
                "⚠ 本提案生成时参考了外部内容（网页/文件/MCP），已强制降级为人工确认", self
            )
            warn.setObjectName("DangerText")
            warn.setWordWrap(True)
            root.addWidget(warn)

        preview = action.get("preview")
        if isinstance(preview, dict):
            if "old_value" in preview and "new_value" in preview:
                direction = str(preview.get("diff_direction") or "tighten")
                cfg_key = str(preview.get("config_key") or "").strip()
                prefix = f"参数：{cfg_key} · " if cfg_key else ""
                diff_lbl = QLabel(
                    f"{prefix}变更：{preview['old_value']} → {preview['new_value']}"
                    f"（{'放宽风险' if direction == 'loosen' else '收紧风险'}）",
                    self,
                )
                diff_lbl.setObjectName("DangerText" if direction == "loosen" else "SuccessText")
                diff_lbl.setWordWrap(True)
                root.addWidget(diff_lbl)
            elif preview:
                tool_name = str(preview.get("tool_name") or "").strip()
                summary_dict = {k: v for k, v in preview.items() if k != "tool_name"}
                summary_text = json.dumps(summary_dict, ensure_ascii=False, default=str)
                if len(summary_text) > 220:
                    summary_text = f"{summary_text[:220]}…"
                detail_lbl = QLabel(
                    f"操作：{tool_name} · {summary_text}" if tool_name else summary_text,
                    self,
                )
                detail_lbl.setObjectName("Muted")
                detail_lbl.setWordWrap(True)
                root.addWidget(detail_lbl)

        reason = str(action.get("reason") or "").strip()
        if reason:
            reason_lbl = QLabel(reason, self)
            reason_lbl.setObjectName("Muted")
            reason_lbl.setWordWrap(True)
            root.addWidget(reason_lbl)

        self.result_label = QLabel("", self)
        self.result_label.setWordWrap(True)
        self.result_label.hide()
        root.addWidget(self.result_label)

        self.phrase_input = QLineEdit(self)
        self.phrase_input.setPlaceholderText("实盘 L3 操作请输入确认短语…")
        root.addWidget(self.phrase_input)

        self.allow_session_cb = QCheckBox("本会话允许此类操作", self)
        root.addWidget(self.allow_session_cb)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 2, 0, 0)
        btn_row.setSpacing(8)
        btn_row.addStretch(1)
        self.reject_btn = QPushButton("拒绝", self)
        self.reject_btn.setObjectName("Ghost")
        self.reject_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reject_btn.clicked.connect(
            lambda: self.reject_requested.emit(self._action_id, "用户拒绝")
        )
        self.confirm_btn = QPushButton("确认执行", self)
        self.confirm_btn.setObjectName(
            "Danger" if self._trade_env == "live" and self._risk_level == "L3" else "Primary"
        )
        self.confirm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.confirm_btn.clicked.connect(self._on_confirm)
        btn_row.addWidget(self.reject_btn)
        btn_row.addWidget(self.confirm_btn)
        root.addLayout(btn_row)

        self.set_status(self._status, str(action.get("error") or ""))

    def set_status(self, status: str, detail: str = "") -> None:
        """更新卡片状态、按钮可用性与结果提示。"""
        self._status = status or "pending"
        label = _ACTION_STATUS_LABELS.get(self._status, self._status)
        self.status_label.setText(label)
        if self._status == "succeeded":
            self.status_label.setObjectName("SuccessText")
        elif self._status in {"failed", "expired", "unknown"}:
            self.status_label.setObjectName("DangerText")
        else:
            self.status_label.setObjectName("Muted")
        style = self.status_label.style()
        if style is not None:
            style.unpolish(self.status_label)
            style.polish(self.status_label)

        is_pending = self._status == "pending"
        self.phrase_input.setVisible(
            is_pending and self._trade_env == "live" and self._risk_level == "L3"
        )
        self.allow_session_cb.setVisible(is_pending and self._risk_level in {"L1", "L2"})
        self.reject_btn.setEnabled(is_pending)
        self.confirm_btn.setEnabled(is_pending)
        if detail:
            self.result_label.setText(detail)
            self.result_label.setObjectName(
                "DangerText" if self._status in {"failed", "expired", "unknown"} else "SuccessText"
            )
            rstyle = self.result_label.style()
            if rstyle is not None:
                rstyle.unpolish(self.result_label)
                rstyle.polish(self.result_label)
            self.result_label.show()
        elif self._status == "pending":
            self.result_label.hide()

    def _on_confirm(self) -> None:
        self.confirm_requested.emit(
            self._action_id,
            self._payload_hash,
            self.phrase_input.text().strip(),
            self.allow_session_cb.isChecked(),
        )


__all__ = ["ActionCard"]
