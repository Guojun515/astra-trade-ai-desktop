"""可插拔鉴权抽象（0.2.3 默认令牌实现，0.3.1 可无缝切 JWT Cookie）。"""

from __future__ import annotations

import secrets
from typing import Protocol

from fastapi import Header, Query, Request

from astra_trade.backend.infra.http.errors import UnauthorizedError
from astra_trade.common.utils.token import TOKEN_HEADER


class AuthProvider(Protocol):
    """HTTP 与 WebSocket 统一鉴权协议。"""

    def verify_http(self, request: Request, token: str | None) -> None:
        """校验 HTTP 请求凭证；失败抛出 ``UnauthorizedError``。"""
        ...

    def verify_ws(self, token: str | None) -> bool:
        """校验 WebSocket 握手凭证；返回 ``True`` 表示放行。"""
        ...


class TokenAuthProvider:
    """基于本地内部令牌（``X-Astra-Token`` / ``?token=``）的默认鉴权实现。"""

    def __init__(self, expected_token: str) -> None:
        """保存预期内部令牌。"""
        self._expected = expected_token

    def verify_http(self, request: Request, token: str | None) -> None:
        """以常量时间比对 HTTP 请求头令牌。"""
        _ = request
        if not token or not secrets.compare_digest(token, self._expected):
            raise UnauthorizedError("无效的内部访问令牌")

    def verify_ws(self, token: str | None) -> bool:
        """以常量时间比对 WebSocket 查询参数令牌。"""
        return bool(token and secrets.compare_digest(token, self._expected))


async def require_auth(
    request: Request,
    x_astra_token: str | None = Header(default=None, alias=TOKEN_HEADER),
) -> None:
    """标准 FastAPI 鉴权依赖：委托 ``app.state.auth_provider`` 执行校验。"""
    provider: AuthProvider | None = getattr(request.app.state, "auth_provider", None)
    if provider is None:
        raise UnauthorizedError("鉴权服务未初始化")
    provider.verify_http(request, x_astra_token)


def verify_ws_token(app_state: object, token: str | None = Query(default=None)) -> bool:
    """校验 WebSocket 握手令牌，供 WS 路由复用。"""
    provider: AuthProvider | None = getattr(app_state, "auth_provider", None)
    if provider is None:
        return False
    return provider.verify_ws(token)


__all__ = [
    "AuthProvider",
    "TokenAuthProvider",
    "require_auth",
    "verify_ws_token",
]
