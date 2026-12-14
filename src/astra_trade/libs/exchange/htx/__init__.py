"""HTX 交易所实现，按功能划分为三个子包。

* :mod:`.transport`：配置、签名、限频、REST/WebSocket 客户端与协议模型；
* :mod:`.market`：公共行情数据源与行情提供者（实盘与模拟账户共用）；
* :mod:`.trading`：实盘交易适配器与交易会话。

顶层重新导出传输层与协议模型，保持既有调用方不必关心子包划分。
"""

from astra_trade.libs.exchange.htx.transport.auth import (
    redact_auth_params,
    sign,
    signed_query,
    ws_auth_payload,
)
from astra_trade.libs.exchange.htx.transport.config import HtxConfig
from astra_trade.libs.exchange.htx.transport.errors import (
    HtxApiError,
    HtxAuthError,
    HtxConfigError,
    HtxError,
    HtxPermissionError,
    HtxProtocolError,
    HtxRateLimitError,
    HtxTradingDisabledError,
    HtxTransportError,
    HtxValidationError,
)
from astra_trade.libs.exchange.htx.transport.models import (
    HtxAccountBalance,
    HtxAssetMode,
    HtxCancelResult,
    HtxFill,
    HtxLeverage,
    HtxOrder,
    HtxOrderDetail,
    HtxPlaceOrderResult,
    HtxPosition,
    HtxPositionMode,
    HtxRiskLimit,
)
from astra_trade.libs.exchange.htx.transport.rest import HtxRestClient
from astra_trade.libs.exchange.htx.transport.symbols import HtxContract, HtxSymbolCache
from astra_trade.libs.exchange.htx.transport.ws import (
    HtxWebSocketClient,
    HtxWsMessage,
    depth_topic,
    kline_topic,
    ticker_topic,
    trade_topic,
)

__all__ = [
    "HtxAccountBalance",
    "HtxApiError",
    "HtxAssetMode",
    "HtxAuthError",
    "HtxCancelResult",
    "HtxConfig",
    "HtxConfigError",
    "HtxContract",
    "HtxError",
    "HtxFill",
    "HtxLeverage",
    "HtxOrder",
    "HtxOrderDetail",
    "HtxPermissionError",
    "HtxPlaceOrderResult",
    "HtxPosition",
    "HtxPositionMode",
    "HtxProtocolError",
    "HtxRateLimitError",
    "HtxRestClient",
    "HtxRiskLimit",
    "HtxSymbolCache",
    "HtxTradingDisabledError",
    "HtxTransportError",
    "HtxValidationError",
    "HtxWebSocketClient",
    "HtxWsMessage",
    "depth_topic",
    "kline_topic",
    "redact_auth_params",
    "sign",
    "signed_query",
    "ticker_topic",
    "trade_topic",
    "ws_auth_payload",
]
