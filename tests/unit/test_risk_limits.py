"""保证金与风控名义金额上限换算测试。"""

from __future__ import annotations

from decimal import Decimal

from astra_trade.libs.domain.risk import RiskConfig, amount_text, margin_cap, margins_by_leverage


def _config(**overrides: object) -> RiskConfig:
    """构造单策略 300、总名义额度 1000 的风控配置。"""
    data: dict[str, object] = {
        "max_leverage": 10,
        "max_position_amount": Decimal("300"),
        "max_total_position_amount": Decimal("1000"),
    }
    data.update(overrides)
    return RiskConfig(**data)  # type: ignore[arg-type]


def test_margin_cap_divides_single_strategy_limit_by_leverage() -> None:
    """单策略名义金额上限按杠杆换算为保证金。"""
    config = _config()

    assert amount_text(margin_cap(config, 3)) == "100.00000000"
    assert amount_text(margin_cap(config, 1)) == "300.00000000"


def test_margin_cap_respects_remaining_position_and_available() -> None:
    """已有持仓与可用保证金都会压缩剩余额度。"""
    config = _config()

    assert amount_text(margin_cap(config, 2, existing_notional=Decimal("250"))) == "25.00000000"
    assert amount_text(margin_cap(config, 5, available_margin=Decimal("20"))) == "20.00000000"


def test_margin_cap_respects_total_notional_remaining() -> None:
    """其他币种已占用的名义额度会压缩账户总剩余额度。"""
    config = _config()

    # 总剩余 1000-960=40，3x 下最多 13.33333333。
    assert (
        amount_text(margin_cap(config, 3, existing_total_notional=Decimal("960")))
        == "13.33333333"
    )


def test_margin_cap_never_returns_negative() -> None:
    """超出仓位或总名义额度或杠杆非法时返回 0，不产生负额度。"""
    config = _config()

    assert margin_cap(config, 2, existing_notional=Decimal("2000")) == Decimal("0")
    assert margin_cap(config, 2, existing_total_notional=Decimal("2000")) == Decimal("0")
    assert margin_cap(config, 0) == Decimal("0")


def test_margins_by_leverage_lists_common_levels() -> None:
    """只列出不超过风控最大杠杆的常见档位。"""
    config = _config(
        max_leverage=4,
        max_position_amount=Decimal("90"),
        max_total_position_amount=Decimal("1000"),
    )

    margins = margins_by_leverage(config, available_margin=Decimal("1000"))

    assert list(margins) == ["1", "2", "3", "4"]
    assert margins["3"] == "30.00000000"
    assert margins["4"] == "22.50000000"
