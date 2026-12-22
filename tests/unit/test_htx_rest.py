"""HTX REST 客户端测试（全部使用 MockTransport，不需要真实凭证）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any
from urllib.parse import quote, urlencode

import httpx
import pytest

from astra_trade.backend.modules.exchange.adapters.htx.client.rest import (
    HtxRestClient,
    normalize_kline_period,
)
from astra_trade.backend.modules.exchange.adapters.htx.common.config import HtxConfig
from astra_trade.backend.modules.exchange.adapters.htx.common.errors import (
    HtxAuthError,
    HtxPermissionError,
    HtxProtocolError,
    HtxRateLimitError,
    HtxTradingDisabledError,
    HtxTransportError,
    HtxValidationError,
)
from astra_trade.backend.modules.exchange.adapters.htx.common.rate_limit import HtxRateLimiter
from astra_trade.backend.modules.exchange.adapters.htx.common.symbols import HtxContract

Handler = Callable[[httpx.Request], httpx.Response]

BTC_CONTRACT = {
    "symbol": "BTC",
    "contract_code": "BTC-USDT",
    "contract_size": 0.001,
    "price_tick": 0.1,
    "contract_status": 1,
    "support_margin_mode": "all",
    "business_type": "swap",
}

BALANCE_DATA = {
    "state": "normal",
    "equity": "100.5",
    "available_margin": "80",
    "profit_unreal": "1.5",
    "initial_margin": "20",
    "maintenance_margin": "2",
    "created_time": 1700000000000,
    "updated_time": 1700000001000,
    "details": [
        {
            "currency": "USDT",
            "equity": "100.5",
            "available": "80",
            "withdraw_available": "70",
            "profit_unreal": "1.5",
            "initial_margin": "20",
            "maintenance_margin": "2",
            "isolated_equity": "0",
        }
    ],
}


def build_config(**overrides: Any) -> HtxConfig:
    """构造测试用 HTX 配置，并允许按需覆盖默认值。

    Args:
        **overrides: 覆盖默认配置的字段值。

    Returns:
        带测试凭证且关闭限频的 HTX 配置。
    """
    values: dict[str, Any] = {
        "api_key": "test-key",
        "api_secret": "test-secret",
        "rest_host": "https://api.btcgateway.pro",
        "trading_enabled": True,
        "rate_limit_enabled": False,
        "max_retries": 1,
        "retry_backoff_seconds": 0.0,
    }
    values.update(overrides)
    return HtxConfig(**values)


async def no_sleep(_: float) -> None:
    """替代真实休眠，供重试逻辑在测试中立即返回。

    Args:
        _: 本应休眠的秒数，此处忽略。
    """
    return None


def independent_signature(
    secret: str,
    method: str,
    host: str,
    path: str,
    params: dict[str, str],
) -> str:
    """独立计算签名，避免测试直接复用被测实现。

    Args:
        secret: 用于 HMAC-SHA256 计算的密钥。
        method: HTTP 方法。
        host: 请求主机名。
        path: 请求路径。
        params: 待签名的查询参数，已有的 Signature 会被忽略。

    Returns:
        Base64 编码后的签名值。
    """
    items = sorted((key, value) for key, value in params.items() if key != "Signature")
    query = urlencode(items, quote_via=quote, safe="")
    payload = "\n".join([method.upper(), host.lower(), path, query])
    return base64.b64encode(
        hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()
    ).decode()


def assert_signed_request(
    request: httpx.Request,
    *,
    method: str,
    path: str,
    secret: str,
) -> dict[str, str]:
    """断言请求已正确签名，并返回去掉签名后的查询参数。

    Args:
        request: 被 MockTransport 捕获的 HTTP 请求。
        method: 期望的 HTTP 方法。
        path: 期望的请求路径。
        secret: 用于独立复算签名的密钥。

    Returns:
        请求中除 Signature 之外的查询参数。
    """
    assert request.method == method
    assert request.url.path == path
    params = dict(request.url.params)
    assert params["SignatureMethod"] == "HmacSHA256"
    assert params["SignatureVersion"] == "2"
    assert params["AccessKeyId"] == "test-key"
    signature = params.pop("Signature")
    assert signature == independent_signature(secret, method, request.url.host, path, params)
    return params


def make_client(
    handler: Handler,
    *,
    config: HtxConfig | None = None,
) -> tuple[HtxRestClient, httpx.AsyncClient]:
    """基于 MockTransport 创建 REST 客户端及其底层 HTTP 客户端。

    Args:
        handler: 处理模拟请求并返回响应的回调。
        config: 可选的 HTX 配置，未提供时使用默认测试配置。

    Returns:
        REST 客户端与需要由调用方关闭的异步 HTTP 客户端。
    """
    client_config = config or build_config()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    limiter = HtxRateLimiter(client_config, enabled=False)
    rest = HtxRestClient(
        client_config,
        http_client=http_client,
        limiter=limiter,
        sleep=no_sleep,
        time_provider=lambda: 1_800_000_000.0,
    )
    return rest, http_client


def json_response(payload: object, status: int = 200) -> httpx.Response:
    """把 Python 对象序列化为 JSON 响应。

    Args:
        payload: 需要序列化的响应体。
        status: HTTP 状态码，默认为 200。

    Returns:
        带 JSON 内容类型头的 HTTP 响应。
    """
    return httpx.Response(
        status, content=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
    )


def test_normalize_period() -> None:
    """验证 K 线周期别名转换为 HTX 格式，非法周期抛出校验错误。"""
    assert normalize_kline_period("15m") == "15min"
    assert normalize_kline_period("1h") == "60min"
    assert normalize_kline_period("4h") == "4hour"
    assert normalize_kline_period("1M") == "1mon"
    with pytest.raises(HtxValidationError):
        normalize_kline_period("7m")


async def test_get_symbols() -> None:
    """验证交易对接口返回的合约信息被转换为带精度和最小下单量的交易对。"""

    def handler(request: httpx.Request) -> httpx.Response:
        """返回测试预设的 HTTP 响应。

        Args:
            request: httpx 发出的请求，可用于断言路径与参数。

        Returns:
            测试预设的状态码与 JSON 响应。
        """
        assert request.url.path == "/linear-swap-api/v1/swap_contract_info"
        return json_response({"status": "ok", "ts": 1, "data": [BTC_CONTRACT]})

    rest, http = make_client(handler)
    try:
        symbols = await rest.get_symbols()
        assert len(symbols) == 1
        assert symbols[0].symbol == "BTC-USDT"
        assert symbols[0].price_precision == 1
        assert symbols[0].min_order_amount == Decimal("1")
    finally:
        await http.aclose()


async def test_get_ticker() -> None:
    """验证行情接口解析最新价、24 小时涨跌幅、成交量与时间戳。"""

    def handler(request: httpx.Request) -> httpx.Response:
        """返回测试预设的 HTTP 响应。

        Args:
            request: httpx 发出的请求，可用于断言路径与参数。

        Returns:
            测试预设的状态码与 JSON 响应。
        """
        assert request.url.path == "/linear-swap-ex/market/detail/merged"
        assert request.url.params["contract_code"] == "BTC-USDT"
        return json_response(
            {
                "ch": "market.BTC-USDT.detail.merged",
                "status": "ok",
                "tick": {
                    "open": "100",
                    "close": "110",
                    "high": "120",
                    "low": "90",
                    "amount": "5",
                    "vol": "5000",
                    "ts": 1700000000000,
                },
            }
        )

    rest, http = make_client(handler)
    try:
        ticker = await rest.get_ticker("BTC-USDT")
        assert ticker.last_price == Decimal("110")
        assert ticker.change_percent_24h == Decimal("10")
        assert ticker.volume_24h == Decimal("5")
        assert ticker.timestamp_ms == 1700000000000
    finally:
        await http.aclose()


async def test_get_tickers_filters_local_snapshot() -> None:
    """验证批量行情拉取全市场快照后在本地过滤，并复用单合约解析规则。"""

    def handler(request: httpx.Request) -> httpx.Response:
        """返回测试预设的 HTTP 响应。

        Args:
            request: httpx 发出的请求，可用于断言路径与参数。

        Returns:
            测试预设的状态码与 JSON 响应。
        """
        assert request.url.path == "/linear-swap-ex/market/detail/batch_merged"
        # HTX 不接受多个 contract_code，因此不携带该参数。
        assert "contract_code" not in request.url.params
        return json_response(
            {
                "status": "ok",
                "ts": 1700000000000,
                "ticks": [
                    {
                        "contract_code": "BTC-USDT",
                        "open": "100",
                        "close": "110",
                        "amount": "5",
                        "vol": "5000",
                        "ts": 1700000000000,
                    },
                    {
                        "contract_code": "ETH-USDT",
                        "open": "200",
                        "close": "190",
                        "amount": "8",
                        "vol": "8000",
                        "ts": 1700000000001,
                    },
                ],
            }
        )

    rest, http = make_client(handler)
    try:
        wanted = await rest.get_tickers(["btc-usdt"])
        assert set(wanted) == {"BTC-USDT"}
        assert wanted["BTC-USDT"].last_price == Decimal("110")
        assert wanted["BTC-USDT"].change_percent_24h == Decimal("10")
        assert wanted["BTC-USDT"].volume_24h == Decimal("5")

        everything = await rest.get_tickers()
        assert set(everything) == {"BTC-USDT", "ETH-USDT"}
        assert everything["ETH-USDT"].last_price == Decimal("190")
        assert everything["ETH-USDT"].change_percent_24h == Decimal("-5")
    finally:
        await http.aclose()


async def test_get_klines_marks_completed_candles() -> None:
    """验证 K 线请求参数与解析结果，并标记历史 K 线为已完成。"""

    def handler(request: httpx.Request) -> httpx.Response:
        """返回测试预设的 HTTP 响应。

        Args:
            request: httpx 发出的请求，可用于断言路径与参数。

        Returns:
            测试预设的状态码与 JSON 响应。
        """
        assert request.url.path == "/linear-swap-ex/market/history/kline"
        assert request.url.params["period"] == "15min"
        assert request.url.params["size"] == "2"
        return json_response(
            {
                "ch": "market.BTC-USDT.kline.15min",
                "status": "ok",
                "data": [
                    {
                        "id": 1796652000,
                        "open": 46604.4,
                        "close": 46609.7,
                        "high": 46758.7,
                        "low": 46533.4,
                        "amount": 90.392,
                        "vol": 90392,
                    },
                    {
                        "id": 1796652900,
                        "open": 46618.6,
                        "close": 46404.9,
                        "high": 46667.6,
                        "low": 46342.0,
                        "amount": 67.694,
                        "vol": 67694,
                    },
                ],
            }
        )

    rest, http = make_client(handler)
    try:
        candles = await rest.get_klines("BTC-USDT", "15m", limit=2)
        assert len(candles) == 2
        assert candles[0].open_time_ms == 1796652000000
        assert candles[0].close == Decimal("46609.7")
        assert candles[0].volume == Decimal("90.392")
        assert all(candle.closed for candle in candles)
    finally:
        await http.aclose()


async def test_get_balance_signs_get_query() -> None:
    """验证余额查询以 GET 签名发送，且响应被解析为账户余额。"""
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """返回测试预设的 HTTP 响应。

        Args:
            request: httpx 发出的请求，可用于断言路径与参数。

        Returns:
            测试预设的状态码与 JSON 响应。
        """
        captured.append(request)
        assert_signed_request(
            request, method="GET", path="/v5/account/balance", secret="test-secret"
        )
        return json_response({"code": 200, "message": "Success", "data": BALANCE_DATA})

    rest, http = make_client(handler)
    try:
        balance = await rest.get_balance()
        assert balance.equity == Decimal("100.5")
        assert balance.available_for("USDT") == Decimal("80")
        assert len(captured) == 1
    finally:
        await http.aclose()


async def test_place_order_normalizes_and_signs_auth_only() -> None:
    """验证限价单规整价格与数量，业务参数走 JSON Body，查询串仅含鉴权字段。"""
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        """返回测试预设的 HTTP 响应。

        Args:
            request: httpx 发出的请求，可用于断言路径与参数。

        Returns:
            测试预设的状态码与 JSON 响应。
        """
        params = assert_signed_request(
            request, method="POST", path="/v5/trade/order", secret="test-secret"
        )
        captured["query"] = params
        captured["body"] = json.loads(request.content)
        return json_response(
            {
                "code": 200,
                "message": "Success",
                "data": {"order_id": "123", "client_order_id": "456"},
            }
        )

    rest, http = make_client(handler)
    try:
        result = await rest.place_order(
            contract_code="BTC-USDT",
            side="buy",
            order_type="limit",
            volume=Decimal("2.8"),
            price=Decimal("46387.94"),
            client_order_id="456",
            contract=HtxContract.from_api(BTC_CONTRACT),
        )
        assert result.order_id == "123"
        assert result.client_order_id == "456"
        # POST 的查询串只包含鉴权参数，业务参数在 JSON Body。
        assert set(captured["query"]) == {
            "AccessKeyId",
            "SignatureMethod",
            "SignatureVersion",
            "Timestamp",
        }
        body = captured["body"]
        assert body["price"] == "46387.9"
        assert body["volume"] == "2"
        assert body["margin_mode"] == "cross"
        assert body["reduce_only"] == 0
        assert body["client_order_id"] == "456"
    finally:
        await http.aclose()


async def test_place_market_order_uses_price_match() -> None:
    """验证市价单不发送价格字段，并通过 price_match 指定成交价格类型。"""
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        """返回测试预设的 HTTP 响应。

        Args:
            request: httpx 发出的请求，可用于断言路径与参数。

        Returns:
            测试预设的状态码与 JSON 响应。
        """
        captured["body"] = json.loads(request.content)
        return json_response({"code": 200, "data": {"order_id": "1"}})

    rest, http = make_client(handler)
    try:
        await rest.place_order(
            contract_code="BTC-USDT",
            side="sell",
            order_type="market",
            volume=Decimal("1.9"),
            price_match="opponent",
            contract=HtxContract.from_api(BTC_CONTRACT),
        )
        assert "price" not in captured["body"]
        assert captured["body"]["volume"] == "1"
        assert captured["body"]["price_match"] == "opponent"
    finally:
        await http.aclose()


async def test_place_order_aligns_stop_loss_trigger_price() -> None:
    """止损触发价按合约 tick 对齐，避免 HTX 1069 Invalid price。"""
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        """捕获请求体。"""
        captured["body"] = json.loads(request.content)
        return json_response({"code": 200, "data": {"order_id": "1"}})

    rest, http = make_client(handler)
    try:
        await rest.place_order(
            contract_code="BTC-USDT",
            side="buy",
            order_type="market",
            volume=Decimal("1"),
            price_match="opponent",
            sl_trigger_price=Decimal("49491.400000000002969484"),
            contract=HtxContract.from_api(BTC_CONTRACT),
        )

        assert captured["body"]["sl_trigger_price"] == "49491.4"
    finally:
        await http.aclose()


async def test_place_order_requires_trading_enabled() -> None:
    """验证未开启交易开关时下单会被拒绝。"""
    rest, http = make_client(
        lambda request: json_response({"code": 200, "data": {}}),
        config=build_config(trading_enabled=False),
    )
    try:
        with pytest.raises(HtxTradingDisabledError):
            await rest.place_order(
                contract_code="BTC-USDT",
                side="buy",
                order_type="market",
                volume=Decimal("1"),
            )
    finally:
        await http.aclose()


async def test_place_order_rejects_market_with_price() -> None:
    """验证市价单同时携带价格时抛出参数校验错误。"""
    rest, http = make_client(lambda request: json_response({"code": 200, "data": {}}))
    try:
        with pytest.raises(HtxValidationError):
            await rest.place_order(
                contract_code="BTC-USDT",
                side="buy",
                order_type="market",
                volume=Decimal("1"),
                price=Decimal("100"),
                contract=HtxContract.from_api(BTC_CONTRACT),
            )
    finally:
        await http.aclose()


async def test_api_error_mapping() -> None:
    """验证不同 API 错误码被映射为对应的异常类型。"""
    cases = [
        ({"code": 401, "message": "Incorrect Access key"}, HtxAuthError),
        ({"code": 403, "message": "No permission"}, HtxPermissionError),
        ({"code": 429, "message": "rate limit"}, HtxRateLimitError),
    ]
    for payload, expected in cases:
        rest, http = make_client(lambda request, payload=payload: json_response(payload))
        try:
            with pytest.raises(expected):
                await rest.get_balance()
        finally:
            await http.aclose()


async def test_get_retries_on_server_error() -> None:
    """验证 GET 请求遇到服务端错误后自动重试并最终成功。"""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        """返回测试预设的 HTTP 响应。

        Args:
            request: httpx 发出的请求，可用于断言路径与参数。

        Returns:
            测试预设的状态码与 JSON 响应。
        """
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(500, text="boom")
        return json_response({"status": "ok", "ts": 123})

    rest, http = make_client(handler)
    try:
        assert await rest.get_server_time() == 123
        assert calls == 2
    finally:
        await http.aclose()


async def test_post_is_not_retried() -> None:
    """验证 POST 请求遇到服务端错误不会重试，并抛出传输错误。"""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        """返回测试预设的 HTTP 响应。

        Args:
            request: httpx 发出的请求，可用于断言路径与参数。

        Returns:
            测试预设的状态码与 JSON 响应。
        """
        nonlocal calls
        calls += 1
        return httpx.Response(500, text="boom")

    rest, http = make_client(handler)
    try:
        with pytest.raises(HtxTransportError):
            await rest.set_position_mode("single_side")
        assert calls == 1
    finally:
        await http.aclose()


async def test_invalid_json_raises_protocol_error() -> None:
    """验证响应体不是合法 JSON 时抛出协议错误。"""

    def handler(request: httpx.Request) -> httpx.Response:
        """返回测试预设的 HTTP 响应。

        Args:
            request: httpx 发出的请求，可用于断言路径与参数。

        Returns:
            测试预设的状态码与 JSON 响应。
        """
        return httpx.Response(200, text="<html>not json</html>")

    rest, http = make_client(handler)
    try:
        with pytest.raises(HtxProtocolError):
            await rest.get_server_time()
    finally:
        await http.aclose()


async def test_cancel_and_cancel_all_parsing() -> None:
    """验证单笔撤单与全部撤单响应的成功和失败结果解析。"""
    responses = [
        {"code": 200, "data": {"order_id": "123", "client_order_id": "456"}},
        {
            "code": 200,
            "data": [
                {"order_id": "1", "code": 200, "message": "Success"},
                {"order_id": "2", "code": 1032, "message": "order not exist"},
            ],
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        """返回测试预设的 HTTP 响应。

        Args:
            request: httpx 发出的请求，可用于断言路径与参数。

        Returns:
            测试预设的状态码与 JSON 响应。
        """
        return json_response(responses.pop(0))

    rest, http = make_client(handler)
    try:
        cancelled = await rest.cancel_order(contract_code="BTC-USDT", order_id="123")
        assert cancelled.successes == ("123",)
        assert cancelled.failures == ()

        all_cancelled = await rest.cancel_all_orders(contract_code="BTC-USDT")
        assert all_cancelled.successes == ("1",)
        assert all_cancelled.failures[0].order_id == "2"
    finally:
        await http.aclose()


async def test_get_positions_and_order_details() -> None:
    """验证持仓与订单详情接口分别解析为对应模型。"""

    def handler(request: httpx.Request) -> httpx.Response:
        """返回测试预设的 HTTP 响应。

        Args:
            request: httpx 发出的请求，可用于断言路径与参数。

        Returns:
            测试预设的状态码与 JSON 响应。
        """
        if request.url.path == "/v5/trade/position/opens":
            return json_response(
                {
                    "code": 200,
                    "data": [
                        {
                            "contract_code": "BTC-USDT",
                            "position_side": "both",
                            "direction": "buy",
                            "margin_mode": "cross",
                            "open_avg_price": "100",
                            "volume": "1",
                            "available": "1",
                            "lever_rate": 10,
                            "initial_margin": "10",
                            "maintenance_margin": "1",
                            "profit_unreal": "0",
                            "profit_rate": "0",
                            "margin_rate": "0.1",
                        }
                    ],
                }
            )
        if request.url.path == "/v5/trade/order/details":
            return json_response(
                {
                    "code": 200,
                    "data": {
                        "order_id": "1",
                        "contract_code": "BTC-USDT",
                        "volume": "1",
                        "price": "100",
                        "trades": [{"trade_id": "9", "order_id": "1", "trade_price": "100"}],
                    },
                }
            )
        raise AssertionError(request.url.path)

    rest, http = make_client(handler)
    try:
        positions = await rest.get_positions("BTC-USDT")
        assert len(positions) == 1
        assert positions[0].contract_code == "BTC-USDT"

        detail = await rest.get_order_details(order_id="1")
        assert detail.order.order_id == "1"
        assert detail.fills[0].trade_id == "9"
    finally:
        await http.aclose()


async def test_connectivity_and_permissions() -> None:
    """验证连通性检查返回服务器时间，权限检查在只读通过时标记交易权限未知。"""

    def handler(request: httpx.Request) -> httpx.Response:
        """返回测试预设的 HTTP 响应。

        Args:
            request: httpx 发出的请求，可用于断言路径与参数。

        Returns:
            测试预设的状态码与 JSON 响应。
        """
        if request.url.path == "/api/v1/timestamp":
            return json_response({"status": "ok", "ts": 1700000000000})
        if request.url.path == "/v5/account/balance":
            return json_response({"code": 200, "data": BALANCE_DATA})
        if request.url.path == "/v5/trade/position/opens":
            return json_response({"code": 200, "data": []})
        if request.url.path == "/v5/trade/order/opens":
            return json_response({"code": 200, "data": []})
        raise AssertionError(request.url.path)

    rest, http = make_client(handler)
    try:
        connectivity = await rest.connectivity_test()
        assert connectivity.ok
        assert connectivity.server_time_ms == 1700000000000
        assert [check.name for check in connectivity.checks] == [
            "server_time",
            "account_balance",
        ]

        permissions = await rest.check_permissions()
        assert permissions.read_ok
        assert permissions.trade_unknown
        assert permissions.errors == ()
    finally:
        await http.aclose()


async def test_rest_client_ignores_system_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """回归：代理环境残留不得把死代理烧进 REST 传输层。

    代理软件退出后 trust_env=True 会让所有 REST 请求 ConnectError，
    而不走代理的 WS 仍正常，造成“列表有行情、K 线全挂”的割裂现象。
    """
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    rest = HtxRestClient(build_config())
    try:
        assert rest._client._mounts == {}
    finally:
        await rest.aclose()
