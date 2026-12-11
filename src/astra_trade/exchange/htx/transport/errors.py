"""HTX API 错误类型与错误映射。

统一包装交易所返回的错误码与消息，避免上层直接处理原始响应。
错误码与文案可能随交易所调整，因此分类时同时参考错误码与关键字。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

# V5 成功码。
HTX_SUCCESS_CODE = 200

# 鉴权相关错误码：REST 为 401；私有 WebSocket 为 2003 等。
_AUTH_CODES = frozenset({"401", "2002", "2003", "2004", "1002", "1003", "1004"})
_PERMISSION_CODES = frozenset({"403", "2005", "2006"})
_RATE_LIMIT_CODES = frozenset({"429", "1042", "1043", "1300"})
_RATE_LIMIT_KEYWORDS = ("rate limit", "too many", "frequency", "限频", "频率", "请求过多")


class HtxError(Exception):
    """HTX 集成相关错误的基类。"""


class HtxConfigError(HtxError):
    """配置缺失或取值非法。"""


class HtxTransportError(HtxError):
    """网络、超时或 HTTP 层错误。"""


class HtxProtocolError(HtxError):
    """响应格式不符合 HTX 协议约定。"""


class HtxValidationError(HtxError):
    """本地参数校验失败（精度、必填项、取值等）。"""


class HtxTradingDisabledError(HtxError):
    """未开启交易开关却尝试下单/撤单。"""


class HtxApiError(HtxError):
    """HTX 业务错误（带交易所错误码）。

    Attributes:
        code: HTX 返回的错误码。
        message: HTX 返回的错误信息。
        request_path: 触发错误的接口路径。
        request_id: 本地请求 ID，便于日志排查。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        request_path: str = "",
        request_id: str = "",
    ) -> None:
        """构造带上下文的 HTX 业务错误。

        Args:
            code: HTX 返回的错误码。
            message: HTX 返回的错误信息。
            request_path: 触发错误的接口路径。
            request_id: 本地请求 ID，便于日志排查。
        """
        detail = f"HTX API 错误 {code}: {message}"
        if request_path:
            detail += f" [{request_path}]"
        if request_id:
            detail += f" (request_id={request_id})"
        super().__init__(detail)
        self.code = code
        self.message = message
        self.request_path = request_path
        self.request_id = request_id


class HtxAuthError(HtxApiError):
    """鉴权失败：Key/Secret 或时间戳不正确。"""


class HtxPermissionError(HtxApiError):
    """API Key 权限不足。"""


class HtxRateLimitError(HtxApiError):
    """触发交易所限频。"""


def _as_text(value: object) -> str:
    """把任意标量转为字符串，None 转为空串。"""
    if value is None:
        return ""
    return str(value)


def is_auth_error(code: str, message: str) -> bool:
    """判断是否为鉴权错误。

    Args:
        code: 交易所错误码。
        message: 交易所错误信息。

    Returns:
        错误码或文案命中鉴权特征时返回 True。
    """
    return code in _AUTH_CODES or "signature" in message.lower() or "access key" in message.lower()


def is_permission_error(code: str, message: str) -> bool:
    """判断是否为权限错误。

    Args:
        code: 交易所错误码。
        message: 交易所错误信息。

    Returns:
        错误码或文案命中权限特征时返回 True。
    """
    lowered = message.lower()
    return code in _PERMISSION_CODES or "permission" in lowered or "no permission" in lowered


def is_rate_limit_error(code: str, message: str) -> bool:
    """判断是否为限频错误。

    Args:
        code: 交易所错误码。
        message: 交易所错误信息。

    Returns:
        错误码或文案命中限频特征时返回 True。
    """
    lowered = message.lower()
    return code in _RATE_LIMIT_CODES or any(word in lowered for word in _RATE_LIMIT_KEYWORDS)


def build_api_error(
    payload: Mapping[str, Any],
    *,
    request_path: str = "",
    request_id: str = "",
) -> HtxApiError:
    """根据 HTX 响应构造最合适的错误类型。

    Args:
        payload: HTX 原始响应。
        request_path: 触发错误的接口路径。
        request_id: 本地请求 ID。

    Returns:
        鉴权、权限、限频或通用业务错误实例。
    """
    code = _as_text(payload.get("code") or payload.get("err-code") or payload.get("err_code"))
    message = _as_text(
        payload.get("message") or payload.get("err-msg") or payload.get("err_msg") or "未知错误"
    )
    if is_auth_error(code, message):
        return HtxAuthError(code, message, request_path=request_path, request_id=request_id)
    if is_permission_error(code, message):
        return HtxPermissionError(code, message, request_path=request_path, request_id=request_id)
    if is_rate_limit_error(code, message):
        return HtxRateLimitError(code, message, request_path=request_path, request_id=request_id)
    return HtxApiError(code, message, request_path=request_path, request_id=request_id)


def ensure_success(
    payload: Mapping[str, Any],
    *,
    request_path: str = "",
    request_id: str = "",
) -> None:
    """校验 HTX 响应是否成功，失败时抛出分类后的异常。

    V5 接口使用 ``code == 200``；旧版行情接口使用 ``status == "ok"``。
    两者都没有时视为成功（部分旧接口只返回 ``data``）。

    Args:
        payload: HTX 原始响应。
        request_path: 触发错误的接口路径。
        request_id: 本地请求 ID。

    Raises:
        HtxApiError: 响应表示业务失败。
    """
    raw_code = payload.get("code")
    if raw_code is not None:
        if _as_text(raw_code) != str(HTX_SUCCESS_CODE):
            raise build_api_error(payload, request_path=request_path, request_id=request_id)
        return

    raw_status = payload.get("status")
    if raw_status is not None and _as_text(raw_status).lower() != "ok":
        raise build_api_error(payload, request_path=request_path, request_id=request_id)
