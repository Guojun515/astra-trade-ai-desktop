"""交易模块 API 路由：仪表盘聚合视图（标准静态 APIRouter）。"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog
from fastapi import APIRouter, Depends, Query, Request

from astra_trade.backend.infra.http import AppError, ServiceUnavailableError, require_auth
from astra_trade.backend.modules.trading import service as _service
from astra_trade.backend.modules.trading.api.dependencies import (
    get_manager,
    get_optional_agent_runtime,
    resolve_account_key,
)
from astra_trade.backend.modules.trading.models.dto import DashboardResponse

router = APIRouter(tags=["trading"], dependencies=[Depends(require_auth)])
logger = structlog.get_logger(__name__)


@router.get("/api/dashboard", response_model=DashboardResponse)
async def dashboard(
    request: Request,
    start_ms: int | None = Query(default=None, ge=0),
    manager: Any = Depends(get_manager),
    agent: Any = Depends(get_optional_agent_runtime),
    account: str | None = Depends(resolve_account_key),
) -> DashboardResponse:
    """仪表盘聚合：账户、持仓、策略、事件、风控与 Agent 状态。"""

    def runtime() -> Any:
        rt = getattr(request.app.state, "worker_runtime", None)
        if rt is None:
            raise ServiceUnavailableError("后台服务暂不可用: 未注入交易运行时")
        return rt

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
        except AppError as exc:
            return key, {"error": exc.message}
        except Exception:
            logger.exception("dashboard.fetch_failed", section=key)
            return key, {"error": "数据加载失败，请稍后重试"}

    keys = ("account", "pnl", "positions", "strategies", "events", "risk", "worker", "agent")
    payload = dict(await asyncio.gather(*(fetch(key) for key in keys)))
    payload["backend"] = manager.status().model_dump()
    return DashboardResponse.model_validate(payload)


__all__ = ["router"]
