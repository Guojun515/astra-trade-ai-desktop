"""FastAPI 全局异常处理器：统一错误响应体并屏蔽未预期内部堆栈。"""

from __future__ import annotations

from typing import Any

import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from astra_trade.backend.infra.http.errors import AppError
from astra_trade.backend.infra.http.responses import ErrorResponse

logger = structlog.get_logger(__name__)

_STATUS_CODES: dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
    429: "TOO_MANY_REQUESTS",
    500: "INTERNAL_ERROR",
    502: "BAD_GATEWAY",
    503: "SERVICE_UNAVAILABLE",
}


def _request_id(request: Request) -> str:
    """从请求上下文提取 ``request_id``。"""
    return str(getattr(request.state, "request_id", "") or "")


def _json_error(
    *,
    status_code: int,
    code: str,
    message: str,
    request_id: str,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """构造统一 ``ErrorResponse`` JSON 响应。"""
    payload = ErrorResponse(
        code=code,
        message=message,
        detail=message,
        request_id=request_id,
        details=details,
    )
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(exclude_none=True),
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """为 FastAPI 应用注册全局异常处理器。"""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return _json_error(
            status_code=exc.http_status,
            code=exc.code,
            message=exc.message,
            request_id=_request_id(request),
            details=exc.details,
        )

    @app.exception_handler(HTTPException)
    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(
        request: Request,
        exc: HTTPException | StarletteHTTPException,
    ) -> JSONResponse:
        message = str(exc.detail) if exc.detail is not None else "请求失败"
        code = _STATUS_CODES.get(exc.status_code, f"HTTP_{exc.status_code}")
        raw_headers = getattr(exc, "headers", None)
        headers = dict(raw_headers) if raw_headers is not None else None
        return _json_error(
            status_code=exc.status_code,
            code=code,
            message=message,
            request_id=_request_id(request),
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        errors = [
            {
                "loc": list(item.get("loc", ())),
                "msg": str(item.get("msg", "")),
                "type": str(item.get("type", "")),
            }
            for item in exc.errors()
        ]
        return _json_error(
            status_code=422,
            code="VALIDATION_ERROR",
            message="请求参数校验失败",
            request_id=_request_id(request),
            details={"errors": errors},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        request_id = _request_id(request)
        logger.exception(
            "http.unhandled_exception",
            method=request.method,
            path=request.url.path,
            request_id=request_id,
            error_type=type(exc).__name__,
        )
        return _json_error(
            status_code=500,
            code="INTERNAL_ERROR",
            message="服务器内部错误",
            request_id=request_id,
        )


__all__ = ["register_exception_handlers"]
