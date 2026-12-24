"""对话消息结构化卡片组件：响应式工具网格、研判报告卡、表格预览卡与导出文件卡。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QResizeEvent
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QLayoutItem,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.chat.markdown_renderer import render_markdown_html
from astra_trade.desktop.styles.theme_manager import current_theme_tokens
from astra_trade.desktop.styles.tokens import ThemeTokens


class FlowLayout(QLayout):
    """轻量自适应换行布局，避免多枚附件/标签横向溢出产生滚动条。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        h_spacing: int = 6,
        v_spacing: int = 6,
    ) -> None:
        """创建流式换行布局。"""
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._h_space = h_spacing
        self._v_space = v_spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item: QLayoutItem) -> None:
        """添加布局项。"""
        self._items.append(item)

    def count(self) -> int:
        """返回布局项数量。"""
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        """按索引返回布局项。"""
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> QLayoutItem | None:
        """移除并返回指定索引布局项。"""
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        """不主动在任意方向拉伸。"""
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        """高度依赖可用宽度换行计算。"""
        return True

    def heightForWidth(self, width: int) -> int:
        """计算给定宽度下的布局总高度。"""
        return self._do_layout(QRect(0, 0, max(1, width), 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        """应用换行几何排布。"""
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        """返回建议尺寸。"""
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        """返回最小包络尺寸。"""
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(
            margins.left(), margins.top(), -margins.right(), -margins.bottom()
        )
        x = effective.x()
        y = effective.y()
        line_height = 0
        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width()
            if next_x > effective.right() + 1 and line_height > 0:
                x = effective.x()
                y += line_height + self._v_space
                next_x = x + hint.width()
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x + self._h_space
            line_height = max(line_height, hint.height())
        return y + line_height - rect.y() + margins.bottom()


class _ResponsiveChipGrid(QWidget):
    """宽屏 4 列、中屏 3 列、窄屏 2 列（极窄 1 列）的等宽自适应工具网格。"""

    def __init__(self, widgets: list[QWidget], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._widgets = list(widgets)
        self._current_cols = 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(8)
        self._grid.setVerticalSpacing(6)
        self._relayout(self._cols_for_width(self.width() or 760))

    @staticmethod
    def _cols_for_width(width: int) -> int:
        if width >= 720:
            return 4
        if width >= 520:
            return 3
        if width >= 340:
            return 2
        return 1

    def column_count(self) -> int:
        """当前排布列数。"""
        return self._current_cols

    def add_widget(self, widget: QWidget) -> None:
        """增量追加单个工具胶囊到下一个网格槽位，绝不销毁已有按钮。"""
        idx = len(self._widgets)
        self._widgets.append(widget)
        cols = self._current_cols or self._cols_for_width(self.width() or 760)
        self._current_cols = cols
        for col in range(4):
            self._grid.setColumnStretch(col, 1 if col < cols else 0)
        r, c = divmod(idx, cols)
        self._grid.addWidget(widget, r, c)

    def _relayout(self, cols: int) -> None:
        if cols == self._current_cols or not self._widgets:
            return
        self._current_cols = cols
        while self._grid.count():
            self._grid.takeAt(0)
        for col in range(4):
            self._grid.setColumnStretch(col, 1 if col < cols else 0)
        for idx, widget in enumerate(self._widgets):
            r, c = divmod(idx, cols)
            self._grid.addWidget(widget, r, c)

    def resizeEvent(self, event: QResizeEvent) -> None:
        """窗口缩放时动态重排列数。"""
        super().resizeEvent(event)
        self._relayout(self._cols_for_width(event.size().width()))


class ToolCallChips(QWidget):
    """以响应式 4/3/2 列胶囊网格展示工具调用状态与耗时，点击胶囊可展开详情。"""

    def __init__(self, tool_calls: list[dict[str, Any]], parent: QWidget | None = None) -> None:
        """创建工具调用标签组。"""
        super().__init__(parent)
        self._records = list(tool_calls)
        self._buttons: list[QPushButton] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        for idx, item in enumerate(self._records):
            chip = QPushButton(self)
            chip.setObjectName("ChatToolChip")
            chip.setCheckable(True)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self._apply_chip_state(chip, item)
            chip.clicked.connect(lambda checked, i=idx: self._toggle_detail(i, checked))
            self._buttons.append(chip)

        self.grid_widget = _ResponsiveChipGrid(self._buttons, self)
        outer.addWidget(self.grid_widget)

        self.detail_frame = QFrame(self)
        self.detail_frame.setObjectName("ChatToolDetail")
        detail_layout = QVBoxLayout(self.detail_frame)
        detail_layout.setContentsMargins(10, 8, 10, 8)
        detail_layout.setSpacing(4)
        self.detail_title = QLabel("", self.detail_frame)
        self.detail_title.setObjectName("ChatToolDetailTitle")
        self.detail_body = QLabel("", self.detail_frame)
        self.detail_body.setObjectName("Muted")
        self.detail_body.setWordWrap(True)
        self.detail_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        detail_layout.addWidget(self.detail_title)
        detail_layout.addWidget(self.detail_body)
        self.detail_frame.hide()
        outer.addWidget(self.detail_frame)

    @staticmethod
    def _apply_chip_state(chip: QPushButton, item: dict[str, Any]) -> None:
        name = str(item.get("name") or "tool")
        status = str(item.get("status") or "ok")
        norm_status = status if status in {"ok", "running", "error"} else "error"
        latency = item.get("latency_ms")
        suffix = f" · {latency}ms" if latency not in (None, "") else ""
        dot = "●" if norm_status == "ok" else ("◐" if norm_status == "running" else "✕")
        text = f"{dot} {name}{suffix}"
        if chip.text() != text:
            chip.setText(text)
        if chip.property("status") != norm_status:
            chip.setProperty("status", norm_status)
            style = chip.style()
            if style is not None:
                style.unpolish(chip)
                style.polish(chip)
        err = str(item.get("error") or "").strip()
        if norm_status == "error" and err:
            chip.setToolTip(f"{name} 失败：{err}\n点击查看详情")
        elif norm_status == "ok":
            chip.setToolTip(f"{name} 成功 · 点击查看参数")
        else:
            chip.setToolTip(f"{name} 执行中…")

    def can_update_in_place(self, tool_calls: list[dict[str, Any]]) -> bool:
        """新列表不少于现有按钮时均支持原地更新 + 增量追加，彻底消除销毁重建闪烁。"""
        return len(tool_calls) >= len(self._buttons)

    def update_records(self, tool_calls: list[dict[str, Any]]) -> None:
        """原地更新已有工具胶囊，仅对新增工具增量创建按钮。"""
        self._records = list(tool_calls)
        existing_cnt = len(self._buttons)
        for chip, item in zip(self._buttons, self._records[:existing_cnt], strict=False):
            self._apply_chip_state(chip, item)
        for idx in range(existing_cnt, len(self._records)):
            chip = QPushButton(self)
            chip.setObjectName("ChatToolChip")
            chip.setCheckable(True)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self._apply_chip_state(chip, self._records[idx])
            chip.clicked.connect(lambda checked, i=idx: self._toggle_detail(i, checked))
            self._buttons.append(chip)
            self.grid_widget.add_widget(chip)

    def _toggle_detail(self, index: int, checked: bool) -> None:
        for i, btn in enumerate(self._buttons):
            if i != index:
                btn.setChecked(False)
        if not checked or index >= len(self._records):
            self.detail_frame.hide()
            return
        rec = self._records[index]
        name = str(rec.get("name") or "tool")
        status = str(rec.get("status") or "ok")
        latency = rec.get("latency_ms")
        status_text = {"ok": "成功", "running": "执行中", "error": "失败"}.get(status, status)
        lat_text = f" · {latency}ms" if latency not in (None, "") else ""
        self.detail_title.setText(f"{name} · {status_text}{lat_text}")
        lines: list[str] = []
        args = rec.get("arguments")
        if args:
            try:
                args_str = json.dumps(args, ensure_ascii=False)
            except TypeError:
                args_str = str(args)
            lines.append(f"参数：{args_str}")
        err = str(rec.get("error") or "").strip()
        if err:
            lines.append(f"错误：{err}")
        self.detail_body.setText("\n".join(lines) if lines else "无更多明细")
        self.detail_frame.show()


class _ResponsiveMetricGrid(QWidget):
    """研判核心指标宫格：宽屏 5 列平铺，窄屏自动折成 3/2 列。"""

    def __init__(self, cards: list[QWidget], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cards = list(cards)
        self._current_cols = 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(10)
        self._grid.setVerticalSpacing(10)
        self._relayout(self._cols_for_width(self.width() or 860))

    @staticmethod
    def _cols_for_width(width: int) -> int:
        if width >= 760:
            return 5
        if width >= 500:
            return 3
        if width >= 300:
            return 2
        return 1

    def column_count(self) -> int:
        """当前指标宫格列数。"""
        return self._current_cols

    def _relayout(self, cols: int) -> None:
        if cols == self._current_cols or not self._cards:
            return
        self._current_cols = cols
        while self._grid.count():
            self._grid.takeAt(0)
        for col in range(5):
            self._grid.setColumnStretch(col, 1 if col < cols else 0)
        for idx, card in enumerate(self._cards):
            r, c = divmod(idx, cols)
            self._grid.addWidget(card, r, c)

    def resizeEvent(self, event: QResizeEvent) -> None:
        """随容器宽度自适应折行。"""
        super().resizeEvent(event)
        self._relayout(self._cols_for_width(event.size().width()))


_SYMBOL_RE = re.compile(r"\b([A-Z]{2,8})[-/](USDT|USDC|USD)\b")


def extract_market_report_data(
    content: str,
    tool_calls: list[dict[str, Any]] | None = None,
    *,
    updated_at: str = "",
) -> dict[str, Any] | None:
    """从行情研判类回复文本中轻量提取结构化报告字段（无匹配时返回 ``None``）。"""
    text = (content or "").strip()
    if len(text) < 40:
        return None
    market_cues = ("ATR", "资金费率", "支撑", "阻力", "衍生品", "情绪", "趋势研判", "风控建议")
    cue_hits = sum(1 for kw in market_cues if kw.lower() in text.lower())
    if cue_hits < 2:
        return None

    symbol = ""
    sym_match = _SYMBOL_RE.search(text.upper())
    if sym_match:
        symbol = f"{sym_match.group(1)}/{sym_match.group(2)}"
    if not symbol and tool_calls:
        for tc in tool_calls:
            args = tc.get("arguments")
            if isinstance(args, dict) and args.get("symbol"):
                raw = str(args["symbol"]).upper().replace("-SWAP", "")
                symbol = raw.replace("-", "/") if "-" in raw else f"{raw}/USDT"
                break
    if not symbol:
        return None

    # 简单情绪识别
    sentiment_label = "中性震荡"
    sentiment_tone = "neutral"
    if any(k in text for k in ("偏多", "看多", "突破上行", "多头占优")):
        sentiment_label = "偏多"
        sentiment_tone = "danger"  # A股/项目规范红涨绿跌
    elif any(k in text for k in ("偏空", "看空", "跌破支撑", "空头占优")):
        sentiment_label = "偏空"
        sentiment_tone = "success"

    def _find_value(pattern: str, default: str = "—") -> str:
        m = re.search(pattern, text, flags=re.IGNORECASE)
        return m.group(1).strip() if m else default

    price = _find_value(r"(?:当前价格|现价|最新价|价格)[：:\s]*(\$?\d[\d,]*(?:\.\d+)?)")
    chg = _find_value(r"([+-]\d+(?:\.\d+)?%)")
    atr = _find_value(
        r"(?:1H|4H|1D)?\s*ATR(?!\s*(?:周期|倍数|period|timeframe|multiplier))"
        r"[^0-9\n]{0,10}(\$?\d[\d,]*(?:\.\d+)?)"
    )
    funding = _find_value(r"资金费率[：:\s]*([+-]?\d+(?:\.\d+)?%)")
    support = _find_value(r"支撑[位]?[：:\s]*(\$?\d[\d,]*(?:\.\d+)?)")
    resist = _find_value(r"阻力[位]?[：:\s]*(\$?\d[\d,]*(?:\.\d+)?)")
    # 只有真正解析到至少两个市场数值（且包含价格/支撑阻力/资金费率之一）才转研判卡；
    # 否则类似“账户/风控配置快照”提到 ATR、止损等词也会被误包装成全是 “—” 的报告卡。
    has_market_value = any(
        value != "—" for value in (price, funding, support, resist)
    )
    concrete_value_hits = sum(
        value != "—" for value in (price, chg, atr, funding, support, resist)
    )
    if concrete_value_hits < 2 or not has_market_value:
        return None
    sr_text = f"{support} / {resist}" if (support != "—" or resist != "—") else "—"

    metrics = [
        {
            "label": "当前价格与涨跌",
            "value": price,
            "sub": chg if chg != "—" else "实时行情",
            "tone": "danger"
            if chg.startswith("+")
            else ("success" if chg.startswith("-") else "neutral"),
        },
        {"label": "1H ATR", "value": atr, "sub": "波动率指标", "tone": "neutral"},
        {"label": "资金费率", "value": funding, "sub": "永续合约", "tone": "neutral"},
        {"label": "支撑 / 阻力位", "value": sr_text, "sub": "关键价位", "tone": "neutral"},
        {
            "label": "衍生品情绪",
            "value": sentiment_label,
            "sub": "综合研判",
            "tone": sentiment_tone,
        },
    ]

    # 按 Markdown 标题或关键段切分正文
    sections: list[dict[str, str]] = []
    heading_blocks = re.split(r"\n(?=#{1,3}\s+)", "\n" + text)
    for block in heading_blocks:
        cleaned = block.strip()
        if not cleaned:
            continue
        lines = cleaned.splitlines()
        head = lines[0].lstrip("#").strip() if lines[0].startswith("#") else ""
        body = "\n".join(lines[1:]).strip() if head else cleaned
        if not head:
            if any(k in body for k in ("趋势", "均线", "K线")):
                head = "趋势研判"
            elif any(k in body for k in ("资金费率", "持仓量", "情绪", "多空比")):
                head = "衍生品与情绪"
            elif any(k in body for k in ("建议", "风控", "止损", "网格")):
                head = "交易与风控建议"
            else:
                head = "分析摘要"
        icon = "📌"
        if any(k in head for k in ("趋势", "技术", "走势")):
            icon = "📈"
        elif any(k in head for k in ("衍生品", "情绪", "资金")):
            icon = "📊"
        elif any(k in head for k in ("风控", "建议", "策略", "操作")):
            icon = "🛡"
        sections.append({"icon": icon, "title": head, "body": body})

    return {
        "type": "report",
        "symbol": symbol,
        "title": f"{symbol} 实时研判分析报告",
        "updated_at": updated_at,
        "sentiment": sentiment_label,
        "sentiment_tone": sentiment_tone,
        "metrics": metrics,
        "sections": sections[:6],
        "raw_markdown": text,
    }


class MarketReportCard(QFrame):
    """全宽白色结构化行情研判报告卡片。"""

    action_requested = Signal(str, dict)

    def __init__(
        self,
        data: dict[str, Any],
        parent: QWidget | None = None,
        *,
        tokens: ThemeTokens | None = None,
    ) -> None:
        """创建研判报告卡片。"""
        super().__init__(parent)
        self._data = dict(data)
        self._tokens = tokens
        self._section_labels: list[tuple[QLabel, str]] = []
        self.setObjectName("ChatReportCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(12)

        # 头部：标题 + 更新时间 + 情绪徽章
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(10)
        title_lbl = QLabel(str(data.get("title") or "实时研判分析报告"), self)
        title_lbl.setObjectName("ReportTitle")
        header.addWidget(title_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        updated = str(data.get("updated_at") or "").strip()
        if updated:
            time_lbl = QLabel(f"更新于 {updated}", self)
            time_lbl.setObjectName("Muted")
            header.addWidget(time_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addStretch(1)
        sentiment = str(data.get("sentiment") or "").strip()
        if sentiment:
            sent_lbl = QLabel(sentiment, self)
            sent_lbl.setObjectName("ReportSentimentPill")
            sent_lbl.setProperty("tone", str(data.get("sentiment_tone") or "neutral"))
            header.addWidget(sent_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(header)

        # 核心指标宫格（宽屏 5 列，窄屏 3/2 列）
        raw_metrics = list(data.get("metrics") or [])
        if raw_metrics:
            metric_widgets: list[QWidget] = []
            for m in raw_metrics[:5]:
                tile = QFrame(self)
                tile.setObjectName("ReportMetricTile")
                t_layout = QVBoxLayout(tile)
                t_layout.setContentsMargins(12, 10, 12, 10)
                t_layout.setSpacing(3)
                k_lbl = QLabel(str(m.get("label") or ""), tile)
                k_lbl.setObjectName("ReportMetricLabel")
                v_lbl = QLabel(str(m.get("value") or "—"), tile)
                v_lbl.setObjectName("ReportMetricValue")
                v_lbl.setProperty("tone", str(m.get("tone") or "neutral"))
                v_lbl.setWordWrap(True)
                s_lbl = QLabel(str(m.get("sub") or ""), tile)
                s_lbl.setObjectName("ReportMetricSub")
                t_layout.addWidget(k_lbl)
                t_layout.addWidget(v_lbl)
                t_layout.addWidget(s_lbl)
                metric_widgets.append(tile)
            self.metric_grid = _ResponsiveMetricGrid(metric_widgets, self)
            root.addWidget(self.metric_grid)

        # 分点研判正文（统一走 Markdown 富文本排版，避免 Qt MarkdownText 行距过密）
        sections = list(data.get("sections") or [])
        for sec in sections:
            sec_box = QFrame(self)
            sec_box.setObjectName("ReportSectionBox")
            sb_layout = QVBoxLayout(sec_box)
            sb_layout.setContentsMargins(0, 2, 0, 0)
            sb_layout.setSpacing(4)
            icon = str(sec.get("icon") or "•")
            stitle = str(sec.get("title") or "")
            h_lbl = QLabel(f"{icon}  {stitle}" if icon else stitle, sec_box)
            h_lbl.setObjectName("ReportSectionTitle")
            b_lbl = QLabel(sec_box)
            b_lbl.setObjectName("ChatBody")
            b_lbl.setWordWrap(True)
            b_lbl.setMinimumWidth(0)
            b_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            b_lbl.setTextFormat(Qt.TextFormat.RichText)
            b_lbl.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
                | Qt.TextInteractionFlag.LinksAccessibleByMouse
            )
            b_lbl.setOpenExternalLinks(True)
            body_text = str(sec.get("body") or "")
            b_lbl.setText(render_markdown_html(body_text, self._resolve_tokens()))
            self._section_labels.append((b_lbl, body_text))
            sb_layout.addWidget(h_lbl)
            sb_layout.addWidget(b_lbl)
            root.addWidget(sec_box)

        # 底部快捷操作栏
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 4, 0, 0)
        footer.setSpacing(8)
        actions = (
            ("create_grid", "生成网格策略", "Primary"),
            ("watch", "加入观察", "ReportActionBtn"),
            ("alert", "触发预警", "ReportActionBtn"),
            ("export_report", "导出完整报告", "ReportActionBtn"),
        )
        for key, label, obj_name in actions:
            btn = QPushButton(label, self)
            btn.setObjectName(obj_name)
            btn.setProperty("compact", "true")
            btn.setFixedHeight(30)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=key: self.action_requested.emit(k, self._data))
            footer.addWidget(btn)
        footer.addStretch(1)
        root.addLayout(footer)

    def _resolve_tokens(self) -> ThemeTokens:
        """返回当前渲染使用的主题令牌。"""
        return self._tokens if self._tokens is not None else current_theme_tokens()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后按新令牌重渲染各章节 Markdown 正文。"""
        self._tokens = tokens
        for label, body_text in self._section_labels:
            if body_text:
                label.setText(render_markdown_html(body_text, tokens))


class TableCard(QFrame):
    """结构化表格预览卡片（默认折叠为摘要行，点击按需创建 ``QTableWidget`` 避免卡顿）。"""

    def __init__(
        self,
        title: str,
        rows: list[dict[str, Any]],
        parent: QWidget | None = None,
    ) -> None:
        """创建表格卡片。"""
        super().__init__(parent)
        self.setObjectName("SubCard")
        self._rows = list(rows)
        self._table: QTableWidget | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 7, 10, 7)
        layout.setSpacing(6)
        self._layout = layout

        hdr_row = QHBoxLayout()
        hdr_row.setContentsMargins(0, 0, 0, 0)
        hdr_row.setSpacing(8)
        header = QLabel(f"{title}（共 {len(rows)} 行）", self)
        header.setObjectName("Muted")
        self.toggle_btn = QPushButton("展开预览 ▾", self)
        self.toggle_btn.setObjectName("Ghost")
        self.toggle_btn.setCheckable(True)
        self.toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_btn.toggled.connect(self._toggle_table)
        hdr_row.addWidget(header, 1)
        hdr_row.addWidget(self.toggle_btn, 0)
        layout.addLayout(hdr_row)

    def _toggle_table(self, checked: bool) -> None:
        if checked and self._table is None and self._rows:
            columns = list(self._rows[0].keys())[:8]
            preview = self._rows[:10]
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
            self._table = table
            self._layout.addWidget(table)
        if self._table is not None:
            self._table.setVisible(checked)
        self.toggle_btn.setText("收起预览 ▴" if checked else "展开预览 ▾")


class FileCard(QFrame):
    """导出产物或附件文件卡片，支持直接打开、下载（另存为）或定位所在目录。"""

    def __init__(self, meta: dict[str, Any], parent: QWidget | None = None) -> None:
        """创建文件卡片。"""
        super().__init__(parent)
        self.setObjectName("SubCard")
        self.setMinimumWidth(0)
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
        name_lbl.setMinimumWidth(0)
        name_lbl.setWordWrap(True)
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
        sub_lbl.setMinimumWidth(0)
        sub_lbl.setWordWrap(True)
        if self._file_path:
            sub_lbl.setToolTip(self._file_path)
        info.addWidget(sub_lbl)
        row.addLayout(info, 1)

        if self._file_path:
            open_btn = QPushButton("打开", self)
            open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            open_btn.clicked.connect(self._open_file)
            download_btn = QPushButton("下载", self)
            download_btn.setObjectName("Ghost")
            download_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            download_btn.clicked.connect(self._download_file)
            folder_btn = QPushButton("目录", self)
            folder_btn.setObjectName("Ghost")
            folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            folder_btn.clicked.connect(self._open_folder)
            row.addWidget(open_btn)
            row.addWidget(download_btn)
            row.addWidget(folder_btn)

    def _open_file(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        src = Path(self._file_path)
        if src.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(src)))
        else:
            QMessageBox.warning(self, "文件不存在", f"未找到文件：{self._file_path}")

    def _download_file(self) -> None:
        import shutil

        from PySide6.QtWidgets import QFileDialog, QMessageBox

        src = Path(self._file_path)
        if not src.exists():
            QMessageBox.warning(self, "文件不存在", f"未找到文件：{self._file_path}")
            return
        ext = src.suffix.lower()
        filt = (
            f"{ext.lstrip('.').upper()} 文件 (*{ext});;所有文件 (*.*)" if ext else "所有文件 (*.*)"
        )
        dest, _ = QFileDialog.getSaveFileName(self, "另存为", src.name, filt)
        if not dest:
            return
        try:
            shutil.copy2(src, dest)
        except OSError as exc:
            QMessageBox.warning(self, "保存失败", f"复制文件失败：{exc}")

    def _open_folder(self) -> None:
        parent = Path(self._file_path).parent
        if parent.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(parent)))


__all__ = [
    "FileCard",
    "FlowLayout",
    "MarketReportCard",
    "TableCard",
    "ToolCallChips",
    "extract_market_report_data",
]
