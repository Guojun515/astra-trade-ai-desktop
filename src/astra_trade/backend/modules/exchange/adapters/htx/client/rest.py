"""HTX REST 客户端（按职责拆分为行情/账户/交易三个混入）。

覆盖两类接口：
- 行情：旧版 ``/linear-swap-api/v1``、``/linear-swap-ex/market`` 与 V5 公共行情；
- 账户/交易：V5 私有接口 ``/v5/...``，使用查询串签名。
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import httpx
import structlog

from astra_trade.backend.modules.exchange.adapters.htx.client.rest_account import (
    HtxConnectivityResult,
    HtxEndpointCheck,
    HtxPermissionCheck,
    HtxRestAccountMixin,
)
from astra_trade.backend.modules.exchange.adapters.htx.client.rest_market import (
    KLINE_PERIODS,
    HtxRestMarketMixin,
    normalize_kline_period,
)
from astra_trade.backend.modules.exchange.adapters.htx.client.rest_trade import (
    HtxRestTradeMixin,
)
from astra_trade.backend.modules.exchange.adapters.htx.common import (
    HtxConfig,
    HtxProtocolError,
    HtxRateLimiter,
    HtxSymbolCache,
    HtxTradingDisabledError,
    HtxTransportError,
    RateLimitKind,
    encode_params,
    ensure_success,
    redact_auth_params,
    signed_query,
)

logger = structlog.get_logger(__name__)

Sleeper = Callable[[float], Awaitable[None]]
TimeProvider = Callable[[], float]


class HtxRestClient(HtxRestMarketMixin, HtxRestAccountMixin, HtxRestTradeMixin):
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
        """初始化 REST 客户端与内部限频、缓存。"""
        self.config = config or HtxConfig.from_settings()
        self.config.validate()
        # trust_env=False：不继承系统/进程代理，避免代理软件退出后残留地址导致 REST 断连。
        self._client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(self.config.request_timeout_seconds),
            trust_env=False,
        )
        self._owns_client = http_client is None
        self._limiter = limiter or HtxRateLimiter(self.config)
        self._symbols = HtxSymbolCache()
        self._sleep = sleep
        self._time = time_provider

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

    def _url(self, path: str) -> str:
        """拼接完整的 REST 请求地址。"""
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
        """发送请求并校验 HTX 响应（GET 默认重试，交易 POST 默认不重试）。"""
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

        raise last_error or HtxTransportError(f"HTX 请求失败 {upper_method} {path}")

    @staticmethod
    def _error_from_response(
        response: httpx.Response,
        path: str,
        request_id: str,
    ) -> Exception | None:
        """尝试从 HTTP 错误响应中解析 HTX 错误码。"""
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

    def _require_trading(self) -> None:
        """确认交易开关已开启且凭证齐全。"""
        if not self.config.trading_enabled:
            raise HtxTradingDisabledError(
                "HTX 交易开关未开启；请在交易所管理中启用允许交易并确认使用模拟盘"
            )
        self.config.require_credentials()


__all__ = [
    "KLINE_PERIODS",
    "HtxConnectivityResult",
    "HtxEndpointCheck",
    "HtxPermissionCheck",
    "HtxRestClient",
    "normalize_kline_period",
]
