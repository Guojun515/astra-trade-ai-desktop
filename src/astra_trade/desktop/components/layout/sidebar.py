"""左侧导航栏：品牌、分组导航与后台状态。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from astra_trade import __version__
from astra_trade.desktop.styles.icons import logo_pixmap, make_icon
from astra_trade.desktop.styles.tokens import ThemeTokens

# 展开 / 收起时的宽度（px）：收起后只留图标与状态灯。
_EXPANDED_WIDTH = 236
_COLLAPSED_WIDTH = 64


class _BrandWidget(QWidget):
    """品牌区：整块可点击，用于切换导航栏收起/展开。"""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        """创建品牌区并启用手型光标。"""
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """左键点击品牌区发出 clicked；其余按键交给基类。"""
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class Sidebar(QFrame):
    """分组导航 + 底部后台状态，可收起为图标栏。"""

    page_selected = Signal(str)
    # 用户手动切换收起状态时发出，供主窗口持久化到 ui 设置。
    collapsed_changed = Signal(bool)

    GROUPS: ClassVar[tuple[tuple[str, tuple[str, ...]], ...]] = (
        ("总览", ("dashboard", "market")),
        ("交易", ("signals", "ai_agent", "strategy", "trading")),
        ("审计", ("trade_logs", "ai_logs")),
        (
            "配置",
            (
                "exchange",
                "llm",
                "agent_config",
                "sentiment_config",
                "signal_config",
                "risk",
                "settings",
            ),
        ),
    )
    ICONS: ClassVar[dict[str, str]] = {
        "dashboard": "dashboard",
        "market": "chart",
        "ai_agent": "chat",
        "signals": "spark",
        "strategy": "layers",
        "trading": "swap",
        "trade_logs": "log",
        "ai_logs": "audit",
        "risk": "shield",
        "exchange": "bank",
        "llm": "spark",
        "agent_config": "bot",
        "sentiment_config": "bell",
        "signal_config": "sliders",
        "settings": "sliders",
    }

    def __init__(
        self,
        pages: Sequence[tuple[str, str]],
        tokens: ThemeTokens,
        parent: QWidget | None = None,
    ) -> None:
        """创建侧边栏。

        Args:
            pages: ``(page_id, label)`` 列表。
            tokens: 主题颜色。
            parent: 父窗口。
        """
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(_EXPANDED_WIDTH)
        self._tokens = tokens
        self._buttons: dict[str, QPushButton] = {}
        self._page_labels: dict[str, str] = dict(pages)
        self._section_labels: list[QLabel] = []
        self._collapsed = False
        self._backend_status = "offline"
        self._backend_text = "后台未连接"
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 18, 14, 14)
        layout.setSpacing(10)
        self._layout = layout

        layout.addWidget(self._build_brand())
        layout.addWidget(self._divider())

        labels = dict(pages)
        nav = QVBoxLayout()
        nav.setContentsMargins(0, 0, 0, 0)
        nav.setSpacing(2)
        placed: set[str] = set()
        for section, page_ids in self.GROUPS:
            available = [page_id for page_id in page_ids if page_id in labels]
            if not available:
                continue
            nav.addSpacing(4)
            section_label = QLabel(section, self)
            section_label.setObjectName("NavSection")
            nav.addWidget(section_label)
            self._section_labels.append(section_label)
            for page_id in available:
                nav.addWidget(self._nav_button(page_id, labels[page_id]))
                placed.add(page_id)
        leftovers = [page_id for page_id in labels if page_id not in placed]
        if leftovers:
            nav.addSpacing(4)
            section_label = QLabel("其他", self)
            section_label.setObjectName("NavSection")
            nav.addWidget(section_label)
            self._section_labels.append(section_label)
            for page_id in leftovers:
                nav.addWidget(self._nav_button(page_id, labels[page_id]))
        layout.addLayout(nav)
        layout.addStretch(1)
        layout.addWidget(self._build_status())

    def _build_brand(self) -> QWidget:
        """品牌区：Logo + 名称，整块可点击切换收起/展开。"""
        brand = _BrandWidget(self)
        self._brand = brand
        brand.clicked.connect(self.toggle_collapsed)
        brand.setToolTip("收起导航栏")
        row = QHBoxLayout(brand)
        row.setContentsMargins(4, 0, 4, 0)
        row.setSpacing(10)
        self._brand_row = row

        logo = QLabel(brand)
        self._logo = logo
        logo.setPixmap(
            logo_pixmap(34, accent=self._tokens.accent, accent_hover=self._tokens.accent_hover)
        )
        logo.setFixedSize(34, 34)
        row.addWidget(logo)

        text = QWidget(brand)
        self._brand_text = text
        text_box = QVBoxLayout(text)
        text_box.setContentsMargins(0, 0, 0, 0)
        text_box.setSpacing(1)
        name = QLabel("AstraTrade", text)
        name.setObjectName("BrandName")
        tag = QLabel("AI TRADING TERMINAL", text)
        tag.setObjectName("BrandTag")
        text_box.addWidget(name)
        text_box.addWidget(tag)
        row.addWidget(text)
        row.addStretch(1)
        collapse_hint = QLabel(brand)
        self._collapse_hint = collapse_hint
        collapse_hint.setPixmap(make_icon("collapse", self._tokens.muted, size=15).pixmap(15, 15))
        collapse_hint.setFixedSize(16, 16)
        row.addWidget(collapse_hint)
        return brand

    def _divider(self) -> QFrame:
        """水平分割线。"""
        line = QFrame(self)
        line.setObjectName("HLine")
        line.setFixedHeight(1)
        return line

    def _nav_button(self, page_id: str, label: str) -> QPushButton:
        """创建一个导航按钮。"""
        button = QPushButton(label, self)
        button.setObjectName("NavButton")
        button.setCheckable(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFixedHeight(34)
        button.setIconSize(QSize(18, 18))
        icon_name = self.ICONS.get(page_id)
        if icon_name is not None:
            button.setIcon(
                make_icon(
                    icon_name,
                    self._tokens.muted,
                    size=18,
                    selected_color=self._tokens.accent,
                )
            )
        button.clicked.connect(
            lambda _checked=False, current=page_id: self.page_selected.emit(current)
        )
        self._group.addButton(button)
        self._buttons[page_id] = button
        return button

    def _build_status(self) -> QWidget:
        """底部后台状态卡片。"""
        card = QFrame(self)
        card.setObjectName("SidebarStatus")
        self._status_card = card
        box = QVBoxLayout(card)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(4)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.status_dot = QLabel("●", card)
        self.status_dot.setStyleSheet(
            f"color: {self._tokens.status_color('offline')}; font-size: 10px;"
        )
        self.status_label = QLabel("后台未连接", card)
        self.status_label.setObjectName("Muted")
        row.addWidget(self.status_dot)
        row.addWidget(self.status_label)
        row.addStretch(1)
        box.addLayout(row)

        self.version_label = QLabel(f"v{__version__} · 本地服务", card)
        self.version_label.setObjectName("Muted")
        box.addWidget(self.version_label)
        return card

    def select(self, page_id: str) -> None:
        """按页面 ID 选中并通知页面切换。"""
        button = self._buttons.get(page_id)
        if button is not None and not button.isChecked():
            button.setChecked(True)
            self.page_selected.emit(page_id)

    def is_collapsed(self) -> bool:
        """当前是否处于收起（仅图标）状态。"""
        return self._collapsed

    def toggle_collapsed(self) -> None:
        """用户点击收起/展开按钮。"""
        self.set_collapsed(not self._collapsed, notify=True)

    def set_collapsed(self, collapsed: bool, *, notify: bool = False) -> None:
        """收起或展开导航栏。

        Args:
            collapsed: ``True`` 时只保留图标与状态灯，宽度缩到 64px。
            notify: 是否发出 :attr:`collapsed_changed`；启动时回填设置不通知。
        """
        collapsed = bool(collapsed)
        changed = collapsed != self._collapsed
        self._collapsed = collapsed
        self.setFixedWidth(_COLLAPSED_WIDTH if collapsed else _EXPANDED_WIDTH)
        # 收起后左右留白更小，给图标腾出居中空间。
        margins = (8, 18, 8, 14) if collapsed else (14, 18, 14, 14)
        self._layout.setContentsMargins(*margins)
        self._brand_text.setVisible(not collapsed)
        self._collapse_hint.setVisible(not collapsed)
        # 收起后品牌区只剩 Logo，收紧内边距让它水平居中。
        if collapsed:
            self._brand_row.setContentsMargins(7, 0, 7, 0)
        else:
            self._brand_row.setContentsMargins(4, 0, 4, 0)
        for label in self._section_labels:
            label.setVisible(not collapsed)
        for page_id, button in self._buttons.items():
            label = self._page_labels.get(page_id, page_id)
            button.setText("" if collapsed else label)
            button.setToolTip(label if collapsed else "")
            # 收起时文字为空，需要显式居中，否则图标会贴在左侧内边距上。
            button.setStyleSheet("padding: 9px 0; text-align: center;" if collapsed else "")
        self._brand.setToolTip("展开导航栏" if collapsed else "收起导航栏")
        self.status_label.setVisible(not collapsed)
        self.version_label.setVisible(not collapsed)
        self._status_card.setToolTip("" if collapsed else self._backend_text)
        if changed and notify:
            self.collapsed_changed.emit(collapsed)

    def set_backend_status(self, status: str, text: str) -> None:
        """更新底部后台状态灯。"""
        self._backend_status = status
        self._backend_text = text
        color = self._tokens.status_color(status)
        self.status_dot.setStyleSheet(f"color: {color}; font-size: 10px;")
        self.status_label.setText(text)
        self._status_card.setToolTip("" if self._collapsed else text)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后更新 Logo、导航图标与状态色。"""
        self._tokens = tokens
        self._logo.setPixmap(
            logo_pixmap(34, accent=tokens.accent, accent_hover=tokens.accent_hover)
        )
        for page_id, button in self._buttons.items():
            icon_name = self.ICONS.get(page_id)
            if icon_name is not None:
                button.setIcon(
                    make_icon(
                        icon_name,
                        tokens.muted,
                        size=18,
                        selected_color=tokens.accent,
                    )
                )
        self._collapse_hint.setPixmap(make_icon("collapse", tokens.muted, size=15).pixmap(15, 15))
        self.set_backend_status(self._backend_status, self._backend_text)

    def section_of(self, page_id: str) -> str:
        """返回页面所属的侧边栏分组名称。"""
        for section, page_ids in self.GROUPS:
            if page_id in page_ids:
                return section
        return "其他"


__all__ = ["Sidebar"]
