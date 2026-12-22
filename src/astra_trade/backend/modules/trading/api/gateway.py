"""交易模块网关路由（进程内直调交易服务）。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.exchange import service as _exchange_service
from astra_trade.backend.modules.trading import service as _service
from astra_trade.common.domain.risk import RiskConfigError


def build_trading_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建模块网关路由。"""
    router = APIRouter()
    manager = ctx.manager
    agent = ctx.agent_runtime
    require_token = ctx.require_token

    def runtime() -> Any:
        """读取交易运行时；未注入时返回 503。"""
        if ctx.worker_runtime is None:
            raise HTTPException(status_code=503, detail="后台服务暂不可用: 未注入交易运行时")
        return ctx.worker_runtime

    async def account_key(account_id: int | None) -> str | None:
        """把账户主键解析为运行时键。"""
        return await _exchange_service.account_key(account_id)

    @router.get("/api/dashboard", dependencies=[Depends(require_token)])
    async def dashboard(
        account_id: int | None = None,
        start_ms: int | None = Query(default=None, ge=0),
    ) -> dict[str, Any]:
        """仪表盘聚合：账户、持仓、策略、事件、风控与 Agent 状态。

        各分区并行读取进程内服务，互不阻塞；指定 ``account_id`` 时按该账户
        聚合，未指定时使用交易主账户。
        """
        account = await account_key(account_id)

        async def fetch(key: str) -> tuple[str, Any]:
            try:
                rt = runtime()
                if key == "account":
                    return key, await _service.get_account_snapshot(rt, account)
                if key == "pnl":
                    # 累计盈亏取全历史成交，与区间无关；缺 start_ms 时用 0 兜底，
                    # 再把区间盈亏置空，避免把「全历史区间」当成用户选的区间。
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
        payload["supervisor"] = manager.snapshot().model_dump()
        return payload

    @router.get("/api/account", dependencies=[Depends(require_token)])
    async def account(account_id: int | None = None) -> Any:
        """账户余额。"""
        selected = await account_key(account_id)
        try:
            return await _service.get_account_snapshot(runtime(), selected)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/accounts", dependencies=[Depends(require_token)])
    async def accounts() -> Any:
        """已加载的交易所账户。"""
        return _service.list_accounts(runtime())

    @router.get("/api/positions", dependencies=[Depends(require_token)])
    async def positions(account_id: int | None = None) -> Any:
        """当前持仓。"""
        selected = await account_key(account_id)
        try:
            return await _service.list_positions(runtime(), selected)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/orders", dependencies=[Depends(require_token)])
    async def orders(
        limit: int = Query(default=100, ge=1, le=1000),
        account_id: int | None = None,
    ) -> Any:
        """订单列表。"""
        selected = await account_key(account_id)
        try:
            return await _service.list_orders(runtime(), selected, limit=limit)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/analysis/pnl", dependencies=[Depends(require_token)])
    async def pnl_analysis(
        days: int = Query(default=30, ge=1, le=365),
        account_id: int | None = None,
    ) -> Any:
        """盈亏分析（按账户）。"""
        selected = await account_key(account_id)
        try:
            return await _service.get_pnl_analysis(runtime(), selected, days)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/events", dependencies=[Depends(require_token)])
    async def trade_events(
        limit: int = Query(default=100, ge=1, le=1000),
        account_id: int | None = None,
    ) -> Any:
        """策略执行与关键交易事件。"""
        selected = await account_key(account_id)
        try:
            return await _service.list_events(runtime(), selected, limit=limit)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/orders/{local_order_id}/cancel", dependencies=[Depends(require_token)])
    async def cancel_order(local_order_id: str, account_id: int | None = None) -> Any:
        """撤销订单。"""
        selected = await account_key(account_id)
        try:
            return await _service.cancel_order(runtime(), selected, local_order_id)
        except HTTPException:
            raise
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/positions/close", dependencies=[Depends(require_token)])
    async def close_position(
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """手动平仓。"""
        selected = await account_key(account_id)
        try:
            return await _service.close_position(runtime(), selected, body)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/strategies", dependencies=[Depends(require_token)])
    async def strategies(account_id: int | None = None) -> Any:
        """策略列表。"""
        selected = await account_key(account_id)
        try:
            return await _service.list_strategies(runtime(), selected)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/strategies/{strategy_id}", dependencies=[Depends(require_token)])
    async def strategy_detail(strategy_id: str, account_id: int | None = None) -> Any:
        """策略详情。"""
        selected = await account_key(account_id)
        try:
            return await _service.get_strategy_detail(runtime(), selected, strategy_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.put("/api/strategies/{strategy_id}", dependencies=[Depends(require_token)])
    async def edit_strategy(
        strategy_id: str,
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """编辑未启动策略；策略归属于所选账户。"""
        selected = await account_key(account_id)
        try:
            return await _service.edit_strategy_from_runtime(runtime(), selected, strategy_id, body)
        except HTTPException:
            raise
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/strategies", dependencies=[Depends(require_token)])
    async def create_strategy(
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """创建策略；策略归属于所选账户。"""
        selected = await account_key(account_id)
        try:
            return await _service.create_strategy_from_runtime(runtime(), selected, body)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post(
        "/api/strategies/{strategy_id}/{action}",
        dependencies=[Depends(require_token)],
    )
    async def strategy_action(
        strategy_id: str,
        action: str,
        account_id: int | None = None,
    ) -> Any:
        """策略启动/暂停/恢复/停止/平仓。"""
        selected = await account_key(account_id)
        try:
            return await _service.run_strategy_action(runtime(), selected, strategy_id, action)
        except _service.UnknownStrategyAction as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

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

    @router.post("/api/exchange/test", dependencies=[Depends(require_token)])
    async def exchange_test(account_id: int | None = None) -> Any:
        """测试指定账户的交易所连接；未指定时使用主账户。"""
        selected = await account_key(account_id)
        return await _service.test_exchange(runtime(), selected)

    @router.get(
        "/api/exchange-accounts/{account_id}/leverages",
        dependencies=[Depends(require_token)],
    )
    async def exchange_leverages(account_id: int, refresh: bool = False) -> Any:
        """账户-合约杠杆配置；``refresh`` 为真时回读交易所实际值。"""
        selected = await _exchange_service.account_key(account_id)
        try:
            return await _service.list_leverage(runtime(), selected, refresh=refresh)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.put(
        "/api/exchange-accounts/{account_id}/leverages",
        dependencies=[Depends(require_token)],
    )
    async def save_exchange_leverages(account_id: int, body: dict[str, Any] = Body(...)) -> Any:
        """保存期望杠杆；只落库，不下发交易所。"""
        selected = await _exchange_service.account_key(account_id)
        try:
            return await _service.save_leverage(runtime(), selected, body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post(
        "/api/exchange-accounts/{account_id}/leverages/sync",
        dependencies=[Depends(require_token)],
    )
    async def sync_exchange_leverages(account_id: int, body: dict[str, Any] = Body(...)) -> Any:
        """保存并下发杠杆到交易所；逐合约返回结果，耗时较长。"""
        selected = await _exchange_service.account_key(account_id)
        try:
            return await _service.sync_leverage(runtime(), selected, body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
