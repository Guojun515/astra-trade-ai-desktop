"""按交易所账户拆分的交易运行时。

行情是交易所的公共部分：同一交易所对接下的所有账户（实盘与模拟）
共享一份行情（:class:`astra_trade.backend.modules.exchange.adapters.hub.ExchangeMarketHub`）；
交易实现按实盘/模拟由 :class:`astra_trade.backend.modules.exchange.adapters.base.TradingProvider`
选择，运行时只依赖 ``MarketDataPort`` 与 ``TradingSession`` 两个标准接口。
"""

from __future__ import annotations

from typing import Any

import structlog

from astra_trade.backend.infra.ports import (
    AgentDecisionLookup,
    SignalStatusUpdater,
)
from astra_trade.backend.modules.exchange.adapters import (
    ExchangeMarket,
    ExchangeMarketHub,
    ExchangeProviderRegistry,
    ProviderContext,
    TradingSession,
    UnsupportedExchangeError,
    default_provider_registry,
)
from astra_trade.backend.modules.exchange.service import (
    demo_balance_provider,
    leverage_service_for,
)
from astra_trade.backend.modules.trading.adapters import TradingAdapter
from astra_trade.backend.modules.trading.common import ExcursionTracker
from astra_trade.backend.modules.trading.engine import StrategyEngine, TradingEngine
from astra_trade.backend.modules.trading.engine.direct import DirectStrategyEngine
from astra_trade.backend.modules.trading.engine.grid import EngineGridPort, GridStrategyEngine
from astra_trade.backend.modules.trading.job import StopLossMonitor
from astra_trade.backend.modules.trading.repository import (
    RiskRepository,
    StrategyRepository,
    TradingRepository,
)
from astra_trade.backend.modules.trading.service.account_service import AccountManager
from astra_trade.backend.modules.trading.service.order_service import OrderManager
from astra_trade.backend.modules.trading.service.position_service import PositionManager
from astra_trade.backend.modules.trading.service.risk_service import RiskManager
from astra_trade.common.config import Settings
from astra_trade.common.domain.account import ExchangeAccountConfig, ExchangeConfig
from astra_trade.common.domain.strategy import StrategyEventType, StrategyMode, StrategyStatus
from astra_trade.common.domain.trading import OrderStatus
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

# 周期刷新交易所快照，避免余额与浮动盈亏只能在成交后更新。
SNAPSHOT_REFRESH_INTERVAL_MS = 5_000
# 私有 WebSocket 在线时的低频 REST 兜底刷新间隔（60s）。
FALLBACK_SNAPSHOT_REFRESH_INTERVAL_MS = 60_000
# 账户快照落库间隔；UI 读取内存最新值，落库仅用于历史盈亏曲线。
ACCOUNT_SNAPSHOT_PERSIST_MS = 60_000
# 成交明细补录：HTX 订单详情只保留最近 3 天，超过后无法回补。
FILL_SYNC_WINDOW_MS = 3 * 86_400_000
FILL_SYNC_INTERVAL_MS = 10_000
FALLBACK_ORDER_POLL_INTERVAL_MS = 60_000
FILL_SYNC_LIMIT = 20
FILL_SYNC_MAX_ATTEMPTS = 3


def placeholder_account_config(settings: Settings) -> ExchangeAccountConfig:
    """构造未配置账户占位；凭证不会从环境变量读取。"""
    exchange = ExchangeConfig(
        exchange_code="htx",
        exchange_no="htx-0",
        exchange_name="未配置交易所",
        rest_host=settings.htx_rest_host,
        ws_public_url=settings.htx_ws_public_url,
        ws_private_url=settings.htx_ws_private_url,
        request_timeout_seconds=settings.htx_request_timeout_seconds,
        rate_limit_enabled=settings.htx_rate_limit_enabled,
        read_rate_limit=settings.htx_read_rate_limit,
        trade_rate_limit=settings.htx_trade_rate_limit,
        public_rate_limit=settings.htx_public_rate_limit,
        rate_limit_period_seconds=settings.htx_rate_limit_period_seconds,
        max_retries=settings.htx_max_retries,
        retry_backoff_seconds=settings.htx_retry_backoff_seconds,
        enabled=False,
        is_default=False,
        demo=settings.htx_demo,
        extra={"source": "placeholder"},
    )
    return ExchangeAccountConfig(
        exchange=exchange,
        account_code="htx-0-futures",
        account_name="未配置交易所账户",
        account_type="futures",
        margin_mode=settings.htx_margin_mode,
        position_mode=settings.htx_position_mode,
        enabled=False,
        trading_enabled=False,
        is_default=False,
        extra={"source": "placeholder"},
    )


class AccountRuntime:
    """一个交易所账户的交易、风控与策略运行时。"""

    def __init__(
        self,
        session_factory: Any,
        settings: Settings,
        config: ExchangeAccountConfig,
        *,
        providers: ExchangeProviderRegistry | None = None,
        markets: ExchangeMarketHub | None = None,
        decision_lookup: AgentDecisionLookup | None = None,
        signal_status: SignalStatusUpdater | None = None,
    ) -> None:
        """按账户配置装配交易所公共行情与交易实现。"""
        self.config = config
        self.settings = settings
        registry = providers or default_provider_registry()
        # 未注入共享行情中心时自建一份，关闭账户时一并释放（测试/单账户场景）。
        owned_markets: ExchangeMarketHub | None = None
        shared_markets: ExchangeMarketHub | None = None
        if markets is None:
            markets = ExchangeMarketHub(registry)
            owned_markets = markets
        else:
            shared_markets = markets
        self._owned_markets = owned_markets
        self._shared_markets = shared_markets
        self._closed = False
        self._last_snapshot_refresh_ms = 0
        self._last_account_persist_ms = 0
        self._last_fill_sync_ms = 0
        self._last_order_poll_ms = 0
        self._fill_sync_attempts: dict[str, int] = {}
        context = ProviderContext(
            settings=settings,
            config=config,
            # 模拟适配器属于 adapters/ 层，不得直接访问数据库；虚拟资金由 exchange 服务层读取。
            demo_balance_provider=demo_balance_provider(session_factory, config.account_id),
        )
        # 行情按交易所共享；交易按实盘/模拟选择实现，两者解耦。
        self.market: ExchangeMarket = markets.acquire(context)
        self.session: TradingSession = registry.build_trading(context, market=self.market)
        self.adapter: TradingAdapter = self.session.adapter
        self.trading_repository = TradingRepository(
            session_factory,
            exchange_id=config.exchange_id,
            account_id=config.account_id,
        )
        self.risk_repository = RiskRepository(
            session_factory,
            exchange_id=config.exchange_id,
            account_id=config.account_id,
        )
        self.strategy_repository = StrategyRepository(session_factory, account_id=config.account_id)
        # 杠杆是账户 × 合约级配置，策略启动、下单与风控都从这里取值。
        self.leverage_repository = leverage_service_for(
            session_factory,
            account_id=config.account_id,
            exchange_id=config.exchange_id,
        )
        self.risk = RiskManager(
            self.risk_repository,
            strategy_repository=self.strategy_repository,
        )
        self.trading = TradingEngine(
            self.trading_repository,
            OrderManager(self.trading_repository, self.adapter),
            PositionManager(self.trading_repository, self.adapter),
            AccountManager(self.trading_repository, self.adapter),
            risk_gate=self.risk,
        )
        self.decision_lookup = decision_lookup
        self.signal_status = signal_status
        # 止损监控与策略引擎共享同一份持仓期间 MFE/MAE 极值记录。
        self.excursion_tracker = ExcursionTracker()
        self.stop_monitor = StopLossMonitor(
            self.trading,
            self.risk,
            self.market,
            strategy_repository=self.strategy_repository,
            fill_lookup=self.trading_repository.list_fills,
            strategy_fill_lookup=self.trading_repository.list_fills_by_strategies,
            signal_status=self.signal_status,
            excursion_tracker=self.excursion_tracker,
            adapter=self.adapter,
        )
        self.direct = DirectStrategyEngine(
            self.strategy_repository,
            self.trading,
            self.risk,
            self.market,
            self.decision_lookup,
            self.leverage_repository,
            signal_status=self.signal_status,
            fill_lookup=self.trading_repository.list_fills,
            strategy_fill_lookup=self.trading_repository.list_fills_by_strategies,
            excursion_tracker=self.excursion_tracker,
            stop_monitor=self.stop_monitor,
        )
        self.grid = GridStrategyEngine(
            self.strategy_repository,
            EngineGridPort(self.trading, self.leverage_repository),
            self.risk,
            self.market,
            self.trading_repository,
            self.leverage_repository,
            signal_status=self.signal_status,
            excursion_tracker=self.excursion_tracker,
        )
        self.strategies = StrategyEngine(
            self.strategy_repository, self.direct, self.grid, self.risk, self.market
        )
        self.trading.on_order_updated = self._notify_grid_fill

    @property
    def key(self) -> str:
        """账户唯一键。"""
        return self.config.key

    async def reconcile(self) -> None:
        """启动对账、持仓模式同步与止损恢复。"""
        # 持仓模式由交易实现负责：实盘访问交易所，模拟实现为空操作。
        await self.session.sync_position_mode()
        start_ws = getattr(self.session, "start_private_stream", None)
        if start_ws is not None and not self.config.demo and self.config.has_credentials:
            try:
                await start_ws()
            except Exception as exc:
                logger.warning("account.private_ws_start_failed", account=self.key, error=str(exc))
        try:
            await self.trading.reconcile()
        except Exception as exc:
            logger.warning("account.reconcile_failed", account=self.key, error=str(exc))
        # 对账已经刷新过快照，从当前时间重新计时，避免启动后立即重复请求。
        self._last_snapshot_refresh_ms = utc_now_ms()
        self._last_account_persist_ms = self._last_snapshot_refresh_ms
        try:
            restored = await self.stop_monitor.restore()
            logger.info("account.stop_monitor_restored", account=self.key, count=restored)
        except Exception as exc:
            logger.warning("account.stop_monitor_restore_failed", account=self.key, error=str(exc))
        # 策略预算统一取风控单策略最大名义仓位；按交易对（含币种覆盖）同步。
        try:
            strategies = await self.strategy_repository.list_strategies()
            budgets = {}
            for item in strategies:
                config = await self.risk.config_for(item.symbol)
                budgets[item.symbol] = config.max_position_amount
            synced = await self.strategy_repository.sync_budget(budgets) if budgets else 0
            if synced:
                logger.info("account.strategy_budget_synced", account=self.key, count=synced)
        except Exception as exc:
            logger.warning("account.strategy_budget_sync_failed", account=self.key, error=str(exc))
        for strategy in await self.strategy_repository.list_running():
            if strategy.mode is not StrategyMode.GRID:
                continue
            try:
                restored = await self.grid.restore(strategy)
                if not restored:
                    logger.error(
                        "account.grid_restore_failed",
                        account=self.key,
                        strategy_id=strategy.strategy_id,
                    )
            except Exception as exc:
                message = f"网格运行状态恢复失败: {exc}"
                logger.exception(
                    "account.grid_restore_error",
                    account=self.key,
                    strategy_id=strategy.strategy_id,
                    error=str(exc),
                )
                await self.strategy_repository.update_status(
                    strategy.strategy_id, StrategyStatus.ERROR, error=message
                )
                await self.strategy_repository.append_execution(
                    strategy.strategy_id,
                    StrategyEventType.ERROR,
                    status="restore_failed",
                    message=message,
                )

    async def cycle(self) -> None:
        """执行一轮撮合、断线对账、快照刷新、止损与策略检查。"""
        consume_flag = getattr(self.session, "consume_reconcile_flag", None)
        if callable(consume_flag) and consume_flag():
            try:
                await self.trading.reconcile()
                logger.info("account.ws_reconnect_reconciled", account=self.key)
            except Exception as exc:
                logger.warning(
                    "account.ws_reconnect_reconcile_failed", account=self.key, error=str(exc)
                )
        await self._sync_fills()
        await self._refresh_snapshots()
        try:
            await self.stop_monitor.check_once()
        except Exception:
            logger.exception("account.stop_monitor_cycle_failed", account=self.key)
        try:
            await self.strategies.tick()
        except Exception:
            logger.exception("account.strategy_tick_failed", account=self.key)

    async def _refresh_snapshots(self) -> None:
        """周期刷新账户与持仓，保证余额、未实现盈亏跟随行情变化。

        账户快照每 5 秒从交易所刷新一次并更新内存值，落库降频到 1 分钟；
        持仓每次刷新都会覆盖本地快照。两者都不记录例行事件，避免日志噪声。
        """
        if not self.config.enabled:
            return
        if not self.config.demo and not self.config.has_credentials:
            return
        now_ms = utc_now_ms()
        ws_online = bool(getattr(self.session, "private_ws_connected", False))
        refresh_interval = (
            FALLBACK_SNAPSHOT_REFRESH_INTERVAL_MS if ws_online else SNAPSHOT_REFRESH_INTERVAL_MS
        )
        if now_ms - self._last_snapshot_refresh_ms < refresh_interval:
            return
        self._last_snapshot_refresh_ms = now_ms
        persist = now_ms - self._last_account_persist_ms >= ACCOUNT_SNAPSHOT_PERSIST_MS
        try:
            await self.trading.refresh_account(persist=persist, record_event=False)
            if persist:
                self._last_account_persist_ms = now_ms
        except Exception as exc:
            logger.warning("account.refresh_account_failed", account=self.key, error=str(exc))
        try:
            await self.trading.refresh_positions(record_event=False)
        except Exception as exc:
            logger.warning("account.refresh_positions_failed", account=self.key, error=str(exc))

    async def _sync_fills(self) -> None:
        """同步模拟撮合与实盘订单/成交/持仓/账户 WS 推送，并路由网格完整成交。"""
        poll_account = getattr(self.session, "poll_account", None)
        if callable(poll_account):
            ws_account = poll_account()
            if ws_account is not None:
                now_ms = utc_now_ms()
                persist = now_ms - self._last_account_persist_ms >= ACCOUNT_SNAPSHOT_PERSIST_MS
                try:
                    await self.trading.apply_account_snapshot(
                        ws_account, persist=persist, record_event=False
                    )
                    if persist:
                        self._last_account_persist_ms = now_ms
                except Exception as exc:
                    logger.warning(
                        "account.ws_account_apply_failed", account=self.key, error=str(exc)
                    )
        poll_positions = getattr(self.session, "poll_positions", None)
        if callable(poll_positions):
            ws_positions = poll_positions()
            if ws_positions is not None:
                try:
                    await self.trading.apply_positions(ws_positions)
                except Exception as exc:
                    logger.warning(
                        "account.ws_positions_apply_failed", account=self.key, error=str(exc)
                    )
        poll_trade_fills = getattr(self.session, "poll_trade_fills", None)
        if callable(poll_trade_fills):
            for ws_fill in poll_trade_fills():
                local_order = await self.trading_repository.find_by_exchange_order_id(
                    ws_fill.exchange_order_id
                )
                if local_order is None:
                    continue
                try:
                    await self.trading.apply_fill(local_order.local_order_id, ws_fill)
                except Exception as exc:
                    logger.warning(
                        "account.ws_fill_apply_failed",
                        account=self.key,
                        exchange_order_id=ws_fill.exchange_order_id,
                        error=str(exc),
                    )
        try:
            changed = await self.session.poll_fills()
        except Exception:
            logger.exception("account.fill_poll_failed", account=self.key)
            changed = []
        if not self.config.demo:
            now_ms = utc_now_ms()
            ws_online = bool(getattr(self.session, "private_ws_connected", False))
            should_poll_orders = (not ws_online) or (
                now_ms - self._last_order_poll_ms >= FALLBACK_ORDER_POLL_INTERVAL_MS
            )
            if should_poll_orders:
                self._last_order_poll_ms = now_ms
                for local in await self.trading_repository.list_open_orders():
                    if not local.exchange_order_id:
                        continue
                    try:
                        changed.append(
                            await self.adapter.get_order(
                                symbol=local.symbol, order_id=local.exchange_order_id
                            )
                        )
                    except Exception as exc:
                        logger.warning(
                            "account.live_order_poll_failed",
                            account=self.key,
                            local_order_id=local.local_order_id,
                            error=str(exc),
                        )
        for exchange_order in changed:
            local_order = await self.trading_repository.find_by_exchange_order_id(
                exchange_order.exchange_order_id
            )
            if local_order is None or local_order.status.is_terminal:
                continue
            try:
                updated = await self.trading.apply_exchange_order(
                    local_order.local_order_id, exchange_order
                )
            except Exception:
                logger.exception(
                    "account.fill_apply_failed",
                    account=self.key,
                    exchange_order_id=exchange_order.exchange_order_id,
                )
                continue
            # 本系统下的单一旦成交，当轮就把成交明细写入本地库。
            if exchange_order.status in {OrderStatus.FILLED, OrderStatus.PARTIALLY_FILLED}:
                await self._persist_order_fills(updated)
        await self._sync_order_fills()

    async def _persist_order_fills(self, order: Any) -> None:
        """从适配器拉取某笔订单的成交明细并幂等写入本地库。"""
        await self.trading.persist_order_fills(order)

    async def _sync_order_fills(self) -> None:
        """把已成交订单的成交明细补录到 ``trade_fill``。

        订单状态同步只更新成交量，不写成交明细；盈亏分析依赖成交表，
        因此按需从适配器回拉并幂等落库。模拟盘由适配器根据订单推导。
        """
        loader = getattr(self.adapter, "get_fills", None)
        if loader is None:
            return
        now_ms = utc_now_ms()
        if now_ms - self._last_fill_sync_ms < FILL_SYNC_INTERVAL_MS:
            return
        self._last_fill_sync_ms = now_ms
        try:
            pending = await self.trading_repository.list_orders_pending_fills(
                since_ms=now_ms - FILL_SYNC_WINDOW_MS, limit=FILL_SYNC_LIMIT
            )
        except Exception:
            logger.exception("account.fill_sync_query_failed", account=self.key)
            return
        for order in pending:
            if not order.exchange_order_id:
                continue
            attempts = self._fill_sync_attempts.get(order.local_order_id, 0)
            if attempts >= FILL_SYNC_MAX_ATTEMPTS:
                continue
            self._fill_sync_attempts[order.local_order_id] = attempts + 1
            await self._persist_order_fills(order)

    async def _notify_grid_fill(self, order: Any) -> None:
        """完整成交后触发网格止盈与补单；部分成交不当作完整成交。"""
        strategy = await self.strategy_repository.get(str(order.strategy_id))
        if strategy is None or strategy.mode is not StrategyMode.GRID:
            return
        if strategy.status not in {StrategyStatus.RUNNING, StrategyStatus.STARTING}:
            return
        try:
            await self.grid.on_filled(
                strategy,
                local_order_id=order.local_order_id,
                fill_price=order.avg_price,
            )
        except Exception as exc:
            message = f"网格成交处理失败: {exc}"
            logger.exception(
                "account.grid_fill_failed", account=self.key, strategy_id=strategy.strategy_id
            )
            await self.strategy_repository.update_status(
                strategy.strategy_id, StrategyStatus.ERROR, error=message
            )
            await self.strategy_repository.append_execution(
                strategy.strategy_id,
                StrategyEventType.ERROR,
                status="fill_failed",
                message=message,
            )

    async def close(self) -> None:
        """释放交易连接并归还共享行情引用；自建行情则直接关闭。"""
        if self._closed:
            return
        self._closed = True
        await self.session.aclose()
        if self._owned_markets is not None:
            await self._owned_markets.aclose()
        elif self._shared_markets is not None:
            await self._shared_markets.release(self.config.exchange_id)

    def summary(self) -> dict[str, Any]:
        """返回账户运行摘要。"""
        return {
            "exchange_id": self.config.exchange_id,
            "account_id": self.config.account_id,
            "exchange_code": self.config.exchange.exchange_code,
            "exchange_no": self.config.exchange.exchange_no,
            "exchange_name": self.config.exchange.exchange_name,
            "account_code": self.config.account_code,
            "account_name": self.config.account_name,
            "account_type": self.config.account_type,
            "demo": self.config.demo,
            "enabled": self.config.enabled,
            "trading_enabled": self.config.trading_enabled,
            "has_credentials": self.config.has_credentials,
            "trading_paused": self.trading.paused,
            "pause_reason": self.trading.pause_reason,
            "active_protections": len(self.stop_monitor.protections),
        }


__all__ = [
    "AccountRuntime",
    "UnsupportedExchangeError",
    "placeholder_account_config",
]
