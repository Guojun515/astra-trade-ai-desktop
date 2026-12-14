"""行情 WebSocket 线程生命周期回归测试。"""

from __future__ import annotations

import importlib.util

import pytest

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)


def test_emits_are_ignored_after_qt_object_deleted() -> None:
    """窗口先于后台线程销毁时，emit 不得抛 RuntimeError。"""
    import shiboken6
    from PySide6.QtWidgets import QApplication

    from astra_trade.apps.desktop.services.market_ws import MarketWebSocketThread

    app = QApplication.instance() or QApplication([])
    ws = MarketWebSocketThread("http://127.0.0.1:1", "token")
    events: list[dict[str, object]] = []
    ws.event_received.connect(events.append)

    # 对象有效时正常投递。
    ws._emit_event({"channel": "ticker"})
    assert events == [{"channel": "ticker"}]

    # 模拟窗口销毁：C++ 对象被删除，Python 包装仍被后台线程持有。
    shiboken6.delete(ws)
    assert shiboken6.isValid(ws) is False

    # 信号源已删除，投递必须静默丢弃而不是抛异常。
    ws._emit_event({"channel": "ticker"})
    ws._emit_connection(False, "boom")
    assert events == [{"channel": "ticker"}]
    app.processEvents()


def test_stop_marks_signal_source_unavailable() -> None:
    """请求停止后线程不再被视为可发送状态，但对象本身仍然有效。"""
    import shiboken6
    from PySide6.QtWidgets import QApplication

    from astra_trade.apps.desktop.services.market_ws import MarketWebSocketThread

    app = QApplication.instance() or QApplication([])
    ws = MarketWebSocketThread("http://127.0.0.1:1", "token")
    assert ws._is_alive() is True

    ws.stop()
    assert ws._is_alive() is False
    assert shiboken6.isValid(ws) is True
    app.processEvents()
