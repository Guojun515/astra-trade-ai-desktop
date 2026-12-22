"""共享工具的基础冒烟测试。"""

from __future__ import annotations

import pytest

from astra_trade import __version__
from astra_trade.common.utils.ids import new_request_id
from astra_trade.common.utils.money import format_decimal, quantize, to_decimal
from astra_trade.common.utils.time import from_utc_ms, utc_now_ms


def test_version() -> None:
    """验证包版本号与当前发布版本一致。"""
    assert __version__ == "0.2.2"


def test_decimal_arithmetic() -> None:
    """验证 Decimal 转换与量化格式化避免浮点误差。"""
    assert to_decimal("0.1") + to_decimal("0.2") == to_decimal("0.3")
    assert format_decimal(quantize("1.2345", 2)) == "1.23"


def test_utc_millisecond_roundtrip() -> None:
    """验证 UTC 毫秒时间戳转换为时间后能还原到毫秒精度。"""
    now = utc_now_ms()
    assert from_utc_ms(now).timestamp() * 1000 == pytest.approx(now, abs=1)


def test_request_id_prefix() -> None:
    """验证生成的请求 ID 带 req_ 前缀。"""
    assert new_request_id().startswith("req_")
