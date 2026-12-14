"""交易所实现提供者测试：公共行情按交易所共享、交易按实盘/模拟选择。"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from fakes import FakeMarketData
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.apps.worker.accounts import AccountRuntime
from astra_trade.libs.common.config import Settings
from astra_trade.libs.domain.account import ExchangeAccountConfig, ExchangeConfig
from astra_trade.libs.domain.trading import OrderRequest, OrderSide, OrderStatus, OrderType
from astra_trade.libs.exchange.htx.market import HtxMarketProvider
from astra_trade.libs.exchange.htx.trading.perp import HtxPerpAdapter
from astra_trade.libs.exchange.htx.trading.provider import HtxLiveTradingSession
from astra_trade.libs.exchange.hub import ExchangeMarketHub
from astra_trade.libs.exchange.market import ExchangeMarket, backfill_limit
from astra_trade.libs.exchange.providers import (
    DEMO_MODE,
    LIVE_MODE,
    ExchangeProviderRegistry,
    ProviderContext,
    UnsupportedExchangeError,
    default_provider_registry,
)
from astra_trade.libs.exchange.simulated import (
    SimulatedTradingProvider,
    SimulatedTradingSession,
)
from astra_trade.libs.exchange.simulated.adapter import SimulatedTradingAdapter

SYMBOL = "BTC-USDT"


class _StubMarketProvider:
    """记录构建与关闭次数的行情提供者，用于断言共享行为。"""

    exchange_code = "htx"

    def __init__(self) -> None:
        """初始化计数与释放记录。"""
        self.builds = 0
        self.closed = 0

    def build_market(self, context: ProviderContext) -> ExchangeMarket:
        """每次调用返回新的行情会话。"""
        self.builds += 1
        return ExchangeMarket(
            FakeMarketData(), exchange_code=self.exchange_code, closer=self._close
        )

    async def _close(self) -> None:
        """记录一次释放。"""
        self.closed += 1


def _config(
    *,
    demo: bool = True,
    exchange_code: str = "htx",
    account_type: str = "futures",
    credentials: bool = False,
    exchange_id: int = 1,
    account_id: int = 2,
) -> ExchangeAccountConfig:
    """构造账户配置；模拟与实盘的差异只在交易所对接层。"""
    exchange = ExchangeConfig(
        exchange_code=exchange_code,
        exchange_no=f"{exchange_code}-1",
        id=exchange_id,
        exchange_name=f"{exchange_code.upper()} 模拟" if demo else f"{exchange_code.upper()}",
        demo=demo,
        api_key="key" if credentials else "",
        api_secret="secret" if credentials else "",
    )
    return ExchangeAccountConfig(
        exchange=exchange,
        id=account_id,
        account_code=f"{exchange.exchange_no}-{account_type}",
        account_type=account_type,
        trading_enabled=True,
    )


def _context(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    config: ExchangeAccountConfig,
) -> ProviderContext:
    """构造提供者上下文。"""
    return ProviderContext(settings=settings, config=config, session_factory=session_factory)


def _market_order(volume: str = "1") -> OrderRequest:
    """构造一笔市价买单。"""
    return OrderRequest(
        symbol=SYMBOL,
        side=OrderSide.BUY,
        volume=Decimal(volume),
        order_type=OrderType.MARKET,
        idempotency_key=f"market-{volume}",
    )


def test_market_provider_is_selected_by_exchange_not_mode() -> None:
    """行情按交易所解析：同一交易所的模拟与实盘账户拿到同一个提供者。"""
    registry = default_provider_registry()

    demo_provider = registry.market_provider(_config(demo=True))
    live_provider = registry.market_provider(_config(demo=False))
    assert isinstance(demo_provider, HtxMarketProvider)
    assert live_provider is demo_provider

    with pytest.raises(UnsupportedExchangeError, match="okx 的行情实现"):
        registry.market_provider(_config(demo=True, exchange_code="okx"))


def test_trading_provider_is_selected_by_mode() -> None:
    """交易按实盘/模拟选择；未知交易所与账户类型给出明确错误。"""
    registry = default_provider_registry()

    demo_provider = registry.trading_provider(_config(demo=True))
    assert demo_provider.mode == DEMO_MODE
    assert demo_provider.requires_credentials is False

    live_provider = registry.trading_provider(_config(demo=False))
    assert live_provider.mode == LIVE_MODE
    assert live_provider.requires_credentials is True

    with pytest.raises(UnsupportedExchangeError, match="暂不支持交易所 okx"):
        registry.trading_provider(_config(demo=False, exchange_code="okx"))
    with pytest.raises(UnsupportedExchangeError, match="暂不支持账户类型 spot"):
        registry.trading_provider(_config(demo=True, account_type="spot"))


def test_registry_requires_credentials_follows_implementation() -> None:
    """模拟账户无需凭证；实盘与未知交易所都需要。"""
    registry = default_provider_registry()
    assert registry.requires_credentials(_config(demo=True)) is False
    assert registry.requires_credentials(_config(demo=False)) is True
    # 未实现的交易所按“需要凭证”处理，加载时跳过而不是让 Worker 崩溃。
    assert (
        registry.requires_credentials(_config(demo=False, exchange_code="okx", credentials=True))
        is True
    )


def test_backfill_limit_caps_request_size() -> None:
    """K 线回源数量按窗口估算并设置上限；未知周期返回 None。"""
    assert backfill_limit("7min", 0, 1_700_000_000_000) is None
    assert backfill_limit("1min", 0, 60_000) == 13
    assert backfill_limit("1min", 0, 60_000 * 5_000) == 2000


async def test_market_hub_shares_one_instance_per_exchange(
    session_factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    """同一交易所的多个账户共用一个行情实例；不同交易所各自独立。"""
    registry = ExchangeProviderRegistry()
    provider = _StubMarketProvider()
    registry.register_market(provider)
    hub = ExchangeMarketHub(registry)
    settings = Settings(data_dir=tmp_path)

    first = hub.acquire(_context(settings, session_factory, _config(account_id=2)))
    second = hub.acquire(_context(settings, session_factory, _config(account_id=3)))
    other = hub.acquire(_context(settings, session_factory, _config(exchange_id=7, account_id=4)))

    assert first is second
    assert other is not first
    assert provider.builds == 2
    assert hub.size == 2
    assert provider.closed == 0

    # 还有账户在用时释放一次不会关闭连接，行情仍在缓存中。
    await hub.release(1)
    assert provider.closed == 0
    assert hub.peek(1) is first

    await hub.aclose()
    assert provider.closed == 2
    assert hub.size == 0


async def test_market_hub_release_counts_references(
    session_factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    """引用计数归零才释放行情；重复释放安全。"""
    registry = ExchangeProviderRegistry()
    provider = _StubMarketProvider()
    registry.register_market(provider)
    hub = ExchangeMarketHub(registry)
    settings = Settings(data_dir=tmp_path)

    hub.acquire(_context(settings, session_factory, _config(account_id=2)))
    hub.acquire(_context(settings, session_factory, _config(account_id=3)))

    await hub.release(1)
    assert provider.closed == 0
    assert hub.size == 1

    await hub.release(1)
    assert provider.closed == 1
    assert hub.size == 0

    # 重复释放不该报错，也不该重复关闭。
    await hub.release(1)
    assert provider.closed == 1


async def test_market_session_backfills_and_filters_klines() -> None:
    """公共行情集中实现 K 线回源：补齐交易对/周期字段并按窗口过滤。"""
    market = FakeMarketData()
    now_ms = 1_700_000_000_000
    market.bars = [
        {
            "open_time_ms": now_ms - 900_000,
            "open": "1",
            "high": "2",
            "low": "1",
            "close": "2",
            "volume": "5",
            "closed": True,
        },
        {
            "open_time_ms": now_ms,
            "open": "2",
            "high": "3",
            "low": "2",
            "close": "3",
            "volume": "6",
            "closed": False,
        },
    ]
    session = ExchangeMarket(market, exchange_code="htx")

    bars = await session.backfill_klines(SYMBOL, "15min", now_ms - 900_000, now_ms)
    assert [item["open_time_ms"] for item in bars] == [now_ms - 900_000, now_ms]
    assert all(item["symbol"] == SYMBOL for item in bars)
    assert all(item["timeframe"] == "15min" for item in bars)

    # 未知周期不回源，避免把错误周期发给交易所。
    assert await session.backfill_klines(SYMBOL, "7min", 0, now_ms) == []
    await session.aclose()


async def test_simulated_trading_uses_exchange_market(
    session_factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    """模拟交易只替换交易侧：成交价与浮动盈亏来自交易所公共行情。"""
    market = FakeMarketData("1000")
    settings = Settings(data_dir=tmp_path)
    provider = SimulatedTradingProvider()
    session = provider.build_trading(
        _context(settings, session_factory, _config(demo=True)), market
    )
    assert isinstance(session, SimulatedTradingSession)

    await session.sync_position_mode()
    assert await session.poll_fills() == []

    adapter = session.adapter
    assert isinstance(adapter, SimulatedTradingAdapter)
    order = await adapter.place_order(_market_order(), client_order_id="client-1")
    assert order.status is OrderStatus.FILLED
    assert order.avg_price == Decimal("1000")

    market.set_price(SYMBOL, "1200")
    positions = await adapter.get_positions()
    assert positions[0].mark_price == Decimal("1200")
    assert positions[0].unrealized_pnl == Decimal("200")
    await session.aclose()


async def test_live_trading_session_exposes_htx_adapter(
    session_factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    """实盘交易会话提供 HTX 适配器，且不参与本地撮合。"""
    settings = Settings(data_dir=tmp_path)
    session = default_provider_registry().build_trading(
        _context(settings, session_factory, _config(demo=False)), FakeMarketData()
    )
    assert isinstance(session, HtxLiveTradingSession)
    assert isinstance(session.adapter, HtxPerpAdapter)
    assert await session.poll_fills() == []

    # 未配置凭证时同步持仓模式直接返回，不发起请求。
    await session.sync_position_mode()
    await session.aclose()


async def test_account_runtime_shares_market_and_switches_trading(
    session_factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    """同一交易所下的模拟与实盘账户共用行情，交易实现各自独立。"""
    settings = Settings(data_dir=tmp_path)
    registry = default_provider_registry()
    hub = ExchangeMarketHub(registry)
    demo = AccountRuntime(
        session_factory,
        settings,
        _config(demo=True, account_id=2),
        providers=registry,
        markets=hub,
    )
    live = AccountRuntime(
        session_factory,
        settings,
        _config(demo=False, account_id=3),
        providers=registry,
        markets=hub,
    )
    other = AccountRuntime(
        session_factory,
        settings,
        _config(demo=True, exchange_id=9, account_id=4),
        providers=registry,
        markets=hub,
    )
    try:
        assert demo.market is live.market
        assert other.market is not demo.market
        assert isinstance(demo.session, SimulatedTradingSession)
        assert isinstance(live.session, HtxLiveTradingSession)
        assert hub.size == 2

        # 账户关闭只释放自己的引用，行情在最后一个账户退出后才关闭。
        await demo.close()
        assert hub.size == 2
        await live.close()
        assert hub.size == 1
    finally:
        await live.close()
        await other.close()
        await hub.aclose()


async def test_account_runtime_has_no_exchange_specific_branches(
    session_factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    """账户运行时只依赖标准接口：模拟账户没有交易所客户端。"""
    settings = Settings(data_dir=tmp_path)
    runtime = AccountRuntime(session_factory, settings, _config(demo=True))
    try:
        assert isinstance(runtime.session, SimulatedTradingSession)
        assert isinstance(runtime.adapter, SimulatedTradingAdapter)
        assert runtime.market.exchange_code == "htx"
        assert not hasattr(runtime, "htx_client")
        # 账户尚未落库时余额回退为 0，说明模拟适配器未访问任何私有接口。
        assert (await runtime.adapter.get_balance()).equity == Decimal("0")
    finally:
        await runtime.close()
