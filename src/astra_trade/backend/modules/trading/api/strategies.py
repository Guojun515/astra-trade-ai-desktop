"""交易模块 API 路由：策略查询、创建、编辑与启停动作。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from astra_trade.backend.infra.http import BadRequestError, NotFoundError, require_auth
from astra_trade.backend.modules.trading import service as _service
from astra_trade.backend.modules.trading.api.dependencies import (
    get_trading_runtime,
    resolve_account_key,
)
from astra_trade.backend.modules.trading.models.dto import StrategyWriteRequest

router = APIRouter(tags=["trading"], dependencies=[Depends(require_auth)])


@router.get("/api/strategies")
async def strategies(
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> Any:
    """策略列表。"""
    try:
        return await _service.list_strategies(runtime, selected)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc


@router.get("/api/strategies/{strategy_id}")
async def strategy_detail(
    strategy_id: str,
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> Any:
    """策略详情。"""
    try:
        return await _service.get_strategy_detail(runtime, selected, strategy_id)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc


@router.put("/api/strategies/{strategy_id}")
async def edit_strategy(
    strategy_id: str,
    body: StrategyWriteRequest,
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> Any:
    """编辑未启动策略；策略归属于所选账户。"""
    try:
        return await _service.edit_strategy_from_runtime(
            runtime, selected, strategy_id, body.model_dump(exclude_none=True)
        )
    except HTTPException:
        raise
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except Exception as exc:
        raise BadRequestError(str(exc)) from exc


@router.post("/api/strategies")
async def create_strategy(
    body: StrategyWriteRequest,
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> Any:
    """创建策略；策略归属于所选账户。"""
    try:
        return await _service.create_strategy_from_runtime(
            runtime, selected, body.model_dump(exclude_none=True)
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise BadRequestError(str(exc)) from exc


@router.post("/api/strategies/{strategy_id}/{action}")
async def strategy_action(
    strategy_id: str,
    action: str,
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> Any:
    """策略启动/暂停/恢复/停止/平仓。"""
    try:
        return await _service.run_strategy_action(runtime, selected, strategy_id, action)
    except _service.UnknownStrategyAction as exc:
        raise NotFoundError(str(exc)) from exc
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except Exception as exc:
        raise BadRequestError(str(exc)) from exc


__all__ = ["router"]
