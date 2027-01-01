"""交易所模块 API 路由：交易所对接配置管理（标准静态 APIRouter）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends, Request

from astra_trade.backend.infra.http import (
    BadRequestError,
    NotFoundError,
    OkResponse,
    require_auth,
)
from astra_trade.backend.modules.exchange import service as _service
from astra_trade.backend.modules.exchange.api.dependencies import (
    get_app_settings,
    get_test_exchange_cb,
    reload_worker_from_request,
)
from astra_trade.backend.modules.exchange.models.dto import (
    ExchangeDTO,
    ExchangeStatusDTO,
    ExchangeTestResponse,
    ExchangeWriteRequest,
)
from astra_trade.common.config import Settings

router = APIRouter(prefix="/api", tags=["exchange"], dependencies=[Depends(require_auth)])


@router.get("/exchange/status", response_model=ExchangeStatusDTO)
async def exchange_status(settings: Settings = Depends(get_app_settings)) -> ExchangeStatusDTO:
    """交易所连接配置摘要，不返回任何密钥。"""
    data = await _service.get_exchange_status(settings)
    return ExchangeStatusDTO.model_validate(data)


@router.post("/exchange/test", response_model=ExchangeTestResponse)
async def exchange_test(
    account_id: int | None = None,
    test_cb: Callable[[str | None], Awaitable[Any]] = Depends(get_test_exchange_cb),
) -> ExchangeTestResponse:
    """测试指定账户的交易所连接；未指定时使用主账户。"""
    selected = await _service.account_key(account_id)
    data = await test_cb(selected)
    return ExchangeTestResponse.model_validate(data if isinstance(data, dict) else {"result": data})


@router.get("/exchanges", response_model=list[ExchangeDTO])
async def list_exchanges() -> list[ExchangeDTO]:
    """列出交易所对接（不返回明文凭证）。"""
    rows = await _service.list_exchanges()
    return [ExchangeDTO.model_validate(row) for row in rows]


@router.post("/exchanges", response_model=ExchangeDTO)
async def save_exchange(body: ExchangeWriteRequest, request: Request) -> ExchangeDTO:
    """创建或更新交易所对接。"""
    try:
        payload = await _service.save_exchange(body.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    await reload_worker_from_request(request)
    return ExchangeDTO.model_validate(payload)


@router.put("/exchanges/{exchange_id}", response_model=ExchangeDTO)
async def update_exchange(
    exchange_id: int,
    body: ExchangeWriteRequest,
    request: Request,
) -> ExchangeDTO:
    """更新指定交易所对接。"""
    data = body.model_dump(exclude_unset=True)
    data["exchange_id"] = exchange_id
    try:
        payload = await _service.save_exchange(data)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    await reload_worker_from_request(request)
    return ExchangeDTO.model_validate(payload)


@router.post("/exchanges/{exchange_id}/default", response_model=ExchangeDTO)
async def default_exchange(exchange_id: int, request: Request) -> ExchangeDTO:
    """设置默认交易所对接。"""
    try:
        payload = await _service.set_default_exchange(exchange_id)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    await reload_worker_from_request(request)
    return ExchangeDTO.model_validate(payload)


@router.delete("/exchanges/{exchange_id}", response_model=OkResponse)
async def delete_exchange(exchange_id: int, request: Request) -> OkResponse:
    """删除交易所对接及其下属账户与加密凭证。"""
    try:
        await _service.delete_exchange(exchange_id)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    await reload_worker_from_request(request)
    return OkResponse(ok=True)


__all__ = ["router"]
