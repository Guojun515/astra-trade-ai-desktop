"""独立「舆情配置」页面（全局级：免费舆情数据源开关、采集周期、Key、预算与保留天数）。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QWidget

from astra_trade.desktop.api.api_client import BackendApiClient
from astra_trade.desktop.components.common.loading import LoadingButton
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.views.base import BasePage
from astra_trade.desktop.views.config.agent_config.agent_sentiment_tab import AgentSentimentTab


class SentimentConfigPage(BasePage):
    """全局舆情与免费数据源管理页面。"""

    account_scoped = False

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建舆情配置页面。"""
        super().__init__(
            "舆情配置",
            "管理全局免费舆情数据源开关、采集周期、加密 API Key、预算与数据保留天数。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        refresh = LoadingButton("刷新", self, color=tokens.muted)
        refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh.setIcon(make_icon("refresh", tokens.muted, size=15))
        refresh.setIconSize(QSize(15, 15))
        refresh.clicked.connect(self._refresh_with_loading)
        self.register_refresh_button(refresh)
        self.add_header_action(refresh)

        self.sentiment_tab = AgentSentimentTab(context, self)
        self.content.addWidget(self.sentiment_tab, 1)

    def fetch_data(self, client: BackendApiClient) -> list[dict[str, Any]]:
        """后台读取舆情数据源列表。"""
        try:
            items = client.intel_sources()
        except Exception:
            return []
        return list(items) if isinstance(items, list) else []

    def apply_data(self, data: Any) -> None:
        """回填舆情数据源配置。"""
        if isinstance(data, list) and data:
            self.sentiment_tab._apply_sources(data)


__all__ = ["SentimentConfigPage"]
