"""定时任务面板与 AI Agent 页面替换「自动研判分析流」单测。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from astra_trade.backend.modules.agent.chat.service import REPORT_PLACEHOLDER_SPECS
from astra_trade.desktop.views.trading.ai_agent.scheduled_tasks import (
    DEFAULT_REPORT_VARIABLES,
    InsertVariableDialog,
    ScheduledTaskDialog,
    ScheduledTaskView,
)


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def test_scheduled_task_view_renders_runs_and_proposals() -> None:
    """单任务视图应展示执行历史、Markdown 报告、事实快照与提案操作按钮。"""
    app = _ensure_app()
    view = ScheduledTaskView()
    task = {
        "task_id": "t1",
        "name": "每日交易复盘",
        "template_type": "daily_review",
        "cron_expr": "0 9 * * *",
        "timezone": "Asia/Shanghai",
        "enabled": True,
    }
    runs = [
        {
            "run_id": "r1",
            "task_id": "t1",
            "trigger_source": "manual",
            "status": "succeeded",
            "model": "test-model",
            "tokens_used": 120,
            "latency_ms": 500,
            "fact_snapshot": {"net_pnl": 12.5},
            "summary_md": "## 复盘结论\n\n整体稳定。",
            "proposals": [
                {
                    "proposal_id": "p1",
                    "target": "gate_config",
                    "gate_code": "G3_NET_RR",
                    "diff": [{"field": "params.min_rr", "old": "1.5", "new": "1.8"}],
                    "reason": "180天回测验证",
                    "status": "pending",
                }
            ],
            "created_at_ms": 1_798_698_000_000,
        }
    ]
    view.set_task(task, runs)
    app.processEvents()

    assert view.title_label.text() == "每日交易复盘"
    assert view.runs_list.count() == 1
    assert "复盘结论" in view.report_browser.toPlainText()
    assert view._proposals_layout.count() == 1
    assert view.proposals_header.isHidden() is False

    # 空态切换
    view.set_task(None)
    assert view.empty_label.isHidden() is False
    assert view.content.isHidden() is True


def test_scheduled_task_view_loading_state() -> None:
    """点击立即执行后应显示进度条、禁用按钮并切换文案，结束后恢复。"""
    _ensure_app()
    view = ScheduledTaskView()
    view.set_task(
        {
            "task_id": "t1",
            "name": "参数审计",
            "template_type": "param_audit",
            "cron_expr": "0 9 * * *",
            "timezone": "Asia/Shanghai",
            "enabled": True,
        },
        [],
    )
    assert view.is_running() is False
    assert view.loading_bar.isHidden() is True
    assert view.run_now_button.text() == "立即执行"

    view.set_running(True)
    assert view.is_running() is True
    assert view.loading_bar.isHidden() is False
    assert view.run_now_button.isEnabled() is False
    assert view.run_now_button.text() == "执行中…"
    assert view.edit_button.isEnabled() is False
    assert view.delete_button.isEnabled() is False
    assert "正在生成报告" in view.run_meta_label.text()

    view.set_running(False)
    assert view.is_running() is False
    assert view.loading_bar.isHidden() is True
    assert view.run_now_button.isEnabled() is True
    assert view.run_now_button.text() == "立即执行"


def test_scheduled_task_dialog_model_selection_filters_disabled_providers() -> None:
    """新建/编辑定时任务应支持指定模型，并自动过滤未启用供应商或已停用模型。"""
    _ensure_app()
    models = [
        {
            "model_id": "m_default",
            "model_name": "default-m",
            "provider_name": "Xiaomi",
            "enabled": True,
            "provider_enabled": True,
            "is_default": True,
        },
        {
            "model_id": "m_alt",
            "model_name": "alt-m",
            "provider_name": "DeepSeek",
            "enabled": True,
            "provider_enabled": True,
            "is_default": False,
        },
        {
            "model_id": "m_prov_off",
            "model_name": "off-prov-m",
            "provider_name": "OldProxy",
            "enabled": True,
            "provider_enabled": False,
        },
    ]
    dlg = ScheduledTaskDialog(
        task={"name": "日报", "template_type": "daily_review", "model_id": "m_alt"},
        models=models,
    )
    ids = [dlg.model_combo.itemData(i) for i in range(dlg.model_combo.count())]
    assert ids == ["", "m_default", "m_alt"]
    assert dlg.payload()["model_id"] == "m_alt"

    view = ScheduledTaskView()
    view.set_task(
        {"task_id": "t1", "name": "日报", "template_type": "daily_review", "model_id": "m_alt"},
        [],
        models=models,
    )
    assert view.model_badge.text() == "alt-m"


def test_scheduled_task_dialog_payload() -> None:
    """新建/编辑对话框应支持模板自动填入可编辑提示词及可视化重复/时间 ↔ Cron 转换。"""
    _ensure_app()
    # 新建默认选中每日交易复盘并自动填入提示词
    new_dlg = ScheduledTaskDialog()
    assert "${fact_snapshot}" in new_dlg.prompt_edit.toPlainText()
    # 切换至参数审计模板应自动填入对应内容且允许继续修改
    idx = new_dlg.template_combo.findData("param_audit")
    assert idx >= 0
    new_dlg.template_combo.setCurrentIndex(idx)
    assert "13 项入场闸门" in new_dlg.prompt_edit.toPlainText()
    new_dlg.prompt_edit.setPlainText(new_dlg.prompt_edit.toPlainText() + "\n额外要求：简明。")
    assert "额外要求：简明。" in new_dlg.payload()["prompt_override"]
    # 切换到自定义时清空提示词框
    custom_idx = new_dlg.template_combo.findData("custom")
    assert custom_idx >= 0
    new_dlg.template_combo.setCurrentIndex(custom_idx)
    assert new_dlg.prompt_edit.toPlainText() == ""

    dlg = ScheduledTaskDialog(
        task={
            "name": "因子健康周报",
            "template_type": "factor_health",
            "cron_expr": "0 10 * * 1",
            "timezone": "Asia/Shanghai",
            "enabled": False,
            "prompt_override": "聚焦平稳因子",
        }
    )
    payload = dlg.payload()
    assert payload["name"] == "因子健康周报"
    assert payload["template_type"] == "factor_health"
    assert payload["cron_expr"] == "0 10 * * 1"
    assert payload["enabled"] is False
    assert payload["prompt_override"] == "聚焦平稳因子"


def test_insert_variable_dialog_and_cursor_insertion() -> None:
    """验证参数选择弹框搜索/多选/双击插入、光标插入及与后端单一事实源保持同步。"""
    app = _ensure_app()
    assert tuple(DEFAULT_REPORT_VARIABLES) == tuple(REPORT_PLACEHOLDER_SPECS)

    picker = InsertVariableDialog()
    # 搜索过滤
    picker.search_edit.setText("闸门")
    app.processEvents()
    selectable = [
        picker.var_list.item(i)
        for i in range(picker.var_list.count())
        if picker.var_list.item(i).data(Qt.ItemDataRole.UserRole)
    ]
    assert len(selectable) == 2
    assert {it.data(Qt.ItemDataRole.UserRole) for it in selectable} == {
        "${gate_reject_funnel}",
        "${gate_configs}",
    }

    # 多选勾选 + 确认
    for it in selectable:
        it.setCheckState(Qt.CheckState.Checked)
    app.processEvents()
    picker._on_accept()
    assert picker.selected_placeholders() == ["${gate_reject_funnel}", "${gate_configs}"]

    # 在光标位置精确插入
    dlg = ScheduledTaskDialog()
    dlg.prompt_edit.setPlainText("头部[]尾部")
    cursor = dlg.prompt_edit.textCursor()
    cursor.setPosition(3)
    dlg.prompt_edit.setTextCursor(cursor)
    dlg.insert_placeholders(["${recent_signals_count}"])
    assert dlg.prompt_edit.toPlainText() == "头部[${recent_signals_count}]尾部"

    # 双击直接选中并接受
    picker2 = InsertVariableDialog()
    first_var = next(
        picker2.var_list.item(i)
        for i in range(picker2.var_list.count())
        if picker2.var_list.item(i).data(Qt.ItemDataRole.UserRole) == "${generated_at}"
    )
    picker2._on_item_double_clicked(first_var)
    assert picker2.selected_placeholders() == ["${generated_at}"]
