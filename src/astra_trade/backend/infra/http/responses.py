"""统一 HTTP 错误信封、健康响应与通用分页模型。"""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class ErrorResponse(BaseModel):
    """统一错误响应体。

    保留 ``detail`` 字段与 ``message`` 同值，兼顾既有 FastAPI 客户端兼容性。
    """

    code: str
    message: str
    detail: str
    request_id: str = ""
    details: dict[str, Any] | None = None


class OkResponse(BaseModel):
    """通用布尔确认响应。"""

    ok: bool = True
    message: str | None = None


class HealthResponse(BaseModel):
    """后台存活探测响应。"""

    status: str = "ok"
    role: str = "backend"
    version: str


class PageParams(BaseModel):
    """通用 offset/limit 分页查询参数。"""

    limit: int = Field(default=100, ge=1, le=1000)
    offset: int = Field(default=0, ge=0)


class PageResult(BaseModel, Generic[T]):
    """通用分页列表响应。"""

    items: list[T]
    total: int
    limit: int
    offset: int


__all__ = [
    "ErrorResponse",
    "HealthResponse",
    "OkResponse",
    "PageParams",
    "PageResult",
]
