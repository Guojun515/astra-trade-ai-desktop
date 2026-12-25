"""交易模块 API 路由：风控配置、币种覆盖、熔断与风控日志。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.exchange import service as _exchange_service
from astra_trade.backend.modules.trading import service as _service
from astra_trade.common.domain.risk import RiskConfigError


def build_risk_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建风控配置、币种覆盖、熔断与风控日志路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    def runtime() -> Any:
        """读取交易运行时；未注入时返回 503。"""
        if ctx.worker_runtime is None:
            raise HTTPException(status_code=503, detail="后台服务暂不可用: 未注入交易运行时")
        return ctx.worker_runtime

    async def account_key(account_id: int | None) -> str | None:
        """把账户主键解析为运行时键。"""
        return await _exchange_service.account_key(account_id)

    @router.get("/api/risk/config", dependencies=[Depends(require_token)])
    async def risk_config(account_id: int | None = None) -> Any:
        """风控配置（按账户）。"""
        selected = await account_key(account_id)
        try:
            return await _service.get_risk_config(runtime(), selected)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.put("/api/risk/config", dependencies=[Depends(require_token)])
    async def update_risk_config(
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """更新风控配置（按账户）。"""
        selected = await account_key(account_id)
        try:
            return await _service.update_risk_config(runtime(), selected, body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (RiskConfigError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/api/risk/overrides/{symbol}", dependencies=[Depends(require_token)])
    async def save_risk_override(
        symbol: str,
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """保存某个币种的风控覆盖（按账户）。"""
        selected = await account_key(account_id)
        try:
            return await _service.save_risk_override(runtime(), selected, symbol, body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (RiskConfigError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/api/risk/overrides/{symbol}", dependencies=[Depends(require_token)])
    async def delete_risk_override(
        symbol: str,
        account_id: int | None = None,
    ) -> Any:
        """删除某个币种的风控覆盖（按账户）。"""
        selected = await account_key(account_id)
        try:
            return await _service.delete_risk_override(runtime(), selected, symbol)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/risk/kill-switch", dependencies=[Depends(require_token)])
    async def kill_switch(
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """停止新开仓（按账户）。"""
        selected = await account_key(account_id)
        try:
            return await _service.set_kill_switch(runtime(), selected, body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/risk/records", dependencies=[Depends(require_token)])
    async def risk_records(
        strategy_id: str | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
        account_id: int | None = None,
    ) -> Any:
        """风控记录（按账户）。"""
        selected = await account_key(account_id)
        try:
            return await _service.list_risk_records(
                runtime(), selected, strategy_id=strategy_id, limit=limit
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    def _profile_sf() -> Any:
        from astra_trade.backend.infra.db import get_sessionmaker

        rt = ctx.worker_runtime
        sf = getattr(rt, "_session_factory", None) if rt is not None else None
        return sf if sf is not None else get_sessionmaker()

    async def _current_setup_and_risk(
        account_id: int | None,
    ) -> tuple[int, int, str | None, dict[str, Any], dict[str, Any]]:
        selected = await account_key(account_id)
        acct = runtime().account(selected)
        ex_id = int(acct.exchange_id)
        acc_id = int(acct.account_id)
        risk_cfg = await _service.get_risk_config(runtime(), selected)
        setup_cfg: dict[str, Any] = {}
        agent_rt = ctx.agent_runtime
        if agent_rt is not None and getattr(agent_rt, "signal_repository", None) is not None:
            setup_cfg = await agent_rt.signal_repository.get_setup_config(
                exchange_id=ex_id, account_id=acc_id
            )
        return ex_id, acc_id, selected, setup_cfg, risk_cfg

    @router.get("/api/trading-profiles", dependencies=[Depends(require_token)])
    async def list_trading_profiles(account_id: int | None = None) -> dict[str, Any]:
        """列出全部交易方案（内置缺失自动填充默认），并返回当前账户匹配的方案 ID。"""
        items = await _service.list_trading_profiles(_profile_sf())
        matched_id: str | None = None
        if account_id is not None or ctx.worker_runtime is not None:
            try:
                _, _, _, setup_cfg, risk_cfg = await _current_setup_and_risk(account_id)
                for item in items:
                    if _service.matches_profile(item, setup_cfg, risk_cfg):
                        matched_id = str(item["profile_id"])
                        break
            except Exception:
                matched_id = None
        return {"items": items, "matched_profile_id": matched_id}

    @router.post("/api/trading-profiles", dependencies=[Depends(require_token)])
    async def create_trading_profile(
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """创建自定义交易方案；未传的参数按对应周期默认值或当前账户配置补齐。"""
        payload = dict(body or {})
        if "setup_params" not in payload or "risk_params" not in payload:
            try:
                _, _, _, setup_cfg, risk_cfg = await _current_setup_and_risk(account_id)
                payload.setdefault("setup_params", setup_cfg)
                payload.setdefault("risk_params", risk_cfg)
            except Exception:
                pass
        try:
            return await _service.create_trading_profile(_profile_sf(), payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/api/trading-profiles/{profile_id}", dependencies=[Depends(require_token)])
    async def update_trading_profile(
        profile_id: str,
        body: dict[str, Any] = Body(...),
    ) -> dict[str, Any]:
        """更新交易方案（内置与自定义均允许修改，修改后以修改值为准）。"""
        try:
            return await _service.update_trading_profile(_profile_sf(), profile_id, body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/trading-profiles/{profile_id}/reset", dependencies=[Depends(require_token)])
    async def reset_trading_profile(profile_id: str) -> dict[str, Any]:
        """将内置交易方案恢复为出厂默认配置。"""
        try:
            return await _service.reset_trading_profile(_profile_sf(), profile_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/api/trading-profiles/{profile_id}", dependencies=[Depends(require_token)])
    async def delete_trading_profile(profile_id: str) -> dict[str, Any]:
        """删除自定义交易方案（内置方案不可删除）。"""
        try:
            deleted = await _service.delete_trading_profile(_profile_sf(), profile_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail=f"交易方案不存在: {profile_id}")
        return {"ok": True}

    @router.post("/api/trading-profiles/{profile_id}/apply", dependencies=[Depends(require_token)])
    async def apply_trading_profile(
        profile_id: str,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """一键将方案的风格参数联动应用到当前账户的信号配置与风控配置（保留安全底线）。"""
        profile = await _service.get_trading_profile(_profile_sf(), profile_id)
        if profile is None:
            raise HTTPException(status_code=404, detail=f"交易方案不存在: {profile_id}")
        try:
            ex_id, acc_id, selected, cur_setup, _ = await _current_setup_and_risk(account_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        # 合并 setup_config（保留 gate_overrides 中未被方案覆盖的自定义键）
        setup_updates = dict(profile["setup_params"])
        merged_ov = dict(cur_setup.get("gate_overrides") or {})
        prof_ov = setup_updates.get("gate_overrides")
        if isinstance(prof_ov, dict):
            merged_ov.update(prof_ov)
        setup_updates["gate_overrides"] = merged_ov

        updated_setup = cur_setup
        agent_rt = ctx.agent_runtime
        if agent_rt is not None and getattr(agent_rt, "signal_repository", None) is not None:
            updated_setup = await agent_rt.signal_repository.update_setup_config(
                setup_updates, exchange_id=ex_id, account_id=acc_id
            )

        # 更新风控风格参数，强制剔除账户安全底线字段
        risk_updates = {
            k: v
            for k, v in dict(profile["risk_params"]).items()
            if k not in _service.FORBIDDEN_SAFETY_KEYS
        }
        try:
            updated_risk = await _service.update_risk_config(runtime(), selected, risk_updates)
        except (RiskConfigError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return {
            "profile": profile,
            "setup_config": updated_setup,
            "risk_config": updated_risk,
            "kept_safety_fields": list(_service.FORBIDDEN_SAFETY_KEYS),
        }

    return router
