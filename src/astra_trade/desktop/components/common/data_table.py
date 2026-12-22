"""通用数据表格：列配置、对齐、行线与空态。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHeaderView,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QToolTip,
    QWidget,
)

from astra_trade.desktop.components.common.empty_state import EmptyStateWidget

# 全局行高令牌：调整这里即可统一所有表格的行距。
ROW_HEIGHT = 34
COMPACT_ROW_HEIGHT = 28
MIN_ROW_HEIGHT = 22
HEADER_HEIGHT = 32
COMPACT_HEADER_HEIGHT = 30
# 单元格左右内边距（与 QSS 保持一致），用于判断文本是否被截断。
CELL_PADDING = 22


@dataclass(frozen=True, slots=True)
class Column:
    """表格列配置。

    Attributes:
        title: 表头文案。
        align: 显式水平对齐；None 时按数据自动判断数字列。
        resize: 列宽策略。
        width: 定宽模式下的像素宽度。
    """

    title: str
    align: Qt.AlignmentFlag | None = None
    resize: QHeaderView.ResizeMode = QHeaderView.ResizeMode.Stretch
    width: int | None = None


class DataTable(QTableWidget):
    """只读、可排序、带列配置的数据表格。"""

    def __init__(
        self,
        columns: Sequence[str | Column],
        parent: QWidget | None = None,
        *,
        stretch_last: bool = True,
        sortable: bool = True,
        compact: bool = False,
        row_height: int | None = None,
        auto_height: bool = False,
    ) -> None:
        """创建表格。

        Args:
            columns: 列配置，字符串等价于默认的拉伸列。
            parent: 父控件。
            stretch_last: 最后一列是否拉伸填满剩余宽度。
            sortable: 是否允许点击表头排序。
            compact: 紧凑模式，使用更小的字号与行高。
            row_height: 显式行高；缺省时使用全局行高令牌。
            auto_height: 是否按行数自动收缩高度（适合少量数据的小表）。
        """
        specs = _normalize_columns(columns)
        super().__init__(0, len(specs), parent)
        self.setObjectName("DataTable")
        if compact:
            self.setProperty("compact", "true")
        self._columns = specs
        self._stretch_last = stretch_last
        self._sortable = sortable
        self._auto_height = auto_height
        self._row_height = row_height or (COMPACT_ROW_HEIGHT if compact else ROW_HEIGHT)
        self._header_height = COMPACT_HEADER_HEIGHT if compact else HEADER_HEIGHT
        self._resolved_alignments: list[Qt.AlignmentFlag] = [
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter for _ in specs
        ]

        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setAlternatingRowColors(False)
        self.setSortingEnabled(sortable)
        self.setWordWrap(False)
        self.setShowGrid(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setCornerButtonEnabled(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumHeight(self._header_height + self._row_height * 2)
        if auto_height:
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        vertical = self.verticalHeader()
        vertical.setVisible(False)
        vertical.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        vertical.setMinimumSectionSize(MIN_ROW_HEIGHT)
        vertical.setDefaultSectionSize(self._row_height)
        header = self.horizontalHeader()
        header.setFixedHeight(self._header_height)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setHighlightSections(False)
        header.setMinimumSectionSize(56)
        header.setSortIndicatorShown(False)

        self.configure_columns(specs)

        self._empty = EmptyStateWidget("暂无数据", parent=self.viewport())
        self._empty.setGeometry(self.viewport().rect())
        self._empty.raise_()
        self._empty.show()

    def setRowCount(self, rows: int) -> None:
        """统一行高：外部直接调用 ``setRowCount`` 时也保持全局行距。"""
        super().setRowCount(rows)
        height = getattr(self, "_row_height", ROW_HEIGHT)
        for row in range(rows):
            self.setRowHeight(row, height)
        if getattr(self, "_auto_height", False):
            self._apply_auto_height(rows)

    def configure_columns(
        self,
        columns: Sequence[str | Column],
        *,
        stretch_last: bool | None = None,
    ) -> None:
        """设置列标题、对齐和宽度策略。"""
        specs = _normalize_columns(columns)
        self._columns = specs
        if stretch_last is not None:
            self._stretch_last = stretch_last
        self.setColumnCount(len(specs))
        self.setHorizontalHeaderLabels([column.title for column in specs])
        header = self.horizontalHeader()
        for index, column in enumerate(specs):
            if column.resize == QHeaderView.ResizeMode.Fixed:
                header.setSectionResizeMode(index, QHeaderView.ResizeMode.Fixed)
                header.resizeSection(index, column.width or 120)
            else:
                header.setSectionResizeMode(index, column.resize)
            if column.align is not None:
                self._set_header_alignment(index, column.align)
        last_stretch = (
            self._stretch_last
            and bool(specs)
            and specs[-1].resize == QHeaderView.ResizeMode.Stretch
        )
        header.setStretchLastSection(last_stretch)
        self._realign_rows()

    def set_rows(self, rows: Sequence[Sequence[Any]]) -> None:
        """整体替换行数据。"""
        data = [list(row) for row in rows]
        alignments = self._resolve_alignments(data)
        self.setSortingEnabled(False)
        self.setRowCount(len(data))
        for row_index, row in enumerate(data):
            for column, value in enumerate(row[: self.columnCount()]):
                item = QTableWidgetItem("" if value is None else str(value))
                item.setTextAlignment(alignments[column])
                self.setItem(row_index, column, item)
        self.setSortingEnabled(self._sortable)
        self.horizontalHeader().setSortIndicatorShown(False)
        if self._auto_height:
            self._apply_auto_height(len(data))
        self._empty.setGeometry(self.viewport().rect())
        self._empty.raise_()
        self._empty.setVisible(not data)

    def set_cell_widget(
        self,
        row: int,
        column: int,
        widget: QWidget,
        *,
        text: str = "",
    ) -> None:
        """在指定单元格放置控件，文字只作为检索数据保留。

        ``text`` 不作为显示文本写入单元格：控件盖在单元格上（如操作列入
        容器、徽章），表格仍会把显示文本画在控件下方，与控件内容叠在一起。
        因此文本存入 ``Qt.ItemDataRole.UserRole``，由 :meth:`_cell_text` 读取。
        """
        if not 0 <= row < self.rowCount() or not 0 <= column < self.columnCount():
            return
        item = self.item(row, column)
        if item is None:
            item = QTableWidgetItem("")
            if column < len(self._resolved_alignments):
                item.setTextAlignment(self._resolved_alignments[column])
            self.setItem(row, column, item)
        item.setData(Qt.ItemDataRole.UserRole, text)
        self.setCellWidget(row, column, widget)

    def set_empty_state(
        self,
        title: str,
        description: str = "",
        *,
        action_text: str | None = None,
        action: Callable[[], None] | None = None,
    ) -> None:
        """自定义空态标题、说明与主操作。"""
        self._empty.set_message(title, description)
        self._empty.set_action(action_text or "", action)

    def selected_row_values(self) -> list[str]:
        """返回当前选中行的文本。"""
        selected = self.selectionModel().selectedRows()
        if not selected:
            return []
        row = selected[0].row()
        return [self._cell_text(row, column) for column in range(self.columnCount())]

    def _cell_text(self, row: int, column: int) -> str:
        """读取单元格文本；带控件的单元格回退到 UserRole 里的检索文本。"""
        item = self.item(row, column)
        if item is None:
            return ""
        text = item.text()
        if text:
            return text
        stored = item.data(Qt.ItemDataRole.UserRole)
        return str(stored) if stored else ""

    def resizeEvent(self, event: QResizeEvent) -> None:
        """空态保持在视口中央。"""
        super().resizeEvent(event)
        if hasattr(self, "_empty"):
            self._empty.setGeometry(self.viewport().rect())
            self._empty.raise_()

    def viewportEvent(self, event: QEvent) -> bool:
        """鼠标悬停在被截断的单元格上时显示完整内容。"""
        if event.type() == QEvent.Type.ToolTip:
            self._show_cell_tooltip(event)
            return True
        return super().viewportEvent(event)

    def _show_cell_tooltip(self, event: QEvent) -> None:
        """按需弹出完整文本；短文本不打扰用户。"""
        index = self.indexAt(event.pos())
        if not index.isValid() or self.isColumnHidden(index.column()):
            QToolTip.hideText()
            return
        text = self._cell_tooltip_text(index.row(), index.column())
        if not text:
            QToolTip.hideText()
            return
        rect = self.visualRect(index)
        available = max(1, rect.width() - CELL_PADDING)
        if self.fontMetrics().horizontalAdvance(text) <= available:
            QToolTip.hideText()
            return
        QToolTip.showText(event.globalPos(), _wrap_long_text(text), self)

    def _cell_tooltip_text(self, row: int, column: int) -> str:
        """读取单元格完整文本；内嵌 QLabel 优先于存储文本。"""
        stem = self.cellWidget(row, column)
        if stem is not None:
            label = getattr(stem, "text", None)
            if callable(label):
                value = label()
                if isinstance(value, str) and value.strip():
                    return value.strip()
            return ""
        item = self.item(row, column)
        if item is None:
            return ""
        explicit = item.toolTip().strip()
        if explicit:
            return explicit
        return item.text().strip()

    def _apply_auto_height(self, rows: int) -> None:
        """按行数收缩高度，避免少行表格底部出现大片空白。"""
        visible = min(max(rows, 1), 6) if rows else 3
        self.setFixedHeight(self._header_height + self._row_height * visible + 2)

    def _resolve_alignments(
        self,
        rows: Sequence[Sequence[Any]],
    ) -> list[Qt.AlignmentFlag]:
        """按显式配置或数据内容解析对齐方式。"""
        alignments: list[Qt.AlignmentFlag] = []
        for index, column in enumerate(self._columns):
            if column.align is not None:
                horizontal = column.align
            elif _is_numeric_column(rows, index):
                horizontal = Qt.AlignmentFlag.AlignRight
            else:
                horizontal = Qt.AlignmentFlag.AlignLeft
            align = horizontal | Qt.AlignmentFlag.AlignVCenter
            alignments.append(align)
            self._set_header_alignment(index, horizontal)
        return alignments

    def _set_header_alignment(
        self,
        index: int,
        align: Qt.AlignmentFlag,
    ) -> None:
        """同步表头与数据列的水平对齐。"""
        item = self.horizontalHeaderItem(index)
        if item is not None:
            item.setTextAlignment(align | Qt.AlignmentFlag.AlignVCenter)

    def _realign_rows(self) -> None:
        """列配置变化后重新对齐已有行。"""
        rows = [
            [
                self.item(row, column).text() if self.item(row, column) else ""
                for column in range(self.columnCount())
            ]
            for row in range(self.rowCount())
        ]
        alignments = self._resolve_alignments(rows)
        self._resolved_alignments = alignments
        for row in range(self.rowCount()):
            for column in range(self.columnCount()):
                item = self.item(row, column)
                if item is not None:
                    item.setTextAlignment(alignments[column])


def _normalize_columns(columns: Sequence[str | Column]) -> list[Column]:
    """把字符串表头转换为默认列配置。"""
    return [item if isinstance(item, Column) else Column(str(item)) for item in columns]


def _is_numeric_column(rows: Sequence[Sequence[Any]], column: int) -> bool:
    """根据数据内容判断是否为数字/金额列。"""
    seen = False
    for row in rows:
        if column >= len(row):
            continue
        value = row[column]
        if value is None:
            continue
        text = str(value).strip()
        if text in {"", "--", "—", "-"}:
            continue
        seen = True
        cleaned = text.replace(",", "").replace(" ", "").rstrip("%")
        if cleaned.startswith("+"):
            cleaned = cleaned[1:]
        try:
            Decimal(cleaned)
        except (InvalidOperation, ValueError):
            return False
    return seen


def _wrap_long_text(text: str, limit: int = 64) -> str:
    """为无空格的超长文本（URL/堆栈）插入换行，避免提示框超出屏幕。"""
    if " " in text or "\n" in text or len(text) <= limit:
        return text
    return "\n".join(text[index : index + limit] for index in range(0, len(text), limit))


__all__ = [
    "COMPACT_ROW_HEIGHT",
    "MIN_ROW_HEIGHT",
    "ROW_HEIGHT",
    "Column",
    "DataTable",
]
