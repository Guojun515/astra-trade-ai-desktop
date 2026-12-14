"""子进程健康检查服务。

Agent Runtime 与 Trading Worker 启动后在本机端口暴露 ``/health``，
Supervisor 通过它判断进程是否真正就绪，而不仅仅是“进程还活着”。
"""

from __future__ import annotations

import os
import secrets
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException

from astra_trade.libs.common.time import utc_now_ms

# 所有内部请求统一使用的令牌头。
TOKEN_HEADER = "X-Astra-Token"


def create_health_app(role: str, token: str) -> FastAPI:
    """创建只包含健康检查接口的 FastAPI 应用。

    Args:
        role: 进程角色，例如 ``agent``、``worker``。
        token: 内部访问令牌。

    Returns:
        仅注册了 ``/health`` 接口的 FastAPI 应用。
    """
    app = FastAPI(
        title=f"AstraTrade {role} health",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.get("/health")
    async def health(
        x_astra_token: str | None = Header(default=None, alias=TOKEN_HEADER),
    ) -> dict[str, Any]:
        """返回进程健康状态；令牌不匹配时拒绝访问。"""
        if not x_astra_token or not secrets.compare_digest(x_astra_token, token):
            raise HTTPException(status_code=401, detail="无效的内部访问令牌")
        return {
            "status": "ok",
            "role": role,
            "pid": os.getpid(),
            "time_ms": utc_now_ms(),
        }

    return app


def run_health_server(role: str, port: int, token: str, host: str = "127.0.0.1") -> None:
    """阻塞式运行健康检查服务，由子进程入口调用。

    Args:
        role: 进程角色，例如 ``agent``、``worker``。
        port: 健康检查监听端口。
        token: 内部访问令牌。
        host: 监听地址，默认只监听本机回环地址。
    """
    import uvicorn

    uvicorn.run(
        create_health_app(role, token),
        host=host,
        port=port,
        log_level="warning",
        # 窗口版没有 stdout，禁用 uvicorn 默认日志配置，沿用应用的 root handlers。
        log_config=None,
        use_colors=False,
    )


async def check_health(client: httpx.AsyncClient, url: str, token: str) -> bool:
    """请求健康检查接口，成功返回 True。

    任何网络错误、超时或非 200 都视为不健康。

    Args:
        client: 复用的异步 HTTP 客户端。
        url: 完整的健康检查地址。
        token: 内部访问令牌。

    Returns:
        响应为 200 且 ``status == "ok"`` 时返回 True，否则返回 False。
    """
    try:
        response = await client.get(url, headers={TOKEN_HEADER: token})
    except httpx.HTTPError:
        return False

    if response.status_code != 200:
        return False

    try:
        payload = response.json()
    except ValueError:
        return False

    return bool(payload.get("status") == "ok")
