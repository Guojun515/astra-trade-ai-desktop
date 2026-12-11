"""敏感信息脱敏工具。

API Key、Secret、Token 等绝不能以明文进入日志或诊断信息。
"""

from __future__ import annotations

# 默认需要脱敏的键名（小写匹配）。
DEFAULT_SECRET_KEYS = frozenset(
    {"api_key", "api_secret", "secret", "password", "token", "access_token"}
)


def redact_secret(value: str | None, visible: int = 4) -> str:
    """返回适合写入日志的脱敏字符串。

    规则：

    - 空值返回空串；
    - 太短的值整体替换为 ``***``；
    - 较长值保留首尾各 visible 位，中间用 ``...`` 代替。

    Args:
        value: 原始敏感值；None 视为空值。
        visible: 首尾各自保留的字符数，默认 4。

    Returns:
        脱敏后的字符串；输入为空时返回空串。
    """
    if not value:
        return ""
    if len(value) <= visible * 2:
        return "***"
    return f"{value[:visible]}...{value[-visible:]}"


def redact_mapping(
    data: dict[str, str],
    secret_keys: frozenset[str] = DEFAULT_SECRET_KEYS,
) -> dict[str, str]:
    """对扁平字典中看起来像密钥的字段进行脱敏。

    Args:
        data: 待脱敏的扁平字典。
        secret_keys: 需要脱敏的键名集合（小写匹配），默认使用
            ``DEFAULT_SECRET_KEYS``。

    Returns:
        新的脱敏字典，不修改输入对象。
    """
    return {
        key: redact_secret(value) if key.lower() in secret_keys else value
        for key, value in data.items()
    }
