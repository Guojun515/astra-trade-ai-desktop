"""format_api_error / format_error_text 单元测试。"""

from __future__ import annotations

import httpx

from astra_trade.apps.desktop.utils.error_formatter import format_api_error, format_error_text

_BASE = "http://127.0.0.1:8100/api/strategies"


def _status_error(
    status: int,
    *,
    payload: object | None = None,
    content: bytes = b"",
    method: str = "POST",
    url: str = _BASE,
) -> httpx.HTTPStatusError:
    """构造带响应的 httpx.HTTPStatusError。"""
    request = httpx.Request(method, url)
    if payload is not None:
        response = httpx.Response(status, json=payload, request=request)
    else:
        response = httpx.Response(status, content=content, request=request)
    return httpx.HTTPStatusError(f"{type(response).__name__}", request=request, response=response)


def test_fastapi_detail_string_is_used_as_message() -> None:
    """FastAPI 400 的 detail 字符串直接作为人话主提示。"""
    exc = _status_error(400, payload={"detail": "止盈距离必须大于 0"})
    message, detail = format_api_error(exc)
    assert message == "止盈距离必须大于 0"
    assert detail.startswith("HTTP 400 · POST http://127.0.0.1:8100/api/strategies")
    assert "developer.mozilla.org" not in detail


def test_422_validation_list_is_summarized() -> None:
    """422 校验错误列表提取字段与原因并拼成中文说明。"""
    exc = _status_error(
        422,
        payload={
            "detail": [
                {
                    "loc": ["body", "take_profit"],
                    "msg": "ensure this value is greater than 0",
                    "type": "value_error.number.not_gt",
                },
                {
                    "loc": ["body", "max_leverage"],
                    "msg": "value could not be parsed to an integer",
                    "type": "type_error.integer",
                },
            ]
        },
    )
    message, _ = format_api_error(exc)
    assert message.startswith("提交的数据未通过校验：")
    assert "take_profit" in message
    assert "max_leverage" in message
    assert "body" not in message


def test_message_and_error_fields_are_preferred() -> None:
    """响应中的 message 或 error 字段同样优先提取为主提示。"""
    exc = _status_error(409, payload={"message": "同名策略已存在"})
    assert format_api_error(exc)[0] == "同名策略已存在"
    exc = _status_error(409, payload={"error": "该账户正在交易中"})
    assert format_api_error(exc)[0] == "该账户正在交易中"


def test_invalid_json_falls_back_to_status_mapping() -> None:
    """无法解析 JSON 时按状态码映射兜底，正文进入技术详情。"""
    body = (
        b"Internal Server Error. "
        b"For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/500"
    )
    exc = _status_error(500, content=body)
    message, detail = format_api_error(exc)
    assert message == "本地服务内部错误"
    assert "Internal Server Error" in detail
    assert "developer.mozilla.org" not in detail


def test_unknown_status_uses_generic_message() -> None:
    """未收录的状态码给出带编号的通用提示。"""
    exc = _status_error(418, payload={"detail": ""})
    message, _ = format_api_error(exc)
    assert message == "请求失败（HTTP 418）"


def test_connect_error_is_humanized() -> None:
    """连接失败给出启动 Supervisor 的提示。"""
    exc = httpx.ConnectError(
        "[WinError 10061] 由于目标计算机积极拒绝，无法连接。",
        request=httpx.Request("GET", _BASE),
    )
    message, detail = format_api_error(exc)
    assert message == "无法连接本地服务，请确认 Supervisor 正在运行"
    assert "ConnectError" in detail
    assert "10061" in detail


def test_timeout_error_is_humanized() -> None:
    """超时异常给出重试提示。"""
    exc = httpx.ReadTimeout("timed out", request=httpx.Request("GET", _BASE))
    message, _ = format_api_error(exc)
    assert message == "请求超时，请稍后重试"


def test_other_exception_with_cjk_is_kept() -> None:
    """其他异常若本身是中文说明则直接作为主提示。"""
    exc = KeyError("Provider 不存在: deepseek")
    message, detail = format_api_error(exc)
    assert message == "'Provider 不存在: deepseek'"
    assert detail.startswith("KeyError:")


def test_other_exception_without_cjk_gets_generic_summary() -> None:
    """非中文异常给出简洁中文摘要，原文归入技术详情。"""
    exc = ValueError("boom payload")
    message, detail = format_api_error(exc)
    assert message == "操作失败，请稍后重试"
    assert detail == "ValueError: boom payload"


def test_format_error_text_recovers_from_raw_string() -> None:
    """历史链路的异常字符串也能转换为人话。"""
    message, detail = format_error_text(
        "Client error '400 Bad Request' for url 'http://127.0.0.1/api'"
    )
    assert message == "请求参数有误，请检查填写内容"
    assert detail.startswith("Client error")

    message, _ = format_error_text("[WinError 10061] 由于目标计算机积极拒绝，无法连接。")
    assert message == "无法连接本地服务，请确认 Supervisor 正在运行"

    message, detail = format_error_text("未找到 Supervisor 令牌，请先启动后台")
    assert message == "未找到 Supervisor 令牌，请先启动后台"
    assert detail == message
