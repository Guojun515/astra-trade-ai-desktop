"""API 异常解析：把底层异常转换为「人话主提示 + 技术详情」。

界面弹窗与提示条统一使用 :func:`format_api_error`，禁止直接打印
httpx 异常原文；未识别的异常原样归入技术详情，主提示给出简洁中文摘要。
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

# 常见 HTTP 状态码的中文兜底提示。
_STATUS_MESSAGES: dict[int, str] = {
    400: "请求参数有误，请检查填写内容",
    401: "访问凭证无效，请重新启动后台获取令牌",
    403: "没有访问权限",
    404: "请求的资源不存在",
    405: "请求方式不受支持",
    409: "操作冲突，请刷新后重试",
    413: "请求数据过大",
    422: "提交的数据未通过校验，请检查填写内容",
    429: "请求过于频繁，请稍后重试",
    500: "本地服务内部错误",
    502: "本地服务暂时不可用",
    503: "本地服务暂时不可用，请稍后重试",
    504: "本地服务响应超时，请稍后重试",
}

# httpx 响应正文附带的 MDN 说明链接对排查无用，从技术详情中剔除。
_MDN_NOTE = re.compile(r"\s*For more information check: \S+", re.IGNORECASE)
_STATUS_IN_TEXT = re.compile(r"(?:client|server) error '(\d{3})", re.IGNORECASE)
_CJK = re.compile(r"[\u4e00-\u9fff]")
_MAX_BODY_CHARS = 4000


def format_api_error(exc: BaseException) -> tuple[str, str]:
    """把异常转换为 ``(人话主提示, 技术详情)``。

    Args:
        exc: 捕获到的异常，常见为 httpx 抛出的网络 / 状态错误。

    Returns:
        主提示给用户阅读；技术详情包含状态码、请求方法、URL 与原始
        响应文本，默认折叠展示。
    """
    if isinstance(exc, httpx.HTTPStatusError):
        return _format_status_error(exc)
    if isinstance(exc, httpx.ConnectError):
        return "无法连接本地服务，请确认 Supervisor 正在运行", _detail_of(exc)
    if isinstance(exc, httpx.TimeoutException):
        return "请求超时，请稍后重试", _detail_of(exc)
    if isinstance(exc, httpx.HTTPError):
        return "本地服务通信异常，请稍后重试", _detail_of(exc)
    text = str(exc).strip()
    if text and _CJK.search(text):
        return text, f"{type(exc).__name__}: {text}"
    return "操作失败，请稍后重试", f"{type(exc).__name__}: {text}".strip(": ")


def format_error_text(text: str) -> tuple[str, str]:
    """把后端返回的异常字符串转为人话；未识别时原样返回。

    用于历史链路里只拿到 ``str(exc)`` 的场景（例如持久化的
    ``context.last_error``）。
    """
    raw = (text or "").strip()
    if not raw:
        return "", ""
    lowered = raw.lower()
    if any(
        key in lowered
        for key in ("connecterror", "connecttimeout", "connection refused", "winerror 10061")
    ):
        return "无法连接本地服务，请确认 Supervisor 正在运行", raw
    if "timeout" in lowered or "timed out" in lowered:
        return "请求超时，请稍后重试", raw
    match = _STATUS_IN_TEXT.search(raw)
    if match:
        status = int(match.group(1))
        return _STATUS_MESSAGES.get(status, f"请求失败（HTTP {status}）"), raw
    return raw, raw


def _format_status_error(exc: httpx.HTTPStatusError) -> tuple[str, str]:
    """解析带响应体的 HTTP 状态错误。"""
    response = exc.response
    request = response.request
    status = response.status_code
    message = _message_from_response(response) or _STATUS_MESSAGES.get(
        status, f"请求失败（HTTP {status}）"
    )

    body = _MDN_NOTE.sub("", response.text).strip()
    if len(body) > _MAX_BODY_CHARS:
        body = body[:_MAX_BODY_CHARS] + "…"
    detail = f"HTTP {status} · {request.method} {request.url}"
    if body:
        detail = f"{detail}\n\n{body}"
    return message, detail


def _message_from_response(response: httpx.Response) -> str:
    """优先提取响应 JSON 里的业务错误信息。"""
    try:
        payload: Any = response.json()
    except (json.JSONDecodeError, ValueError):
        return ""
    if not isinstance(payload, dict):
        return ""
    detail = payload.get("detail")
    if detail is None:
        detail = payload.get("message")
    if detail is None:
        detail = payload.get("error")
    if isinstance(detail, str) and detail.strip():
        return detail.strip()
    if isinstance(detail, list):
        parts: list[str] = []
        for item in detail[:3]:
            if not isinstance(item, dict):
                continue
            field = ".".join(str(level) for level in item.get("loc", []) if str(level) != "body")
            reason = str(item.get("msg") or item.get("message") or "校验失败")
            parts.append(f"{field or '请求'}：{reason}")
        if parts:
            hidden = len(detail) - len(parts)
            summary = "提交的数据未通过校验：" + "；".join(parts)
            if hidden > 0:
                summary += f"（另有 {hidden} 项）"
            return summary
    if isinstance(detail, dict):
        text = json.dumps(detail, ensure_ascii=False)
        return text
    return ""


def _detail_of(exc: BaseException) -> str:
    """生成连接类异常的技术详情。"""
    text = str(exc).strip()
    if not text:
        return type(exc).__name__
    return f"{type(exc).__name__}: {text}"


__all__ = ["format_api_error", "format_error_text"]
