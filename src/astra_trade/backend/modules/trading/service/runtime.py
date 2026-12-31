"""Trading Worker 运行时装配。

支持多个交易所账户：每个账户拥有独立的 Adapter、Trading Engine、
Risk Manager、止损监控与策略引擎。当前已实现 HTX 永续合约 Adapter，
其他交易所或账户类型会保存在 SQLite，等待后续 Adapter 实现。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from contextlib import suppress
from typing import Any

import structlog

from astra_trade.backend.infra.db import SessionFactory
from astra_trade.backend.infra.ports import (
    AgentDecisionLookup,
    SignalStatusUpdater,
)
from astra_trade.backend.modules.exchange.adapters import (
    ExchangeMarketHub,
    ExchangeProviderRegistry,
    default_provider_registry,
)
from astra_trade.backend.modules.exchange.service import list_account_configs
from astra_trade.backend.modules.llm.service import AgentConfigService
from astra_trade.backend.modules.market.service import (
    build_derivative_collector,
    build_kline_store,
    build_market_stream_hub,
    create_freshness_guard,
    derivative_service_for,
)
from astra_trade.backend.modules.system.service import system_config_repository
from astra_trade.backend.modules.trading.service.account_runtime import (
    AccountRuntime,
    UnsupportedExchangeError,
    placeholder_account_config,
)
from astra_trade.backend.modules.trading.service.trading_account_service import (
    TradingAccountService,
)
from astra_trade.common.config import Settings, get_settings

logger = structlog.get_logger(__name__)


class TradingWorkerRuntime:
    """交易、风控与策略的运行时容器。"""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        settings: Settings | None = None,
        decision_lookup: AgentDecisionLookup | None = None,
        signal_status: SignalStatusUpdater | None = None,
        managed_loops: bool = False,
    ) -> None:
        """构建默认账户运行时。

        Args:
            session_factory: 主库会话工厂。
            settings: 全局配置。
            decision_lookup: AI 决策只读端口；由 Agent 模块实现并注入。
            signal_status: 信号状态回写端口；由 Agent 模块实现并注入。
            managed_loops: 是否由外部 JobManager 托管周期循环（生产单后台使用）。
        """
        self.settings = settings or get_settings()
        self._session_factory = session_factory
        self.agent_config_repository = AgentConfigService(session_factory)
        self.decision_lookup = decision_lookup
        self.signal_status = signal_status
        self.accounts: dict[str, AccountRuntime] = {}
        # 交易所实现注册表：行情按交易所共享，交易按「交易所 + 实盘/模拟」选择。
        self._providers: ExchangeProviderRegistry = default_provider_registry()
        self._markets = ExchangeMarketHub(self._providers)
        self.freshness = create_freshness_guard()
        self.market_hub = build_market_stream_hub(
            flush_interval=self.settings.market_stream_flush_ms / 1000.0,
        )
        self.market_hub.freshness = self.freshness
        self.market_hub.kline_sink = self._persist_klines
        self.market_hub.ticker_fallback = self._rest_ticker
        self._background_tickers: set[str] = set()
        self._background_klines: set[tuple[str, str]] = set()
        self._market_interest_lock = asyncio.Lock()
        self._wake_event = asyncio.Event()
        self._last_wake_monotonic: float = 0.0
        self._wake_debounce_seconds: float = 0.15
        self.kline_store = build_kline_store(session_factory, self._backfill_klines)
        self.derivative_repository = derivative_service_for(session_factory)
        self.derivative_collector = build_derivative_collector(
            session_factory,
            lambda: self.market,
        )
        self.primary = AccountRuntime(
            session_factory,
            self.settings,
            placeholder_account_config(self.settings),
            providers=self._providers,
            markets=self._markets,
            decision_lookup=self.decision_lookup,
            signal_status=self.signal_status,
        )
        self._install_primary(self.primary)
        self._cycle_task: asyncio.Task[None] | None = None
        self._derivative_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._ready = False
        self._managed_loops = managed_loops
        self._active = False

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

    async def start(self) -> None:
        """加载数据库账户，立即启动 API 并在后台执行对账。"""
        await self._load_kline_session_mode()
        await self._load_accounts()
        self._stop_event.clear()
        self._active = True
        self._ready = False
        if self.settings.market_stream_enabled:
            add_listener = getattr(self.market_hub, "add_ticker_listener", None)
            if callable(add_listener):
                add_listener(self._on_ticker_update)
            self.market_hub.start()
        if self._managed_loops:
            # 周期循环由 bootstrap 的受管 Job 驱动，此处不创建裸任务。
            return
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
        self._active = False
        self._stop_event.set()
        for task_attr in ("_cycle_task", "_derivative_task"):
            task = getattr(self, task_attr, None)
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
                setattr(self, task_attr, None)
        self._ready = False
        remove_listener = getattr(self.market_hub, "remove_ticker_listener", None)
        if callable(remove_listener):
            remove_listener(self._on_ticker_update)
        self._background_tickers.clear()
        self._background_klines.clear()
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
        self.primary = AccountRuntime(
            self._session_factory,
            self.settings,
            placeholder_account_config(self.settings),
            providers=self._providers,
            markets=self._markets,
            decision_lookup=self.decision_lookup,
            signal_status=self.signal_status,
        )
        self._install_primary(self.primary)
        await self.start()

    async def _load_accounts(self) -> None:
        """从 SQLite 加载交易所账户；没有配置时保持未配置占位。"""
        try:
            configs = await list_account_configs(
                session_factory=self._session_factory,
                include_secret=True,
            )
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
                    decision_lookup=self.decision_lookup,
                    signal_status=self.signal_status,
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
            if hasattr(runtime.stop_monitor, "set_ws_price_provider"):
                runtime.stop_monitor.set_ws_price_provider(self._ws_price_for)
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
        if hasattr(self.stop_monitor, "set_ws_price_provider"):
            self.stop_monitor.set_ws_price_provider(self._ws_price_for)
        self.direct = runtime.direct
        self.grid = runtime.grid
        self.strategies = runtime.strategies

    def _ws_price_for(self, symbol: str) -> tuple[Any, int] | None:
        """从 ``MarketStreamHub`` 内存状态读取最新价与时间戳（供止损监控零 REST 读价）。"""
        from decimal import Decimal

        ticker = self.market_hub.tickers.get(symbol.strip().upper())
        if not isinstance(ticker, dict):
            return None
        raw_price = ticker.get("last_price")
        raw_ts = ticker.get("timestamp_ms")
        if raw_price is None or raw_ts is None:
            return None
        try:
            price = Decimal(str(raw_price))
            ts_ms = int(raw_ts)
        except Exception:
            return None
        if price <= 0 or ts_ms <= 0:
            return None
        return (price, ts_ms)

    async def _rest_ticker(self, symbol: str) -> Any:
        """公共 REST ticker 兜底，不依赖行情页面订阅。"""
        return await self.primary.market.ticker_snapshot(symbol)

    def _on_ticker_update(self, symbol: str, _ticker: dict[str, Any]) -> None:
        """WS ticker 更新时按 150ms 合并防抖唤醒止损监控循环。"""
        sym = symbol.strip().upper()
        if not sym:
            return
        has_protection = any(
            prot.symbol.upper() == sym
            for runtime in list(self.accounts.values())
            for prot in runtime.stop_monitor.protections
        )
        if not has_protection:
            return
        now = time.monotonic()
        if now - self._last_wake_monotonic < self._wake_debounce_seconds:
            return
        self._last_wake_monotonic = now
        self._wake_event.set()

    async def ensure_background_klines(self, pairs: Sequence[tuple[str, str]]) -> None:
        """维护后台 K 线 WS 订阅，确保无 UI 打开时 ``BarCloseScheduler`` 也能收到闭合事件。"""
        wanted: set[tuple[str, str]] = set()
        for symbol, timeframe in pairs:
            sym = str(symbol or "").strip().upper()
            tf = str(timeframe or "").strip().lower()
            if sym and tf:
                wanted.add((sym, tf))
        if not wanted:
            return
        add_kline = getattr(self.market_hub, "add_kline", None)
        if not callable(add_kline):
            return
        async with self._market_interest_lock:
            for sym, tf in sorted(wanted - self._background_klines):
                try:
                    await add_kline(sym, tf)
                    self._background_klines.add((sym, tf))
                except Exception as exc:
                    logger.debug(
                        "worker.background_kline_subscribe_failed",
                        symbol=sym,
                        timeframe=tf,
                        error=str(exc),
                    )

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

    async def publish_agent_event(self, data: dict[str, Any]) -> None:
        """把 Agent 运行事件写入行情总线（供桌面端实时动态流消费）。"""
        symbols = data.get("symbols")
        if not isinstance(symbols, list):
            result = data.get("result")
            symbols = [result.get("symbol")] if isinstance(result, dict) else []
        await self.ensure_background_market([str(item) for item in symbols if str(item)])
        hub = getattr(self, "market_hub", None)
        if hub is not None:
            hub.publish_agent_event(data)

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
            saved = await system_config_repository(self._session_factory).get(
                "market.kline_session_mode"
            )
            if saved:
                from astra_trade.common.domain.kline_session import normalize_kline_session_mode

                self.kline_session_mode = normalize_kline_session_mode(saved).value
        except Exception as exc:
            logger.warning("worker.kline_session_mode_load_failed", error=str(exc))

    def account_service_for(self, key: str | None = None) -> TradingAccountService:
        """构造指向指定账户的交易服务（默认主账户）。"""
        target = self.account(key) if key is not None else self.primary
        return TradingAccountService(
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
            account_code=target.config.account_code,
            kline_session_provider=lambda: getattr(self, "kline_session_mode", "utc_8"),
        )

    async def _bootstrap_and_run(self) -> None:
        """先完成所有账户对账，再进入周期检查。"""
        await self._bootstrap_accounts()
        if not self._stop_event.is_set() and self.accounts:
            await self._run_loop()

    async def _bootstrap_accounts(self) -> None:
        """对账全部账户并刷新后台行情兴趣，完成后标记运行时就绪。"""
        if not self.accounts:
            await self.ensure_background_market()
            self._ready = True
            logger.info("worker.waiting_for_exchange_configuration")
            return
        for runtime in list(self.accounts.values()):
            await runtime.reconcile()
        await self.ensure_background_market()
        self._ready = True

    async def run_cycle_loop(self, stop_event: asyncio.Event) -> None:
        """受管 ``trading.cycle`` job：账户对账、行情兴趣维护与周期止损/策略检查。"""
        while not stop_event.is_set():
            if not self._active:
                await self._wait_or_stop(stop_event, 0.5, wake_on_reload=False)
                continue
            if not self._ready:
                try:
                    await self._bootstrap_accounts()
                except Exception as exc:
                    logger.exception("worker.bootstrap_failed", error=str(exc))
                    await self._wait_or_stop(stop_event, 2.0)
                    continue
            try:
                await self.ensure_background_market()
            except Exception:
                logger.exception("worker.background_market_failed")
            for runtime in list(self.accounts.values()):
                try:
                    await runtime.cycle()
                except Exception:
                    logger.exception("worker.account_cycle_failed", account=runtime.key)
            await self._wait_or_stop(stop_event, 2.0)

    async def run_derivative_collector_loop(self, stop_event: asyncio.Event) -> None:
        """受管 ``market.derivative_collector`` job：周期采集衍生品情绪指标。"""
        interval = self.derivative_collector.interval_seconds
        while not stop_event.is_set():
            if self._active:
                try:
                    symbols = list(self.primary.config.exchange.symbols)
                    if symbols:
                        await self.derivative_collector.collect_once(
                            symbols,
                            exchange_id=self.primary.config.exchange_id,
                        )
                except Exception as exc:
                    logger.warning("worker.derivative_loop_error", error=str(exc))
            await self._wait_or_stop(stop_event, interval)

    async def _wait_or_stop(
        self,
        stop_event: asyncio.Event,
        seconds: float,
        *,
        wake_on_reload: bool = True,
    ) -> None:
        """等待指定秒数，期间响应受管 job 停止或运行时重载唤醒。"""
        if not wake_on_reload:
            with suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=max(0.0, seconds))
            return
        self._wake_event.clear()
        waiters = [
            asyncio.create_task(stop_event.wait()),
            asyncio.create_task(self._stop_event.wait()),
            asyncio.create_task(self._wake_event.wait()),
        ]
        try:
            await asyncio.wait(
                waiters,
                timeout=max(0.0, seconds),
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for task in waiters:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*waiters, return_exceptions=True)

    async def _run_loop(self) -> None:
        """周期检查所有账户的止损与策略（WS 行情到达时即时唤醒，2s 兜底）。"""
        while not self._stop_event.is_set():
            try:
                await self.ensure_background_market()
            except Exception:
                logger.exception("worker.background_market_failed")
            for runtime in list(self.accounts.values()):
                await runtime.cycle()
            self._wake_event.clear()
            waiters = [
                asyncio.create_task(self._stop_event.wait()),
                asyncio.create_task(self._wake_event.wait()),
            ]
            try:
                await asyncio.wait(
                    waiters,
                    timeout=2.0,
                    return_when=asyncio.FIRST_COMPLETED,
                )
            finally:
                for task in waiters:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*waiters, return_exceptions=True)


def build_default_runtime(
    settings: Settings | None = None,
    *,
    managed_loops: bool = False,
    decision_lookup: AgentDecisionLookup | None = None,
    signal_status: SignalStatusUpdater | None = None,
) -> TradingWorkerRuntime:
    """用全局数据库配置构建运行时；注入决策只读与信号回写端口。"""
    from astra_trade.backend.infra.db import get_sessionmaker

    return TradingWorkerRuntime(
        get_sessionmaker(),
        settings=settings,
        decision_lookup=decision_lookup,
        signal_status=signal_status,
        managed_loops=managed_loops,
    )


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
