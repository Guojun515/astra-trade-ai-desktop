"""账户杠杆仓储测试：按币种补齐、保存与读取。"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.exchange.repository.leverage_repository import LeverageRepository
from astra_trade.backend.modules.trading.models.entity.strategy import (
    StrategyDirectConfig,
    StrategyInfo,
)


async def _seed_direct_strategy(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    account_id: int,
    leverage: int,
) -> None:
    """写入一条 DIRECT 策略，用于验证杠杆初始值推断。"""
    async with session_factory() as session:
        session.add(
            StrategyInfo(
                strategy_id="str_seed",
                name="种子策略",
                account_id=account_id,
                symbol="BTC-USDT",
                mode="DIRECT",
                status="draft",
                budget=Decimal("1000"),
            )
        )
        session.add(
            StrategyDirectConfig(
                strategy_id="str_seed",
                direction="long",
                amount=Decimal("100"),
                leverage=leverage,
            )
        )
        await session.commit()


async def test_ensure_seeds_from_existing_strategy_leverage(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """补齐缺失行时，初始杠杆取账户内 DIRECT 策略的最大值。"""
    await _seed_direct_strategy(session_factory, account_id=7, leverage=8)
    repository = LeverageRepository(session_factory, account_id=7, exchange_id=2)

    rows = await repository.ensure(["btc-usdt", "ETH-USDT"])

    assert [row["symbol"] for row in rows] == ["BTC-USDT", "ETH-USDT"]
    assert {row["lever_rate"] for row in rows} == {8}
    assert {row["sync_status"] for row in rows} == {"pending"}


async def test_ensure_defaults_to_three_without_strategy(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """账户还没有策略时使用保守默认杠杆。"""
    repository = LeverageRepository(session_factory, account_id=8)

    rows = await repository.ensure(["BTC-USDT"])

    assert rows[0]["lever_rate"] == 3


async def test_save_resets_sync_state_and_rate_reads_back(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """保存新杠杆后状态回到待同步，rate / max_rate 反映最新值。"""
    repository = LeverageRepository(session_factory, account_id=9)
    await repository.ensure(["BTC-USDT"])
    await repository.mark_sync("BTC-USDT", status="synced", actual=5)

    rows = await repository.save([{"symbol": "btc-usdt", "lever_rate": 9}])

    assert rows[0]["lever_rate"] == 9
    assert rows[0]["sync_status"] == "pending"
    assert await repository.rate("btc-usdt") == 9
    assert await repository.max_rate() == 9


async def test_save_clamps_out_of_range_leverage(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """杠杆值收敛到 1..125，避免非法值写入后无法下发。"""
    repository = LeverageRepository(session_factory, account_id=10)

    rows = await repository.save(
        [
            {"symbol": "BTC-USDT", "lever_rate": 0},
            {"symbol": "ETH-USDT", "lever_rate": 999},
        ]
    )

    assert {row["symbol"]: row["lever_rate"] for row in rows} == {
        "BTC-USDT": 1,
        "ETH-USDT": 125,
    }


async def test_rate_falls_back_when_symbol_missing(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """未配置的交易对回退到调用方给的兜底值。"""
    repository = LeverageRepository(session_factory, account_id=11)

    assert await repository.rate("SOL-USDT", fallback=4) == 4
    assert await repository.max_rate() == 0
