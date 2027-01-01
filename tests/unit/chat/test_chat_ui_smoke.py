"""桌面端对话组件 offscreen 冒烟测试（全宽重构、工具网格、研判报告卡与主题切换）。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QInputMethodEvent, QPalette
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from astra_trade.desktop.components.chat import (
    ActionCard,
    ChatDrawer,
    ChatView,
    FileCard,
    MarketReportCard,
    MessageBubble,
    TableCard,
    ToolCallChips,
    extract_market_report_data,
)
from astra_trade.desktop.styles.theme_manager import ThemeManager, ThemeName


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_chat_view_streaming_cards_and_theme_switch() -> None:
    """验证流式事件、顶栏操作组、工具网格、模型切换与浅/深色主题 QSS。"""
    _ensure_app()
    theme = ThemeManager()
    view = ChatView()
    view.load_session(
        {
            "session_id": "cs_demo",
            "title": "对BTC进行分析",
            "model_id": "deepseek-chat",
            "messages": [{"role": "user", "content": "导出明细"}],
            "attachments": [{"filename": "report.pdf"}],
        }
    )
    assert view.export_btn.text() == "导出报告"
    assert view.rename_btn.text() == "重命名"
    assert view.clear_btn.text() == "清除历史"
    assert "实时监控中" in view.status_pill.text()

    view.begin_streaming()
    view.handle_stream_event({"type": "reasoning", "text": "先检索数据"})
    view.handle_stream_event({"type": "delta", "text": "已完成导出。"})
    view.handle_stream_event({"type": "tool_start", "call_id": "t1", "name": "export_table"})
    first_chips_widget = view._streaming_bubble._tool_chips_widget  # type: ignore[union-attr]
    first_btn = first_chips_widget._buttons[0]
    # 新增工具 #2 时也绝不销毁已有胶囊 #1
    view.handle_stream_event({"type": "tool_start", "call_id": "t2", "name": "get_kline"})
    assert view._streaming_bubble._tool_chips_widget is first_chips_widget  # type: ignore[union-attr]
    assert first_chips_widget._buttons[0] is first_btn
    assert len(first_chips_widget._buttons) == 2
    view.handle_stream_event(
        {
            "type": "tool_end",
            "call_id": "t1",
            "name": "export_table",
            "status": "ok",
            "latency_ms": 12,
        }
    )
    assert view._streaming_bubble._tool_chips_widget is first_chips_widget  # type: ignore[union-attr]
    assert first_chips_widget._buttons[0] is first_btn
    assert view._streaming_bubble._reasoning_scroll.maximumHeight() <= 140  # type: ignore[union-attr]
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
    bubbles = view.findChildren(MessageBubble)
    assert view.findChildren(TableCard)
    assert view.findChildren(FileCard)
    assert len(bubbles) == 2
    # 思考与工具调用折叠面板
    ai_bubble = bubbles[1]
    assert "思考与工具调用 (1)" in ai_bubble.reasoning_toggle.text()
    assert "30 tokens" in ai_bubble.trace_meta_label.text()
    assert ai_bubble.trace_card.isHidden() is False
    ai_bubble.reasoning_toggle.click()
    assert ai_bubble._trace_body.isHidden() is True
    ai_bubble.reasoning_toggle.click()
    assert ai_bubble._trace_body.isHidden() is False

    # 无横向滚动条 + 三档权限提示联动
    assert view.scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert view.mode_combo.count() == 3
    view.set_permission_mode("read_only", trade_env="demo")
    assert "仅允许查询" in view.input_bar.hint_label.text()
    view.set_permission_mode("ask", trade_env="demo")
    assert "人工确认" in view.input_bar.hint_label.text()
    view.set_permission_mode("auto", trade_env="live")
    assert view.live_auto_badge.isHidden() is False
    assert "自动执行" in view.input_bar.hint_label.text()

    # 模型切换器填充与信号测试
    changed_models: list[str] = []
    view.model_changed.connect(changed_models.append)
    view.set_models(
        [
            {
                "model_id": "m_default",
                "label": "DeepSeek Chat",
                "provider_name": "DeepSeek",
                "model_name": "deepseek-chat",
                "enabled": True,
                "is_default": True,
            },
            {
                "model_id": "m_pro",
                "label": "Claude Sonnet",
                "provider_name": "Anthropic",
                "model_name": "claude-sonnet",
                "enabled": True,
                "is_default": False,
            },
            {
                "model_id": "m_off",
                "label": "Disabled Model",
                "enabled": False,
            },
        ]
    )
    # 保留会话历史里未出现在列表中的 model_id（"deepseek-chat"）不丢失，再显式刷新验证筛选
    assert view.model_combo.count() == 4
    view.set_models(
        [
            {
                "model_id": "m_default",
                "label": "DeepSeek Chat",
                "provider_name": "DeepSeek",
                "model_name": "deepseek-chat",
                "enabled": True,
                "is_default": True,
            },
            {
                "model_id": "m_pro",
                "label": "Claude Sonnet",
                "provider_name": "Anthropic",
                "model_name": "claude-sonnet",
                "enabled": True,
                "is_default": False,
            },
            {
                "model_id": "m_off",
                "label": "Disabled Model",
                "enabled": False,
            },
        ],
        selected_id="",
    )
    assert view.model_combo.count() == 3  # 跟随默认模型 + 2 个启用模型
    view.model_combo.setCurrentIndex(2)
    assert view.selected_model_id() == "m_pro"
    assert changed_models == ["m_pro"]

    # Skill 与 MCP 插件按钮、激活态同步及信号联动
    ext_changes: list[list[str]] = []
    view.active_skills_changed.connect(ext_changes.append)
    view.set_available_extensions(
        skills=[
            {
                "skill_id": "sk_1",
                "name": "btc-swing",
                "description": "BTC 波段分析模板",
                "enabled": True,
            },
            {"skill_id": "sk_2", "name": "disabled-skill", "enabled": False},
        ],
        plugins=[
            {"source_id": "mcp_1", "name": "tradingview", "transport": "stdio", "enabled": True},
        ],
    )
    assert view.input_bar.plugin_btn.text() == "插件 (1) ▾"
    view.input_bar._toggle_skill("sk_1", "btc-swing", True)
    assert view.input_bar.skill_btn.text() == "Skill (1) ▾"
    assert view.input_bar.active_skills() == ["sk_1"]
    assert ext_changes == [["sk_1"]]
    view.input_bar._toggle_skill("sk_1", "btc-swing", False)
    assert view.input_bar.skill_btn.text() == "Skill ▾"
    assert ext_changes[-1] == []

    # 中文 IME 预编辑期间隐藏占位提示，提交或取消后自动恢复
    editor = view.input_bar.editor
    assert editor.placeholderText() != ""
    QApplication.sendEvent(editor, QInputMethodEvent("zai'c", []))
    assert editor.placeholderText() == ""
    QApplication.sendEvent(editor, QInputMethodEvent("", []))
    assert editor.placeholderText() != ""

    # 工具胶囊响应式 4/3/2 列网格，且点击失败胶囊展开详情
    chips = ToolCallChips(
        [
            {
                "name": "get_market_data",
                "status": "error",
                "latency_ms": 928,
                "arguments": {"symbol": "BTC"},
                "error": "invalid-parameter",
            },
            {"name": "get_kline", "status": "ok", "latency_ms": 422},
            {"name": "calculate_atr", "status": "ok", "latency_ms": 310},
            {"name": "get_position", "status": "ok", "latency_ms": 18},
        ]
    )
    assert chips.grid_widget._cols_for_width(820) == 4
    assert chips.grid_widget._cols_for_width(580) == 3
    assert chips.grid_widget._cols_for_width(400) == 2
    assert chips.detail_frame.isHidden() is True
    chips._buttons[0].click()
    assert chips.detail_frame.isHidden() is False
    assert "invalid-parameter" in chips.detail_body.text()
    chips.deleteLater()

    # 行情研判回复自动渲染为结构化 5 列指标报告卡
    sample_md = (
        "## 趋势研判\n"
        "BTC-USDT 当前价格：$94,520 (+2.35%)，1H ATR 约 620，支撑位 92,000，阻力位 96,500，整体偏多。\n\n"
        "## 衍生品与情绪\n"
        "资金费率：+0.012%，多空比健康。\n\n"
        "## 交易与风控建议\n"
        "建议逢低分批网格布局，严格控制止损。"
    )
    report_data = extract_market_report_data(sample_md)
    assert report_data is not None
    assert report_data["symbol"] == "BTC/USDT"
    assert len(report_data["metrics"]) == 5
    report_card = MarketReportCard(report_data)
    section_labels = [
        lbl for lbl in report_card.findChildren(QLabel) if lbl.objectName() == "ChatBody"
    ]
    assert section_labels
    assert all(lbl.textFormat() == Qt.TextFormat.RichText for lbl in section_labels)
    assert "line-height:160%" in section_labels[0].text()
    assert report_card.metric_grid._cols_for_width(860) == 5
    assert report_card.metric_grid._cols_for_width(560) == 3
    assert report_card.metric_grid._cols_for_width(360) == 2
    fired: list[str] = []
    report_card.action_requested.connect(lambda k, _d: fired.append(k))
    report_card.deleteLater()

    # 账户/风控配置快照即便提到 ATR、止损、止盈，也不能误判成行情研判报告卡
    snapshot_md = (
        "环境已就绪，以下是当前快照：\n"
        "账户\n- 关联账户：测试账户（模拟盘）\n- 权益（equity）：500.00 USDT\n"
        "持仓与策略\n- 当前持仓：无\n\n"
        "**风控配置（risk）**\n"
        "- 最大杠杆：10x；单品种最大名义仓位 1000 USDT\n"
        "- ATR 周期（atr_timeframe）：1h；ATR 周期（atr_period）：14；ATR 倍数（atr_multiplier）：2.0\n"
        "- 强制止损开关：开启；允许交易开关：开\n"
        "- 止盈模式：AGENT；固定止盈距离：未设\n"
    )
    assert extract_market_report_data(snapshot_md) is None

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
        for target_theme in (ThemeName.LIGHT, ThemeName.DARK):
            theme.set_theme(target_theme)
            qss = theme.stylesheet()
            for selector in (
                "AgentSplitter",
                "ChatSessionRow",
                "ChatHeaderTitle",
                "ChatStatusPill",
                "ChatTraceCard",
                "ChatReportCard",
                "ReportMetricTile",
                "ChatUserBubble",
                "ChatAssistantBubble",
                "ChatComposer",
                "ComposerWarningPill",
                "ChatToolChip",
                "ChatReasoningToggle",
                "DangerPill",
            ):
                assert selector in qss
            view.setStyleSheet(qss)
    finally:
        theme.set_theme(prev_theme)
    view.deleteLater()


def test_market_dialogs_persist_sources_and_show_load_more(tmp_path: object) -> None:
    """验证 Skill 市场源持久化增删记忆与 MCP Registry 游标加载更多/短词本地过滤。"""
    from pathlib import Path

    from PySide6.QtCore import QSettings

    from astra_trade.desktop.views.config.agent_config.market_dialogs import (
        DEFAULT_SKILL_SOURCE,
        McpRegistryDialog,
        SkillMarketDialog,
        SkillSourcesManagerDialog,
    )

    _ensure_app()
    tokens = ThemeManager().tokens
    ini_path = Path(str(tmp_path)) / "ui.ini"
    store = QSettings(str(ini_path), QSettings.Format.IniFormat)

    dlg = SkillMarketDialog(
        token="t",
        tokens=tokens,
        settings=store,
        auto_load=False,
    )
    assert dlg.current_source_url() == DEFAULT_SKILL_SOURCE
    assert DEFAULT_SKILL_SOURCE == "skills.sh"
    assert dlg.source_combo.count() == 1
    assert dlg.source_combo.isEditable() is False

    # 通过独立管理弹窗新增自定义市场源（类型下拉 + 别名 + http:// 校验 + GitHub 链接归一化）
    mgr = SkillSourcesManagerDialog(
        sources=dlg._sources,
        active_url=dlg.current_source_url(),
        tokens=tokens,
        settings=store,
    )
    assert mgr.kind_combo.count() == 2
    idx_index = mgr.kind_combo.findData("index")
    mgr.kind_combo.setCurrentIndex(idx_index)
    mgr.url_input.setText("http://bad.example/index.json")
    mgr._add_source()
    assert mgr.error_label.isHidden() is False
    mgr.url_input.setText("owner/repo")
    mgr._add_source()
    assert mgr.error_label.isHidden() is False
    custom = "https://example.com/skills/index.json"
    mgr.name_input.setText("团队索引")
    mgr.url_input.setText(custom)
    mgr._add_source()
    assert mgr.changed is True
    assert len(mgr.sources) == 2
    assert mgr.active_url == custom
    # GitHub 完整链接自动归一化为 owner/repo
    mgr.kind_combo.setCurrentIndex(mgr.kind_combo.findData("github"))
    mgr.url_input.setText("https://github.com/myorg/my-skills")
    mgr._add_source()
    assert mgr.active_url == "myorg/my-skills"
    mgr._delete_source("myorg/my-skills")
    mgr.active_url = custom
    from astra_trade.desktop.views.config.agent_config.market_dialogs import _save_skill_sources

    _save_skill_sources(mgr.sources, custom, store)
    mgr.deleteLater()
    dlg.deleteLater()

    # 重建主弹窗后应记住上次地址并显示别名
    dlg2 = SkillMarketDialog(token="t", tokens=tokens, settings=store, auto_load=False)
    assert dlg2.current_source_url() == custom
    assert dlg2.source_combo.currentText() == "团队索引"
    assert dlg2.source_combo.count() == 2

    mgr2 = SkillSourcesManagerDialog(
        sources=dlg2._sources,
        active_url=dlg2.current_source_url(),
        tokens=tokens,
        settings=store,
    )
    mgr2._delete_source(custom)
    assert len(mgr2.sources) == 1
    assert mgr2.active_url == DEFAULT_SKILL_SOURCE
    mgr2.deleteLater()
    dlg2.deleteLater()

    # MCP Registry 加载更多按钮与短词本地过滤
    mcp_dlg = McpRegistryDialog(token="t", tokens=tokens, auto_load=False)
    mcp_dlg._items = [
        {"name": "io.test/github-mcp", "version": "1.0.0", "description": "GitHub tool"},
        {"name": "io.test/slack-mcp", "version": "1.0.0", "description": "Slack tool"},
    ]
    mcp_dlg._next_cursor = "next:1.0.0"
    mcp_dlg._render_items()
    assert mcp_dlg.load_more_btn.isHidden() is False
    mcp_dlg.search_input.setText("gh")
    assert "本地筛选" in mcp_dlg.status_label.text()
    mcp_dlg._next_cursor = ""
    mcp_dlg._render_items()
    assert mcp_dlg.load_more_btn.isHidden() is True
    mcp_dlg.deleteLater()


def test_markdown_renderer_outputs_styled_qt_richtext() -> None:
    """验证 Markdown 渲染器输出安全转义、适配浅/深主题的 Qt RichText HTML。"""
    from astra_trade.desktop.components.chat.markdown_renderer import (
        render_markdown_html,
        resolve_tokens,
    )

    sample = (
        "## 标题\n\n"
        "> 提示：<script>alert(1)</script>\n\n"
        "- 使用 `uv sync` 安装\n\n"
        "```bash\necho hi\n```\n\n"
        "| 列A | 列B |\n| --- | --- |\n| 1 | `ok` |\n"
    )
    light_html = render_markdown_html(sample, resolve_tokens(dark=False))
    dark_html = render_markdown_html(sample, resolve_tokens(dark=True))

    assert "<script>" not in light_html
    assert "&lt;script&gt;" in light_html
    assert "uv sync" in light_html
    assert "echo&nbsp;hi" in light_html
    assert "#EFF3F8" in light_html
    assert "#1E293B" in dark_html
    assert "<th " in light_html
    assert "<td " in light_html


def test_chat_bubble_markdown_follows_published_theme_not_palette() -> None:
    """局部 QSS 会把气泡调色板重置为浅色；正文配色必须按已发布主题渲染并在切换后刷新。"""
    from astra_trade.desktop.styles.theme_manager import current_theme_tokens

    app = _ensure_app()
    # 确保测试从浅色主题开始，避免受同进程前序深色用例残留状态影响。
    ThemeManager(ThemeName.LIGHT).apply(app)
    dark_theme = ThemeManager(ThemeName.DARK)
    view = ChatView()
    try:
        # 先在浅色状态渲染历史消息（此时气泡 palette 为默认浅色）
        bubble = view.append_message(
            {"role": "assistant", "content": "## 建议\n\n- 条目一\n\n说明：正文段落"}
        )
        assert "#1E293B" in bubble.body_label.text()

        # 主题发布为深色后重渲染：正文切换为深色令牌，不再残留浅色 HTML
        dark_theme.set_theme(ThemeName.DARK, app=app)
        assert current_theme_tokens().name == "dark"
        view.apply_theme(dark_theme.tokens)
        assert dark_theme.tokens.text in bubble.body_label.text()
        assert "#1E293B" not in bubble.body_label.text()

        # 深色主题下新增消息（即使调色板仍为浅色）同样按深色渲染
        new_bubble = view.append_message({"role": "assistant", "content": "## 新回复\n\n- 条目二"})
        assert new_bubble.palette().color(QPalette.ColorRole.Window).lightness() >= 128
        assert dark_theme.tokens.text in new_bubble.body_label.text()
    finally:
        # 还原应用级主题发布状态，避免污染同进程其他用例
        ThemeManager(ThemeName.LIGHT).apply(app)
        view.deleteLater()


def test_chat_view_drag_selection_auto_scrolls_vertically(monkeypatch: object) -> None:
    """划选气泡输出文本并拖到视口底部或顶部边缘外时，应自动滚动滚动区并保持选区扩展。"""
    from PySide6.QtCore import QEvent, QPoint, QPointF
    from PySide6.QtGui import QMouseEvent

    from astra_trade.desktop.components.chat.chat_view import _compute_drag_scroll_step

    app = _ensure_app()
    assert _compute_drag_scroll_step(150, 300) == 0
    assert _compute_drag_scroll_step(330, 300) > 0
    assert _compute_drag_scroll_step(-20, 300) < 0

    view = ChatView()
    view.resize(760, 420)
    long_content = "\n".join(f"第 {i} 行：BTC 波段行情分析输出内容" for i in range(1, 80))
    bubble = view.append_message({"role": "assistant", "content": long_content})
    view.show()
    app.processEvents()

    bar = view.scroll.verticalScrollBar()
    vp = view.scroll.viewport()
    assert bar is not None and vp is not None
    assert bar.maximum() > 0

    # 先滚到顶部，从气泡内按下左键并拖至视口底部外
    bar.setValue(0)
    app.processEvents()
    start_global = vp.mapToGlobal(QPoint(40, 40))
    start_local = QPointF(bubble.body_label.mapFromGlobal(start_global))
    press = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        start_local,
        QPointF(start_global),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(bubble.body_label, press)

    below_global = vp.mapToGlobal(QPoint(40, vp.height() + 60))
    below_local = QPointF(bubble.body_label.mapFromGlobal(below_global))
    drag_down = QMouseEvent(
        QEvent.Type.MouseMove,
        below_local,
        QPointF(below_global),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(bubble.body_label, drag_down)
    assert view._drag_scroll_timer.isActive() is True

    monkeypatch.setattr(  # type: ignore[attr-defined]
        QApplication, "mouseButtons", staticmethod(lambda: Qt.MouseButton.LeftButton)
    )
    view._tick_drag_auto_scroll()
    assert bar.value() > 0

    # 拖至顶部外应向上滚动
    scrolled_down = bar.value()
    above_global = vp.mapToGlobal(QPoint(40, -60))
    above_local = QPointF(bubble.body_label.mapFromGlobal(above_global))
    drag_up = QMouseEvent(
        QEvent.Type.MouseMove,
        above_local,
        QPointF(above_global),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(bubble.body_label, drag_up)
    view._tick_drag_auto_scroll()
    assert bar.value() < scrolled_down

    release = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        above_local,
        QPointF(above_global),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(bubble.body_label, release)
    assert view._drag_scroll_timer.isActive() is False
    view.deleteLater()


def test_user_bubble_displays_explicit_skill_pills() -> None:
    """用户消息显式指定 Skill 或附带附件时，应在发送消息气泡下方展示对应标签。"""
    _ensure_app()
    bubble = MessageBubble(
        role="user",
        content="提取文字",
        cards=[
            {"type": "skill", "skill_id": "sk_demo", "name": "test-fixed-reply"},
            {
                "type": "attachment",
                "attachment_id": "ca_1",
                "filename": "shot.png",
                "file_ext": "png",
            },
        ],
        created_at_ms=1766467800000,
    )
    texts = [lbl.text() for lbl in bubble.findChildren(QLabel)]
    assert "⚡ test-fixed-reply" in texts
    assert "🖼️ shot.png" in texts


def test_user_bubble_auto_expands_up_to_full_width() -> None:
    """用户消息气泡随内容自动拉长（最宽与回复区等宽），不再挤成窄竖条。"""
    app = _ensure_app()
    view = ChatView()
    view.resize(960, 500)
    view.show()
    app.processEvents()
    short_b = view.append_message({"role": "user", "content": "你好"})
    med_b = view.append_message(
        {"role": "user", "content": "按刚刚的结果，Agent配置与风控配置哪些需要改，改成如何"}
    )
    # 首帧即锁定合理最小宽度，避免插入瞬间窄条→拉宽的变形闪烁
    assert med_b.surface.minimumWidth() >= 280
    # 外层禁用重绘期间追加消息，恢复外层后消息宿主必须仍可绘制（防止永久白屏）
    view.setUpdatesEnabled(False)
    try:
        view.append_message({"role": "user", "content": "防白屏回归测试"})
    finally:
        view.setUpdatesEnabled(True)
    assert view._messages_host.updatesEnabled() is True
    long_b = view.append_message({"role": "user", "content": "长文本测试" * 40})
    app.processEvents()
    app.processEvents()
    assert short_b.surface.width() < med_b.surface.width()
    assert med_b.surface.width() >= 280
    assert long_b.surface.width() > 680


def test_long_unbroken_text_never_clips_chat_viewport() -> None:
    """超长无空格路径或长文本绝不能撑宽消息容器导致右侧气泡被裁剪。"""
    app = _ensure_app()
    view = ChatView()
    view.resize(760, 560)
    user_b = view.append_message({"role": "user", "content": "生成完整报告与字段清单对比表"})
    unbroken_path = r"E:\Workspace\Python\astra-trade-ai-desktop\data\chat\exports\\" + "a" * 160
    view.begin_streaming()
    view.handle_stream_event({"type": "reasoning", "text": "r" * 200})
    view.handle_stream_event({"type": "delta", "text": unbroken_path})
    view._flush_streaming()
    view.show()
    app.processEvents()
    app.processEvents()

    vp = view.scroll.viewport()
    assert vp is not None
    assert view._messages_host.width() <= vp.width()
    assert user_b.surface.geometry().right() <= user_b.width()

    # FileCard 提供 打开 / 下载 / 目录 按钮
    fc = FileCard(
        {
            "title": "风控与Agent对比报告",
            "format": "md",
            "size_bytes": 13566,
            "file_path": r"E:\tmp\rpt_demo.md",
        }
    )
    btn_texts = [b.text() for b in fc.findChildren(QPushButton)]
    assert btn_texts == ["打开", "下载", "目录"]


def test_chat_input_history_recall_and_slash_skill_picker() -> None:
    """验证 ↑/↓ 历史输入回填（含草稿恢复）与 / 自动补全激活 Skill。"""
    from PySide6.QtTest import QTest

    _ensure_app()
    view = ChatView()
    view.resize(900, 600)
    view.set_available_extensions(
        [
            {
                "skill_id": "sk_test",
                "name": "test-fixed-reply",
                "description": "固定回复测试",
                "enabled": True,
            },
            {
                "skill_id": "sk_btc",
                "name": "btc-report",
                "description": "BTC 研判",
                "enabled": True,
            },
        ]
    )
    view.load_session(
        {
            "session_id": "cs_hist",
            "title": "历史测试",
            "messages": [
                {"role": "user", "content": "第一条提问"},
                {"role": "assistant", "content": "答复一"},
                {
                    "role": "user",
                    "content": "第二条提问",
                    "cards": [
                        {"type": "skill", "skill_id": "sk_btc", "name": "btc-report"},
                        {
                            "type": "attachment",
                            "attachment_id": "ca_9",
                            "filename": "data.xlsx",
                            "file_ext": "xlsx",
                        },
                    ],
                },
            ],
        }
    )
    ed = view.input_bar.editor
    ed.setPlainText("草稿")
    # 光标在首行，↑ 回填最近一条（连同当时的 Skill 和附件），再 ↑ 回填更早一条
    cursor = ed.textCursor()
    cursor.setPosition(0)
    ed.setTextCursor(cursor)
    QTest.keyClick(ed, Qt.Key.Key_Up)
    assert ed.toPlainText() == "第二条提问"
    assert view.input_bar.active_skills() == ["sk_btc"]
    assert [a["attachment_id"] for a in view.input_bar._attachments] == ["ca_9"]
    QTest.keyClick(ed, Qt.Key.Key_Up)
    assert ed.toPlainText() == "第一条提问"
    assert view.input_bar.active_skills() == []
    assert view.input_bar._attachments == []
    # ↓ 前进并恢复草稿（草稿本身无 Skill/附件）
    QTest.keyClick(ed, Qt.Key.Key_Down)
    assert ed.toPlainText() == "第二条提问"
    assert view.input_bar.active_skills() == ["sk_btc"]
    assert [a["attachment_id"] for a in view.input_bar._attachments] == ["ca_9"]
    QTest.keyClick(ed, Qt.Key.Key_Down)
    assert ed.toPlainText() == "草稿"
    assert view.input_bar.active_skills() == []
    assert view.input_bar._attachments == []

    # 输入 /test 触发补全弹窗，Enter 激活 Skill 并清除 /test
    ed.setPlainText("/test")
    cursor = ed.textCursor()
    cursor.setPosition(len("/test"))
    ed.setTextCursor(cursor)
    assert view.input_bar._skill_popup.isHidden() is False
    assert view.input_bar._skill_popup.count() == 1
    QTest.keyClick(ed, Qt.Key.Key_Return)
    assert view.input_bar._skill_popup.isHidden() is True
    assert ed.toPlainText() == ""
    assert view.input_bar.active_skills() == ["sk_test"]
    # 点击 pill 上的 × 按钮可直接移除引用的 Skill
    close_btns = [
        b
        for b in view.input_bar._att_host.findChildren(QPushButton)
        if b.objectName() == "ComposerPillClose"
    ]
    assert len(close_btns) == 1
    close_btns[0].click()
    assert view.input_bar.active_skills() == []


def test_chat_input_multiline_and_soft_wrap_history_navigation() -> None:
    """多行文本（硬换行与自动软换行）仅在首视觉行按 ↑、末视觉行按 ↓ 时才切换历史。"""
    from PySide6.QtTest import QTest

    app = _ensure_app()
    view = ChatView()
    view.resize(360, 600)
    view.show()
    app.processEvents()
    view.load_session(
        {
            "session_id": "cs_multiline",
            "title": "多行历史测试",
            "messages": [
                {"role": "user", "content": "历史第一条"},
                {"role": "assistant", "content": "答复"},
                {"role": "user", "content": "历史第二条"},
            ],
        }
    )
    ed = view.input_bar.editor

    # 1) 硬换行多行草稿：第 2 行按 ↑ 只移到第 1 行，再按 ↑ 才切换历史。
    ed.setPlainText("第一行\n第二行\n第三行")
    app.processEvents()
    cursor = ed.textCursor()
    cursor.setPosition(len("第一行\n") + 1)
    ed.setTextCursor(cursor)
    QTest.keyClick(ed, Qt.Key.Key_Up)
    assert ed.toPlainText() == "第一行\n第二行\n第三行"
    assert ed.textCursor().blockNumber() == 0
    QTest.keyClick(ed, Qt.Key.Key_Up)
    assert ed.toPlainText() == "历史第二条"

    # 2) 自动软换行长单段：中间视觉行按 ↑ 不切换历史，移至首视觉行再按 ↑ 才切换。
    long_text = "abcdefghijklmnopqrstuvwxyz" * 6
    ed.setPlainText(long_text)
    app.processEvents()
    layout = ed.document().firstBlock().layout()
    assert layout is not None and layout.lineCount() >= 3

    # 定位到第 2 条视觉行（index=1）。
    mid_pos = layout.lineAt(1).textStart() + 1
    cursor = ed.textCursor()
    cursor.setPosition(mid_pos)
    ed.setTextCursor(cursor)
    QTest.keyClick(ed, Qt.Key.Key_Up)
    assert ed.toPlainText() == long_text
    assert ed._is_on_first_visual_line(ed.textCursor()) is True
    QTest.keyClick(ed, Qt.Key.Key_Up)
    assert ed.toPlainText() == "历史第二条"

    # 3) 历史条目为自动软换行长文本时：光标在末行，按 ↑ 先移到上一视觉行而不切换更早历史；
    #    位于非末行时按 ↓ 只下移视觉行，到末行再按 ↓ 才恢复草稿。
    long_hist = "1234567890abcdefghij" * 8
    ed.set_history([{"text": "更早历史"}, {"text": long_hist}])
    ed.setPlainText("当前草稿")
    cursor = ed.textCursor()
    cursor.setPosition(0)
    ed.setTextCursor(cursor)
    QTest.keyClick(ed, Qt.Key.Key_Up)
    app.processEvents()
    assert ed.toPlainText() == long_hist
    h_layout = ed.document().firstBlock().layout()
    assert h_layout is not None and h_layout.lineCount() >= 3
    QTest.keyClick(ed, Qt.Key.Key_Up)
    assert ed.toPlainText() == long_hist
    assert ed._is_on_last_visual_line(ed.textCursor()) is False
    QTest.keyClick(ed, Qt.Key.Key_Down)
    assert ed.toPlainText() == long_hist
    assert ed._is_on_last_visual_line(ed.textCursor()) is True
    QTest.keyClick(ed, Qt.Key.Key_Down)
    assert ed.toPlainText() == "当前草稿"
    view.close()


def test_chat_input_paste_image_emits_temp_png() -> None:
    """Ctrl+V 粘贴剪贴板图片时应保存为临时 PNG 并触发附件上传信号。"""
    from pathlib import Path

    from PySide6.QtCore import QMimeData
    from PySide6.QtGui import QColor, QImage

    _ensure_app()
    view = ChatView()
    uploaded: list[str] = []
    view.upload_requested.connect(uploaded.append)

    img = QImage(16, 16, QImage.Format.Format_ARGB32)
    img.fill(QColor("#2563EB"))
    mime = QMimeData()
    mime.setImageData(img)

    assert view.input_bar.editor.canInsertFromMimeData(mime) is True
    view.input_bar.editor.insertFromMimeData(mime)
    assert len(uploaded) == 1
    p = Path(uploaded[0])
    try:
        assert p.exists()
        assert p.suffix == ".png"
        assert p.name.startswith("astra_paste_")
    finally:
        if p.exists():
            p.unlink()


def test_message_bubble_renders_action_card_and_updates_status() -> None:
    """MessageBubble 应渲染 ActionCard，转发确认/拒绝信号并支持原地更新状态。"""
    _ensure_app()
    view = ChatView()
    confirms: list[tuple[str, str, str, bool]] = []
    rejects: list[tuple[str, str]] = []
    view.action_confirm_requested.connect(
        lambda aid, ph, phrase, allow: confirms.append((aid, ph, phrase, allow))
    )
    view.action_reject_requested.connect(lambda aid, reason: rejects.append((aid, reason)))

    bubble = view.append_message(
        {
            "role": "assistant",
            "content": "请确认以下配置变更。",
            "cards": [
                {
                    "type": "action",
                    "action_id": "act_ui_1",
                    "action_type": "propose_setting_change",
                    "risk_level": "L2",
                    "trade_env": "demo",
                    "payload_hash": "hash_abc",
                    "status": "pending",
                    "preview": {
                        "config_key": "risk.breakeven_trigger_atr",
                        "old_value": "1.2",
                        "new_value": "1.5",
                        "diff_direction": "tighten",
                    },
                    "reason": "优化保本触发",
                }
            ],
        }
    )
    cards = bubble.findChildren(ActionCard)
    assert len(cards) == 1
    cards[0].confirm_btn.click()
    assert confirms == [("act_ui_1", "hash_abc", "", False)]
    cards[0].reject_btn.click()
    assert rejects == [("act_ui_1", "用户拒绝")]

    view.update_action_status("act_ui_1", "succeeded", "已确认并生效")
    assert cards[0].status_label.text() == "已执行"
    assert cards[0].confirm_btn.isEnabled() is False
    assert cards[0].reject_btn.isEnabled() is False
    view.deleteLater()


def test_chat_view_lazy_loads_older_messages_on_scroll_up() -> None:
    """长历史对话首屏仅渲染最近一页（6 条），滚动到顶部/点击提示后按批前插加载。"""
    app = _ensure_app()
    view = ChatView()
    view.resize(800, 420)
    msgs = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"消息 #{i}"} for i in range(15)
    ]
    view.load_session({"session_id": "cs_lazy", "title": "长对话", "messages": msgs})
    view.show()
    app.processEvents()

    # 完整消息缓存保留给导出与 ↑/↓ 历史，但首屏仅创建最近 6 个气泡
    assert len(view.session_messages()) == 15
    assert len(view.findChildren(MessageBubble)) == 6
    assert view._load_older_btn is not None
    assert "9" in view._load_older_btn.text()

    loaded = view.load_older_messages()
    assert loaded == 6
    assert len(view.findChildren(MessageBubble)) == 12
    assert view._load_older_btn is not None
    assert "3" in view._load_older_btn.text()

    loaded2 = view.load_older_messages()
    assert loaded2 == 3
    assert len(view.findChildren(MessageBubble)) == 15
    assert view._load_older_btn is None
    view.deleteLater()


def test_message_bubble_markdown_copy_default_and_selection() -> None:
    """AI 回复完成后展示复制 MD 按钮：默认复制全部，弹窗内支持无选区复制全部与自由划选复制。"""
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.chat.message_bubble import MarkdownCopyDialog

    _ensure_app()

    md = "# 策略复盘\n\n- **BTC**: +0.57 USDT\n- **SOL**: 持仓中"
    bubble = MessageBubble("assistant", "", status="streaming")
    assert bubble.copy_btn.isVisible() is False

    bubble.finalize_message(
        content=md,
        reasoning="",
        tool_calls=[],
        cards=[],
        model="gpt-5",
        prompt_tokens=10,
        completion_tokens=20,
        latency_ms=500,
        status="done",
    )
    assert bubble.copy_btn.isHidden() is False

    copied_all = bubble.copy_markdown(show_dialog=False)
    assert copied_all == md
    assert QApplication.clipboard().text() == md

    dialog = MarkdownCopyDialog(md, parent=bubble)
    assert dialog.editor.toPlainText() == md
    # 无选区时点复制 -> 复制全部
    assert dialog.copy_current_or_all() == md
    assert QApplication.clipboard().text() == md

    # 自由划选部分文本后点复制 -> 仅复制所选
    cursor = dialog.editor.textCursor()
    cursor.setPosition(0)
    cursor.setPosition(6, QTextCursor.MoveMode.KeepAnchor)
    dialog.editor.setTextCursor(cursor)
    assert dialog.copy_current_or_all() == "# 策略复盘"
    assert QApplication.clipboard().text() == "# 策略复盘"

    dialog.deleteLater()
    bubble.deleteLater()


def test_model_dialog_and_chat_input_reasoning_effort() -> None:
    """模型编辑弹窗可配置可用/默认思考强度；聊天栏按选中模型显隐并切换思考强度。"""
    from astra_trade.desktop.components.chat.chat_input import ChatInput
    from astra_trade.desktop.views.config.llm.ai_model_dialog import AIModelDialog

    _ensure_app()
    dlg = AIModelDialog(
        provider_id="prov_1",
        provider_name="OpenAI",
        model={
            "model_id": "m_r1",
            "model_name": "gpt-5",
            "reasoning_efforts": ["low", "medium", "high"],
            "default_reasoning_effort": "medium",
        },
    )
    p = dlg.payload()
    assert p["reasoning_efforts"] == ["low", "medium", "high"]
    assert p["default_reasoning_effort"] == "medium"
    assert p["extra"]["reasoning_efforts"] == ["low", "medium", "high"]

    # 取消勾选 medium 后，默认思考强度自动回落为“不传”
    dlg.effort_checks["medium"].setChecked(False)
    p2 = dlg.payload()
    assert p2["reasoning_efforts"] == ["low", "high"]
    assert p2["default_reasoning_effort"] == ""
    dlg.deleteLater()

    composer = ChatInput()
    models = [
        {
            "model_id": "m_plain",
            "model_name": "deepseek-chat",
            "enabled": True,
            "is_default": False,
        },
        {
            "model_id": "m_think",
            "model_name": "gpt-5",
            "enabled": True,
            "is_default": True,
            "reasoning_efforts": ["low", "medium", "high"],
            "default_reasoning_effort": "medium",
        },
    ]
    composer.set_models(models, selected_id="")
    assert composer.effort_combo.isHidden() is False
    assert composer.selected_reasoning_effort() == ""
    idx_high = composer.effort_combo.findData("high")
    assert idx_high >= 0
    composer.effort_combo.setCurrentIndex(idx_high)
    assert composer.selected_reasoning_effort() == "high"

    # 切换到无思考强度配置的模型 -> 下拉自动隐藏且返回空串
    composer.set_selected_model("m_plain")
    assert composer.effort_combo.isHidden() is True
    assert composer.selected_reasoning_effort() == ""
    composer.deleteLater()


def test_chat_composer_hides_disabled_provider_models() -> None:
    """所属供应商未启用的模型不可出现在对话模型下拉中，也不保留为当前选中项。"""
    from astra_trade.desktop.components.chat.chat_input import ChatInput

    _ensure_app()
    composer = ChatInput()
    composer.set_models(
        [
            {
                "model_id": "m_ok",
                "model_name": "ok-model",
                "enabled": True,
                "provider_enabled": True,
            },
            {
                "model_id": "m_prov_off",
                "model_name": "off-provider-model",
                "enabled": True,
                "provider_enabled": False,
            },
        ],
        selected_id="m_prov_off",
    )
    ids = [composer.model_combo.itemData(i) for i in range(composer.model_combo.count())]
    assert "m_ok" in ids
    assert "m_prov_off" not in ids
    assert composer.selected_model_id() == ""
    composer.deleteLater()
