"""T8 系统参数注册表风险分级、L4 锁定与回滚处理器单元测试。"""

from __future__ import annotations

import pytest

from astra_trade.backend.modules.system.common.settings_registry import (
    RiskLevel,
    classify_change,
    get_setting_spec,
    validate_setting_value,
)
from astra_trade.backend.modules.system.service import (
    register_default_rollback_handlers,
    register_rollback_handler,
)


def test_settings_registry_risk_direction_and_l4_locks() -> None:
    """校验风控/机会引擎/对话默认档位的收紧/放宽判定及 L4 锁死拒绝。"""
    # 风控收紧 -> L2，放宽 -> L3
    risk_cap = get_setting_spec("risk.max_position_amount")
    assert risk_cap is not None
    assert classify_change(risk_cap, "2000", "1000") is RiskLevel.L2
    assert classify_change(risk_cap, "1000", "3000") is RiskLevel.L3

    # 机会引擎最低评分：提高门槛=收紧(L2)，降低门槛=放宽(L3)
    min_score = get_setting_spec("setup.min_score")
    assert min_score is not None
    assert classify_change(min_score, 60, 75) is RiskLevel.L2
    assert classify_change(min_score, 75, 50) is RiskLevel.L3

    # 三档对话权限：read_only < ask < auto
    perm = get_setting_spec("chat.default_permission_mode")
    assert perm is not None
    assert validate_setting_value(perm, "ask") == "ask"
    assert classify_change(perm, "ask", "read_only") is RiskLevel.L2
    assert classify_change(perm, "ask", "auto") is RiskLevel.L3
    with pytest.raises(ValueError):
        validate_setting_value(perm, "autonomous")

    # L4 锁死参数必须拒绝修改
    for locked_key in ("risk.stop_loss_enabled", "security.api_credentials"):
        spec = get_setting_spec(locked_key)
        assert spec is not None
        assert spec.locked is True
        assert classify_change(spec, True, False) is RiskLevel.L4
        with pytest.raises(ValueError):
            validate_setting_value(spec, False)


def test_rollback_handler_registration_idempotent() -> None:
    """验证默认回滚处理器与扩展前缀处理器可幂等注册。"""
    register_default_rollback_handlers()

    async def _noop(key: str, old_value: object) -> None:
        _ = (key, old_value)

    for prefix in ("risk.", "setup.", "agent.", "ai.task_binding.", "chat."):
        register_rollback_handler(prefix, _noop)
