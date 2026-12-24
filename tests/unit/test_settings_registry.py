"""系统可修改参数声明表与风险方向判定测试。"""

from __future__ import annotations

import pytest

from astra_trade.backend.modules.system.common.settings_registry import (
    BUILTIN_SETTINGS,
    RiskLevel,
    SettingSpec,
    classify_change,
    classify_changes,
    get_setting_spec,
    list_setting_specs,
    validate_setting_value,
)


def test_builtin_settings_cover_core_scopes_and_are_unique() -> None:
    """内置声明表覆盖风控、机会引擎、Agent、任务绑定、UI 与对话参数且无重复。"""
    keys = [spec.key for spec in BUILTIN_SETTINGS]
    assert len(keys) == len(set(keys))
    for key in (
        "risk.max_position_amount",
        "risk.enable_trading",
        "risk.stop_loss_enabled",
        "setup.mode",
        "setup.min_score",
        "agent.interval_seconds",
        "ai.task_binding.strategy_decision",
        "ui.theme",
        "chat.daily_token_budget",
    ):
        assert get_setting_spec(key) is not None

    symbol_specs = list_setting_specs(scope="symbol")
    assert symbol_specs
    assert all(spec.scope == "symbol" for spec in symbol_specs)

    # 已改为动态定仓：原单笔风险预算比例字段不再登记，避免暴露给 AI/配置界面。
    assert get_setting_spec("risk.risk_per_trade_pct") is None

    spec = get_setting_spec("risk.max_position_amount")
    assert spec is not None
    payload = spec.to_dict()
    assert payload["risk_direction"] == "higher_riskier"
    assert payload["level_tighten"] == "L2"
    assert payload["level_loosen"] == "L3"
    assert payload["requires_reload"] == ["trading"]


def test_stop_loss_is_locked_l4() -> None:
    """强制止损为 L4 硬锁定参数，分类恒为 L4 且校验拒绝修改。"""
    spec = get_setting_spec("risk.stop_loss_enabled")
    assert spec is not None
    assert spec.locked is True
    assert spec.level_tighten is RiskLevel.L4
    assert spec.level_loosen is RiskLevel.L4
    assert classify_change(spec, True, False) is RiskLevel.L4
    with pytest.raises(ValueError, match="已锁定"):
        validate_setting_value(spec, False)


def test_higher_riskier_classification() -> None:
    """越高越危险的参数：上调升级为 L3，下调收紧为 L2。"""
    spec = get_setting_spec("risk.max_position_amount")
    assert spec is not None
    assert classify_change(spec, "1000", "2000") is RiskLevel.L3
    assert classify_change(spec, "2000", "1000") is RiskLevel.L2
    assert classify_change(spec, "1000", "1000") is RiskLevel.L2


def test_lower_riskier_and_enable_flags() -> None:
    """越低越危险与开启更危险的参数按方向判定收紧/放宽级别。"""
    min_score = get_setting_spec("setup.min_score")
    assert min_score is not None
    assert classify_change(min_score, 60, 70) is RiskLevel.L2
    assert classify_change(min_score, 60, 50) is RiskLevel.L3

    max_same = get_setting_spec("setup.max_same_direction")
    assert max_same is not None
    assert classify_change(max_same, 2, 3) is RiskLevel.L3
    assert classify_change(max_same, 2, 1) is RiskLevel.L2

    enable = get_setting_spec("risk.enable_trading")
    assert enable is not None
    assert classify_change(enable, False, True) is RiskLevel.L3
    assert classify_change(enable, True, False) is RiskLevel.L2


def test_enum_setup_mode_risk_levels_and_neutral_levels() -> None:
    """枚举风险映射与中性参数按声明级别返回。"""
    mode = get_setting_spec("setup.mode")
    assert mode is not None
    assert classify_change(mode, "off", "shadow") is RiskLevel.L2
    assert classify_change(mode, "shadow", "live") is RiskLevel.L3
    assert classify_change(mode, "live", "shadow") is RiskLevel.L2

    interval = get_setting_spec("agent.interval_seconds")
    assert interval is not None
    assert classify_change(interval, 300, 600) is RiskLevel.L2

    theme = get_setting_spec("ui.theme")
    assert theme is not None
    assert classify_change(theme, "light", "dark") is RiskLevel.L1


def test_batch_change_takes_highest_level() -> None:
    """批量变更取最高风险级别；空变更返回 L1。"""
    risk = get_setting_spec("risk.max_position_amount")
    stop = get_setting_spec("risk.stop_loss_enabled")
    theme = get_setting_spec("ui.theme")
    assert risk is not None and stop is not None and theme is not None
    assert classify_changes([(risk, "1000", "2000"), (theme, "light", "dark")]) is RiskLevel.L3
    assert classify_changes([(risk, "1000", "2000"), (stop, True, False)]) is RiskLevel.L4
    assert classify_changes([]) is RiskLevel.L1


def test_validate_setting_value_range_and_types() -> None:
    """参数校验覆盖类型、范围与列表约束。"""
    min_score = get_setting_spec("setup.min_score")
    assert min_score is not None
    assert validate_setting_value(min_score, "70") == 70
    with pytest.raises(ValueError, match="不能大于"):
        validate_setting_value(min_score, 101)
    with pytest.raises(ValueError, match="需要整数"):
        validate_setting_value(min_score, True)

    symbols = get_setting_spec("agent.symbols")
    assert symbols is not None
    assert validate_setting_value(symbols, ("BTC-USDT", " ETH-USDT ")) == [
        "BTC-USDT",
        "ETH-USDT",
    ]
    with pytest.raises(ValueError, match="至少需要"):
        validate_setting_value(symbols, [])

    mode = get_setting_spec("setup.mode")
    assert mode is not None
    with pytest.raises(ValueError, match="必须是"):
        validate_setting_value(mode, "turbo")


def test_validate_rejects_nan_and_inf() -> None:
    """数值参数拒绝 NaN 与无穷值。"""
    spec = get_setting_spec("risk.atr_multiplier")
    assert spec is not None
    with pytest.raises(ValueError, match="NaN"):
        validate_setting_value(spec, "nan")
    with pytest.raises(ValueError, match="NaN"):
        validate_setting_value(spec, "inf")


def test_validate_str_list_and_unknown_constraints() -> None:
    """字符串长度、列表上限与未知类型校验均按声明生效。"""
    text_spec = SettingSpec(
        key="test.text",
        scope="global",
        type="str",
        title="文本",
        description="测试文本长度约束",
        constraints={"min_length": 2, "max_length": 4},
    )
    assert validate_setting_value(text_spec, " abc ") == "abc"
    with pytest.raises(ValueError, match="长度不能小于"):
        validate_setting_value(text_spec, "a")
    with pytest.raises(ValueError, match="长度不能大于"):
        validate_setting_value(text_spec, "abcde")

    symbols = get_setting_spec("agent.symbols")
    assert symbols is not None
    with pytest.raises(ValueError, match="最多允许"):
        validate_setting_value(symbols, [f"SYM{i}-USDT" for i in range(65)])

    unknown = SettingSpec(
        key="test.unknown",
        scope="global",
        type="json",  # type: ignore[arg-type]
        title="未知类型",
        description="测试未知类型兜底",
    )
    with pytest.raises(ValueError, match="不支持的参数类型"):
        validate_setting_value(unknown, "{}")


def test_risk_order_enum_classification() -> None:
    """显式 risk_order 声明可按枚举顺序判定风险方向。"""
    spec = SettingSpec(
        key="test.order",
        scope="global",
        type="enum",
        title="枚举顺序",
        description="测试 risk_order 分支",
        constraints={"enum": ["low", "mid", "high"], "risk_order": ["low", "mid", "high"]},
        risk_direction="higher_riskier",
        level_tighten=RiskLevel.L2,
        level_loosen=RiskLevel.L3,
    )
    assert classify_change(spec, "mid", "high") is RiskLevel.L3
    assert classify_change(spec, "high", "mid") is RiskLevel.L2
    assert classify_change(spec, "low", "mid") is RiskLevel.L3


def test_registry_lookup_and_unfiltered_listing() -> None:
    """未登记 key 返回 None，未指定作用域时返回全部声明。"""
    assert get_setting_spec("unknown.key") is None
    assert len(list_setting_specs()) == len(BUILTIN_SETTINGS)
