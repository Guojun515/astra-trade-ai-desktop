"""HTTP 错误详情解析。"""

from __future__ import annotations

import json
from typing import Any

_DETAIL_LIMIT = 140


def describe_http_error(status: int, body: str) -> str:
    """把非 2xx 响应压缩成一句可读提示。

    网关（尤其是本地代理）常在响应体里带 attempts、uid、账号名等内部诊断，
    直接拼进界面提示会变成一大段 JSON，用户读不出所以然。这里只保留
    状态码、人话原因和一小段可读说明，完整 body 交给日志。

    Args:
        status: HTTP 状态码。
        body: 响应体原文。

    Returns:
        适合直接展示的一行提示。
    """
    detail = _error_detail(body)
    probe = f"{detail} {body[:200]}".lower()
    if (
        status == 429
        or "rate limit" in probe
        or "exceeded the rate" in probe
        or "too many requests" in probe
    ):
        hint = "请求过于频繁，请稍后重试"
    elif (
        status in (401, 403)
        or "unauthorized" in probe
        or "invalid_api_key" in probe
        or "invalid api key" in probe
        or "http 401" in probe
        or _has_attempt_status(body, {401, 403})
    ):
        hint = "认证失败，请检查 API Key 是否正确或已过期"
    elif status == 402 or "insufficient balance" in probe or "insufficient_quota" in probe:
        hint = "API 账户余额不足，请充值或切换其他模型"
    elif status == 404:
        hint = "接口或模型不存在，请检查 Base URL 与模型名称"
    elif status >= 500:
        hint = "服务端错误，请稍后重试"
    else:
        hint = "请求被拒绝，请检查模型参数"
    suffix = f"（{detail}）" if detail else ""
    return f"LLM HTTP {status} {hint}{suffix}"


def _error_detail(body: str) -> str:
    """从错误响应体里取一句可读补充说明；取不到时返回空串。"""
    text = body.strip()
    if not text:
        return ""
    try:
        data = json.loads(text)
    except ValueError:
        return _shorten(text)
    detail = _pick_detail(data)
    # 说明本身若还是一段 JSON，就不往提示里塞了。
    if detail.lstrip().startswith(("{", "[")):
        return ""
    return _shorten(detail)


def _pick_detail(data: Any) -> str:
    """按常见错误结构挑出可读字段（含 ``param`` 以便定位参数错误）。"""
    if isinstance(data, str):
        return data
    if not isinstance(data, dict):
        return ""
    param_text = data.get("param")
    top_param = param_text.strip() if isinstance(param_text, str) else ""
    for key in ("detail", "message", "reason", "error_description"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            msg = value.strip()
            return f"{msg}: {top_param}" if top_param and top_param not in msg else msg
    error = data.get("error")
    if isinstance(error, str):
        return f"{error}: {top_param}" if top_param and top_param not in error else error
    if isinstance(error, dict):
        err_param_raw = error.get("param")
        err_param = (
            err_param_raw.strip()
            if isinstance(err_param_raw, str) and err_param_raw.strip()
            else ""
        ) or top_param
        for key in ("message", "detail", "reason", "type"):
            value = error.get(key)
            if isinstance(value, str) and value.strip():
                msg = value.strip()
                return f"{msg}: {err_param}" if err_param and err_param not in msg else msg
        if err_param:
            return err_param
    return top_param


def _has_attempt_status(body: str, statuses: set[int]) -> bool:
    """检查代理网关 ``error.attempts`` 列表中是否包含指定 HTTP 状态码（不泄露内部诊断）。"""
    text = body.strip()
    if not text.startswith("{"):
        return False
    try:
        data = json.loads(text)
    except ValueError:
        return False
    error = data.get("error") if isinstance(data, dict) else None
    attempts = error.get("attempts") if isinstance(error, dict) else None
    if not isinstance(attempts, list):
        return False
    return any(isinstance(item, dict) and item.get("status") in statuses for item in attempts)


def _shorten(text: str, limit: int = _DETAIL_LIMIT) -> str:
    """压掉换行与多余空白，并限制长度。"""
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else f"{flat[:limit]}…"
