"""行情中心底部联动看盘板块：舆情简报、衍生品情绪曲线与实时动态流。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.api.api_client import SupervisorApiClient
from astra_trade.desktop.components.common.empty_state import EmptyStateWidget
from astra_trade.desktop.components.common.event_log import EventLogPanel
from astra_trade.desktop.components.common.message_dialog import MessageDialog
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.segmented_control import SegmentedControl
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.underline_tabs import UnderlineTabs
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.tokens import ThemeTokens

_PANEL_TABS = ("舆情与简报", "衍生品情绪", "实时动态流")


class MarketSentimentPanel(Panel):
    """横跨行情中心底部的三页签联动板块。"""

    navigation_requested = Signal(str)
    summary_updated = Signal(dict)

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """初始化联动舆情板块。"""
        super().__init__("", "", parent, spacing=8)
        self.setMinimumHeight(130)
        self.context = context
        self._symbol = "BTC-USDT"
        self._news_scope = "symbol"  # symbol | market
        self._news_items: list[dict[str, Any]] = []

        self.tabs = UnderlineTabs(_PANEL_TABS, self)
        self.tabs.changed.connect(self._switch_tab)
        self.add_widget(self.tabs)

        self.stack = QStackedWidget(self)
        self.add_widget(self.stack, 1)

        self._build_sentiment_tab()
        self._build_derivatives_tab()
        self.event_log = EventLogPanel(context.theme.tokens, self.stack, fill_parent=True)
        self.event_log.set_collapsed(False)
        self.stack.addWidget(self.event_log)

    def _build_sentiment_tab(self) -> None:
        """页签 1：综合情绪态势简报 + 快讯流。"""
        page = QWidget(self.stack)
        layout = QHBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(14)

        brief_scroll = QScrollArea(page)
        brief_scroll.setWidgetResizable(True)
        brief_scroll.setFrameShape(QFrame.Shape.NoFrame)
        brief_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._brief_box = QWidget(brief_scroll)
        brief_layout = QVBoxLayout(self._brief_box)
        brief_layout.setContentsMargins(0, 0, 8, 0)
        brief_layout.setSpacing(8)
        top = QHBoxLayout()
        self.score_badge = StatusBadge("中性 · 0.00", "neutral", self._brief_box)
        self.fng_label = QLabel("F&G: -- (Data: Alternative.me)", self._brief_box)
        self.fng_label.setObjectName("Muted")
        self.fng_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.score_badge)
        top.addWidget(self.fng_label, 1)
        brief_layout.addLayout(top)

        self.narrative_label = QLabel(
            "暂无舆情态势简报，开启舆情引擎后将自动生成。", self._brief_box
        )
        self.narrative_label.setWordWrap(True)
        self.narrative_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        brief_layout.addWidget(self.narrative_label)

        self.freshness_label = QLabel("", self._brief_box)
        self.freshness_label.setObjectName("Muted")
        self.freshness_label.setWordWrap(True)
        self.freshness_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        brief_layout.addWidget(self.freshness_label)

        self.empty_intel = EmptyStateWidget(
            "舆情引擎未启用",
            "可在「Agent 配置 → 舆情与数据源」启用免费新闻与 F&G 采集",
            action_text="前往配置 →",
            parent=self._brief_box,
        )
        self.empty_intel.action_clicked.connect(
            lambda: self.navigation_requested.emit("agent_config")
        )
        self.empty_intel.hide()
        brief_layout.addWidget(self.empty_intel)
        brief_layout.addStretch(1)
        brief_scroll.setWidget(self._brief_box)
        layout.addWidget(brief_scroll, 4)

        news_box = QWidget(page)
        news_layout = QVBoxLayout(news_box)
        news_layout.setContentsMargins(0, 0, 0, 0)
        news_layout.setSpacing(6)
        news_hdr = QHBoxLayout()
        news_hdr.addWidget(QLabel("快讯摘要（点击查看 3 天内完整原文）", news_box), 1)
        self.news_scope_seg = SegmentedControl(["当前币种", "全市场"], news_box)
        self.news_scope_seg.changed.connect(self._on_news_scope_changed)
        news_hdr.addWidget(self.news_scope_seg)
        news_layout.addLayout(news_hdr)

        self.news_list = QListWidget(news_box)
        self.news_list.setMinimumHeight(50)
        self.news_list.setMaximumHeight(120)
        self.news_list.itemClicked.connect(self._open_news_detail)
        news_layout.addWidget(self.news_list, 1)
        layout.addWidget(news_box, 6)

        self.stack.addWidget(page)

    def _build_derivatives_tab(self) -> None:
        """页签 2：HTX 衍生品情绪指标汇总与历史曲线。"""
        page = QWidget(self.stack)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        hdr = QHBoxLayout()
        self.deriv_summary_label = QLabel("资金费率: --  ·  精英多空比: --  ·  OI: --", page)
        hdr.addWidget(self.deriv_summary_label, 1)
        self.deriv_refresh_btn = QPushButton("刷新衍生品", page)
        self.deriv_refresh_btn.setObjectName("Ghost")
        self.deriv_refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.deriv_refresh_btn.clicked.connect(self.refresh_data)
        hdr.addWidget(self.deriv_refresh_btn)
        layout.addLayout(hdr)

        self._deriv_chart_box = QWidget(page)
        self._deriv_chart_layout = QVBoxLayout(self._deriv_chart_box)
        self._deriv_chart_layout.setContentsMargins(0, 0, 0, 0)
        self._deriv_plot: Any = None
        try:
            import pyqtgraph as pg

            plot = pg.PlotWidget(self._deriv_chart_box)
            plot.setMinimumHeight(90)
            plot.showGrid(x=True, y=True, alpha=0.2)
            self._deriv_plot = plot
            self._deriv_chart_layout.addWidget(plot)
        except Exception:
            fallback = QLabel("安装 pyqtgraph 后可展示衍生品历史曲线", self._deriv_chart_box)
            fallback.setObjectName("Muted")
            self._deriv_chart_layout.addWidget(fallback)
        layout.addWidget(self._deriv_chart_box, 1)
        self.stack.addWidget(page)

    def _switch_tab(self, name: str) -> None:
        if name in _PANEL_TABS:
            self.stack.setCurrentIndex(_PANEL_TABS.index(name))

    def _on_news_scope_changed(self, value: str) -> None:
        self._news_scope = "symbol" if value == "当前币种" else "market"
        self._fetch_news()

    def set_symbol(self, symbol: str) -> None:
        """联动行情中心切换交易对。"""
        if symbol == self._symbol:
            return
        self._symbol = symbol
        self.refresh_data()

    def refresh_data(self) -> None:
        """异步刷新当前币种的舆情快照、快讯流与衍生品情绪。"""
        sym = self._symbol

        def _load(client: SupervisorApiClient) -> dict[str, Any]:
            snap_res = client.intel_snapshot(sym)
            deriv_res = client.market_derivatives(sym, metric="funding_rate", limit=120)
            return {"symbol": sym, "snapshot": snap_res, "derivatives": deriv_res}

        self.context.fetch_async(
            _load,
            self._apply_snapshot_and_deriv,
            lambda _msg: None,
        )
        self._fetch_news()

    def _fetch_news(self) -> None:
        sym = self._symbol if self._news_scope == "symbol" else None
        self.context.fetch_async(
            lambda client: client.intel_news(symbol=sym, limit=25),
            self._apply_news,
            lambda _msg: None,
        )

    def _apply_snapshot_and_deriv(self, data: dict[str, Any]) -> None:
        if data.get("symbol") != self._symbol:
            return
        snap_wrap = data.get("snapshot") or {}
        available = bool(snap_wrap.get("available", False))
        self.empty_intel.setVisible(not available)
        items = snap_wrap.get("items") or {}
        snap = items.get(self._symbol) if isinstance(items, dict) else None
        if isinstance(snap, dict):
            score = str(snap.get("composite_score") or "0")
            label = str(snap.get("label") or "中性")
            tone = "success" if "贪婪" in label else ("danger" if "恐惧" in label else "neutral")
            self.score_badge.setText(f"{label} · {score}")
            self.score_badge.set_tone(tone)
            comp = snap.get("components") or {}
            fng = comp.get("fng")
            self.fng_label.setText(
                f"F&G: {fng if fng is not None else '--'} (Data: Alternative.me)"
            )
            self.narrative_label.setText(
                str(snap.get("narrative") or "暂无高重要度事件，市场情绪平缓。")
            )
            freshness = snap.get("freshness") or {}
            self.freshness_label.setText(
                "数据源新鲜度：" + "  ".join(f"{k}={v}" for k, v in freshness.items())
                if freshness
                else ""
            )
            self.summary_updated.emit(
                {
                    "symbol": self._symbol,
                    "label": label,
                    "composite_score": score,
                    "fng": fng,
                    "funding_rate": comp.get("funding_rate"),
                    "elite_account_ls": comp.get("elite_account_ls"),
                }
            )

        deriv = data.get("derivatives") or {}
        summary = deriv.get("summary") or {}
        if isinstance(summary, dict):
            fr = summary.get("funding_rate") or "--"
            ls = summary.get("elite_account_ls") or "--"
            oi = summary.get("open_interest") or "--"
            self.deriv_summary_label.setText(
                f"{self._symbol}  资金费率: {fr}  ·  精英多空比: {ls}  ·  OI: {oi}"
            )
            if not isinstance(snap, dict):
                self.summary_updated.emit(
                    {
                        "symbol": self._symbol,
                        "funding_rate": summary.get("funding_rate"),
                        "elite_account_ls": summary.get("elite_account_ls"),
                    }
                )
        series = deriv.get("series") or []
        if self._deriv_plot is not None:
            self._deriv_plot.clear()
            if series:
                ys = [float(item.get("value") or 0.0) for item in series]
                xs = list(range(len(ys)))
                self._deriv_plot.plot(xs, ys, pen="#2563EB")

    def _apply_news(self, data: dict[str, Any]) -> None:
        self.news_list.clear()
        self._news_items = [item for item in (data.get("items") or []) if isinstance(item, dict)]
        for idx, item in enumerate(self._news_items):
            imp = int(item.get("importance") or 1)
            sent = str(item.get("sentiment") or "0")
            summary = str(item.get("ai_summary") or item.get("title") or "")
            ts_ms = int(item.get("published_at_ms") or 0)
            hhmm = datetime.fromtimestamp(ts_ms / 1000.0).strftime("%m-%d %H:%M") if ts_ms else "--"
            row = QListWidgetItem(f"[{hhmm}] [重要度:{imp} 情绪:{sent}] {summary}")
            row.setData(Qt.ItemDataRole.UserRole, idx)
            self.news_list.addItem(row)

    def _open_news_detail(self, item: QListWidgetItem) -> None:
        idx = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(idx, int) or not (0 <= idx < len(self._news_items)):
            return
        entry = self._news_items[idx]
        item_id = str(entry.get("item_id") or "")
        if not item_id:
            return
        self.context.fetch_async(
            lambda client: client.intel_news_detail(item_id),
            self._show_detail_dialog,
            lambda _msg: None,
        )

    def _show_detail_dialog(self, detail: dict[str, Any]) -> None:
        title = str(detail.get("title") or "新闻详情")
        ai_sum = str(detail.get("ai_summary") or "")
        url = str(detail.get("url") or "")
        if detail.get("content_expired"):
            body = "完整原文已超过 3 天保留期并自动清理。\n"
        else:
            body = str(detail.get("raw_content") or "")
        msg = f"AI 摘要：{ai_sum}\n\n原文内容：\n{body}\n\n来源链接：{url}"
        MessageDialog.info(self, title[:80], msg, self.context.theme.tokens)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """同步主题颜色到内嵌动态流。"""
        self.event_log.apply_theme(tokens)


__all__ = ["MarketSentimentPanel"]
