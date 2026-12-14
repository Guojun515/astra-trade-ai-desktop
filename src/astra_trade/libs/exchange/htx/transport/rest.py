"""HTX REST 客户端。

覆盖两类接口：
- 行情：旧版 ``/linear-swap-api/v1``、``/linear-swap-ex/market`` 与 V5 公共行情；
- 账户/交易：V5 私有接口 ``/v5/...``，使用查询串签名。

HTX 已于 2026-09-19 完成统一账户迁移，升级后的账户只能使用 V5 私有接口；
行情数据仍由旧版公共接口提供（HTX 迁移公告未包含行情）。
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from typing import Any

import httpx
import structlog

from astra_trade.libs.exchange.htx.transport.auth import (
    encode_params,
    redact_auth_params,
    signed_query,
)
from astra_trade.libs.exchange.htx.transport.config import HtxConfig
from astra_trade.libs.exchange.htx.transport.errors import (
    HtxApiError,
    HtxProtocolError,
    HtxTradingDisabledError,
    HtxTransportError,
    HtxValidationError,
    ensure_success,
)
from astra_trade.libs.exchange.htx.transport.models import (
    HtxAccountBalance,
    HtxAssetMode,
    HtxCancelResult,
    HtxLeverage,
    HtxOrder,
    HtxOrderDetail,
    HtxPlaceOrderResult,
    HtxPosition,
    HtxPositionMode,
    HtxRiskLimit,
    as_int,
    as_mapping,
    as_sequence,
    as_text,
)
from astra_trade.libs.exchange.htx.transport.rate_limit import HtxRateLimiter, RateLimitKind
from astra_trade.libs.exchange.htx.transport.symbols import HtxContract, HtxSymbolCache, to_decimal
from astra_trade.libs.exchange.models import Kline, SymbolInfo, Ticker

logger = structlog.get_logger(__name__)

Sleeper = Callable[[float], Awaitable[None]]
TimeProvider = Callable[[], float]

# 官方 K 线周期。
KLINE_PERIODS = frozenset(
    {"1min", "5min", "15min", "30min", "60min", "1hour", "4hour", "12hour", "1day", "1week", "1mon"}
)
# 常见周期别名，统一映射到官方值。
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


def _decimal_text(value: Decimal | int | str | None) -> str | None:
    """把数值转换为请求体中的文本形式。

    Args:
        value: 待转换的数值。

    Returns:
        Decimal 使用普通十进制表示；None 原样返回。
    """
    if value is None:
        return None
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _compact(values: Mapping[str, object | None]) -> dict[str, object]:
    """移除值为 None 的字段，避免把空参数发给交易所。"""
    return {key: value for key, value in values.items() if value is not None}


def _normalize_trigger_price(
    rule: HtxContract,
    value: Decimal | int | str | None,
    *,
    side: str,
    is_stop: bool,
) -> Decimal | None:
    """把止盈/止损触发价对齐到合约最小价格变动单位。

    交易所同样会校验触发价精度，历史数据或浮点回读产生的尾差会触发
    1069 Invalid price。买入时止损在下、止盈在上，卖出时相反。

    Args:
        rule: 合约规则。
        value: 触发价。
        side: 订单方向 ``buy`` / ``sell``。
        is_stop: 是否止损（否则为止盈）。

    Returns:
        对齐后的触发价；未提供时返回 None。

    Raises:
        HtxValidationError: 触发价低于最小价格变动单位。
    """
    if value is None:
        return None
    price = to_decimal(value, field="trigger_price")
    up = (side == "sell") if is_stop else (side == "buy")
    normalized = rule.normalize_price(price, rounding=ROUND_UP if up else ROUND_DOWN)
    if normalized <= 0:
        raise HtxValidationError("止损/止盈触发价低于最小价格变动单位")
    return normalized


@dataclass(frozen=True, slots=True)
class HtxEndpointCheck:
    """单个端点检查结果。"""

    name: str
    ok: bool
    detail: str
    latency_ms: int | None = None


@dataclass(frozen=True, slots=True)
class HtxConnectivityResult:
    """REST 连通性与凭证检查结果。"""

    rest_ok: bool
    credentials_configured: bool
    demo: bool
    server_time_ms: int | None
    checks: tuple[HtxEndpointCheck, ...]

    @property
    def ok(self) -> bool:
        """所有已执行的检查是否通过。"""
        return self.rest_ok and all(item.ok for item in self.checks)


@dataclass(frozen=True, slots=True)
class HtxPermissionCheck:
    """API Key 权限检查结果。

    Attributes:
        account_read: 是否可读取账户余额。
        position_read: 是否可读取持仓。
        order_read: 是否可读取订单。
        trade_unknown: 交易权限是否未知；不提交真实订单时无法可靠验证。
        errors: 各探测项返回的错误信息。

    Note:
        交易权限无法在不提交订单的情况下可靠验证，因此 ``trade_unknown`` 为 True。
    """

    account_read: bool
    position_read: bool
    order_read: bool
    trade_unknown: bool
    errors: tuple[str, ...]

    @property
    def read_ok(self) -> bool:
        """读权限是否全部可用。"""
        return self.account_read and self.position_read and self.order_read


class HtxRestClient:
    """HTX USDT 本位永续合约 REST 客户端。"""

    def __init__(
        self,
        config: HtxConfig | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
        limiter: HtxRateLimiter | None = None,
        sleep: Sleeper = asyncio.sleep,
        time_provider: TimeProvider = time.time,
    ) -> None:
        """初始化 REST 客户端与内部限频、缓存。

        Args:
            config: HTX 连接配置；未提供时从全局 ``Settings`` 构建。
            http_client: 可注入的 HTTP 客户端，便于测试或复用连接池。
            limiter: 可注入的限频器。
            sleep: 可注入的异步等待函数，用于重试退避。
            time_provider: 可注入的时间源，用于判断 K 线是否完成。

        Raises:
            HtxConfigError: 配置校验失败。
        """
        self.config = config or HtxConfig.from_settings()
        self.config.validate()
        # trust_env=False：不继承系统/进程代理。代理软件退出后残留的
        # 代理地址会让所有 REST 请求 ConnectError，而 WS 不走代理仍正常，
        # 造成“列表有行情、K 线全挂”的割裂现象；与项目其余客户端约定一致。
        self._client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(self.config.request_timeout_seconds),
            trust_env=False,
        )
        self._owns_client = http_client is None
        self._limiter = limiter or HtxRateLimiter(self.config)
        self._symbols = HtxSymbolCache()
        self._sleep = sleep
        self._time = time_provider

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    async def __aenter__(self) -> HtxRestClient:
        """进入异步上下文。"""
        return self

    async def __aexit__(self, *_: object) -> None:
        """退出异步上下文并关闭客户端。"""
        await self.aclose()

    async def aclose(self) -> None:
        """关闭内部创建的 HTTP 客户端。"""
        if self._owns_client:
            await self._client.aclose()

    # ------------------------------------------------------------------
    # 请求底层
    # ------------------------------------------------------------------
    def _url(self, path: str) -> str:
        """拼接完整的 REST 请求地址。

        Args:
            path: 接口路径，例如 ``/v5/account/balance``。

        Returns:
            去掉重复斜杠后的完整 URL。
        """
        return f"{self.config.rest_host.rstrip('/')}{path}"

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
    ) -> Mapping[str, Any]:
        """发送请求并校验 HTX 响应。

        GET 请求默认允许重试；交易类 POST 默认不重试，避免重复下单。

        Args:
            method: HTTP 方法。
            path: 接口路径。
            params: GET 查询参数；私有 GET 会参与签名。
            body: POST JSON 请求体。
            private: 是否调用私有接口并执行签名。
            kind: 限频类别；未指定时按接口类型推断。
            retryable: 是否允许重试；None 时 GET 允许、POST 不允许。

        Returns:
            校验通过的 JSON 对象。

        Raises:
            HtxTransportError: 网络错误或 HTTP 状态异常。
            HtxProtocolError: 响应不是合法 JSON 对象。
            HtxApiError: HTX 返回业务错误。
        """
        upper_method = method.upper()
        request_id = uuid.uuid4().hex[:12]
        query: dict[str, Any] = {}
        if upper_method == "GET":
            query.update(params or {})

        if private:
            self.config.require_credentials()
            # GET 需要业务参数一起签名；POST 只签名鉴权参数。
            query = signed_query(
                self.config.api_key,
                self.config.api_secret,
                upper_method,
                self.config.rest_hostname,
                path,
                query if upper_method == "GET" else {},
            )

        encoded_query = encode_params(query)
        url = self._url(path)
        if encoded_query:
            url = f"{url}?{encoded_query}"

        payload_body: bytes | None = None
        headers = {"Accept": "application/json", "User-Agent": "AstraTrade/0.1"}
        if body is not None:
            payload_body = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
            headers["Content-Type"] = "application/json"

        limit_kind: RateLimitKind = kind or ("public" if not private else "read")
        should_retry = (upper_method == "GET") if retryable is None else retryable
        attempts = self.config.max_retries + 1 if should_retry else 1

        logger.debug(
            "htx_request",
            method=upper_method,
            path=path,
            request_id=request_id,
            params=redact_auth_params(query),
        )

        last_error: Exception | None = None
        for attempt in range(attempts):
            await self._limiter.acquire(limit_kind)
            try:
                response = await self._client.request(
                    upper_method,
                    url,
                    content=payload_body,
                    headers=headers,
                )
            except httpx.HTTPError as exc:
                last_error = HtxTransportError(
                    f"HTX 请求失败 {upper_method} {path}: {type(exc).__name__}: {exc}"
                )
                if attempt + 1 < attempts:
                    await self._sleep(self.config.retry_backoff_seconds * (2**attempt))
                    continue
                raise last_error from exc

            if response.status_code >= 500 and attempt + 1 < attempts:
                await self._sleep(self.config.retry_backoff_seconds * (2**attempt))
                continue

            if response.status_code >= 400:
                api_error = self._error_from_response(response, path, request_id)
                if api_error is not None:
                    raise api_error
                raise HtxTransportError(
                    f"HTX HTTP {response.status_code} {upper_method} {path} "
                    f"(request_id={request_id})"
                )

            try:
                payload = response.json()
            except (json.JSONDecodeError, ValueError) as exc:
                raise HtxProtocolError(
                    f"HTX 返回非 JSON 响应 {upper_method} {path} (request_id={request_id})"
                ) from exc

            if not isinstance(payload, Mapping):
                raise HtxProtocolError(
                    f"HTX 响应不是 JSON 对象 {upper_method} {path} (request_id={request_id})"
                )
            ensure_success(payload, request_path=path, request_id=request_id)
            return payload

        # 理论上不可达：循环内要么返回，要么抛出。
        raise last_error or HtxTransportError(f"HTX 请求失败 {upper_method} {path}")

    @staticmethod
    def _error_from_response(
        response: httpx.Response,
        path: str,
        request_id: str,
    ) -> Exception | None:
        """尝试从 HTTP 错误响应中解析 HTX 错误码。

        Args:
            response: HTTP 错误响应。
            path: 接口路径。
            request_id: 本地请求 ID。

        Returns:
            解析出的 HTX 异常；无法解析时返回 None。
        """
        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError):
            return None
        if not isinstance(payload, Mapping):
            return None
        if payload.get("code") is not None or payload.get("status") is not None:
            try:
                ensure_success(payload, request_path=path, request_id=request_id)
            except Exception as exc:
                return exc
        return None

    # ------------------------------------------------------------------
    # 行情
    # ------------------------------------------------------------------
    async def get_server_time(self) -> int:
        """获取 HTX 服务器时间（Unix 毫秒）。"""
        payload = await self._request_json("GET", "/api/v1/timestamp", kind="public")
        timestamp = payload.get("ts")
        if timestamp is None:
            raise HtxProtocolError("HTX 时间接口缺少 ts 字段")
        return as_int(timestamp)

    async def get_contracts(self, contract_code: str | None = None) -> list[HtxContract]:
        """获取 USDT 本位永续合约规则。

        Args:
            contract_code: 可选合约代码；未提供时返回全部永续合约。

        Returns:
            解析后的合约规则列表，同时刷新进程内缓存。
        """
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
        """获取单个合约规则，默认使用进程内缓存。

        Args:
            contract_code: 合约代码，大小写不敏感。
            refresh: 为 True 时跳过缓存，强制重新请求。

        Returns:
            命中的合约规则。

        Raises:
            HtxValidationError: 交易所未返回该合约。
        """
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
        """获取 24 小时行情快照。

        Args:
            symbol: 合约代码，例如 ``BTC-USDT``。

        Returns:
            行情快照。

        Raises:
            HtxProtocolError: 响应缺少 ``tick`` 字段。
        """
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
        """批量获取 24 小时行情快照。

        HTX 的 ``batch_merged`` 不接受多个 ``contract_code``（会返回
        ``invalid-parameter``），因此这里拉取全市场快照后在本地过滤。

        Args:
            symbols: 需要的合约代码；``None`` 表示返回全部。

        Returns:
            大写合约代码到行情快照的映射；未出现的代码不会包含在结果中。
        """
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
        """获取历史 K 线（按时间升序）。

        Args:
            symbol: 合约代码。
            interval: K 线周期，支持 ``1m``、``1h``、``4h`` 等别名。
            limit: 返回数量，范围 1..2000，默认 200。

        Returns:
            按开盘时间升序排列的 K 线。

        Raises:
            HtxValidationError: 周期或数量不合法。
        """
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
        """获取当前资金费率。

        Args:
            symbol: 合约代码。

        Returns:
            当前资金费率。

        Raises:
            HtxProtocolError: 接口返回空数据。
        """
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
        """获取当前未平仓量。

        Args:
            symbol: 合约代码。

        Returns:
            原始字段到字符串值的映射。
        """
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
        """获取当前价格上下限。

        Args:
            symbol: 合约代码。

        Returns:
            ``(最低价, 最高价)``。

        Raises:
            HtxProtocolError: 接口返回空数据。
        """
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

    # ------------------------------------------------------------------
    # 账户
    # ------------------------------------------------------------------
    async def get_asset_mode(self) -> HtxAssetMode:
        """查询资产模式。"""
        payload = await self._request_json(
            "GET", "/v5/account/asset_mode", private=True, kind="read"
        )
        return HtxAssetMode.from_get_api(as_mapping(payload.get("data")))

    async def set_asset_mode(self, mode: int) -> HtxAssetMode:
        """设置资产模式（高风险账户设置，不会自动调用）。

        Args:
            mode: 资产模式编号：0=单币种旧模式，1=多币种，2=单币种新模式。

        Returns:
            设置后的资产模式。

        Raises:
            HtxValidationError: 模式编号不合法。
        """
        if mode not in {0, 1, 2}:
            raise HtxValidationError("资产模式必须是 0、1 或 2")
        payload = await self._request_json(
            "POST",
            "/v5/account/asset_mode",
            body={"assets_mode": mode},
            private=True,
            kind="trade",
        )
        return HtxAssetMode.from_set_api(as_mapping(payload.get("data")))

    async def get_balance(self) -> HtxAccountBalance:
        """查询统一账户余额。"""
        payload = await self._request_json("GET", "/v5/account/balance", private=True, kind="read")
        return HtxAccountBalance.from_api(as_mapping(payload.get("data")))

    async def get_positions(self, contract_code: str | None = None) -> list[HtxPosition]:
        """查询当前持仓。

        Args:
            contract_code: 可选合约代码；未提供时返回全部持仓。

        Returns:
            当前持仓列表。
        """
        payload = await self._request_json(
            "GET",
            "/v5/trade/position/opens",
            params=_compact({"contract_code": contract_code}),
            private=True,
            kind="read",
        )
        return [HtxPosition.from_api(as_mapping(item)) for item in as_sequence(payload.get("data"))]

    # ------------------------------------------------------------------
    # 订单
    # ------------------------------------------------------------------
    async def get_open_orders(
        self,
        *,
        contract_code: str | None = None,
        margin_mode: str | None = None,
        order_id: str | None = None,
        client_order_id: str | None = None,
        offset: int | None = None,
        limit: int | None = None,
        direct: str | None = None,
    ) -> list[HtxOrder]:
        """查询未完成订单。

        Args:
            contract_code: 可选合约代码过滤条件。
            margin_mode: 可选保证金模式过滤条件。
            order_id: 按交易所订单 ID 查询。
            client_order_id: 按客户端订单 ID 查询。
            offset: 分页起始位置。
            limit: 单页数量。
            direct: 翻页方向，``prev`` 或 ``next``。

        Returns:
            未完成订单列表。
        """
        params = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode,
                "order_id": order_id,
                "client_order_id": client_order_id,
                "from": offset,
                "limit": limit,
                "direct": direct,
            }
        )
        payload = await self._request_json(
            "GET", "/v5/trade/order/opens", params=params, private=True, kind="read"
        )
        return [HtxOrder.from_api(as_mapping(item)) for item in as_sequence(payload.get("data"))]

    async def get_order_history(
        self,
        *,
        contract_code: str,
        margin_mode: str | None = None,
        state: str | None = None,
        order_type: str | None = None,
        price_match: str | None = None,
        start_time: int | None = None,
        end_time: int | None = None,
        offset: int | None = None,
        limit: int | None = None,
        direct: str | None = None,
    ) -> list[HtxOrder]:
        """查询历史订单。

        Args:
            contract_code: 合约代码。
            margin_mode: 保证金模式；未提供时使用配置默认值。
            state: 订单状态过滤条件。
            order_type: 订单类型过滤条件。
            price_match: 价格匹配方式过滤条件。
            start_time: 起始时间（UTC Unix 毫秒）。
            end_time: 结束时间（UTC Unix 毫秒）。
            offset: 分页起始位置。
            limit: 单页数量。
            direct: 翻页方向。

        Returns:
            历史订单列表。
        """
        params = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode or self.config.margin_mode,
                "state": state,
                "type": order_type,
                "price_match": price_match,
                "start_time": start_time,
                "end_time": end_time,
                "from": offset,
                "limit": limit,
                "direct": direct,
            }
        )
        payload = await self._request_json(
            "GET", "/v5/trade/order/history", params=params, private=True, kind="read"
        )
        return [HtxOrder.from_api(as_mapping(item)) for item in as_sequence(payload.get("data"))]

    async def get_order(
        self,
        contract_code: str,
        *,
        order_id: str | None = None,
        client_order_id: str | None = None,
        margin_mode: str | None = None,
    ) -> HtxOrder:
        """查询单个订单。

        Args:
            contract_code: 合约代码。
            order_id: 交易所订单 ID；与 ``client_order_id`` 至少提供一个。
            client_order_id: 客户端订单 ID。
            margin_mode: 可选保证金模式。

        Returns:
            订单快照。

        Raises:
            HtxValidationError: 两个订单 ID 都未提供。
            HtxProtocolError: 接口返回空数据。
        """
        if not order_id and not client_order_id:
            raise HtxValidationError("order_id 与 client_order_id 至少提供一个")
        params = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode,
                "order_id": order_id,
                "client_order_id": client_order_id,
            }
        )
        payload = await self._request_json(
            "GET", "/v5/trade/order", params=params, private=True, kind="read"
        )
        data = as_mapping(payload.get("data"))
        if not data:
            raise HtxProtocolError(f"HTX 订单接口返回空数据: {order_id or client_order_id}")
        return HtxOrder.from_api(data)

    async def get_order_details(
        self,
        *,
        contract_code: str | None = None,
        order_id: str | None = None,
        start_time: int | None = None,
        end_time: int | None = None,
        offset: int | None = None,
        limit: int | None = None,
        direct: str | None = None,
    ) -> HtxOrderDetail:
        """查询订单及其成交明细（仅最近 3 天）。

        Args:
            contract_code: 合约代码。
            order_id: 订单 ID。
            start_time: 起始时间（UTC Unix 毫秒）。
            end_time: 结束时间（UTC Unix 毫秒）。
            offset: 分页起始位置。
            limit: 单页数量。
            direct: 翻页方向。

        Returns:
            订单详情与成交列表。

        Raises:
            HtxProtocolError: 接口返回空数据。
        """
        params = _compact(
            {
                "contract_code": contract_code,
                "order_id": order_id,
                "start_time": start_time,
                "end_time": end_time,
                "from": offset,
                "limit": limit,
                "direct": direct,
            }
        )
        payload = await self._request_json(
            "GET", "/v5/trade/order/details", params=params, private=True, kind="read"
        )
        raw = payload.get("data")
        if isinstance(raw, list):
            # 部分网关版本把单笔详情包成数组，取首条即可。
            raw = raw[0] if raw else None
        data = as_mapping(raw)
        if not data:
            raise HtxProtocolError("HTX 订单详情接口返回空数据")
        return HtxOrderDetail.from_api(data)

    async def place_order(
        self,
        *,
        contract_code: str,
        side: str,
        order_type: str,
        volume: Decimal | int | str,
        margin_mode: str | None = None,
        position_side: str | None = None,
        price: Decimal | int | str | None = None,
        price_match: str | None = None,
        client_order_id: str | int | None = None,
        reduce_only: bool = False,
        time_in_force: str | None = None,
        tp_trigger_price: Decimal | int | str | None = None,
        tp_order_price: Decimal | int | str | None = None,
        tp_type: str | None = None,
        tp_trigger_price_type: str | None = None,
        sl_trigger_price: Decimal | int | str | None = None,
        sl_order_price: Decimal | int | str | None = None,
        sl_type: str | None = None,
        sl_trigger_price_type: str | None = None,
        price_protect: bool | None = None,
        self_match_prevent: str | None = None,
        contract: HtxContract | None = None,
    ) -> HtxPlaceOrderResult:
        """提交单个订单。

        ``volume`` 的单位是“张”。如果提供 ``contract``（或缓存中已有该合约），
        会在本地校验并对齐价格/数量精度。

        Args:
            contract_code: 合约代码。
            side: 买卖方向：``buy`` 或 ``sell``。
            order_type: 订单类型：``market``、``limit`` 或 ``post_only``。
            volume: 下单张数。
            margin_mode: 保证金模式；未提供时使用配置默认值。
            position_side: 持仓方向：``long``、``short`` 或 ``both``。
            price: 限价单价格；市价单必须为 None。
            price_match: 市价单价格匹配方式，与 ``price`` 互斥。
            client_order_id: 客户端订单 ID。
            reduce_only: 是否只减仓。
            time_in_force: 有效期策略：``fok``、``ioc``、``gtc`` 或 ``rpi``。
            tp_trigger_price: 止盈触发价。
            tp_order_price: 止盈委托价。
            tp_type: 止盈触发类型。
            tp_trigger_price_type: 止盈触发价格类型。
            sl_trigger_price: 止损触发价。
            sl_order_price: 止损委托价。
            sl_type: 止损触发类型。
            sl_trigger_price_type: 止损触发价格类型。
            price_protect: 是否启用价格保护。
            self_match_prevent: 自成交保护策略。
            contract: 可选的合约规则；未提供时尝试使用缓存。

        Returns:
            下单结果。

        Raises:
            HtxTradingDisabledError: 交易开关未开启。
            HtxValidationError: 参数不合法或精度校验失败。
        """
        self._require_trading()
        side = side.lower()
        order_type = order_type.lower()
        if side not in {"buy", "sell"}:
            raise HtxValidationError("side 必须是 buy 或 sell")
        if order_type not in {"market", "limit", "post_only"}:
            raise HtxValidationError("type 必须是 market、limit 或 post_only")
        if position_side is not None and position_side not in {"long", "short", "both"}:
            raise HtxValidationError("position_side 必须是 long、short 或 both")
        if price_match is not None and price is not None:
            raise HtxValidationError("price_match 与 price 互斥")
        if price_match is not None and price_match not in {
            "opponent",
            "optimal_5",
            "optimal_10",
            "optimal_20",
        }:
            raise HtxValidationError(
                "price_match 必须是 opponent、optimal_5、optimal_10 或 optimal_20"
            )
        if time_in_force is not None and time_in_force not in {"fok", "ioc", "gtc", "rpi"}:
            raise HtxValidationError("time_in_force 必须是 fok、ioc、gtc 或 rpi")
        if self_match_prevent is not None and self_match_prevent not in {
            "cancel_taker",
            "cancel_maker",
            "cancel_both",
        }:
            raise HtxValidationError(
                "self_match_prevent 必须是 cancel_taker、cancel_maker 或 cancel_both"
            )
        _validate_trigger_type(tp_type, "tp_type")
        _validate_trigger_type(sl_type, "sl_type")
        _validate_trigger_price_type(tp_trigger_price_type, "tp_trigger_price_type")
        _validate_trigger_price_type(sl_trigger_price_type, "sl_trigger_price_type")

        parsed_volume = to_decimal(volume, field="volume")
        parsed_price = to_decimal(price, field="price") if price is not None else None
        rule = contract or self._symbols.get(contract_code)
        if rule is not None:
            parsed_price, parsed_volume = rule.validate_order(
                order_type=order_type,
                price=parsed_price,
                volume=parsed_volume,
            )
        else:
            if parsed_volume <= 0:
                raise HtxValidationError("下单数量必须大于 0")
            if order_type == "market":
                if parsed_price is not None:
                    raise HtxValidationError("市价单不能指定价格")
            else:
                if parsed_price is None:
                    raise HtxValidationError(f"{order_type} 订单必须指定价格")
                if parsed_price <= 0:
                    raise HtxValidationError("价格必须大于 0")

        normalized_client_id = _client_order_id(client_order_id)
        if rule is not None:
            sl_trigger_price = _normalize_trigger_price(
                rule, sl_trigger_price, side=side, is_stop=True
            )
            tp_trigger_price = _normalize_trigger_price(
                rule, tp_trigger_price, side=side, is_stop=False
            )
        # 只给触发价、不指定委托价时必须明确市价触发，避免交易所默认限价后校验空委托价。
        if sl_trigger_price is not None and sl_order_price is None and sl_type is None:
            sl_type = "market"
        if tp_trigger_price is not None and tp_order_price is None and tp_type is None:
            tp_type = "market"
        body = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode or self.config.margin_mode,
                "position_side": position_side,
                "side": side,
                "type": order_type,
                "price_match": price_match,
                "client_order_id": normalized_client_id,
                "price": _decimal_text(parsed_price),
                "volume": _decimal_text(parsed_volume),
                "reduce_only": 1 if reduce_only else 0,
                "time_in_force": time_in_force,
                "tp_trigger_price": _decimal_text(tp_trigger_price),
                "tp_order_price": _decimal_text(tp_order_price),
                "tp_type": tp_type,
                "tp_trigger_price_type": tp_trigger_price_type,
                "sl_trigger_price": _decimal_text(sl_trigger_price),
                "sl_order_price": _decimal_text(sl_order_price),
                "sl_type": sl_type,
                "sl_trigger_price_type": sl_trigger_price_type,
                "price_protect": price_protect,
                "self_match_prevent": self_match_prevent,
            }
        )
        try:
            payload = await self._request_json(
                "POST", "/v5/trade/order", body=body, private=True, kind="trade"
            )
        except HtxApiError as exc:
            # 下单拒绝时记录完整入参，便于定位交易所校验的具体字段。
            logger.warning("htx_order_rejected", body=body, error=str(exc))
            raise
        return HtxPlaceOrderResult.from_api(as_mapping(payload.get("data")))

    async def cancel_order(
        self,
        *,
        contract_code: str,
        order_id: str | None = None,
        client_order_id: str | None = None,
    ) -> HtxCancelResult:
        """撤销单个订单。

        Args:
            contract_code: 合约代码。
            order_id: 交易所订单 ID；与 ``client_order_id`` 至少提供一个。
            client_order_id: 客户端订单 ID。

        Returns:
            撤单结果。

        Raises:
            HtxTradingDisabledError: 交易开关未开启。
            HtxValidationError: 两个订单 ID 都未提供。
        """
        self._require_trading()
        if not order_id and not client_order_id:
            raise HtxValidationError("order_id 与 client_order_id 至少提供一个")
        body = _compact(
            {
                "contract_code": contract_code,
                "order_id": order_id,
                "client_order_id": client_order_id,
            }
        )
        payload = await self._request_json(
            "POST", "/v5/trade/cancel_order", body=body, private=True, kind="trade"
        )
        return HtxCancelResult.from_api(payload.get("data"))

    async def cancel_batch_orders(
        self,
        *,
        contract_code: str,
        order_ids: Sequence[str] | None = None,
        client_order_ids: Sequence[str] | None = None,
    ) -> HtxCancelResult:
        """批量撤单，单次最多 10 个订单。

        Args:
            contract_code: 合约代码。
            order_ids: 交易所订单 ID 列表。
            client_order_ids: 客户端订单 ID 列表。

        Returns:
            撤单结果。

        Raises:
            HtxTradingDisabledError: 交易开关未开启。
            HtxValidationError: 未提供订单 ID 或总数超过 10 个。
        """
        self._require_trading()
        if not order_ids and not client_order_ids:
            raise HtxValidationError("order_ids 与 client_order_ids 至少提供一个")
        if len(order_ids or ()) + len(client_order_ids or ()) > 10:
            raise HtxValidationError("批量撤单单次最多 10 个订单")
        body = _compact(
            {
                "contract_code": contract_code,
                "order_id": list(order_ids) if order_ids else None,
                "client_order_id": list(client_order_ids) if client_order_ids else None,
            }
        )
        payload = await self._request_json(
            "POST", "/v5/trade/cancel_batch_orders", body=body, private=True, kind="trade"
        )
        return HtxCancelResult.from_api(payload.get("data"))

    async def cancel_all_orders(
        self,
        *,
        contract_code: str | None = None,
        side: str | None = None,
        position_side: str | None = None,
    ) -> HtxCancelResult:
        """撤销所有未完成订单。

        Args:
            contract_code: 可选合约代码过滤条件。
            side: 可选买卖方向过滤条件。
            position_side: 可选持仓方向过滤条件。

        Returns:
            撤单结果。

        Raises:
            HtxTradingDisabledError: 交易开关未开启。
            HtxValidationError: 过滤条件取值非法。
        """
        self._require_trading()
        if side is not None and side not in {"buy", "sell"}:
            raise HtxValidationError("side 必须是 buy 或 sell")
        if position_side is not None and position_side not in {"long", "short", "both"}:
            raise HtxValidationError("position_side 必须是 long、short 或 both")
        body = _compact(
            {
                "contract_code": contract_code,
                "side": side,
                "position_side": position_side,
            }
        )
        payload = await self._request_json(
            "POST", "/v5/trade/cancel_all_orders", body=body, private=True, kind="trade"
        )
        return HtxCancelResult.from_api(payload.get("data"))

    async def cancel_after(
        self, *, on_off: bool, timeout_seconds: int | None = None
    ) -> dict[str, int]:
        """设置自动撤单（Dead Man's Switch）。

        Args:
            on_off: True 开启，False 关闭。
            timeout_seconds: 触发倒计时秒数；开启时必须大于 0。

        Returns:
            包含 ``current_time`` 与 ``trigger_time`` 的字典。

        Raises:
            HtxTradingDisabledError: 交易开关未开启。
            HtxValidationError: 倒计时不是正数。
        """
        self._require_trading()
        if timeout_seconds is not None and timeout_seconds <= 0:
            raise HtxValidationError("timeout_seconds 必须大于 0")
        body = _compact(
            {
                "on_off": "1" if on_off else "0",
                "time_out": timeout_seconds,
            }
        )
        payload = await self._request_json(
            "POST", "/v5/trade/cancel-after", body=body, private=True, kind="trade"
        )
        data = as_mapping(payload.get("data"))
        return {
            "current_time": as_int(data.get("current_time")),
            "trigger_time": as_int(data.get("trigger_time")),
        }

    async def close_position(
        self,
        *,
        contract_code: str,
        position_side: str = "both",
        margin_mode: str | None = None,
        client_order_id: str | int | None = None,
    ) -> HtxPlaceOrderResult:
        """市价全平某个方向的持仓。

        Args:
            contract_code: 合约代码。
            position_side: 要平仓的方向：``long``、``short`` 或 ``both``。
            margin_mode: 保证金模式；未提供时使用配置默认值。
            client_order_id: 客户端订单 ID。

        Returns:
            平仓下单结果。

        Raises:
            HtxTradingDisabledError: 交易开关未开启。
            HtxValidationError: 持仓方向非法。
        """
        self._require_trading()
        if position_side not in {"long", "short", "both"}:
            raise HtxValidationError("position_side 必须是 long、short 或 both")
        body = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode or self.config.margin_mode,
                "position_side": position_side,
                "client_order_id": _client_order_id(client_order_id),
            }
        )
        payload = await self._request_json(
            "POST", "/v5/trade/position", body=body, private=True, kind="trade"
        )
        return HtxPlaceOrderResult.from_api(as_mapping(payload.get("data")))

    # ------------------------------------------------------------------
    # 杠杆、持仓模式与风险限额
    # ------------------------------------------------------------------
    async def get_leverage(
        self,
        *,
        contract_code: str | None = None,
        margin_mode: str | None = None,
        position_side: str | None = None,
    ) -> list[HtxLeverage]:
        """查询杠杆设置。

        Args:
            contract_code: 可选合约代码过滤条件。
            margin_mode: 可选保证金模式过滤条件。
            position_side: 可选持仓方向过滤条件。

        Returns:
            杠杆设置列表。
        """
        params = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode,
                "position_side": position_side,
            }
        )
        payload = await self._request_json(
            "GET", "/v5/position/lever", params=params, private=True, kind="read"
        )
        return [HtxLeverage.from_api(as_mapping(item)) for item in as_sequence(payload.get("data"))]

    async def set_leverage(
        self,
        *,
        contract_code: str,
        lever_rate: int,
        margin_mode: str | None = None,
        position_side: str | None = None,
    ) -> HtxLeverage:
        """设置杠杆。

        Args:
            contract_code: 合约代码。
            lever_rate: 目标杠杆倍数，必须大于 0。
            margin_mode: 保证金模式；未提供时使用配置默认值。
            position_side: 持仓方向。

        Returns:
            设置后的杠杆信息。

        Raises:
            HtxValidationError: 杠杆倍数不是正数。
        """
        if lever_rate <= 0:
            raise HtxValidationError("lever_rate 必须大于 0")
        body = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode or self.config.margin_mode,
                "lever_rate": lever_rate,
                "position_side": position_side,
            }
        )
        payload = await self._request_json(
            "POST", "/v5/position/lever", body=body, private=True, kind="trade"
        )
        return HtxLeverage.from_api(as_mapping(payload.get("data")))

    async def get_position_mode(self) -> HtxPositionMode:
        """查询持仓模式。"""
        payload = await self._request_json("GET", "/v5/position/mode", private=True, kind="read")
        return HtxPositionMode.from_api(as_mapping(payload.get("data")))

    async def set_position_mode(self, position_mode: str) -> HtxPositionMode:
        """设置持仓模式。

        Args:
            position_mode: ``single_side`` 或 ``dual_side``。

        Returns:
            设置后的持仓模式。

        Raises:
            HtxValidationError: 持仓模式取值非法。
        """
        if position_mode not in {"single_side", "dual_side"}:
            raise HtxValidationError("position_mode 必须是 single_side 或 dual_side")
        payload = await self._request_json(
            "POST",
            "/v5/position/mode",
            body={"position_mode": position_mode},
            private=True,
            kind="trade",
        )
        return HtxPositionMode.from_api(as_mapping(payload.get("data")))

    async def get_risk_limits(
        self,
        *,
        contract_code: str | None = None,
        margin_mode: str | None = None,
        position_side: str | None = None,
    ) -> list[HtxRiskLimit]:
        """查询当前风险限额。

        Args:
            contract_code: 可选合约代码过滤条件。
            margin_mode: 可选保证金模式过滤条件。
            position_side: 可选持仓方向过滤条件。

        Returns:
            当前风险限额列表。
        """
        params = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode,
                "position_side": position_side,
            }
        )
        payload = await self._request_json(
            "GET", "/v5/position/risk/limit", params=params, private=True, kind="read"
        )
        return [
            HtxRiskLimit.from_api(as_mapping(item)) for item in as_sequence(payload.get("data"))
        ]

    async def get_risk_limit_tiers(
        self,
        contract_code: str,
        *,
        margin_mode: str | None = None,
    ) -> list[HtxRiskLimit]:
        """查询风险限额档位。

        Args:
            contract_code: 合约代码。
            margin_mode: 可选保证金模式过滤条件。

        Returns:
            风险限额档位列表。
        """
        params = _compact({"contract_code": contract_code, "margin_mode": margin_mode})
        payload = await self._request_json(
            "GET", "/v5/position/risk/limit_tier", params=params, private=True, kind="read"
        )
        return [
            HtxRiskLimit.from_api(as_mapping(item)) for item in as_sequence(payload.get("data"))
        ]

    # ------------------------------------------------------------------
    # 连接与权限检查
    # ------------------------------------------------------------------
    async def connectivity_test(self) -> HtxConnectivityResult:
        """检查 REST 连通性；配置了凭证时同时检查私有余额接口。"""
        checks: list[HtxEndpointCheck] = []
        server_time: int | None = None
        rest_ok = False

        started = time.perf_counter()
        try:
            server_time = await self.get_server_time()
            rest_ok = server_time > 0
            checks.append(
                HtxEndpointCheck(
                    name="server_time",
                    ok=rest_ok,
                    detail=f"server_time={server_time}",
                    latency_ms=int((time.perf_counter() - started) * 1000),
                )
            )
        except Exception as exc:
            checks.append(HtxEndpointCheck("server_time", False, str(exc)))

        if self.config.has_credentials:
            started = time.perf_counter()
            try:
                balance = await self.get_balance()
                checks.append(
                    HtxEndpointCheck(
                        name="account_balance",
                        ok=True,
                        detail=f"equity={balance.equity}",
                        latency_ms=int((time.perf_counter() - started) * 1000),
                    )
                )
            except Exception as exc:
                checks.append(HtxEndpointCheck("account_balance", False, str(exc)))

        return HtxConnectivityResult(
            rest_ok=rest_ok,
            credentials_configured=self.config.has_credentials,
            demo=self.config.demo,
            server_time_ms=server_time,
            checks=tuple(checks),
        )

    async def check_permissions(self) -> HtxPermissionCheck:
        """检查读权限（账户/持仓/订单）。

        交易权限无法在不产生真实订单的情况下验证，因此不自动试探。
        """
        if not self.config.has_credentials:
            return HtxPermissionCheck(
                account_read=False,
                position_read=False,
                order_read=False,
                trade_unknown=True,
                errors=("未配置 HTX API Key/Secret",),
            )
        errors: list[str] = []
        account_read = await self._probe("账户余额", self.get_balance, errors)
        position_read = await self._probe("持仓", self.get_positions, errors)
        order_read = await self._probe("未完成订单", self.get_open_orders, errors)
        return HtxPermissionCheck(
            account_read=account_read,
            position_read=position_read,
            order_read=order_read,
            trade_unknown=True,
            errors=tuple(errors),
        )

    async def _probe(
        self,
        name: str,
        call: Callable[..., Awaitable[object]],
        errors: list[str],
    ) -> bool:
        """执行一次权限探测并收集错误信息。

        Args:
            name: 探测项名称，用于错误信息。
            call: 无参异步探测函数。
            errors: 错误信息收集列表，会被原地追加。

        Returns:
            探测成功返回 True，捕获到异常返回 False。
        """
        try:
            await call()
            return True
        except Exception as exc:
            errors.append(f"{name}: {exc}")
            return False

    def _require_trading(self) -> None:
        """确认交易开关已开启且凭证齐全。

        Raises:
            HtxTradingDisabledError: 交易开关未开启。
            HtxConfigError: API Key 或 Secret 未配置。
        """
        if not self.config.trading_enabled:
            raise HtxTradingDisabledError(
                "HTX 交易开关未开启；请在交易所管理中启用允许交易并确认使用模拟盘"
            )
        self.config.require_credentials()


def _client_order_id(value: str | int | None) -> str | None:
    """校验 client_order_id 范围 [1, 9223372036854775807]。"""
    if value is None:
        return None
    try:
        number = int(str(value))
    except ValueError as exc:
        raise HtxValidationError("client_order_id 必须是整数") from exc
    if not 1 <= number <= 9223372036854775807:
        raise HtxValidationError("client_order_id 必须在 [1, 9223372036854775807] 之间")
    return str(number)


def _validate_trigger_type(value: str | None, field: str) -> None:
    """校验止盈止损触发类型。

    Args:
        value: 触发类型；None 表示未设置。
        field: 字段名，用于生成错误信息。

    Raises:
        HtxValidationError: 触发类型不在允许范围内。
    """
    if value is None:
        return
    if value not in {"market", "limit", "optimal_5", "optimal_10", "optimal_20"}:
        raise HtxValidationError(
            f"{field} 必须是 market、limit、optimal_5、optimal_10 或 optimal_20"
        )


def _validate_trigger_price_type(value: str | None, field: str) -> None:
    """校验止盈止损触发价格类型。

    Args:
        value: 触发价格类型；None 表示未设置。
        field: 字段名，用于生成错误信息。

    Raises:
        HtxValidationError: 触发价格类型不是 ``last`` 或 ``mark``。
    """
    if value is None:
        return
    if value not in {"last", "mark"}:
        raise HtxValidationError(f"{field} 必须是 last 或 mark")


def _ticker_from_tick(symbol: str, tick: Mapping[str, Any]) -> Ticker:
    """把 HTX 响应中的 ``tick`` 解析为行情快照。

    Args:
        symbol: 合约代码。
        tick: HTX 响应中的 tick 对象。

    Returns:
        行情快照。
    """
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


__all__ = [
    "KLINE_PERIODS",
    "HtxConnectivityResult",
    "HtxEndpointCheck",
    "HtxPermissionCheck",
    "HtxRestClient",
    "normalize_kline_period",
]
