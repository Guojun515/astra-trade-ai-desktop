"""系统模块 API 路由：UI 设置与参数变更管理。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from contextlib import suppress
from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.system import service as _system_service


def build_settings_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建 UI 设置与参数变更管理路由。"""
    router = APIRouter()
    require_token = ctx.require_token
    # 确保系统模块内置的 UI/展示设置回滚处理器已注册（幂等）。
    _system_service.register_default_rollback_handlers()

    @router.get("/api/ui/settings", dependencies=[Depends(require_token)])
    async def ui_settings() -> dict[str, Any]:
        """读取 UI 设置（持久化在 ``sys_config``）。"""
        return await _system_service.get_ui_settings()

    @router.put("/api/ui/settings", dependencies=[Depends(require_token)])
    async def update_ui_settings(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """更新 UI 设置；写入 ``sys_config`` 并同步运行时缓存。"""
        try:
            saved = await _system_service.update_ui_settings(body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if "kline_session_mode" in body:
            from astra_trade.common.domain.kline_session import normalize_kline_session_mode

            raw_mode = normalize_kline_session_mode(body["kline_session_mode"]).value
            with suppress(Exception):
                setter = ctx.set_kline_session_mode
                if setter is not None:
                    setter(raw_mode)
            with suppress(Exception):
                resetter = ctx.reset_agent_scanner_cache
                if resetter is not None:
                    resetter()
        return saved

    @router.get("/api/settings/registry", dependencies=[Depends(require_token)])
    async def settings_registry(
        scope: str | None = Query(default=None),
        key: str | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        """列出可修改系统参数声明表；可按作用域与配置键过滤。"""
        if scope is not None and scope not in {"global", "account", "symbol"}:
            raise HTTPException(status_code=400, detail=f"不支持的参数作用域: {scope}")
        return _system_service.list_setting_registry(
            scope=scope,  # type: ignore[arg-type]
            config_key=key,
        )

    @router.get("/api/config-changes", dependencies=[Depends(require_token)])
    async def config_changes(
        key: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        """查询系统参数变更留痕（按变更时间倒序）。"""
        return await _system_service.list_config_changes(config_key=key, limit=limit)

    @router.post(
        "/api/config-changes/{change_id}/rollback",
        dependencies=[Depends(require_token)],
    )
    async def rollback_config_change_route(
        change_id: int,
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        """回滚指定参数变更记录，恢复变更前旧值。"""
        operator = str(body.get("operator") or "ui").strip() or "ui"
        try:
            return await _system_service.rollback_config_change(
                change_id,
                rolled_back_by=operator,
            )
        except _system_service.ConfigChangeNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except _system_service.ConfigChangeRollbackError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
