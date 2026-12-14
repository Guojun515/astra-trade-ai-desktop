"""Intel Worker 本地 HTTP API 服务。"""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import uvicorn
from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query

from astra_trade import __version__
from astra_trade.libs.common.ipc.health import TOKEN_HEADER
from astra_trade.libs.common.time import utc_now_ms

if TYPE_CHECKING:
    from astra_trade.apps.intel.runtime import IntelRuntime


def _token_dependency(expected_token: str) -> Any:
    """构建内部令牌校验依赖。"""

    async def verify(
        x_astra_token: str | None = Header(default=None, alias=TOKEN_HEADER),
    ) -> None:
        if not x_astra_token or not hmac.compare_digest(x_astra_token, expected_token):
            raise HTTPException(status_code=401, detail="无效的内部访问令牌")

    return verify


def create_intel_app(runtime: IntelRuntime, token: str) -> FastAPI:
    """构建 Intel Worker 的 FastAPI 应用。"""
    require_token = _token_dependency(token)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await runtime.start()
        try:
            yield
        finally:
            await runtime.stop()

    app = FastAPI(title="AstraTrade Intel Worker", version=__version__, lifespan=lifespan)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        """健康检查（供 Supervisor 定时探测）。"""
        return {
            "status": "ok" if runtime.ready else "starting",
            "role": "intel",
            "version": __version__,
            "ts_ms": utc_now_ms(),
        }

    @app.get("/api/status", dependencies=[Depends(require_token)])
    async def status() -> dict[str, Any]:
        """返回舆情引擎运行状态与各数据源新鲜度。"""
        return runtime.status()

    @app.get("/api/snapshot", dependencies=[Depends(require_token)])
    async def snapshots(symbols: str = Query(default="BTC-USDT")) -> dict[str, Any]:
        """批量查询币种最新舆情快照。"""
        sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
        items: dict[str, Any] = {}
        for sym in sym_list:
            items[sym] = await runtime.get_sentiment_snapshot(sym)
        return {"items": items}

    @app.get("/api/news", dependencies=[Depends(require_token)])
    async def news_list(
        symbol: str | None = Query(default=None),
        since_hours: int = Query(default=24, ge=1, le=720),
        min_importance: int = Query(default=0, ge=0, le=5),
        lang: str | None = Query(default=None),
        limit: int = Query(default=20, ge=1, le=100),
    ) -> dict[str, Any]:
        """查询轻量新闻快讯列表。"""
        return await runtime.get_news(
            symbol=symbol,
            since_hours=since_hours,
            min_importance=min_importance,
            lang=lang,
            limit=limit,
        )

    @app.get("/api/news/{item_id}", dependencies=[Depends(require_token)])
    async def news_detail(item_id: str) -> dict[str, Any]:
        """查询单条新闻详情（含 3 天内完整原文）。"""
        return await runtime.get_news_detail(item_id)

    @app.get("/api/history", dependencies=[Depends(require_token)])
    async def sentiment_history(
        symbol: str = Query(default="MARKET"),
        metric: str = Query(default="fng"),
        window: str = Query(default="7d"),
    ) -> dict[str, Any]:
        """查询第三方情绪指标序列。"""
        return await runtime.get_sentiment_history(symbol, metric, window)

    @app.get("/api/tools", dependencies=[Depends(require_token)])
    async def list_tools() -> dict[str, Any]:
        """上报 Intel 只读工具描述（供 Agent 动态发现）。"""
        return {"service": "intel", "tools": runtime.tools.descriptors()}

    @app.post("/api/tools/{tool_name}", dependencies=[Depends(require_token)])
    async def call_tool(
        tool_name: str, body: dict[str, Any] = Body(default_factory=dict)
    ) -> dict[str, Any]:
        """执行 Intel 只读工具调用。"""
        try:
            return await runtime.tools.call(tool_name, body)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/reload", dependencies=[Depends(require_token)])
    async def reload_config() -> dict[str, Any]:
        """重新加载数据源配置与打标模型路由。"""
        await runtime.reload()
        return runtime.status()

    return app


def run_intel_server(runtime: IntelRuntime, token: str, port: int) -> None:
    """以 uvicorn 阻塞运行 Intel Worker HTTP 服务。"""
    app = create_intel_app(runtime, token)
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=port,
        log_config=None,
        use_colors=False,
    )


__all__ = ["create_intel_app", "run_intel_server"]
