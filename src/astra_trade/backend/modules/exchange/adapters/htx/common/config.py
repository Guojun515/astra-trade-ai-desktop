"""HTX 交易所连接配置。

配置只描述连接方式与安全开关，不包含任何硬编码凭证。
所有字段都可以通过 ``ASTRA_HTX_*`` 环境变量覆盖，见 ``Settings``。
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

from astra_trade.backend.modules.exchange.adapters.htx.common.errors import HtxConfigError
from astra_trade.common.config import Settings, get_settings
from astra_trade.common.domain.account import ExchangeAccountConfig


@dataclass(frozen=True, slots=True)
class HtxConfig:
    """HTX USDT 本位永续合约连接配置。

    Attributes:
        api_key: API Key，仅用于签名，不得写入日志。
        api_secret: API Secret，仅用于签名，不得写入日志。
        rest_host: REST 根地址，例如 ``https://api.btcgateway.pro``。
        ws_public_url: 行情 WebSocket 地址。
        ws_private_url: V5 私有 WebSocket 地址。
        margin_mode: 默认保证金模式，``cross`` 或 ``isolated``。
        position_mode: 默认持仓模式，``single_side`` 或 ``dual_side``。
        trading_enabled: 是否允许下单/撤单；默认关闭。
        demo: 是否模拟盘 Key；仅用于提示，不改写官方域名。
        request_timeout_seconds: 单次 HTTP 请求超时。
        rate_limit_enabled: 是否启用本地限频。
        read_rate_limit: 私有读接口每周期上限。
        trade_rate_limit: 私有交易接口每周期上限。
        public_rate_limit: 公共接口每周期上限。
        rate_limit_period_seconds: 限频周期（秒）。
        max_retries: GET 请求最大重试次数（不含首次）。
        retry_backoff_seconds: 重试退避基数（秒）。
    """

    api_key: str = ""
    api_secret: str = ""
    rest_host: str = "https://api.btcgateway.pro"
    ws_public_url: str = "wss://api.btcgateway.pro/linear-swap-ws"
    ws_private_url: str = "wss://api.btcgateway.pro/ws/v5/notification"
    margin_mode: str = "cross"
    position_mode: str = "single_side"
    trading_enabled: bool = False
    demo: bool = False
    request_timeout_seconds: float = 10.0
    rate_limit_enabled: bool = True
    read_rate_limit: int = 72
    trade_rate_limit: int = 72
    public_rate_limit: int = 240
    rate_limit_period_seconds: float = 3.0
    max_retries: int = 2
    retry_backoff_seconds: float = 0.5

    @classmethod
    def from_settings(cls) -> HtxConfig:
        """从全局 ``Settings`` 构建配置。

        Returns:
            根据环境变量或 ``.env`` 生成的 HTX 连接配置。
        """
        settings = get_settings()
        return cls(
            api_key="",
            api_secret="",
            rest_host=settings.htx_rest_host,
            ws_public_url=settings.htx_ws_public_url,
            ws_private_url=settings.htx_ws_private_url,
            margin_mode=settings.htx_margin_mode,
            position_mode=settings.htx_position_mode,
            trading_enabled=False,
            demo=settings.htx_demo,
            request_timeout_seconds=settings.htx_request_timeout_seconds,
            rate_limit_enabled=settings.htx_rate_limit_enabled,
            read_rate_limit=settings.htx_read_rate_limit,
            trade_rate_limit=settings.htx_trade_rate_limit,
            public_rate_limit=settings.htx_public_rate_limit,
            rate_limit_period_seconds=settings.htx_rate_limit_period_seconds,
            max_retries=settings.htx_max_retries,
            retry_backoff_seconds=settings.htx_retry_backoff_seconds,
        )

    @property
    def rest_hostname(self) -> str:
        """REST 域名（小写、不含协议与端口），签名时必须使用。"""
        hostname = urlparse(self.rest_host).hostname
        if not hostname:
            raise HtxConfigError(f"无效的 HTX REST 地址: {self.rest_host!r}")
        return hostname.lower()

    @property
    def ws_private_hostname(self) -> str:
        """私有 WebSocket 域名，签名时必须使用。"""
        hostname = urlparse(self.ws_private_url).hostname
        if not hostname:
            raise HtxConfigError(f"无效的 HTX WebSocket 地址: {self.ws_private_url!r}")
        return hostname.lower()

    @property
    def ws_private_path(self) -> str:
        """私有 WebSocket 路径，签名时必须使用。"""
        path = urlparse(self.ws_private_url).path
        if not path:
            raise HtxConfigError(f"HTX WebSocket 地址缺少路径: {self.ws_private_url!r}")
        return path

    @property
    def has_credentials(self) -> bool:
        """是否同时配置了 Key 与 Secret。"""
        return bool(self.api_key and self.api_secret)

    def require_credentials(self) -> None:
        """校验私有接口所需凭证。

        Raises:
            HtxConfigError: API Key 或 Secret 未配置。
        """
        if not self.has_credentials:
            raise HtxConfigError("未配置 HTX API Key/Secret，请在交易所管理中为账户填写凭证")

    def validate(self) -> None:
        """校验配置取值范围，尽早暴露配置错误。

        Raises:
            HtxConfigError: 任一字段取值非法。
        """
        if self.margin_mode not in {"cross", "isolated"}:
            raise HtxConfigError("HTX margin_mode 必须是 cross 或 isolated")
        if self.position_mode not in {"single_side", "dual_side"}:
            raise HtxConfigError("HTX position_mode 必须是 single_side 或 dual_side")
        if self.request_timeout_seconds <= 0:
            raise HtxConfigError("HTX request_timeout_seconds 必须大于 0")
        if self.rate_limit_period_seconds <= 0:
            raise HtxConfigError("HTX rate_limit_period_seconds 必须大于 0")
        for name, value in (
            ("read_rate_limit", self.read_rate_limit),
            ("trade_rate_limit", self.trade_rate_limit),
            ("public_rate_limit", self.public_rate_limit),
            ("max_retries", self.max_retries),
        ):
            if value < 0:
                raise HtxConfigError(f"HTX {name} 不能为负数")
        # 提前触发 URL 解析，确保签名时不会拿到空域名。
        _ = self.rest_hostname, self.ws_private_hostname, self.ws_private_path


def build_htx_config(settings: Settings, config: ExchangeAccountConfig) -> HtxConfig:
    """把账户配置转换为 HTX 客户端配置；连接地址留空时回退系统设置。"""
    exchange = config.exchange
    return HtxConfig(
        api_key=exchange.api_key,
        api_secret=exchange.api_secret,
        rest_host=exchange.rest_host or settings.htx_rest_host,
        ws_public_url=exchange.ws_public_url or settings.htx_ws_public_url,
        ws_private_url=exchange.ws_private_url or settings.htx_ws_private_url,
        margin_mode=config.margin_mode or settings.htx_margin_mode,
        position_mode=config.position_mode or settings.htx_position_mode,
        trading_enabled=config.trading_enabled,
        demo=config.demo,
        request_timeout_seconds=exchange.request_timeout_seconds,
        rate_limit_enabled=exchange.rate_limit_enabled,
        read_rate_limit=exchange.read_rate_limit,
        trade_rate_limit=exchange.trade_rate_limit,
        public_rate_limit=exchange.public_rate_limit,
        rate_limit_period_seconds=exchange.rate_limit_period_seconds,
        max_retries=exchange.max_retries,
        retry_backoff_seconds=exchange.retry_backoff_seconds,
    )


__all__ = ["HtxConfig", "build_htx_config"]
