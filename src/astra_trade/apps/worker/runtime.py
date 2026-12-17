"""Trading Worker 运行时装配。

支持多个交易所账户：每个账户拥有独立的 Adapter、Trading Engine、
Risk Manager、止损监控与策略引擎。当前已实现 HTX 永续合约 Adapter，
其他交易所或账户类型会保存在 SQLite，等待后续 Adapter 实现。
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.apps.worker.accounts import (
    AccountRuntime,
    UnsupportedExchangeError,
    placeholder_account_config,
)
from astra_trade.apps.worker.backend import WorkerToolBackend
from astra_trade.apps.worker.derivatives import DerivativeCollector
from astra_trade.apps.worker.tools import build_worker_tool_registry
from astra_trade.libs.common.config import Settings, get_settings
from astra_trade.libs.common.tools import ToolRegistry
from astra_trade.libs.exchange.hub import ExchangeMarketHub
from astra_trade.libs.exchange.providers import (
    ExchangeProviderRegistry,
    default_provider_registry,
)
from astra_trade.libs.market.freshness import MarketFreshnessGuard
from astra_trade.libs.market.store import KlineStore
from astra_trade.libs.market.stream import MarketStreamHub
from astra_trade.libs.storage.repositories.agent import AgentRepository
from astra_trade.libs.storage.repositories.ai import AgentConfigRepository, AIProviderRepository
from astra_trade.libs.storage.repositories.derivative import DerivativeRepository
from astra_trade.libs.storage.repositories.exchange import ExchangeRepository
from astra_trade.libs.storage.repositories.market import MarketKlineRepository

logger = structlog.get_logger(__name__)


class TradingWorkerRuntime:
    """交易、风控与策略的运行时容器。"""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        settings: Settings | None = None,
    ) -> None:
        """构建默认账户运行时。"""
        self.settings = settings or get_settings()
        self._session_factory = session_factory
        self.exchange_repository = ExchangeRepository(session_factory)
        self.ai_repository = AIProviderRepository(session_factory)
        self.agent_config_repository = AgentConfigRepository(session_factory)
        self.agent_repository = AgentRepository(session_factory)
        self.accounts: dict[str, AccountRuntime] = {}
        # 交易所实现注册表：行情按交易所共享，交易按「交易所 + 实盘/模拟」选择。
        self._providers: ExchangeProviderRegistry = default_provider_registry()
        self._markets = ExchangeMarketHub(self._providers)
        # 工具注册表按账户懒构建：指定账户时不能复用主账户后端。
        self._account_tools: dict[str, ToolRegistry] = {}
        self.freshness = MarketFreshnessGuard()
        self.market_hub = MarketStreamHub(
            flush_interval=self.settings.market_stream_flush_ms / 1000.0,
        )
        self.market_hub.freshness = self.freshness
        self.market_hub.kline_sink = self._persist_klines
        self.market_hub.ticker_fallback = self._rest_ticker
        self._background_tickers: set[str] = set()
        self._market_interest_lock = asyncio.Lock()
        self.kline_repository = MarketKlineRepository(session_factory)
        self.kline_store = KlineStore(self.kline_repository, self._backfill_klines)
        self.derivative_repository = DerivativeRepository(session_factory)
        self.derivative_collector = DerivativeCollector(
            self.derivative_repository,
            lambda: self.market,
        )
        self.primary = AccountRuntime(
            session_factory,
            self.settings,
            placeholder_account_config(self.settings),
            providers=self._providers,
            markets=self._markets,
        )
        self._install_primary(self.primary)
        self.tools: ToolRegistry = self._build_tools()
        self._cycle_task: asyncio.Task[None] | None = None
        self._derivative_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._ready = False

    @property
    def ready(self) -> bool:
        """启动对账是否完成。"""
        return self._ready

    def account(self, key: str | None = None) -> AccountRuntime:
        """按 ``exchange_no:account_code`` 或 account_code 读取运行时。"""
        if key is None:
            return self.primary
        if key in self.accounts:
            return self.accounts[key]
        for runtime in self.accounts.values():
            if runtime.config.account_code == key:
                return runtime
        raise KeyError(f"账户不存在: {key}")

    def tools_for(self, key: str | None = None) -> ToolRegistry:
        """按账户选择工具注册表；主账户复用全局实例，其余按需构建并缓存。

        Args:
            key: ``exchange_no:account_code``、account_code 或 ``None``（主账户）。

        Raises:
            KeyError: 账户未加载。
        """
        if key is None:
            return self.tools
        runtime = self.account(key)
        if runtime is self.primary:
            return self.tools
        tools = self._account_tools.get(runtime.key)
        if tools is None:
            tools = self._build_tools(runtime)
            self._account_tools[runtime.key] = tools
        return tools

    async def start(self) -> None:
        """加载数据库账户，立即启动 API 并在后台执行对账。"""
        await self._load_kline_session_mode()
        await self._load_accounts()
        self._stop_event.clear()
        if self.settings.market_stream_enabled:
            self.market_hub.start()
        self._cycle_task = asyncio.create_task(self._bootstrap_and_run())
        self._derivative_task = asyncio.create_task(
            self.derivative_collector.run_loop(
                self._stop_event,
                symbols_provider=lambda: list(self.primary.config.exchange.symbols),
                exchange_id_provider=lambda: self.primary.config.exchange_id,
            )
        )

    async def stop(self) -> None:
        """停止周期任务。"""
        self._stop_event.set()
        for task_attr in ("_cycle_task", "_derivative_task"):
            task = getattr(self, task_attr, None)
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
                setattr(self, task_attr, None)
        self._ready = False
        await self.market_hub.stop()
        for runtime in self.accounts.values():
            await runtime.close()
        if self.primary.key not in self.accounts:
            await self.primary.close()
        # 行情是交易所公共资源：账户退出时按引用计数释放，这里叠底关闭。
        await self._markets.aclose()

    async def reload(self) -> None:
        """重新加载交易所账户配置。"""
        await self.stop()
        self.accounts = {}
        self._providers = default_provider_registry()
        self._markets = ExchangeMarketHub(self._providers)
        self._account_tools = {}
        self.primary = AccountRuntime(
            self._session_factory,
            self.settings,
            placeholder_account_config(self.settings),
            providers=self._providers,
            markets=self._markets,
        )
        self._install_primary(self.primary)
        self.tools = self._build_tools()
        await self.start()

    async def _load_accounts(self) -> None:
        """从 SQLite 加载交易所账户；没有配置时保持未配置占位。"""
        try:
            configs = await self.exchange_repository.list_accounts(include_secret=True)
        except Exception as exc:
            logger.warning("worker.load_exchange_accounts_failed", error=str(exc))
            return
        if not configs:
            logger.info(
                "worker.no_exchange_accounts",
                message="未配置交易所账户，等待用户在 UI 中配置",
            )
            return

        loaded: dict[str, AccountRuntime] = {}
        for config in configs:
            if not config.enabled or not config.exchange.enabled:
                continue
            # 是否需要凭证由实现提供者决定：实盘必需，模拟实现无需凭证。
            if not config.has_credentials and self._providers.requires_credentials(config):
                logger.info(
                    "worker.exchange_waiting_credentials",
                    exchange=config.exchange.exchange_no,
                    account=config.account_code,
                )
                continue
            try:
                runtime = AccountRuntime(
                    self._session_factory,
                    self.settings,
                    config,
                    providers=self._providers,
                    markets=self._markets,
                )
            except UnsupportedExchangeError as exc:
                logger.warning(
                    "worker.exchange_unsupported",
                    exchange=config.exchange.exchange_no,
                    account=config.account_code,
                    error=str(exc),
                )
                continue
            except Exception as exc:
                # 配置非法（例如保证金模式脏值）不应让整个 Worker 崩溃。
                logger.warning(
                    "worker.account_runtime_failed",
                    exchange=config.exchange.exchange_no,
                    account=config.account_code,
                    error=str(exc),
                )
                continue
            loaded[runtime.key] = runtime
        if not loaded:
            logger.info(
                "worker.waiting_for_exchange_configuration",
                message="未配置可用的交易所凭证，等待用户在 UI 中配置",
            )
            return

        self.accounts = loaded
        # 主账户优先选择“默认交易所 + 默认账户”。
        primary = max(
            loaded.values(),
            key=lambda item: (
                1 if item.config.exchange.is_default else 0,
                1 if item.config.is_default else 0,
            ),
        )
        old_primary = self.primary
        self.primary = primary
        if old_primary is not primary:
            await old_primary.close()
        self._install_primary(primary)
        self.tools = self._build_tools()
        self._account_tools.clear()
        logger.info("worker.accounts_loaded", accounts=list(loaded))

    def _install_primary(self, runtime: AccountRuntime) -> None:
        """把主账户服务暴露为兼容属性，供现有 API/工具使用。"""
        self.market = runtime.market
        self.adapter = runtime.adapter
        self.trading_repository = runtime.trading_repository
        self.risk_repository = runtime.risk_repository
        self.strategy_repository = runtime.strategy_repository
        self.risk = runtime.risk
        # 行情新鲜度守卫接入风控：行情断流时阻断新开仓。
        # 行情是交易所公共的真实行情，实盘与模拟账户使用同一份数据，因此都接入。
        runtime.risk.freshness = self.freshness
        self.trading = runtime.trading
        self.stop_monitor = runtime.stop_monitor
        self.direct = runtime.direct
        self.grid = runtime.grid
        self.strategies = runtime.strategies

    async def _rest_ticker(self, symbol: str) -> Any:
        """公共 REST ticker 兜底，不依赖行情页面订阅。"""
        return await self.primary.market.ticker_snapshot(symbol)

    async def ensure_background_market(self, symbols: list[str] | None = None) -> None:
        """维护 Agent 监控品种与运行策略品种的持久行情订阅。"""
        wanted = {str(item).strip().upper() for item in symbols or [] if str(item).strip()}
        try:
            config = await self.agent_config_repository.get()
            wanted.update(str(item).strip().upper() for item in config.symbols)
        except Exception as exc:
            logger.debug("worker.agent_symbols_unavailable", error=str(exc))
        for runtime in list(self.accounts.values()):
            for strategy in await runtime.strategy_repository.list_running():
                wanted.add(strategy.symbol.upper())
        if not wanted:
            return
        async with self._market_interest_lock:
            added = sorted(wanted - self._background_tickers)
            if added:
                await self.market_hub.add_tickers(added)
                self._background_tickers.update(added)
                await self.market_hub.refresh_tickers(added)

    async def _persist_klines(self, bars: list[dict[str, Any]]) -> None:
        """把推送的 K 线落库（hub 聚合窗口回调）。"""
        await self.kline_store.persist_bars(bars)

    async def _backfill_klines(
        self, symbol: str, timeframe: str, start_ms: int, end_ms: int
    ) -> list[dict[str, Any]]:
        """本地 K 线缺口回源：行情是交易所公共资源，与账户模式无关。"""
        items = await self.primary.market.backfill_klines(symbol, timeframe, start_ms, end_ms)
        logger.info(
            "kline_backfill",
            symbol=symbol,
            timeframe=timeframe,
            fetched=len(items),
        )
        return items

    async def _load_kline_session_mode(self) -> None:
        """启动时从 sys_config 恢复全局 K 线与涨跌幅基准模式。"""
        try:
            from astra_trade.libs.storage.repositories.system import SystemConfigRepository

            saved = await SystemConfigRepository(self._session_factory).get(
                "market.kline_session_mode"
            )
            if saved:
                from astra_trade.libs.market.kline_session import normalize_kline_session_mode

                self.kline_session_mode = normalize_kline_session_mode(saved).value
        except Exception as exc:
            logger.warning("worker.kline_session_mode_load_failed", error=str(exc))

    def _build_tools(self, account: AccountRuntime | None = None) -> ToolRegistry:
        """构造 Agent 工具注册表；默认使用主账户。"""
        target = account or self.primary
        return build_worker_tool_registry(
            WorkerToolBackend(
                market=target.market,
                trading=target.trading,
                strategies=target.strategies,
                strategy_repository=target.strategy_repository,
                trading_repository=target.trading_repository,
                risk=target.risk,
                leverage=target.leverage_repository,
                derivative_repository=self.derivative_repository,
                # 新建策略必须落到当前账户，否则按账户过滤的列表永远查不到。
                exchange_id=target.config.exchange_id,
                account_id=target.config.account_id,
                kline_session_provider=lambda: getattr(self, "kline_session_mode", "utc_8"),
            )
        )

    async def _bootstrap_and_run(self) -> None:
        """先完成所有账户对账，再进入周期检查。"""
        if not self.accounts:
            await self.ensure_background_market()
            self._ready = True
            logger.info("worker.waiting_for_exchange_configuration")
            return
        for runtime in list(self.accounts.values()):
            await runtime.reconcile()
        await self.ensure_background_market()
        self._ready = True
        await self._run_loop()

    async def _run_loop(self) -> None:
        """周期检查所有账户的止损与策略。"""
        while not self._stop_event.is_set():
            try:
                await self.ensure_background_market()
            except Exception:
                logger.exception("worker.background_market_failed")
            for runtime in list(self.accounts.values()):
                await runtime.cycle()
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
            except TimeoutError:
                continue


def build_default_runtime(settings: Settings | None = None) -> TradingWorkerRuntime:
    """用全局数据库配置构建运行时。"""
    from astra_trade.libs.storage.db import get_sessionmaker

    return TradingWorkerRuntime(get_sessionmaker(), settings=settings)


def runtime_summary(runtime: TradingWorkerRuntime) -> dict[str, Any]:
    """返回 Worker 运行状态摘要。"""
    accounts = [item.summary() for item in runtime.accounts.values()]
    return {
        "ready": runtime.ready,
        "trading_paused": runtime.primary.trading.paused,
        "pause_reason": runtime.primary.trading.pause_reason,
        "active_protections": len(runtime.primary.stop_monitor.protections),
        "trading_enabled": runtime.primary.config.trading_enabled,
        "has_credentials": runtime.primary.config.has_credentials,
        "primary_exchange_id": runtime.primary.config.exchange_id,
        "primary_account_id": runtime.primary.config.account_id,
        "primary_account": runtime.primary.config.account_code,
        "accounts": accounts,
    }


__all__ = ["TradingWorkerRuntime", "build_default_runtime", "runtime_summary"]
