"""交易模块 API 路由：风控配置、币种覆盖、熔断与风控日志。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.exchange import service as _exchange_service
from astra_trade.backend.modules.trading import service as _service
from astra_trade.common.domain.risk import RiskConfigError


def build_risk_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建风控配置、币种覆盖、熔断与风控日志路由。"""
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

    @router.get("/api/risk/config", dependencies=[Depends(require_token)])
    async def risk_config(account_id: int | None = None) -> Any:
        """风控配置（按账户）。"""
        selected = await account_key(account_id)
        try:
            return await _service.get_risk_config(runtime(), selected)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.put("/api/risk/config", dependencies=[Depends(require_token)])
    async def update_risk_config(
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """更新风控配置（按账户）。"""
        selected = await account_key(account_id)
        try:
            return await _service.update_risk_config(runtime(), selected, body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (RiskConfigError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/api/risk/overrides/{symbol}", dependencies=[Depends(require_token)])
    async def save_risk_override(
        symbol: str,
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """保存某个币种的风控覆盖（按账户）。"""
        selected = await account_key(account_id)
        try:
            return await _service.save_risk_override(runtime(), selected, symbol, body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (RiskConfigError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/api/risk/overrides/{symbol}", dependencies=[Depends(require_token)])
    async def delete_risk_override(
        symbol: str,
        account_id: int | None = None,
    ) -> Any:
        """删除某个币种的风控覆盖（按账户）。"""
        selected = await account_key(account_id)
        try:
            return await _service.delete_risk_override(runtime(), selected, symbol)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/risk/kill-switch", dependencies=[Depends(require_token)])
    async def kill_switch(
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """停止新开仓（按账户）。"""
        selected = await account_key(account_id)
        try:
            return await _service.set_kill_switch(runtime(), selected, body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/risk/records", dependencies=[Depends(require_token)])
    async def risk_records(
        strategy_id: str | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
        account_id: int | None = None,
    ) -> Any:
        """风控记录（按账户）。"""
        selected = await account_key(account_id)
        try:
            return await _service.list_risk_records(
                runtime(), selected, strategy_id=strategy_id, limit=limit
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return router
