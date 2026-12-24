"""T12 隐私脱敏与本地模型锁定单元测试。"""

from __future__ import annotations

import pytest

from astra_trade.backend.modules.agent.chat.engine.privacy import (
    ensure_privacy_model_allowed,
    is_local_model_url,
    mask_amounts_text,
    sanitize_outbound_messages,
)


def test_privacy_local_lock_and_amount_masking() -> None:
    """校验仅本地模型锁定、凭证剥离与云端金额打码/比例缩放。"""
    assert is_local_model_url("http://127.0.0.1:11434/v1") is True
    assert is_local_model_url("https://api.deepseek.com") is False

    ensure_privacy_model_allowed("http://localhost:11434/v1", local_only=True)
    with pytest.raises(PermissionError):
        ensure_privacy_model_allowed("https://api.deepseek.com", local_only=True)

    masked = mask_amounts_text("当前余额: 10000，保证金: 250.5", scale_factor=0.0)
    assert "10000" not in masked
    assert "[已脱敏]" in masked

    scaled = mask_amounts_text("balance: 1000", scale_factor=0.1)
    assert "100.00(缩放)" in scaled

    sanitized = sanitize_outbound_messages(
        [{"role": "user", "content": "api_key=sk-1234567890abcdef 余额: 5000"}],
        is_local=False,
        mask_amounts=True,
    )
    assert "sk-1234567890abcdef" not in sanitized[0]["content"]
    assert "5000" not in sanitized[0]["content"]
