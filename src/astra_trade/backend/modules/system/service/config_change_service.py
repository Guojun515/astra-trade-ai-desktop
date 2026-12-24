"""可修改系统参数注册表查询、变更留痕与回滚服务。

- 注册表：读取 ``common.settings_registry`` 中的声明式参数规格；
- 变更留痕：把每次参数修改的旧值/新值与风险级别写入 ``config_change_log``；
- 回滚：按配置键前缀路由到由各模块注册的回滚处理器，恢复旧值并标记已回滚。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from astra_trade.backend.modules.system.common.settings_registry import (
    SettingScope,
    classify_change,
    get_setting_spec,
    list_setting_specs,
)
from astra_trade.backend.modules.system.models.entity import ConfigChangeLog
from astra_trade.backend.modules.system.repository import ConfigChangeLogRepository
from astra_trade.common.utils.time import utc_now_ms

RollbackHandler = Callable[[str, Any], Awaitable[None]]


class ConfigChangeNotFoundError(KeyError):
    """变更记录不存在。"""


class ConfigChangeRollbackError(ValueError):
    """变更记录不可回滚或回滚处理器执行失败。"""


_ROLLBACK_HANDLERS: dict[str, RollbackHandler] = {}


def _config_change_repository() -> ConfigChangeLogRepository:
    """延迟构建绑定主库的变更留痕仓储，避免导入即连接数据库。"""
    return ConfigChangeLogRepository.default()


def register_rollback_handler(prefix: str, handler: RollbackHandler) -> None:
    """注册某类配置键的回滚处理器；同一前缀后注册者覆盖先注册者。"""
    _ROLLBACK_HANDLERS[prefix] = handler


def _encode_value(value: Any) -> str:
    """把任意参数值编码为 JSON 文本，保留布尔、数字与列表类型。"""
    return json.dumps(value, ensure_ascii=False, default=str)


def _decode_value(raw: str | None) -> Any:
    """把留痕文本还原为 Python 值；非 JSON 文本按原字符串返回。"""
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def _risk_level_for(config_key: str, old_value: Any, new_value: Any) -> str:
    """按参数声明表计算本次变更的风险级别；未登记参数按 L2 处理。"""
    spec = get_setting_spec(config_key)
    if spec is None:
        return "L2"
    try:
        return classify_change(spec, old_value, new_value).value
    except (TypeError, ValueError):
        return spec.level_tighten.value


def _to_dict(row: ConfigChangeLog) -> dict[str, Any]:
    """把 ORM 记录转为可序列化字典。"""
    return {
        "id": row.id,
        "config_key": row.config_key,
        "old_value": _decode_value(row.old_value),
        "new_value": _decode_value(row.new_value),
        "risk_level": row.risk_level,
        "status": row.status,
        "changed_by": row.changed_by,
        "reason": row.reason,
        "request_id": row.request_id,
        "changed_at_ms": row.changed_at_ms,
        "rolled_back_at_ms": row.rolled_back_at_ms,
        "rolled_back_by": row.rolled_back_by,
    }


def validate_and_classify_setting(
    config_key: str,
    old_value: Any,
    new_value: Any,
) -> dict[str, Any]:
    """校验系统参数并判定变更风险等级（供上层模块经服务门面调用）。

    Raises:
        ValueError: 参数未登记、已锁定（L4）或取值不符合约束。
    """
    from astra_trade.backend.modules.system.common.settings_registry import (
        validate_setting_value,
    )

    spec = get_setting_spec(config_key)
    if spec is None:
        raise ValueError(f"未在 SettingsRegistry 登记的参数: {config_key}")
    if spec.locked:
        raise ValueError(f"参数 {config_key} 已锁定（L4），禁止修改")
    normalized = validate_setting_value(spec, new_value)
    level = classify_change(spec, old_value, normalized)
    return {
        "key": spec.key,
        "title": spec.title,
        "risk_level": level.value,
        "normalized_value": str(normalized) if hasattr(normalized, "quantize") else normalized,
    }


def list_setting_registry(
    *,
    scope: SettingScope | None = None,
    config_key: str | None = None,
) -> list[dict[str, Any]]:
    """返回可修改系统参数声明表（可按作用域与键过滤）。"""
    specs = list_setting_specs(scope=scope)
    if config_key is not None:
        specs = [spec for spec in specs if spec.key == config_key]
    return [spec.to_dict() for spec in specs]


async def record_config_change(
    config_key: str,
    old_value: Any,
    new_value: Any,
    *,
    reason: str = "",
    changed_by: str = "user",
    request_id: str = "",
    changed_at_ms: int | None = None,
) -> dict[str, Any]:
    """记录一次参数变更，返回写入后的记录字典。"""
    repository = _config_change_repository()
    row = ConfigChangeLog(
        config_key=config_key,
        old_value=_encode_value(old_value),
        new_value=_encode_value(new_value),
        risk_level=_risk_level_for(config_key, old_value, new_value),
        status="applied",
        changed_by=changed_by,
        reason=reason,
        request_id=request_id,
        changed_at_ms=changed_at_ms if changed_at_ms is not None else utc_now_ms(),
    )
    saved = await repository.add(row)
    return _to_dict(saved)


async def list_config_changes(
    *,
    config_key: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """查询参数变更历史，按变更时间倒序。"""
    repository = _config_change_repository()
    rows = (
        await repository.recent_for_key(config_key, limit=limit)
        if config_key is not None
        else await repository.recent(limit=limit)
    )
    return [_to_dict(row) for row in rows]


def _resolve_rollback_handler(config_key: str) -> RollbackHandler | None:
    """按最长前缀匹配回滚处理器。"""
    matched: tuple[int, RollbackHandler] | None = None
    for prefix, handler in _ROLLBACK_HANDLERS.items():
        if config_key == prefix or config_key.startswith(prefix):
            length = len(prefix)
            if matched is None or length > matched[0]:
                matched = (length, handler)
    return None if matched is None else matched[1]


async def rollback_config_change(
    change_id: int,
    *,
    rolled_back_by: str = "user",
) -> dict[str, Any]:
    """回滚指定变更记录：调用处理器恢复旧值，并标记记录为已回滚。"""
    repository = _config_change_repository()
    row = await repository.get_by_id(change_id)
    if row is None:
        raise ConfigChangeNotFoundError(f"变更记录不存在: {change_id}")
    if row.status == "rolled_back":
        raise ConfigChangeRollbackError(f"变更记录已回滚: {change_id}")

    handler = _resolve_rollback_handler(row.config_key)
    if handler is None:
        raise ConfigChangeRollbackError(f"配置键暂不支持自动回滚: {row.config_key}")

    old_value = _decode_value(row.old_value)
    try:
        await handler(row.config_key, old_value)
    except Exception as exc:
        raise ConfigChangeRollbackError(f"回滚执行失败: {exc}") from exc

    rolled_back_at_ms = utc_now_ms()
    await repository.mark_rolled_back(
        change_id,
        rolled_back_by=rolled_back_by,
        rolled_back_at_ms=rolled_back_at_ms,
    )
    return {
        **_to_dict(row),
        "status": "rolled_back",
        "rolled_back_at_ms": rolled_back_at_ms,
        "rolled_back_by": rolled_back_by,
    }


def _ui_settings_keys() -> Mapping[str, str]:
    """系统 UI 设置的字段名 → ``sys_config`` 键映射。"""
    return {
        "theme": "ui.theme",
        "close_action": "ui.close_action",
        "close_prompt": "ui.close_prompt",
        "tray_notify": "ui.tray_notify",
        "depth_color": "ui.depth_color",
        "kline_session_mode": "market.kline_session_mode",
        "sidebar_collapsed": "ui.sidebar_collapsed",
        "market_side_collapsed": "ui.market_side_collapsed",
    }


def _build_default_handlers() -> dict[str, RollbackHandler]:
    """构造系统 UI 设置的默认回滚处理器（惰性导入避免循环依赖）。"""

    async def _rollback_ui(config_key: str, old_value: Any) -> None:
        from astra_trade.backend.modules.system.service import system_service

        field_name = next(
            (name for name, key in _ui_settings_keys().items() if key == config_key),
            None,
        )
        if field_name is None:
            raise ValueError(f"未知 UI 配置键: {config_key}")
        await system_service.update_ui_settings({field_name: old_value})

    return {"ui.": _rollback_ui, "market.": _rollback_ui}


def register_default_rollback_handlers() -> None:
    """注册系统模块内置的 UI/展示设置回滚处理器（幂等）。"""
    for prefix, handler in _build_default_handlers().items():
        _ROLLBACK_HANDLERS.setdefault(prefix, handler)


__all__ = [
    "ConfigChangeNotFoundError",
    "ConfigChangeRollbackError",
    "RollbackHandler",
    "list_config_changes",
    "list_setting_registry",
    "record_config_change",
    "register_default_rollback_handlers",
    "register_rollback_handler",
    "rollback_config_change",
    "validate_and_classify_setting",
]
