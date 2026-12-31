"""HTTP 中间件：Request-ID 透传、结构化访问日志与按需 CORS。"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from astra_trade.common.config import Settings
from astra_trade.common.utils.ids import new_request_id

logger = structlog.get_logger(__name__)

_QUIET_PATHS = frozenset({"/api/health", "/api/health/live"})


def attach_http_middlewares(app: FastAPI, settings: Settings) -> None:
    """挂载请求 ID、访问日志与可选 CORS 中间件。"""
    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.middleware("http")
    async def request_context_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """注入 ``X-Request-ID`` 并按配置记录结构化访问日志。"""
        request_id = request.headers.get("X-Request-ID") or new_request_id()
        request.state.request_id = request_id
        started = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        if settings.enable_access_log and request.url.path not in _QUIET_PATHS:
            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            logger.info(
                "http.request",
                method=request.method,
                path=request.url.path,
                status_code=response.status_code,
                latency_ms=latency_ms,
                request_id=request_id,
            )
        return response


__all__ = ["attach_http_middlewares"]
