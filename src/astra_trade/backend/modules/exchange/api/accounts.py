"""交易所模块 API 路由：交易所账户管理。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

import contextlib
from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.exchange import service as _service

from .utils import reload_worker


def build_accounts_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建交易所账户路由。"""
    router = APIRouter()
    settings = ctx.settings
    require_token = ctx.require_token

    @router.get("/api/exchange-accounts", dependencies=[Depends(require_token)])
    async def list_exchange_accounts(exchange_id: int | None = None) -> list[dict[str, Any]]:
        """列出交易所账户。"""
        return await _service.list_exchange_accounts(exchange_id=exchange_id)

    @router.post("/api/exchange-accounts", dependencies=[Depends(require_token)])
    async def save_exchange_account(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """创建或更新交易所账户。"""
        try:
            payload = await _service.save_exchange_account(body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await reload_worker(ctx)
        return payload

    @router.put(
        "/api/exchange-accounts/{account_id}",
        dependencies=[Depends(require_token)],
    )
    async def update_exchange_account(
        account_id: int, body: dict[str, Any] = Body(...)
    ) -> dict[str, Any]:
        """更新指定交易所账户。"""
        return await save_exchange_account({**body, "account_id": account_id})

    @router.post(
        "/api/exchange-accounts/{account_id}/default",
        dependencies=[Depends(require_token)],
    )
    async def default_exchange_account(account_id: int) -> dict[str, Any]:
        """设置交易所内默认账户。"""
        try:
            payload = await _service.set_default_exchange_account(account_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await reload_worker(ctx)
        return payload

    @router.post(
        "/api/exchange-accounts/{account_id}/deposit",
        dependencies=[Depends(require_token)],
    )
    async def deposit_exchange_account(
        account_id: int, body: dict[str, Any] = Body(...)
    ) -> dict[str, Any]:
        """给模拟交易所的账户充入虚拟资金。

        余额由适配器每次直接读库，因此这里无需重载账户运行时，避免打断策略循环。
        """
        try:
            return await _service.deposit_demo_funds(account_id, body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get(
        "/api/exchange-accounts/{account_id}/cash-flows",
        dependencies=[Depends(require_token)],
    )
    async def list_exchange_account_cash_flows(
        account_id: int, limit: int = 200
    ) -> list[dict[str, Any]]:
        """列出账户的资金流水（充入 / 划出），按时间倒序。"""
        try:
            return await _service.list_account_cash_flows(account_id, limit=limit)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete(
        "/api/exchange-accounts/{account_id}",
        dependencies=[Depends(require_token)],
    )
    async def delete_exchange_account(account_id: int) -> dict[str, Any]:
        """删除交易所账户，并清理其名下的历史数据与模拟盘状态文件。"""
        try:
            await _service.delete_exchange_account(account_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await reload_worker(ctx)
        # 模拟盘适配器把持仓/订单/已实现盈亏持久化在按账户主键命名的独立 JSON
        # 文件里；若不删除，新建账户复用同一主键时旧的模拟持仓会被重新加载。
        # 上面的 reload 已停掉该账户的适配器（账户已不在库中，不会再建），此刻
        # 删文件不会被回写。
        state_file = settings.data_dir / "demo" / f"account_{account_id}.json"
        with contextlib.suppress(OSError):
            state_file.unlink(missing_ok=True)
        return {"ok": True}

    @router.get("/api/accounts/selectable", dependencies=[Depends(require_token)])
    async def selectable_accounts() -> list[dict[str, Any]]:
        """列出可切换的账户：已启用，且已配置凭证或属于模拟交易所。"""
        return await _service.list_selectable_accounts()

    @router.post("/api/accounts/switch", dependencies=[Depends(require_token)])
    async def switch_account(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """切换全局默认账户；跨交易所时同时切换默认交易所。"""
        account_id = int(body.get("account_id") or 0)
        if account_id <= 0:
            raise HTTPException(status_code=400, detail="account_id 必须大于 0")
        try:
            payload = await _service.switch_account(account_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await reload_worker(ctx)
        return payload

    return router
