"""交易所模块 API 路由：账户 × 合约杠杆配置与下发同步（标准静态 APIRouter）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends

from astra_trade.backend.infra.http import BadRequestError, NotFoundError, require_auth
from astra_trade.backend.modules.exchange import service as _service
from astra_trade.backend.modules.exchange.api.dependencies import (
    get_list_leverage_cb,
    get_save_leverage_cb,
    get_sync_leverage_cb,
)
from astra_trade.backend.modules.exchange.models.dto import (
    LeverageSnapshotDTO,
    LeverageWriteRequest,
)

router = APIRouter(
    prefix="/api/exchange-accounts",
    tags=["exchange"],
    dependencies=[Depends(require_auth)],
)


@router.get("/{account_id}/leverages", response_model=LeverageSnapshotDTO)
async def exchange_leverages(
    account_id: int,
    refresh: bool = False,
    list_cb: Callable[[str | None, bool], Awaitable[Any]] = Depends(get_list_leverage_cb),
) -> LeverageSnapshotDTO:
    """账户-合约杠杆配置；``refresh`` 为真时回读交易所实际值。"""
    selected = await _service.account_key(account_id)
    try:
        data = await list_cb(selected, refresh)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return LeverageSnapshotDTO.model_validate(data if isinstance(data, dict) else {"items": data})


@router.put("/{account_id}/leverages", response_model=LeverageSnapshotDTO)
async def save_exchange_leverages(
    account_id: int,
    body: LeverageWriteRequest,
    save_cb: Callable[[str | None, dict[str, Any]], Awaitable[Any]] = Depends(get_save_leverage_cb),
) -> LeverageSnapshotDTO:
    """保存期望杠杆；只落库，不下发交易所。"""
    selected = await _service.account_key(account_id)
    try:
        data = await save_cb(selected, body.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return LeverageSnapshotDTO.model_validate(data if isinstance(data, dict) else {"items": data})


@router.post("/{account_id}/leverages/sync", response_model=LeverageSnapshotDTO)
async def sync_exchange_leverages(
    account_id: int,
    body: LeverageWriteRequest,
    sync_cb: Callable[[str | None, dict[str, Any]], Awaitable[Any]] = Depends(get_sync_leverage_cb),
) -> LeverageSnapshotDTO:
    """保存并下发杠杆到交易所；逐合约返回结果，耗时较长。"""
    selected = await _service.account_key(account_id)
    try:
        data = await sync_cb(selected, body.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return LeverageSnapshotDTO.model_validate(data if isinstance(data, dict) else {"items": data})


__all__ = ["router"]
