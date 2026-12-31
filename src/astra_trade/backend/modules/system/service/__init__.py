"""System service exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.system.service.config_change_service import (
        ConfigChangeNotFoundError as ConfigChangeNotFoundError,
    )
    from astra_trade.backend.modules.system.service.config_change_service import (
        ConfigChangeRollbackError as ConfigChangeRollbackError,
    )
    from astra_trade.backend.modules.system.service.config_change_service import (
        list_config_changes as list_config_changes,
    )
    from astra_trade.backend.modules.system.service.config_change_service import (
        list_setting_registry as list_setting_registry,
    )
    from astra_trade.backend.modules.system.service.config_change_service import (
        record_config_change as record_config_change,
    )
    from astra_trade.backend.modules.system.service.config_change_service import (
        register_default_rollback_handlers as register_default_rollback_handlers,
    )
    from astra_trade.backend.modules.system.service.config_change_service import (
        register_rollback_handler as register_rollback_handler,
    )
    from astra_trade.backend.modules.system.service.config_change_service import (
        rollback_config_change as rollback_config_change,
    )
    from astra_trade.backend.modules.system.service.config_change_service import (
        validate_and_classify_setting as validate_and_classify_setting,
    )
    from astra_trade.backend.modules.system.service.system_service import (
        file_size as file_size,
    )
    from astra_trade.backend.modules.system.service.system_service import (
        get_ui_settings as get_ui_settings,
    )
    from astra_trade.backend.modules.system.service.system_service import (
        read_last_cleanup_ms as read_last_cleanup_ms,
    )
    from astra_trade.backend.modules.system.service.system_service import (
        released_bytes as released_bytes,
    )
    from astra_trade.backend.modules.system.service.system_service import (
        save_last_cleanup_ms as save_last_cleanup_ms,
    )
    from astra_trade.backend.modules.system.service.system_service import (
        shrink_db_memory as shrink_db_memory,
    )
    from astra_trade.backend.modules.system.service.system_service import (
        system_config_repository as system_config_repository,
    )
    from astra_trade.backend.modules.system.service.system_service import (
        update_ui_settings as update_ui_settings,
    )

_EXPORT_MODULES: dict[str, str] = {
    "ConfigChangeNotFoundError": (
        "astra_trade.backend.modules.system.service.config_change_service"
    ),
    "ConfigChangeRollbackError": (
        "astra_trade.backend.modules.system.service.config_change_service"
    ),
    "file_size": "astra_trade.backend.modules.system.service.system_service",
    "get_ui_settings": "astra_trade.backend.modules.system.service.system_service",
    "list_config_changes": "astra_trade.backend.modules.system.service.config_change_service",
    "list_setting_registry": "astra_trade.backend.modules.system.service.config_change_service",
    "read_last_cleanup_ms": "astra_trade.backend.modules.system.service.system_service",
    "record_config_change": "astra_trade.backend.modules.system.service.config_change_service",
    "register_default_rollback_handlers": (
        "astra_trade.backend.modules.system.service.config_change_service"
    ),
    "register_rollback_handler": (
        "astra_trade.backend.modules.system.service.config_change_service"
    ),
    "released_bytes": "astra_trade.backend.modules.system.service.system_service",
    "rollback_config_change": ("astra_trade.backend.modules.system.service.config_change_service"),
    "save_last_cleanup_ms": "astra_trade.backend.modules.system.service.system_service",
    "shrink_db_memory": "astra_trade.backend.modules.system.service.system_service",
    "system_config_repository": "astra_trade.backend.modules.system.service.system_service",
    "update_ui_settings": "astra_trade.backend.modules.system.service.system_service",
    "validate_and_classify_setting": (
        "astra_trade.backend.modules.system.service.config_change_service"
    ),
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "ConfigChangeNotFoundError",
    "ConfigChangeRollbackError",
    "file_size",
    "get_ui_settings",
    "list_config_changes",
    "list_setting_registry",
    "read_last_cleanup_ms",
    "record_config_change",
    "register_default_rollback_handlers",
    "register_rollback_handler",
    "released_bytes",
    "rollback_config_change",
    "save_last_cleanup_ms",
    "shrink_db_memory",
    "system_config_repository",
    "update_ui_settings",
    "validate_and_classify_setting",
]
