"""对话消息中的结构化卡片组件：表格预览卡与导出文件卡。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)


class ToolCallChips(QWidget):
    """以紧凑胶囊展示单条助手消息内的工具调用状态与耗时。"""

    def __init__(self, tool_calls: list[dict[str, Any]], parent: QWidget | None = None) -> None:
        """创建工具调用标签组。"""
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(6)
        for item in tool_calls:
            name = str(item.get("name") or "tool")
            status = str(item.get("status") or "ok")
            latency = item.get("latency_ms")
            suffix = f" · {latency}ms" if latency not in (None, "") else ""
            dot = "●" if status == "ok" else "✕"
            chip = QLabel(f"{dot} {name}{suffix}", self)
            chip.setObjectName("MetaPillMono")
            if status != "ok":
                chip.setToolTip(str(item.get("error") or "调用失败"))
            layout.addWidget(chip)
        layout.addStretch(1)


class TableCard(QFrame):
    """结构化表格预览卡片（默认展示前 10 行，避免长表撑爆气泡）。"""

    def __init__(
        self,
        title: str,
        rows: list[dict[str, Any]],
        parent: QWidget | None = None,
    ) -> None:
        """创建表格卡片。"""
        super().__init__(parent)
        self.setObjectName("SubCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        header = QLabel(f"{title}（预览 {min(len(rows), 10)} / {len(rows)} 行）", self)
        header.setObjectName("Muted")
        layout.addWidget(header)

        columns = list(rows[0].keys())[:8] if rows else []
        preview = rows[:10]
        table = QTableWidget(len(preview), len(columns), self)
        table.setHorizontalHeaderLabels([str(c) for c in columns])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setMaximumHeight(220)
        hdr = table.horizontalHeader()
        if hdr is not None:
            hdr.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for r_idx, row in enumerate(preview):
            for c_idx, col in enumerate(columns):
                val = row.get(col, "")
                table.setItem(r_idx, c_idx, QTableWidgetItem(str(val)))
        layout.addWidget(table)


class FileCard(QFrame):
    """导出产物或附件文件卡片，支持直接打开文件或所在目录。"""

    def __init__(self, meta: dict[str, Any], parent: QWidget | None = None) -> None:
        """创建文件卡片。"""
        super().__init__(parent)
        self.setObjectName("SubCard")
        self._file_path = str(meta.get("file_path") or "")

        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(10)

        info = QVBoxLayout()
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(2)
        title = str(meta.get("title") or Path(self._file_path).name or "导出文件")
        fmt = str(meta.get("format") or "").upper()
        name_lbl = QLabel(f"{title} [{fmt}]" if fmt else title, self)
        name_lbl.setObjectName("CardTitle")
        info.addWidget(name_lbl)

        details: list[str] = []
        if meta.get("row_count") not in (None, ""):
            details.append(f"{meta['row_count']} 行")
        if meta.get("size_bytes") not in (None, ""):
            kb = max(1, int(meta["size_bytes"]) // 1024)
            details.append(f"{kb} KB")
        if meta.get("redacted"):
            details.append("已脱敏")
        sub_lbl = QLabel(" · ".join(details) if details else self._file_path, self)
        sub_lbl.setObjectName("Muted")
        info.addWidget(sub_lbl)
        row.addLayout(info, 1)

        if self._file_path:
            open_btn = QPushButton("打开", self)
            open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            open_btn.clicked.connect(self._open_file)
            folder_btn = QPushButton("目录", self)
            folder_btn.setObjectName("Ghost")
            folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            folder_btn.clicked.connect(self._open_folder)
            row.addWidget(open_btn)
            row.addWidget(folder_btn)

    def _open_file(self) -> None:
        if self._file_path and Path(self._file_path).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._file_path))

    def _open_folder(self) -> None:
        parent = Path(self._file_path).parent
        if parent.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(parent)))


__all__ = ["FileCard", "TableCard", "ToolCallChips"]
