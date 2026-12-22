"""按币种风控覆盖测试：合并、继承、校验与清除。"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.trading.repository.risk_repository import RiskRepository
from astra_trade.common.domain.risk import RiskConfig, RiskConfigError


async def _repository(
    session_factory: async_sessionmaker[AsyncSession],
) -> RiskRepository:
    """构造带账户默认值的风控仓储。"""
    repository = RiskRepository(session_factory, exchange_id=2, account_id=21)
    await repository.save_config(
        RiskConfig(
            enable_trading=True,
            max_position_amount=Decimal("1000"),
            max_total_position_amount=Decimal("5000"),
            atr_timeframe="1h",
            atr_period=14,
            atr_multiplier=Decimal("2"),
        )
    )
    return repository


async def test_config_for_merges_override_and_inherits_rest(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """覆盖字段生效，未覆盖字段继承账户默认。"""
    repository = await _repository(session_factory)
    await repository.save_override(
        "btc-usdt", {"max_position_amount": "200", "atr_timeframe": "15m"}
    )

    config = await repository.get_config_for("BTC-USDT")
    other = await repository.get_config_for("ETH-USDT")

    assert config.max_position_amount == Decimal("200")
    assert config.atr_timeframe == "15m"
    assert config.max_total_position_amount == Decimal("5000")
    assert config.atr_period == 14
    assert other.max_position_amount == Decimal("1000")


async def test_save_override_rejects_invalid_combination(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """合并后单策略最大名义仓位大于总名义额度时拒绝保存。"""
    repository = await _repository(session_factory)

    with pytest.raises(RiskConfigError):
        await repository.save_override("BTC-USDT", {"max_position_amount": "6000"})


async def test_blank_override_deletes_and_restores_default(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """全部字段留空等于清除覆盖，回到账户默认。"""
    repository = await _repository(session_factory)
    await repository.save_override("BTC-USDT", {"max_position_amount": "200"})
    mapped = (await repository.overrides_map())["BTC-USDT"]
    assert Decimal(str(mapped["max_position_amount"])) == Decimal("200")

    await repository.save_override("BTC-USDT", {})

    assert await repository.overrides_map() == {}
    assert (await repository.get_config_for("BTC-USDT")).max_position_amount == Decimal("1000")


async def test_delete_override_reports_missing(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """删除不存在的覆盖返回 False。"""
    repository = await _repository(session_factory)

    assert await repository.delete_override("BTC-USDT") is False
