"""价格精度清理与止损触发价对齐测试。"""

from __future__ import annotations

from decimal import Decimal

from astra_trade.backend.modules.trading.engine.direct.planner import build_direct_plan
from astra_trade.backend.modules.trading.engine.grid.calculator import calculate_grid
from astra_trade.common.domain.strategy import DirectConfig, GridConfig
from astra_trade.common.utils.money import clean_decimal, format_decimal

# SQLite 以 REAL 存储 Decimal 后回读得到的典型尾差。
ARTIFACT_TICK = Decimal("0.1000000000000000055511151231257827")


def test_clean_decimal_removes_storage_float_noise() -> None:
    """清理后的 tick 不应再带浮点尾差，展示时也不能出现科学计数法。"""
    assert clean_decimal(ARTIFACT_TICK) == Decimal("0.1")
    # Decimal 小于 1e-6 时 str() 本身就带 E，展示统一走 format_decimal。
    assert clean_decimal(Decimal("1E-8")) == Decimal("0.00000001")
    assert "E" not in format_decimal(clean_decimal(Decimal("1E-8")))


def test_direct_plan_aligns_stop_to_clean_tick() -> None:
    """历史策略回读的尾差不能传导到止损触发价。"""
    config = DirectConfig(
        direction="long",
        amount=Decimal("20"),
        leverage=3,
        contract_size=Decimal("0.001000000000000000020816681712"),
        price_tick=ARTIFACT_TICK,
        min_volume=Decimal("1"),
    )

    plan = build_direct_plan(
        strategy_id="s1",
        symbol="BTC-USDT",
        config=config,
        entry_price=Decimal("50741.9"),
        atr=Decimal("625.2222018079948284926188809"),
        atr_multiplier=Decimal("2"),
    )

    assert config.price_tick == Decimal("0.1")
    assert plan.volume == Decimal("1")
    assert plan.stop_loss_price == Decimal("49491.4")
    assert plan.stop_loss_price.as_tuple().exponent == -1


def test_grid_prices_align_to_clean_tick() -> None:
    """网格上下限回读的尾差也要被清理后再对齐。"""
    config = GridConfig(
        lower_price=Decimal("90000.000000000000000000001"),
        upper_price=Decimal("90200.000000000000000000002"),
        grid_count=3,
        quantity_per_grid=Decimal("1"),
        contract_size=Decimal("0.001"),
        price_tick=ARTIFACT_TICK,
        max_position_amount=Decimal("1000"),
    )

    plan = calculate_grid(config, reference_price=Decimal("90100"), atr=Decimal("500"))

    assert config.lower_price == Decimal("90000")
    assert config.upper_price == Decimal("90200")
    assert [level.price for level in plan.levels] == [Decimal("90000.0"), Decimal("90200.0")]
