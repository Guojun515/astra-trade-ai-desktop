"""HTX 签名与鉴权测试。"""

from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import quote, urlencode

import pytest

from astra_trade.backend.modules.exchange.adapters.htx.common.auth import (
    encode_params,
    redact_auth_params,
    sign,
    signature_payload,
    signed_query,
    utc_timestamp,
    ws_auth_payload,
)
from astra_trade.backend.modules.exchange.adapters.htx.common.errors import HtxConfigError


def independent_signature(
    secret: str,
    method: str,
    host: str,
    path: str,
    params: dict[str, str],
) -> str:
    """测试侧独立实现，避免直接复用被测函数。

    Args:
        secret: 用于 HMAC-SHA256 计算的密钥。
        method: HTTP 方法，签名时会转为大写。
        host: 请求主机名，签名时会转为小写。
        path: 请求路径。
        params: 待签名的查询参数，其中已有的 Signature 字段会被忽略。

    Returns:
        Base64 编码后的签名字符串。
    """
    items = sorted((key, value) for key, value in params.items() if key != "Signature")
    query = urlencode(items, quote_via=quote, safe="")
    payload = "\n".join([method.upper(), host.lower(), path, query])
    digest = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def test_utc_timestamp_format() -> None:
    """验证 UTC 时间戳按秒级 ISO 格式序列化且不带时区后缀。"""
    moment = datetime(2026, 12, 7, 1, 2, 3, tzinfo=UTC)
    assert utc_timestamp(moment) == "2026-12-07T01:02:03"


def test_encode_params_sorts_and_encodes() -> None:
    """验证参数编码会按键排序、忽略 None、格式化布尔值并进行 URL 转义。"""
    params = {"z": "a b", "a": Decimal("0.10"), "skip": None, "flag": True}
    assert encode_params(params) == "a=0.10&flag=true&z=a%20b"


def test_signature_payload_shape() -> None:
    """验证待签名负载由方法、主机、路径和排序后的查询串四行组成。"""
    payload = signature_payload(
        "get",
        "API.HBDM.COM",
        "/v5/account/balance",
        {"AccessKeyId": "key", "Timestamp": "2026-12-07T01:02:03"},
    )
    assert payload.split("\n")[:3] == ["GET", "api.hbdm.com", "/v5/account/balance"]
    assert payload.split("\n")[3] == "AccessKeyId=key&Timestamp=2026-12-07T01%3A02%3A03"


def test_sign_matches_independent_implementation() -> None:
    """验证签名结果与独立实现的 HMAC-SHA256 计算结果一致。"""
    params = {
        "AccessKeyId": "test-key",
        "SignatureMethod": "HmacSHA256",
        "SignatureVersion": "2",
        "Timestamp": "2026-12-07T01:02:03",
    }
    expected = independent_signature(
        "test-secret", "GET", "api.hbdm.com", "/v5/account/balance", params
    )
    assert sign("test-secret", "GET", "api.hbdm.com", "/v5/account/balance", params) == expected


def test_signed_query_get_signs_business_params() -> None:
    """验证 GET 请求的签名查询串保留业务参数并对完整参数集签名。"""
    result = signed_query(
        "test-key",
        "test-secret",
        "GET",
        "api.hbdm.com",
        "/v5/trade/order",
        {"contract_code": "BTC-USDT", "order_id": "123"},
        timestamp="2026-12-07T01:02:03",
    )
    assert result["contract_code"] == "BTC-USDT"
    assert result["order_id"] == "123"
    assert result["Signature"] == independent_signature(
        "test-secret",
        "GET",
        "api.hbdm.com",
        "/v5/trade/order",
        {key: value for key, value in result.items() if key != "Signature"},
    )


def test_signed_query_post_signs_auth_only() -> None:
    """验证 POST 请求的签名查询串只包含鉴权参数，不含业务参数。"""
    result = signed_query(
        "test-key",
        "test-secret",
        "POST",
        "api.hbdm.com",
        "/v5/trade/order",
        timestamp="2026-12-07T01:02:03",
    )
    assert set(result) == {
        "AccessKeyId",
        "SignatureMethod",
        "SignatureVersion",
        "Timestamp",
        "Signature",
    }
    assert result["Signature"] == independent_signature(
        "test-secret",
        "POST",
        "api.hbdm.com",
        "/v5/trade/order",
        {key: value for key, value in result.items() if key != "Signature"},
    )


def test_ws_auth_payload_signs_v5_path() -> None:
    """验证 WebSocket 鉴权负载使用 v5 通知路径进行签名。"""
    payload = ws_auth_payload(
        "test-key",
        "test-secret",
        "api.hbdm.com",
        "/ws/v5/notification",
        timestamp="2026-12-07T01:02:03",
    )
    assert payload["op"] == "auth"
    assert payload["type"] == "api"
    assert payload["Signature"] == independent_signature(
        "test-secret",
        "GET",
        "api.hbdm.com",
        "/ws/v5/notification",
        {key: value for key, value in payload.items() if key not in {"op", "type", "Signature"}},
    )


def test_missing_secret_raises() -> None:
    """验证密钥为空时签名会抛出配置错误。"""
    with pytest.raises(HtxConfigError):
        sign("", "GET", "api.hbdm.com", "/v5/account/balance", {})


def test_redact_auth_params() -> None:
    """验证鉴权参数脱敏只保留首尾片段，非敏感字段保持原样。"""
    redacted = redact_auth_params(
        {
            "AccessKeyId": "1234567890",
            "Signature": "abcdefghijklmnop",
            "contract_code": "BTC-USDT",
        }
    )
    assert redacted["AccessKeyId"] == "1234...7890"
    assert redacted["Signature"] == "abcd...mnop"
    assert redacted["contract_code"] == "BTC-USDT"
