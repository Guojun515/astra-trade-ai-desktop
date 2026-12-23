"""T7 桌面端对话组件 offscreen 冒烟测试（含浅色/深色主题切换）。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from astra_trade.desktop.components.chat import (
    ActionCard,
    ChatDrawer,
    ChatView,
    FileCard,
    MessageBubble,
    TableCard,
)
from astra_trade.desktop.styles.theme_manager import ThemeManager, ThemeName


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_chat_view_streaming_cards_and_theme_switch() -> None:
    """验证流式事件、卡片渲染与浅色/深色主题切换。"""
    _ensure_app()
    theme = ThemeManager()
    view = ChatView()
    view.load_session(
        {
            "session_id": "cs_demo",
            "title": "BTC 复盘",
            "model_id": "deepseek-chat",
            "messages": [{"role": "user", "content": "导出明细"}],
            "attachments": [{"filename": "report.pdf"}],
        }
    )
    view.begin_streaming()
    view.handle_stream_event({"type": "reasoning", "text": "先检索数据"})
    view.handle_stream_event({"type": "delta", "text": "已完成导出。"})
    view.handle_stream_event({"type": "tool_start", "call_id": "t1", "name": "export_table"})
    view.handle_stream_event(
        {
            "type": "tool_end",
            "call_id": "t1",
            "name": "export_table",
            "status": "ok",
            "latency_ms": 12,
        }
    )
    view.handle_stream_event(
        {
            "type": "message_done",
            "message": {
                "content": "已完成导出。",
                "reasoning": "先检索数据",
                "tool_calls": [{"name": "export_table", "status": "ok", "latency_ms": 12}],
                "cards": [
                    {"type": "table", "title": "预览", "rows": [{"symbol": "BTC-USDT", "pnl": 10}]},
                    {
                        "type": "file",
                        "title": "明细",
                        "format": "xlsx",
                        "row_count": 10000,
                        "size_bytes": 4096,
                        "redacted": True,
                        "file_path": "",
                    },
                ],
                "model": "deepseek-chat",
                "prompt_tokens": 10,
                "completion_tokens": 20,
                "latency_ms": 300,
                "status": "done",
            },
        }
    )
    assert view.findChildren(TableCard)
    assert view.findChildren(FileCard)
    assert len(view.findChildren(MessageBubble)) == 2
    assert view.input_bar.send_btn.isHidden() is False or not view.input_bar._generating

    # 浅色 / 深色主题样式切换冒烟（仅作用于当前控件，避免污染进程级 QApplication）
    assert view.mode_combo.count() == 3
    view.set_permission_mode("auto", trade_env="live")
    assert view.live_auto_badge.isHidden() is False
    card = ActionCard(
        {
            "action_id": "act_1",
            "action_type": "propose_strategy",
            "risk_level": "L3",
            "trade_env": "live",
            "payload_hash": "abc",
            "external_context": True,
            "preview": {"old_value": "0.01", "new_value": "0.03", "diff_direction": "loosen"},
            "status": "pending",
        }
    )
    assert card.phrase_input.isHidden() is False
    drawer = ChatDrawer()
    drawer.deleteLater()
    card.deleteLater()

    prev_theme = theme.theme
    try:
        theme.set_theme(ThemeName.LIGHT)
        view.setStyleSheet(theme.stylesheet())
        theme.set_theme(ThemeName.DARK)
        view.setStyleSheet(theme.stylesheet())
    finally:
        theme.set_theme(prev_theme)
    view.deleteLater()
