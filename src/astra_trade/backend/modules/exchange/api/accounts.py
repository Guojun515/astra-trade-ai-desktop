"""交易所模块 API 路由：交易所账户管理（标准静态 APIRouter）。"""

from __future__ import annotations

import contextlib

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
    reload_worker_from_request,
)
from astra_trade.backend.modules.exchange.models.dto import (
    AccountSwitchRequest,
    AccountSwitchResponse,
    CashFlowDTO,
    DemoDepositRequest,
    DemoDepositResponse,
    ExchangeAccountDTO,
    ExchangeAccountWriteRequest,
)
from astra_trade.common.config import Settings

router = APIRouter(prefix="/api", tags=["exchange"], dependencies=[Depends(require_auth)])


@router.get("/exchange-accounts", response_model=list[ExchangeAccountDTO])
async def list_exchange_accounts(exchange_id: int | None = None) -> list[ExchangeAccountDTO]:
    """列出交易所账户。"""
    rows = await _service.list_exchange_accounts(exchange_id=exchange_id)
    return [ExchangeAccountDTO.model_validate(row) for row in rows]


@router.post("/exchange-accounts", response_model=ExchangeAccountDTO)
async def save_exchange_account(
    body: ExchangeAccountWriteRequest,
    request: Request,
) -> ExchangeAccountDTO:
    """创建或更新交易所账户。"""
    try:
        payload = await _service.save_exchange_account(body.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    await reload_worker_from_request(request)
    return ExchangeAccountDTO.model_validate(payload)


@router.put("/exchange-accounts/{account_id}", response_model=ExchangeAccountDTO)
async def update_exchange_account(
    account_id: int,
    body: ExchangeAccountWriteRequest,
    request: Request,
) -> ExchangeAccountDTO:
    """更新指定交易所账户。"""
    data = body.model_dump(exclude_unset=True)
    data["account_id"] = account_id
    try:
        payload = await _service.save_exchange_account(data)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    await reload_worker_from_request(request)
    return ExchangeAccountDTO.model_validate(payload)


@router.post("/exchange-accounts/{account_id}/default", response_model=ExchangeAccountDTO)
async def default_exchange_account(account_id: int, request: Request) -> ExchangeAccountDTO:
    """设置交易所内默认账户。"""
    try:
        payload = await _service.set_default_exchange_account(account_id)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    await reload_worker_from_request(request)
    return ExchangeAccountDTO.model_validate(payload)


@router.post("/exchange-accounts/{account_id}/deposit", response_model=DemoDepositResponse)
async def deposit_exchange_account(
    account_id: int,
    body: DemoDepositRequest,
) -> DemoDepositResponse:
    """给模拟交易所的账户充入虚拟资金。"""
    try:
        data = await _service.deposit_demo_funds(account_id, body.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return DemoDepositResponse.model_validate(data)


@router.get("/exchange-accounts/{account_id}/cash-flows", response_model=list[CashFlowDTO])
async def list_exchange_account_cash_flows(account_id: int, limit: int = 200) -> list[CashFlowDTO]:
    """列出账户的资金流水（充入 / 划出），按时间倒序。"""
    try:
        rows = await _service.list_account_cash_flows(account_id, limit=limit)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return [CashFlowDTO.model_validate(row) for row in rows]


@router.delete("/exchange-accounts/{account_id}", response_model=OkResponse)
async def delete_exchange_account(
    account_id: int,
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> OkResponse:
    """删除交易所账户，并清理其名下的历史数据与模拟盘状态文件。"""
    try:
        await _service.delete_exchange_account(account_id)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    await reload_worker_from_request(request)
    state_file = settings.data_dir / "demo" / f"account_{account_id}.json"
    with contextlib.suppress(OSError):
        state_file.unlink(missing_ok=True)
    return OkResponse(ok=True)


@router.get("/accounts/selectable", response_model=list[ExchangeAccountDTO])
async def selectable_accounts() -> list[ExchangeAccountDTO]:
    """列出可切换的账户：已启用，且已配置凭证或属于模拟交易所。"""
    rows = await _service.list_selectable_accounts()
    return [ExchangeAccountDTO.model_validate(row) for row in rows]


@router.post("/accounts/switch", response_model=AccountSwitchResponse)
async def switch_account(body: AccountSwitchRequest, request: Request) -> AccountSwitchResponse:
    """切换全局默认账户；跨交易所时同时切换默认交易所。"""
    try:
        payload = await _service.switch_account(body.account_id)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    await reload_worker_from_request(request)
    return AccountSwitchResponse.model_validate(payload)


__all__ = ["router"]
