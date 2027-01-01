"""统一 HTTP / 领域异常体系（映射到标准 HTTP 状态码与错误信封）。"""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """应用级可预期异常基类。"""

    default_code: str = "APP_ERROR"
    default_status: int = 400

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        http_status: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """构造统一业务异常。

        Args:
            message: 面向调用方的可读错误说明。
            code: 机器可读错误码，省略时取类默认值。
            http_status: HTTP 状态码，省略时取类默认值。
            details: 可选结构化附加信息。
        """
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.http_status = http_status if http_status is not None else self.default_status
        self.details = details


class BadRequestError(AppError):
    """请求参数或业务前置条件非法（HTTP 400）。"""

    default_code = "BAD_REQUEST"
    default_status = 400


class UnauthorizedError(AppError):
    """身份认证缺失或无效（HTTP 401）。"""

    default_code = "UNAUTHORIZED"
    default_status = 401


class ForbiddenError(AppError):
    """权限不足（HTTP 403）。"""

    default_code = "FORBIDDEN"
    default_status = 403


class NotFoundError(AppError):
    """目标资源不存在（HTTP 404）。"""

    default_code = "NOT_FOUND"
    default_status = 404


class ConflictError(AppError):
    """资源状态冲突（HTTP 409）。"""

    default_code = "CONFLICT"
    default_status = 409


class ExchangeError(AppError):
    """上游交易所接口错误（HTTP 502）。"""

    default_code = "EXCHANGE_ERROR"
    default_status = 502


class ServiceUnavailableError(AppError):
    """依赖运行时或子服务尚未就绪（HTTP 503）。"""

    default_code = "SERVICE_UNAVAILABLE"
    default_status = 503


__all__ = [
    "AppError",
    "BadRequestError",
    "ConflictError",
    "ExchangeError",
    "ForbiddenError",
    "NotFoundError",
    "ServiceUnavailableError",
    "UnauthorizedError",
]
