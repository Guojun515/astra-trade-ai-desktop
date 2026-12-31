"""入场闸门独立配置标准 FastAPI 路由（``/api/agent/gates``）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from astra_trade.backend.infra.http import (
    BadRequestError,
    NotFoundError,
    require_auth,
)
from astra_trade.backend.modules.agent.api.dependencies import get_agent_runtime
from astra_trade.backend.modules.agent.auto import service as _service
from astra_trade.backend.modules.agent.models.dto import (
    GateItemDTO,
    GateListResponse,
    GateUpdateRequest,
)

router = APIRouter(prefix="/api/agent/gates", tags=["gates"], dependencies=[Depends(require_auth)])


@router.get("", response_model=GateListResponse)
async def list_gates(
    exchange_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    runtime: Any = Depends(get_agent_runtime),
) -> GateListResponse:
    """按重要程度序号（``#1..#13``）返回当前账户的闸门规则配置与只读全局参数。"""
    return await _service.list_gates(runtime, exchange_id=exchange_id, account_id=account_id)


@router.put("/{gate_code}", response_model=GateItemDTO)
async def update_gate(
    gate_code: str,
    body: GateUpdateRequest,
    exchange_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    runtime: Any = Depends(get_agent_runtime),
) -> GateItemDTO:
    """更新单条闸门的启停、排序或私有参数（硬拒绝夹带公共全局参数）。"""
    try:
        return await _service.update_gate(
            runtime,
            gate_code,
            enabled=body.enabled,
            priority_order=body.priority_order,
            params=body.params,
            exchange_id=exchange_id,
            account_id=account_id,
            reason=body.reason,
        )
    except _service.GateNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc
    except _service.GateValidationError as exc:
        raise BadRequestError(str(exc)) from exc


@router.post("/{gate_code}/reset", response_model=GateItemDTO)
async def reset_gate(
    gate_code: str,
    exchange_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    runtime: Any = Depends(get_agent_runtime),
) -> GateItemDTO:
    """恢复指定闸门为出厂默认值。"""
    try:
        return await _service.reset_gate(
            runtime,
            gate_code,
            exchange_id=exchange_id,
            account_id=account_id,
        )
    except _service.GateNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc


__all__ = ["get_agent_runtime", "router"]
