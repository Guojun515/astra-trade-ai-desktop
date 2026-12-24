r"""HTX 请求签名与鉴权。

V5 私有接口使用查询串签名（不是请求头）：

- 公共参数：``AccessKeyId``、``SignatureMethod``、``SignatureVersion``、
  ``Timestamp``、``Signature``；
- 签名原文：``METHOD\nhost\npath\nurlencoded_sorted_params``；
- 签名算法：Base64(HMAC-SHA256(secret, 原文))。

GET 会把业务参数与鉴权参数一起参与签名；
POST 只签名鉴权参数，业务参数放在 JSON Body 中。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import quote, urlencode, urlparse

from astra_trade.backend.infra.security import redact_secret
from astra_trade.backend.modules.exchange.adapters.htx.common.errors import HtxConfigError

SIGNATURE_METHOD = "HmacSHA256"
SIGNATURE_VERSION = "2"
AUTH_PARAM_NAMES = (
    "AccessKeyId",
    "SignatureMethod",
    "SignatureVersion",
    "Timestamp",
    "Signature",
)
REDACTED_PARAM_NAMES = frozenset(AUTH_PARAM_NAMES)


def utc_timestamp(now: datetime | None = None) -> str:
    """返回 HTX 要求的 UTC 时间字符串，格式 ``YYYY-MM-DDTHH:MM:SS``。

    Args:
        now: 可选的时间注入点；未提供时使用当前 UTC 时间。

    Returns:
        不带时区后缀的 UTC 时间字符串。
    """
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S")


def hostname_of(url: str) -> str:
    """提取 URL 域名并转小写；签名必须使用域名而不是完整 URL。

    Args:
        url: 完整 URL。

    Returns:
        小写域名。

    Raises:
        HtxConfigError: URL 中无法解析出域名。
    """
    hostname = urlparse(url).hostname
    if not hostname:
        raise HtxConfigError(f"无法从 URL 解析域名: {url!r}")
    return hostname.lower()


def stringify_param(value: object) -> str:
    """把参数值转换为 HTX 查询串中的文本形式。

    Args:
        value: 任意参数值；布尔值转为小写 ``true``/``false``，
            Decimal 使用普通十进制表示，列表/元组用逗号连接。

    Returns:
        适合参与签名与 URL 编码的文本。
    """
    if isinstance(value, bool):
        # HTX 查询参数使用小写 true/false。
        return "true" if value else "false"
    if isinstance(value, Decimal):
        # 避免 Decimal 使用科学计数法。
        return format(value, "f")
    if isinstance(value, (list, tuple)):
        return ",".join(stringify_param(item) for item in value)
    return str(value)


def encode_params(params: Mapping[str, object]) -> str:
    """按 ASCII 升序对参数排序并 URL 编码。

    值为 ``None`` 的参数会被忽略；空格编码为 ``%20``。

    Args:
        params: 待编码的键值对。

    Returns:
        URL 编码后的查询串；无有效参数时返回空串。
    """
    items = [
        (str(key), stringify_param(value)) for key, value in params.items() if value is not None
    ]
    items.sort(key=lambda item: item[0])
    return urlencode(items, quote_via=quote, safe="")


def signature_payload(
    method: str,
    hostname: str,
    path: str,
    params: Mapping[str, object],
) -> str:
    """构造待签名原文。

    Args:
        method: HTTP 方法。
        hostname: 请求域名。
        path: 接口路径。
        params: 参与签名的参数。

    Returns:
        由方法、域名、路径与编码后参数组成的多行原文。
    """
    return "\n".join(
        [
            method.upper(),
            hostname.lower(),
            path,
            encode_params(params),
        ]
    )


def sign(
    secret: str,
    method: str,
    hostname: str,
    path: str,
    params: Mapping[str, object],
) -> str:
    """计算 HTX HMAC-SHA256 签名（Base64 编码）。

    Args:
        secret: API Secret。
        method: HTTP 方法。
        hostname: 请求域名。
        path: 接口路径。
        params: 参与签名的参数。

    Returns:
        Base64 编码的签名。

    Raises:
        HtxConfigError: Secret 为空。
    """
    if not secret:
        raise HtxConfigError("HTX API Secret 为空，无法签名")
    payload = signature_payload(method, hostname, path, params)
    digest = hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def _auth_base(api_key: str, timestamp: str) -> dict[str, str]:
    """构造不含签名的公共鉴权参数。

    Args:
        api_key: API Key。
        timestamp: UTC 时间字符串。

    Returns:
        包含 ``AccessKeyId`` 等字段的参数字典。

    Raises:
        HtxConfigError: API Key 为空。
    """
    if not api_key:
        raise HtxConfigError("HTX API Key 为空，无法签名")
    return {
        "AccessKeyId": api_key,
        "SignatureMethod": SIGNATURE_METHOD,
        "SignatureVersion": SIGNATURE_VERSION,
        "Timestamp": timestamp,
    }


def signed_query(
    api_key: str,
    api_secret: str,
    method: str,
    hostname: str,
    path: str,
    params: Mapping[str, object] | None = None,
    *,
    timestamp: str | None = None,
) -> dict[str, str]:
    """返回包含鉴权与签名的完整查询参数。

    Args:
        api_key: API Key。
        api_secret: API Secret。
        method: HTTP 方法，GET 或 POST。
        hostname: 域名，例如 ``api.btcgateway.pro``。
        path: 接口路径，例如 ``/v5/account/balance``。
        params: 需要参与签名的业务参数；POST 时传空字典。
        timestamp: 可注入的时间戳，便于测试。

    Returns:
        可直接拼接到 URL 的查询参数字典。
    """
    auth = _auth_base(api_key, timestamp or utc_timestamp())
    signed_params: dict[str, object] = dict(params or {})
    signed_params.update(auth)
    signature = sign(api_secret, method, hostname, path, signed_params)
    result: dict[str, str] = {key: str(value) for key, value in signed_params.items()}
    result["Signature"] = signature
    return result


def ws_auth_payload(
    api_key: str,
    api_secret: str,
    hostname: str,
    path: str,
    *,
    timestamp: str | None = None,
) -> dict[str, str]:
    r"""构造 V5 私有 WebSocket 鉴权消息。

    签名原文使用 ``GET\nhost\npath\n<鉴权参数查询串>``，
    与 REST 的签名规则一致。

    Args:
        api_key: API Key。
        api_secret: API Secret。
        hostname: 私有 WebSocket 域名。
        path: 私有 WebSocket 路径。
        timestamp: 可选的时间戳注入点，便于测试。

    Returns:
        可直接 JSON 序列化并发送的鉴权消息。
    """
    auth = _auth_base(api_key, timestamp or utc_timestamp())
    signature = sign(api_secret, "GET", hostname, path, auth)
    return {
        "op": "auth",
        "type": "api",
        **auth,
        "Signature": signature,
    }


def redact_auth_params(params: Mapping[str, Any]) -> dict[str, Any]:
    """返回脱敏后的参数副本，用于日志。

    Args:
        params: 原始参数映射。

    Returns:
        鉴权相关字段已脱敏的新字典。
    """
    result: dict[str, Any] = {}
    for key, value in params.items():
        if key in REDACTED_PARAM_NAMES:
            result[key] = redact_secret(str(value)) if value is not None else ""
        else:
            result[key] = value
    return result
