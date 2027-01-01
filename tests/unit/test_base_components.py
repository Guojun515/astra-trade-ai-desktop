"""基础 UI 组件无头冒烟测试。"""

from __future__ import annotations

import importlib.util

import pytest

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)


def test_light_tokens_follow_new_canvas_and_card() -> None:
    """验证第一阶段画布、卡片边框与行线 token。"""
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    assert LIGHT_TOKENS.bg == "#F6F9FC"
    assert LIGHT_TOKENS.surface == "#FFFFFF"
    assert LIGHT_TOKENS.border == "#E3E8EE"
    assert LIGHT_TOKENS.row_line == "#F1F5F9"
    assert LIGHT_TOKENS.up == "#EC3434"
    assert LIGHT_TOKENS.down == "#00A854"


def test_data_table_column_configuration_and_empty_state() -> None:
    """验证列对齐、定宽、行高与空态组件。"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QHeaderView

    from astra_trade.desktop.components.common.data_table import ROW_HEIGHT, Column, DataTable
    from astra_trade.desktop.components.common.empty_state import EmptyStateWidget

    app = QApplication.instance() or QApplication([])
    table = DataTable(
        [
            Column("名称"),
            Column(
                "金额",
                align=Qt.AlignmentFlag.AlignRight,
                resize=QHeaderView.ResizeMode.Fixed,
                width=120,
            ),
            Column("数量"),
        ]
    )
    table.set_rows(
        [
            ["BTC-USDT", "1,000.00", "2"],
            ["ETH-USDT", "2.50", "3"],
        ]
    )

    assert table.verticalHeader().isHidden()
    assert table.showGrid() is False
    assert table.verticalHeader().defaultSectionSize() == ROW_HEIGHT
    assert table.rowHeight(0) == ROW_HEIGHT
    assert table.rowHeight(1) == ROW_HEIGHT
    assert table.alternatingRowColors() is False
    assert table.horizontalHeader().sectionResizeMode(1) == QHeaderView.ResizeMode.Fixed
    assert table.horizontalHeader().sectionSize(1) == 120

    assert int(table.horizontalHeaderItem(0).textAlignment()) & int(Qt.AlignmentFlag.AlignLeft)
    assert int(table.horizontalHeaderItem(1).textAlignment()) & int(Qt.AlignmentFlag.AlignRight)
    assert int(table.item(0, 1).textAlignment()) & int(Qt.AlignmentFlag.AlignRight)
    assert int(table.item(0, 2).textAlignment()) & int(Qt.AlignmentFlag.AlignRight)
    assert int(table.horizontalHeaderItem(2).textAlignment()) & int(Qt.AlignmentFlag.AlignRight)

    assert isinstance(table._empty, EmptyStateWidget)
    assert table._empty.isHidden()
    table.set_rows([])
    assert not table._empty.isHidden()
    table.deleteLater()
    app.processEvents()


def test_status_badge_tones_and_dot() -> None:
    """验证状态徽章语义色与圆点。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.common.status_badge import StatusBadge

    app = QApplication.instance() or QApplication([])
    badge = StatusBadge("运行中", "success", dot=True)
    assert badge.property("tone") == "success"
    assert badge.text() == "●  运行中"
    badge.set_status("已停止", "danger")
    assert badge.property("tone") == "danger"
    assert badge.text() == "●  已停止"
    badge.deleteLater()
    app.processEvents()


def test_status_dot_tooltip_keeps_description_after_refresh() -> None:
    """验证状态灯悬停提示包含服务说明，且状态刷新后不被覆盖。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.common.status_dot import StatusDot
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = QApplication.instance() or QApplication([])
    dot = StatusDot(
        "Worker",
        LIGHT_TOKENS,
        description="交易执行服务：下单、持仓与止损监控",
    )
    dot.set_status("ok")
    tip = dot.toolTip()
    assert "Worker" in tip
    assert "交易执行服务" in tip
    assert "当前状态：正常" in tip
    # 顶栏每 15 秒刷新一次状态；说明必须随状态重建而不是被覆盖回状态词。
    dot.set_status("offline")
    assert "交易执行服务" in dot.toolTip()
    assert "当前状态：离线" in dot.toolTip()
    # 连接失败等原因行随刷新保留，清空后不再出现。
    dot.set_reason("无法连接本地服务，请确认后台服务正在运行")
    assert "原因：无法连接本地服务" in dot.toolTip()
    dot.set_status("offline")
    assert "原因：无法连接本地服务" in dot.toolTip()
    dot.set_reason("")
    assert "原因" not in dot.toolTip()
    # 未配置说明的灯保持原有简短提示。
    plain = StatusDot("自定义", LIGHT_TOKENS)
    plain.set_status("ok")
    assert plain.toolTip() == "自定义: 正常"
    dot.deleteLater()
    plain.deleteLater()
    app.processEvents()


def test_segmented_control_changed_signal() -> None:
    """验证分段控件互斥与 changed 信号。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.common.segmented_control import SegmentedControl

    app = QApplication.instance() or QApplication([])
    control = SegmentedControl(["今日", "7日", "30日"])
    changes: list[str] = []
    control.changed.connect(changes.append)
    assert control.current == "今日"
    button = control.button("7日")
    assert button is not None
    button.click()
    assert control.current == "7日"
    assert changes == ["7日"]
    control.set_current("30日")
    assert control.current == "30日"
    assert changes == ["7日"]
    control.deleteLater()
    app.processEvents()


def test_empty_state_action_and_message() -> None:
    """验证空态组件文案与主操作。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.common.empty_state import EmptyStateWidget

    app = QApplication.instance() or QApplication([])
    state = EmptyStateWidget(
        "暂无策略",
        "创建后显示运行状态",
        action_text="创建策略",
    )
    assert state.title_label.text() == "暂无策略"
    assert state.description_label.text() == "创建后显示运行状态"
    triggered: list[bool] = []
    state.action_clicked.connect(lambda: triggered.append(True))
    state.action_button.click()
    assert triggered == [True]
    state.set_message("暂无事件", "")
    assert state.title_label.text() == "暂无事件"
    assert state.description_label.isHidden()
    state.deleteLater()
    app.processEvents()


def test_form_label_mark_is_centered_and_theme_driven() -> None:
    """验证必填星号默认红色、中途非必填只置灰不隐藏，颜色走 QSS。"""
    from PySide6.QtGui import QFontMetrics
    from PySide6.QtWidgets import QApplication, QFormLayout, QLineEdit

    from astra_trade.desktop.components.common.forms import REQUIRED_MARK, FormLabel, form_row
    from astra_trade.desktop.styles.styles import build_stylesheet
    from astra_trade.desktop.styles.tokens import DARK_TOKENS, LIGHT_TOKENS

    app = QApplication.instance() or QApplication([])
    # U+2217（ASTERISK OPERATOR）字形本身垂直居中，U+002A 会明显偏上；
    # 字体缺失该字形时组件应回退到 ASCII "*"。
    assert REQUIRED_MARK == "\u2217"

    label = FormLabel("API Key", required=True)
    expected_mark = (
        REQUIRED_MARK if QFontMetrics(label.mark.font()).inFontUcs4(ord(REQUIRED_MARK)) else "*"
    )
    assert label.text() == "API Key"
    assert label.required is True
    assert label.mark.text() == expected_mark
    assert label.mark.objectName() == "FieldMark"
    assert label.mark.property("required") == "true"
    assert label.mark.isHidden() is False
    required_width = label.sizeHint().width()

    # 中途改为非必填（如模拟盘）：星号置灰但仍然显示，标签宽度不变。
    label.set_required(False)
    assert label.required is False
    assert label.mark.property("required") == "false"
    assert label.mark.isHidden() is False
    assert label.sizeHint().width() == required_width

    # 不涉及必填语义的标签不显示星号，也不留占位缩进。
    plain = FormLabel("API Key")
    assert plain.required is None
    assert plain.mark.isHidden() is True
    assert plain.sizeHint().width() < required_width

    # 红 / 灰两档颜色都来自 QSS（danger / muted），两套主题都有对应规则。
    for tokens in (LIGHT_TOKENS, DARK_TOKENS):
        stylesheet = build_stylesheet(tokens)
        assert f"QLabel#FieldMark {{ color: {tokens.danger};" in stylesheet
        assert f'QLabel#FieldMark[required="false"] {{ color: {tokens.muted}; }}' in stylesheet

    form = QFormLayout()
    row_label = form_row(form, "模型名称", QLineEdit(), required=True)
    assert form.rowCount() == 1
    assert row_label.required is True
    assert form.itemAt(0, QFormLayout.ItemRole.LabelRole).widget() is row_label

    label.deleteLater()
    plain.deleteLater()
    row_label.deleteLater()
    app.processEvents()


def test_inline_actions_tone_and_signal() -> None:
    """验证操作列文字按钮与危险色。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.common.inline_actions import (
        InlineAction,
        InlineActionsCell,
    )

    app = QApplication.instance() or QApplication([])
    cell = InlineActionsCell(
        [
            InlineAction("详情", "detail"),
            InlineAction("停止", "stop", "danger"),
        ]
    )
    triggered: list[str] = []
    cell.action_triggered.connect(triggered.append)
    detail = cell.button("detail")
    danger = cell.button("stop")
    assert detail is not None and danger is not None
    assert danger.property("tone") == "danger"
    detail.click()
    danger.click()
    assert triggered == ["detail", "stop"]
    cell.deleteLater()
    app.processEvents()


def test_toast_floats_at_top_center() -> None:
    """验证所有 Toast 都浮在内容区上方中间（不再区分右下角）。"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QLabel, QWidget

    from astra_trade.desktop.components.common.toast import show_toast
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = QApplication.instance() or QApplication([])

    host = QWidget()
    host.resize(400, 300)
    show_toast(host, "连接成功", LIGHT_TOKENS, level="success")
    label = host.findChild(QLabel)
    assert label is not None
    assert label.text() == "连接成功"
    assert label.y() == 16
    # 短提示也不至于窄成一条。
    assert label.width() == 220
    assert abs(label.x() - (host.width() - label.width()) // 2) <= 1

    # 长提示按 520 上限换行，而不是被挤成很窄的一列。
    wide_host = QWidget()
    wide_host.resize(900, 400)
    long_message = "deepseek-chat：连接失败：DeepSeek HTTP 401 unauthorized，" * 4
    show_toast(wide_host, long_message, LIGHT_TOKENS, level="error")
    wide = wide_host.findChild(QLabel)
    assert wide is not None
    assert wide.width() == 520
    assert wide.height() > 40
    # 折行后左对齐，错误详情与日志一样从上到下逐行阅读。
    assert wide.alignment() & Qt.AlignmentFlag.AlignLeft
    # 高度必须覆盖 QLabel 实际排版需求，否则第二行会被裁掉一半。
    assert wide.heightForWidth(wide.width()) <= wide.height()

    host.deleteLater()
    wide_host.deleteLater()
    app.processEvents()


def test_toast_clips_overlong_message() -> None:
    """验证超长错误（如网关 JSON）会被压成一段并截断。"""
    from PySide6.QtWidgets import QApplication, QLabel, QWidget

    from astra_trade.desktop.components.common.toast import show_toast
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = QApplication.instance() or QApplication([])
    host = QWidget()
    host.resize(900, 400)
    show_toast(host, '{"error": {"attempts": [1, 2, 3]}}\n' * 40, LIGHT_TOKENS, level="error")
    label = host.findChild(QLabel)
    assert label is not None
    assert len(label.text()) <= 240
    assert label.text().endswith("…")
    assert "\n" not in label.text()
    host.deleteLater()
    app.processEvents()


def test_cell_widget_hides_item_text() -> None:
    """验证单元格放控件后不再绘制文字（否则会与按钮文字重叠）。"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QHeaderView

    from astra_trade.desktop.components.common.data_table import Column, DataTable
    from astra_trade.desktop.components.common.inline_actions import (
        InlineAction,
        InlineActionsCell,
    )

    app = QApplication.instance() or QApplication([])
    table = DataTable(
        [
            Column("模型名称"),
            Column("操作", resize=QHeaderView.ResizeMode.Fixed, width=190),
        ],
        sortable=False,
        compact=True,
    )
    table.set_rows([["deepseek-chat", ""]])
    cell = InlineActionsCell(
        [InlineAction("编辑", "edit"), InlineAction("删除", "delete", "danger")]
    )
    table.set_cell_widget(0, 1, cell, text="编辑 删除")

    item = table.item(0, 1)
    assert item is not None
    # 显示文本为空（不参与绘制），检索文本保留在 UserRole。
    assert item.text() == ""
    assert item.data(Qt.ItemDataRole.UserRole) == "编辑 删除"
    table.selectRow(0)
    assert table.selected_row_values() == ["deepseek-chat", "编辑 删除"]
    table.deleteLater()
    app.processEvents()


def test_money_text_uses_two_zeros_for_whole_values() -> None:
    """金额小数全零时保留两位，非零时保留 8 位精度。"""
    from astra_trade.desktop.utils.formatting import decimal_text, signed_text

    assert decimal_text("1000") == "1,000.00"
    assert decimal_text("1000.00") == "1,000.00"
    assert decimal_text("1000.123456789") == "1,000.12345679"
    assert decimal_text("0.5") == "0.50"
    assert decimal_text("17.5") == "17.50"
    assert signed_text("-123.45") == "-123.45"
    assert signed_text("10") == "+10.00"
