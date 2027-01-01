"""HTX REST 公共行情接口混入。"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from astra_trade.backend.modules.exchange.adapters.htx.common import (
    HtxContract,
    HtxProtocolError,
    HtxSymbolCache,
    HtxValidationError,
    RateLimitKind,
    as_int,
    as_mapping,
    as_sequence,
    as_text,
    to_decimal,
)
from astra_trade.backend.modules.exchange.models.dto import Kline, SymbolInfo, Ticker

# 官方 K 线周期。
KLINE_PERIODS = frozenset(
    {"1min", "5min", "15min", "30min", "60min", "1hour", "4hour", "12hour", "1day", "1week", "1mon"}
)
_KLINE_ALIASES = {
    "1m": "1min",
    "5m": "5min",
    "15m": "15min",
    "30m": "30min",
    "1h": "60min",
    "60m": "60min",
    "4h": "4hour",
    "12h": "12hour",
    "1d": "1day",
    "1w": "1week",
    "1M": "1mon",
    "1mon": "1mon",
}
_PERIOD_SECONDS = {
    "1min": 60,
    "5min": 300,
    "15min": 900,
    "30min": 1800,
    "60min": 3600,
    "4hour": 14400,
    "12hour": 43200,
    "1day": 86400,
    "1week": 604800,
    "1mon": 2592000,
}
_MAX_KLINE_LIMIT = 2000


def normalize_kline_period(interval: str) -> str:
    """把常见周期写法转换为 HTX 官方周期。"""
    period = _KLINE_ALIASES.get(interval, interval)
    if period not in KLINE_PERIODS:
        raise HtxValidationError(
            f"不支持的 K 线周期: {interval!r}，可用值: {', '.join(sorted(KLINE_PERIODS))}"
        )
    return period


def _compact(values: Mapping[str, object | None]) -> dict[str, object]:
    """移除值为 None 的字段，避免把空参数发给交易所。"""
    return {key: value for key, value in values.items() if value is not None}


def _ticker_from_tick(symbol: str, tick: Mapping[str, Any]) -> Ticker:
    """把 HTX 响应中的 ``tick`` 解析为行情快照。"""
    last_price = to_decimal(tick.get("close", "0"), field="close")
    open_price = to_decimal(tick.get("open", "0"), field="open")
    change_percent = (
        (last_price - open_price) / open_price * Decimal("100") if open_price > 0 else Decimal("0")
    )
    return Ticker(
        symbol=symbol,
        last_price=last_price,
        change_percent_24h=change_percent,
        volume_24h=to_decimal(tick.get("amount", tick.get("vol", "0")), field="amount"),
        timestamp_ms=as_int(tick.get("ts")),
    )


class HtxRestMarketMixin:
    """为 ``HtxRestClient`` 提供公共行情与合约规则查询能力。"""

    if TYPE_CHECKING:
        _symbols: HtxSymbolCache
        _time: Callable[[], float]

        async def _request_json(
            self,
            method: str,
            path: str,
            *,
            params: Mapping[str, object] | None = None,
            body: Mapping[str, object] | None = None,
            private: bool = False,
            kind: RateLimitKind | None = None,
            retryable: bool | None = None,
        ) -> Mapping[str, Any]: ...

    async def get_server_time(self) -> int:
        """获取 HTX 服务器时间（Unix 毫秒）。"""
        payload = await self._request_json("GET", "/api/v1/timestamp", kind="public")
        timestamp = payload.get("ts")
        if timestamp is None:
            raise HtxProtocolError("HTX 时间接口缺少 ts 字段")
        return as_int(timestamp)

    async def get_contracts(self, contract_code: str | None = None) -> list[HtxContract]:
        """获取 USDT 本位永续合约规则。"""
        params = _compact({"contract_code": contract_code, "business_type": "swap"})
        payload = await self._request_json(
            "GET",
            "/linear-swap-api/v1/swap_contract_info",
            params=params,
            kind="public",
        )
        contracts = [
            HtxContract.from_api(as_mapping(item))
            for item in as_sequence(payload.get("data"))
            if as_mapping(item).get("business_type", "swap") == "swap"
        ]
        self._symbols.update(contracts)
        return contracts

    async def get_symbols(self) -> list[SymbolInfo]:
        """获取全部交易对的精度与最小下单量。"""
        return [contract.to_symbol_info() for contract in await self.get_contracts()]

    async def get_contract(self, contract_code: str, *, refresh: bool = False) -> HtxContract:
        """获取单个合约规则，默认使用进程内缓存。"""
        if not refresh:
            cached = self._symbols.get(contract_code)
            if cached is not None:
                return cached
        candidates = await self.get_contracts(contract_code)
        for contract in candidates:
            if contract.contract_code.upper() == contract_code.upper():
                return contract
        raise HtxValidationError(f"未找到合约规则: {contract_code}")

    async def get_ticker(self, symbol: str) -> Ticker:
        """获取 24 小时行情快照。"""
        payload = await self._request_json(
            "GET",
            "/linear-swap-ex/market/detail/merged",
            params={"contract_code": symbol},
            kind="public",
        )
        tick = as_mapping(payload.get("tick"))
        if not tick:
            raise HtxProtocolError(f"HTX 行情接口缺少 tick 字段: {symbol}")
        return _ticker_from_tick(symbol, tick)

    async def get_tickers(self, symbols: Sequence[str] | None = None) -> dict[str, Ticker]:
        """批量获取 24 小时行情快照（拉取全市场后本地过滤）。"""
        payload = await self._request_json(
            "GET",
            "/linear-swap-ex/market/detail/batch_merged",
            kind="public",
        )
        wanted = {item.upper() for item in symbols} if symbols else None
        result: dict[str, Ticker] = {}
        for raw in as_sequence(payload.get("ticks")):
            tick = as_mapping(raw)
            code = as_text(tick.get("contract_code")).upper()
            if not code or (wanted is not None and code not in wanted):
                continue
            result[code] = _ticker_from_tick(code, tick)
        return result

    async def get_klines(
        self,
        symbol: str,
        interval: str,
        limit: int = 200,
    ) -> list[Kline]:
        """获取历史 K 线（按时间升序）。"""
        period = normalize_kline_period(interval)
        if limit <= 0 or limit > _MAX_KLINE_LIMIT:
            raise HtxValidationError(f"K 线数量必须在 1..{_MAX_KLINE_LIMIT} 之间")
        payload = await self._request_json(
            "GET",
            "/linear-swap-ex/market/history/kline",
            params={"contract_code": symbol, "period": period, "size": limit},
            kind="public",
        )
        raw_items = as_sequence(payload.get("data"))
        now_ms = int(self._time() * 1000)
        period_ms = _PERIOD_SECONDS.get(period, 0) * 1000
        result: list[Kline] = []
        for index, raw in enumerate(raw_items):
            item = as_mapping(raw)
            open_time_ms = as_int(item.get("id")) * 1000
            is_last = index == len(raw_items) - 1
            closed = not is_last
            if is_last and period_ms > 0:
                closed = open_time_ms + period_ms <= now_ms
            result.append(
                Kline(
                    open_time_ms=open_time_ms,
                    open=to_decimal(item.get("open", "0"), field="open"),
                    high=to_decimal(item.get("high", "0"), field="high"),
                    low=to_decimal(item.get("low", "0"), field="low"),
                    close=to_decimal(item.get("close", "0"), field="close"),
                    volume=to_decimal(item.get("amount", item.get("vol", "0")), field="amount"),
                    closed=closed,
                )
            )
        result.sort(key=lambda candle: candle.open_time_ms)
        return result

    async def get_funding_rate(self, symbol: str) -> Decimal:
        """获取当前资金费率。"""
        payload = await self._request_json(
            "GET",
            "/v5/market/funding_rate",
            params={"contract_code": symbol},
            kind="public",
        )
        items = as_sequence(payload.get("data"))
        if not items:
            raise HtxProtocolError(f"HTX 资金费率接口返回空数据: {symbol}")
        return to_decimal(as_mapping(items[0]).get("funding_rate", "0"), field="funding_rate")

    async def get_open_interest(self, symbol: str) -> dict[str, str]:
        """获取当前未平仓量。"""
        payload = await self._request_json(
            "GET",
            "/v5/market/open_interest",
            params={"contract_code": symbol},
            kind="public",
        )
        data = as_mapping(payload.get("data"))
        return {str(key): as_text(value) for key, value in data.items()}

    async def get_elite_account_ratio(self, symbol: str, period: str = "60min") -> dict[str, str]:
        """获取精英账户多空比（按账户数）。"""
        return await self._get_elite_ratio(
            "/linear-swap-api/v1/swap_elite_account_ratio",
            symbol=symbol,
            period=period,
        )

    async def get_elite_position_ratio(self, symbol: str, period: str = "60min") -> dict[str, str]:
        """获取精英持仓多空比（按持仓量）。"""
        return await self._get_elite_ratio(
            "/linear-swap-api/v1/swap_elite_position_ratio",
            symbol=symbol,
            period=period,
        )

    async def _get_elite_ratio(
        self, path: str, *, symbol: str, period: str = "60min"
    ) -> dict[str, str]:
        """查询 HTX 公开精英多空比接口并返回最新一条数据。"""
        payload = await self._request_json(
            "GET",
            path,
            params={"contract_code": symbol, "period": period},
            kind="public",
        )
        data = as_mapping(payload.get("data"))
        items = as_sequence(data.get("list") or payload.get("data"))
        if not items:
            raise HtxProtocolError(f"HTX 精英多空比接口返回空数据: {symbol}")
        latest = as_mapping(items[-1])
        return {str(key): as_text(value) for key, value in latest.items()}

    async def get_price_limit(self, symbol: str) -> tuple[Decimal, Decimal]:
        """获取当前价格上下限。"""
        payload = await self._request_json(
            "GET",
            "/v5/market/price_limit",
            params={"contract_code": symbol},
            kind="public",
        )
        items = as_sequence(payload.get("data"))
        if not items:
            raise HtxProtocolError(f"HTX 价格限制接口返回空数据: {symbol}")
        item = as_mapping(items[0])
        return (
            to_decimal(item.get("low_limit", "0"), field="low_limit"),
            to_decimal(item.get("high_limit", "0"), field="high_limit"),
        )


__all__ = [
    "KLINE_PERIODS",
    "HtxRestMarketMixin",
    "_compact",
    "normalize_kline_period",
]
