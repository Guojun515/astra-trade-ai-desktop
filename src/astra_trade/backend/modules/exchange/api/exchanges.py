"""交易所模块 API 路由：交易所对接配置管理。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.exchange import service as _service

from .utils import reload_worker


def build_exchanges_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建交易所对接配置路由。"""
    router = APIRouter()
    settings = ctx.settings
    require_token = ctx.require_token

    @router.get("/api/exchange/status", dependencies=[Depends(require_token)])
    async def exchange_status() -> dict[str, Any]:
        """交易所连接配置摘要，不返回任何密钥。"""
        return await _service.get_exchange_status(settings)

    @router.post("/api/exchange/test", dependencies=[Depends(require_token)])
    async def exchange_test(account_id: int | None = None) -> Any:
        """测试指定账户的交易所连接；未指定时使用主账户。"""
        if ctx.test_exchange is None:
            raise HTTPException(status_code=503, detail="后台服务暂不可用: 未注入交易所测试回调")
        selected = await _service.account_key(account_id)
        return await ctx.test_exchange(selected)

    @router.get("/api/exchanges", dependencies=[Depends(require_token)])
    async def list_exchanges() -> list[dict[str, Any]]:
        """列出交易所对接（不返回明文凭证）。"""
        return await _service.list_exchanges()

    @router.post("/api/exchanges", dependencies=[Depends(require_token)])
    async def save_exchange(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """创建或更新交易所对接。"""
        try:
            payload = await _service.save_exchange(body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await reload_worker(ctx)
        return payload

    @router.put("/api/exchanges/{exchange_id}", dependencies=[Depends(require_token)])
    async def update_exchange(exchange_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """更新指定交易所对接。"""
        return await save_exchange({**body, "exchange_id": exchange_id})

    @router.post(
        "/api/exchanges/{exchange_id}/default",
        dependencies=[Depends(require_token)],
    )
    async def default_exchange(exchange_id: int) -> dict[str, Any]:
        """设置默认交易所对接。"""
        try:
            payload = await _service.set_default_exchange(exchange_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await reload_worker(ctx)
        return payload

    @router.delete("/api/exchanges/{exchange_id}", dependencies=[Depends(require_token)])
    async def delete_exchange(exchange_id: int) -> dict[str, Any]:
        """删除交易所对接及其下属账户与加密凭证。"""
        try:
            await _service.delete_exchange(exchange_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await reload_worker(ctx)
        return {"ok": True}

    return router
