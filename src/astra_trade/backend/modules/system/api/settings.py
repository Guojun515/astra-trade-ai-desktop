"""系统模块 API 路由：UI 设置与参数变更管理（标准静态 APIRouter）。"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from typing import Literal, cast

from fastapi import APIRouter, Body, Depends, Query

from astra_trade.backend.infra.http import BadRequestError, NotFoundError, require_auth
from astra_trade.backend.modules.system import service as _system_service
from astra_trade.backend.modules.system.api.dependencies import (
    get_kline_mode_setter,
    get_scanner_cache_resetter,
)
from astra_trade.backend.modules.system.models.dto import (
    ConfigChangeDTO,
    ConfigChangeRollbackRequest,
    SettingSpecDTO,
    UiSettingsDTO,
    UiSettingsUpdateRequest,
)
from astra_trade.common.domain.kline_session import normalize_kline_session_mode

router = APIRouter(prefix="/api", tags=["settings"], dependencies=[Depends(require_auth)])
_system_service.register_default_rollback_handlers()


@router.get("/ui/settings", response_model=UiSettingsDTO)
async def ui_settings() -> UiSettingsDTO:
    """读取 UI 设置（持久化在 ``sys_config``）。"""
    data = await _system_service.get_ui_settings()
    return UiSettingsDTO.model_validate(data)


@router.put("/ui/settings", response_model=UiSettingsDTO)
async def update_ui_settings(
    body: UiSettingsUpdateRequest,
    set_kline_mode: Callable[[str], None] | None = Depends(get_kline_mode_setter),
    reset_scanner_cache: Callable[[], None] | None = Depends(get_scanner_cache_resetter),
) -> UiSettingsDTO:
    """更新 UI 设置；写入 ``sys_config`` 并同步运行时缓存。"""
    updates = body.model_dump(exclude_unset=True)
    try:
        saved = await _system_service.update_ui_settings(updates)
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    if "kline_session_mode" in updates and updates["kline_session_mode"] is not None:
        raw_mode = normalize_kline_session_mode(updates["kline_session_mode"]).value
        with suppress(Exception):
            if set_kline_mode is not None:
                set_kline_mode(raw_mode)
        with suppress(Exception):
            if reset_scanner_cache is not None:
                reset_scanner_cache()
    return UiSettingsDTO.model_validate(saved)


@router.get("/settings/registry", response_model=list[SettingSpecDTO])
async def settings_registry(
    scope: str | None = Query(default=None),
    key: str | None = Query(default=None),
) -> list[SettingSpecDTO]:
    """列出可修改系统参数声明表；可按作用域与配置键过滤。"""
    if scope is not None and scope not in {"global", "account", "symbol"}:
        raise BadRequestError(f"不支持的参数作用域: {scope}")
    typed_scope = cast(Literal["global", "account", "symbol"] | None, scope)
    rows = _system_service.list_setting_registry(scope=typed_scope, config_key=key)
    return [SettingSpecDTO.model_validate(row) for row in rows]


@router.get("/config-changes", response_model=list[ConfigChangeDTO])
async def config_changes(
    key: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
) -> list[ConfigChangeDTO]:
    """查询系统参数变更留痕（按变更时间倒序）。"""
    rows = await _system_service.list_config_changes(config_key=key, limit=limit)
    return [ConfigChangeDTO.model_validate(row) for row in rows]


@router.post("/config-changes/{change_id}/rollback", response_model=ConfigChangeDTO)
async def rollback_config_change_route(
    change_id: int,
    body: ConfigChangeRollbackRequest = Body(default_factory=ConfigChangeRollbackRequest),
) -> ConfigChangeDTO:
    """回滚指定参数变更记录，恢复变更前旧值。"""
    operator = str(body.operator or "ui").strip() or "ui"
    try:
        row = await _system_service.rollback_config_change(
            change_id,
            rolled_back_by=operator,
        )
    except _system_service.ConfigChangeNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc
    except _system_service.ConfigChangeRollbackError as exc:
        raise BadRequestError(str(exc)) from exc
    return ConfigChangeDTO.model_validate(row)


__all__ = ["router"]
