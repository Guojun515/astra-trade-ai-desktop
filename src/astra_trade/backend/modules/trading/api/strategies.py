"""交易模块 API 路由：策略查询、创建、编辑与启停动作。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.exchange import service as _exchange_service
from astra_trade.backend.modules.trading import service as _service


def build_strategies_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建策略管理路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    def runtime() -> Any:
        """读取交易运行时；未注入时返回 503。"""
        if ctx.worker_runtime is None:
            raise HTTPException(status_code=503, detail="后台服务暂不可用: 未注入交易运行时")
        return ctx.worker_runtime

    async def account_key(account_id: int | None) -> str | None:
        """把账户主键解析为运行时键。"""
        return await _exchange_service.account_key(account_id)

    @router.get("/api/strategies", dependencies=[Depends(require_token)])
    async def strategies(account_id: int | None = None) -> Any:
        """策略列表。"""
        selected = await account_key(account_id)
        try:
            return await _service.list_strategies(runtime(), selected)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/strategies/{strategy_id}", dependencies=[Depends(require_token)])
    async def strategy_detail(strategy_id: str, account_id: int | None = None) -> Any:
        """策略详情。"""
        selected = await account_key(account_id)
        try:
            return await _service.get_strategy_detail(runtime(), selected, strategy_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.put("/api/strategies/{strategy_id}", dependencies=[Depends(require_token)])
    async def edit_strategy(
        strategy_id: str,
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """编辑未启动策略；策略归属于所选账户。"""
        selected = await account_key(account_id)
        try:
            return await _service.edit_strategy_from_runtime(runtime(), selected, strategy_id, body)
        except HTTPException:
            raise
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/strategies", dependencies=[Depends(require_token)])
    async def create_strategy(
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """创建策略；策略归属于所选账户。"""
        selected = await account_key(account_id)
        try:
            return await _service.create_strategy_from_runtime(runtime(), selected, body)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post(
        "/api/strategies/{strategy_id}/{action}",
        dependencies=[Depends(require_token)],
    )
    async def strategy_action(
        strategy_id: str,
        action: str,
        account_id: int | None = None,
    ) -> Any:
        """策略启动/暂停/恢复/停止/平仓。"""
        selected = await account_key(account_id)
        try:
            return await _service.run_strategy_action(runtime(), selected, strategy_id, action)
        except _service.UnknownStrategyAction as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
