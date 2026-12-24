"""敏感信息脱敏测试。"""

from __future__ import annotations

from astra_trade.backend.infra.security.redact import redact_mapping, redact_secret


def test_redact_secret() -> None:
    """验证长密钥保留首尾片段、短密钥整体遮蔽、空值返回空字符串。"""
    assert redact_secret("1234567890") == "1234...7890"
    assert redact_secret("short") == "***"
    assert redact_secret(None) == ""


def test_redact_mapping() -> None:
    """验证映射中的敏感字段被脱敏，普通字段保持原值。"""
    value = {"api_key": "1234567890", "name": "htx"}
    assert redact_mapping(value) == {"api_key": "1234...7890", "name": "htx"}
