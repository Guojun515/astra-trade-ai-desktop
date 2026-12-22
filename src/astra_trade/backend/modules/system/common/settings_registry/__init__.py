"""可修改系统参数的声明式注册表门面。"""

from __future__ import annotations

from astra_trade.backend.modules.system.common.settings_registry.builtin import (
    BUILTIN_SETTINGS as BUILTIN_SETTINGS,
)
from astra_trade.backend.modules.system.common.settings_registry.builtin import (
    builtin_settings as builtin_settings,
)
from astra_trade.backend.modules.system.common.settings_registry.builtin import (
    get_setting_spec as get_setting_spec,
)
from astra_trade.backend.modules.system.common.settings_registry.builtin import (
    list_setting_specs as list_setting_specs,
)
from astra_trade.backend.modules.system.common.settings_registry.spec import (
    RiskDirection as RiskDirection,
)
from astra_trade.backend.modules.system.common.settings_registry.spec import (
    RiskLevel as RiskLevel,
)
from astra_trade.backend.modules.system.common.settings_registry.spec import (
    SettingScope as SettingScope,
)
from astra_trade.backend.modules.system.common.settings_registry.spec import (
    SettingSpec as SettingSpec,
)
from astra_trade.backend.modules.system.common.settings_registry.spec import (
    SettingType as SettingType,
)
from astra_trade.backend.modules.system.common.settings_registry.spec import (
    classify_change as classify_change,
)
from astra_trade.backend.modules.system.common.settings_registry.spec import (
    classify_changes as classify_changes,
)
from astra_trade.backend.modules.system.common.settings_registry.spec import (
    validate_setting_value as validate_setting_value,
)

__all__ = [
    "BUILTIN_SETTINGS",
    "RiskDirection",
    "RiskLevel",
    "SettingScope",
    "SettingSpec",
    "SettingType",
    "builtin_settings",
    "classify_change",
    "classify_changes",
    "get_setting_spec",
    "list_setting_specs",
    "validate_setting_value",
]
