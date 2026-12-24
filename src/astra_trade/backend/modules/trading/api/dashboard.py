"""交易模块 API 路由：仪表盘聚合视图。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.exchange import service as _exchange_service
from astra_trade.backend.modules.trading import service as _service


def build_dashboard_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建仪表盘聚合路由。"""
    router = APIRouter()
    manager = ctx.manager
    agent = ctx.agent_runtime
    require_token = ctx.require_token

    def runtime() -> Any:
        """读取交易运行时；未注入时返回 503。"""
        if ctx.worker_runtime is None:
            raise HTTPException(status_code=503, detail="后台服务暂不可用: 未注入交易运行时")
        return ctx.worker_runtime

    @router.get("/api/dashboard", dependencies=[Depends(require_token)])
    async def dashboard(
        account_id: int | None = None,
        start_ms: int | None = Query(default=None, ge=0),
    ) -> dict[str, Any]:
        """仪表盘聚合：账户、持仓、策略、事件、风控与 Agent 状态。"""
        account = await _exchange_service.account_key(account_id)

        async def fetch(key: str) -> tuple[str, Any]:
            try:
                rt = runtime()
                if key == "account":
                    return key, await _service.get_account_snapshot(rt, account)
                if key == "pnl":
                    forwarded = await _service.get_account_pnl(rt, account, start_ms or 0)
                    if start_ms is None and isinstance(forwarded, dict):
                        return key, {**forwarded, "range_pnl": None}
                    return key, forwarded
                if key == "positions":
                    return key, await _service.list_positions(rt, account)
                if key == "strategies":
                    return key, await _service.list_strategies(rt, account)
                if key == "events":
                    return key, await _service.list_events(rt, account, limit=100)
                if key == "risk":
                    return key, await _service.get_risk_config(rt, account)
                if key == "worker":
                    return key, _service.runtime_state(rt)
                if agent is None:
                    return key, {"error": "Agent 运行时不可用"}
                return key, agent.status()
            except HTTPException as exc:
                return key, {"error": exc.detail}
            except Exception as exc:
                return key, {"error": str(exc)}

        keys = ("account", "pnl", "positions", "strategies", "events", "risk", "worker", "agent")
        payload = dict(await asyncio.gather(*(fetch(key) for key in keys)))
        payload["backend"] = manager.status().model_dump()
        return payload

    return router
