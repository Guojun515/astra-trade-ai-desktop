"""交易模块 API 路由：风控配置、币种覆盖、熔断与交易方案（标准静态 APIRouter）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from astra_trade.backend.infra.http import (
    BadRequestError,
    NotFoundError,
    OkResponse,
    require_auth,
)
from astra_trade.backend.modules.trading import service as _service
from astra_trade.backend.modules.trading.api.dependencies import (
    get_optional_agent_runtime,
    get_trading_runtime,
    resolve_account_key,
)
from astra_trade.backend.modules.trading.models.dto import (
    KillSwitchRequest,
    RiskConfigDTO,
    RiskConfigUpdateRequest,
    RiskOverrideResponse,
    RiskOverrideUpdateRequest,
    RiskRecordDTO,
    TradingProfileApplyResponse,
    TradingProfileDTO,
    TradingProfileListResponse,
    TradingProfileWriteRequest,
)
from astra_trade.common.domain.risk import RiskConfigError

router = APIRouter(tags=["trading"], dependencies=[Depends(require_auth)])


def _profile_sf(request: Request) -> Any:
    rt = getattr(request.app.state, "worker_runtime", None)
    return _service.resolve_profile_session_factory(rt)


async def _current_setup_and_risk(
    runtime: Any,
    agent_rt: Any,
    selected: str | None,
) -> tuple[int, int, str | None, dict[str, Any], dict[str, Any]]:
    acct = runtime.account(selected)
    ex_id = int(acct.exchange_id)
    acc_id = int(acct.account_id)
    risk_cfg = await _service.get_risk_config(runtime, selected)
    setup_cfg: dict[str, Any] = {}
    if agent_rt is not None and getattr(agent_rt, "signal_repository", None) is not None:
        setup_cfg = await agent_rt.signal_repository.get_setup_config(
            exchange_id=ex_id, account_id=acc_id
        )
    return ex_id, acc_id, selected, setup_cfg, risk_cfg


@router.get("/api/risk/config", response_model=RiskConfigDTO)
async def risk_config(
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> RiskConfigDTO:
    """风控配置（按账户）。"""
    try:
        data = await _service.get_risk_config(runtime, selected)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return RiskConfigDTO.model_validate(data)


@router.put("/api/risk/config", response_model=RiskConfigDTO)
async def update_risk_config(
    body: RiskConfigUpdateRequest,
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> RiskConfigDTO:
    """更新风控配置（按账户）。"""
    try:
        data = await _service.update_risk_config(
            runtime, selected, body.model_dump(exclude_unset=True)
        )
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except (RiskConfigError, ValueError) as exc:
        raise BadRequestError(str(exc)) from exc
    return RiskConfigDTO.model_validate(data)


@router.put("/api/risk/overrides/{symbol}", response_model=RiskOverrideResponse)
async def save_risk_override(
    symbol: str,
    body: RiskOverrideUpdateRequest,
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> RiskOverrideResponse:
    """保存某个币种的风控覆盖（按账户）。"""
    try:
        data = await _service.save_risk_override(
            runtime, selected, symbol, body.model_dump(exclude_unset=True)
        )
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except (RiskConfigError, ValueError) as exc:
        raise BadRequestError(str(exc)) from exc
    return RiskOverrideResponse.model_validate(data)


@router.delete("/api/risk/overrides/{symbol}", response_model=RiskOverrideResponse)
async def delete_risk_override(
    symbol: str,
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> RiskOverrideResponse:
    """删除某个币种的风控覆盖（按账户）。"""
    try:
        data = await _service.delete_risk_override(runtime, selected, symbol)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return RiskOverrideResponse.model_validate(data)


@router.post("/api/risk/kill-switch", response_model=RiskConfigDTO)
async def kill_switch(
    body: KillSwitchRequest,
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> RiskConfigDTO:
    """停止新开仓（按账户）。"""
    try:
        data = await _service.set_kill_switch(runtime, selected, body.model_dump())
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return RiskConfigDTO.model_validate(data)


@router.get("/api/risk/records", response_model=list[RiskRecordDTO])
async def risk_records(
    strategy_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> list[RiskRecordDTO]:
    """风控记录（按账户）。"""
    try:
        rows = await _service.list_risk_records(
            runtime, selected, strategy_id=strategy_id, limit=limit
        )
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return [RiskRecordDTO.model_validate(row) for row in rows]


@router.get("/api/trading-profiles", response_model=TradingProfileListResponse)
async def list_trading_profiles(
    request: Request,
    selected: str | None = Depends(resolve_account_key),
    agent_rt: Any = Depends(get_optional_agent_runtime),
) -> TradingProfileListResponse:
    """列出全部交易方案（内置缺失自动填充默认），并返回当前账户匹配的方案 ID。"""
    items = await _service.list_trading_profiles(_profile_sf(request))
    matched_id: str | None = None
    worker_rt = getattr(request.app.state, "worker_runtime", None)
    if worker_rt is not None:
        try:
            _, _, _, setup_cfg, risk_cfg = await _current_setup_and_risk(
                worker_rt, agent_rt, selected
            )
            for item in items:
                if _service.matches_profile(item, setup_cfg, risk_cfg):
                    matched_id = str(item["profile_id"])
                    break
        except Exception:
            matched_id = None
    return TradingProfileListResponse(
        items=[TradingProfileDTO.model_validate(item) for item in items],
        matched_profile_id=matched_id,
    )


@router.post("/api/trading-profiles", response_model=TradingProfileDTO)
async def create_trading_profile(
    body: TradingProfileWriteRequest,
    request: Request,
    selected: str | None = Depends(resolve_account_key),
    agent_rt: Any = Depends(get_optional_agent_runtime),
) -> TradingProfileDTO:
    """创建自定义交易方案；未传的参数按对应周期默认值或当前账户配置补齐。"""
    payload = body.model_dump(exclude_unset=True)
    worker_rt = getattr(request.app.state, "worker_runtime", None)
    if worker_rt is not None and ("setup_params" not in payload or "risk_params" not in payload):
        try:
            _, _, _, setup_cfg, risk_cfg = await _current_setup_and_risk(
                worker_rt, agent_rt, selected
            )
            payload.setdefault("setup_params", setup_cfg)
            payload.setdefault("risk_params", risk_cfg)
        except Exception:
            pass
    try:
        data = await _service.create_trading_profile(_profile_sf(request), payload)
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return TradingProfileDTO.model_validate(data)


@router.put("/api/trading-profiles/{profile_id}", response_model=TradingProfileDTO)
async def update_trading_profile(
    profile_id: str,
    body: TradingProfileWriteRequest,
    request: Request,
) -> TradingProfileDTO:
    """更新交易方案（内置与自定义均允许修改，修改后以修改值为准）。"""
    try:
        data = await _service.update_trading_profile(
            _profile_sf(request), profile_id, body.model_dump(exclude_unset=True)
        )
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return TradingProfileDTO.model_validate(data)


@router.post("/api/trading-profiles/{profile_id}/reset", response_model=TradingProfileDTO)
async def reset_trading_profile(profile_id: str, request: Request) -> TradingProfileDTO:
    """将内置交易方案恢复为出厂默认配置。"""
    try:
        data = await _service.reset_trading_profile(_profile_sf(request), profile_id)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return TradingProfileDTO.model_validate(data)


@router.delete("/api/trading-profiles/{profile_id}", response_model=OkResponse)
async def delete_trading_profile(profile_id: str, request: Request) -> OkResponse:
    """删除自定义交易方案（内置方案不可删除）。"""
    try:
        deleted = await _service.delete_trading_profile(_profile_sf(request), profile_id)
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    if not deleted:
        raise NotFoundError(f"交易方案不存在: {profile_id}")
    return OkResponse(ok=True)


@router.post("/api/trading-profiles/{profile_id}/apply", response_model=TradingProfileApplyResponse)
async def apply_trading_profile(
    profile_id: str,
    request: Request,
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
    agent_rt: Any = Depends(get_optional_agent_runtime),
) -> TradingProfileApplyResponse:
    """一键将方案的风格参数联动应用到当前账户的信号配置与风控配置（保留安全底线）。"""
    profile = await _service.get_trading_profile(_profile_sf(request), profile_id)
    if profile is None:
        raise NotFoundError(f"交易方案不存在: {profile_id}")
    try:
        ex_id, acc_id, acc_key, cur_setup, _ = await _current_setup_and_risk(
            runtime, agent_rt, selected
        )
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc

    raw_setup_params = dict(profile["setup_params"])
    gates_dict: dict[str, dict[str, Any]] = (
        dict(raw_setup_params.pop("gates"))
        if isinstance(raw_setup_params.get("gates"), dict)
        else {}
    )
    updated_setup = cur_setup
    if agent_rt is not None and getattr(agent_rt, "signal_repository", None) is not None:
        updated_setup = await agent_rt.signal_repository.update_setup_config(
            raw_setup_params, exchange_id=ex_id, account_id=acc_id
        )

    risk_updates = {
        k: v
        for k, v in dict(profile["risk_params"]).items()
        if k not in _service.FORBIDDEN_SAFETY_KEYS
    }
    try:
        updated_risk = await _service.update_risk_config(runtime, acc_key, risk_updates)
    except (RiskConfigError, ValueError) as exc:
        raise BadRequestError(str(exc)) from exc

    return TradingProfileApplyResponse(
        profile=TradingProfileDTO.model_validate(profile),
        setup_config=updated_setup,
        risk_config=updated_risk,
        gates=gates_dict,
        kept_safety_fields=list(_service.FORBIDDEN_SAFETY_KEYS),
    )


__all__ = ["router"]
