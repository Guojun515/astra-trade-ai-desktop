"""HTX 交易所实现，按功能划分为子包并暴露 Provider 注册入口。

* :mod:`.client`：REST/WebSocket 客户端与行情主题工具；
* :mod:`.common`：配置、签名、限频与协议模型；
* :mod:`.market`：公共行情数据源与行情提供者（实盘与模拟账户共用）；
* :mod:`.trading`：实盘交易适配器与交易会话；
* :mod:`.provider`：Provider 注册入口（行情提供者与实盘交易提供者）。

顶层重新导出客户端与协议模型，保持既有调用方不必关心子包划分。
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.exchange.adapters.htx.client import (
        HtxRestClient as HtxRestClient,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.client import (
        HtxWebSocketClient as HtxWebSocketClient,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.client import (
        HtxWsMessage as HtxWsMessage,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.client import depth_topic as depth_topic
    from astra_trade.backend.modules.exchange.adapters.htx.client import kline_topic as kline_topic
    from astra_trade.backend.modules.exchange.adapters.htx.client import (
        normalize_kline_period as normalize_kline_period,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.client import (
        ticker_topic as ticker_topic,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.client import trade_topic as trade_topic
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxAccountBalance as HtxAccountBalance,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import HtxApiError as HtxApiError
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxAssetMode as HtxAssetMode,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxAuthError as HtxAuthError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxCancelResult as HtxCancelResult,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import HtxConfig as HtxConfig
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxConfigError as HtxConfigError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import HtxContract as HtxContract
    from astra_trade.backend.modules.exchange.adapters.htx.common import HtxError as HtxError
    from astra_trade.backend.modules.exchange.adapters.htx.common import HtxFill as HtxFill
    from astra_trade.backend.modules.exchange.adapters.htx.common import HtxLeverage as HtxLeverage
    from astra_trade.backend.modules.exchange.adapters.htx.common import HtxOrder as HtxOrder
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxOrderDetail as HtxOrderDetail,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxPermissionError as HtxPermissionError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxPlaceOrderResult as HtxPlaceOrderResult,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import HtxPosition as HtxPosition
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxPositionMode as HtxPositionMode,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxProtocolError as HtxProtocolError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxRateLimitError as HtxRateLimitError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxRiskLimit as HtxRiskLimit,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxSymbolCache as HtxSymbolCache,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxTradingDisabledError as HtxTradingDisabledError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxTransportError as HtxTransportError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        HtxValidationError as HtxValidationError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        redact_auth_params as redact_auth_params,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import sign as sign
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        signed_query as signed_query,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common import (
        ws_auth_payload as ws_auth_payload,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.provider import (
        HtxLiveTradingProvider as HtxLiveTradingProvider,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.provider import (
        HtxMarketProvider as HtxMarketProvider,
    )

_EXPORT_MODULES: dict[str, str] = {
    "HtxAccountBalance": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxApiError": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxAssetMode": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxAuthError": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxCancelResult": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxConfig": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxConfigError": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxContract": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxError": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxFill": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxLeverage": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxLiveTradingProvider": "astra_trade.backend.modules.exchange.adapters.htx.provider",
    "HtxMarketProvider": "astra_trade.backend.modules.exchange.adapters.htx.provider",
    "HtxOrder": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxOrderDetail": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxPermissionError": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxPlaceOrderResult": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxPosition": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxPositionMode": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxProtocolError": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxRateLimitError": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxRestClient": "astra_trade.backend.modules.exchange.adapters.htx.client",
    "HtxRiskLimit": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxSymbolCache": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxTradingDisabledError": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxTransportError": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxValidationError": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "HtxWebSocketClient": "astra_trade.backend.modules.exchange.adapters.htx.client",
    "HtxWsMessage": "astra_trade.backend.modules.exchange.adapters.htx.client",
    "depth_topic": "astra_trade.backend.modules.exchange.adapters.htx.client",
    "kline_topic": "astra_trade.backend.modules.exchange.adapters.htx.client",
    "normalize_kline_period": "astra_trade.backend.modules.exchange.adapters.htx.client",
    "redact_auth_params": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "sign": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "signed_query": "astra_trade.backend.modules.exchange.adapters.htx.common",
    "ticker_topic": "astra_trade.backend.modules.exchange.adapters.htx.client",
    "trade_topic": "astra_trade.backend.modules.exchange.adapters.htx.client",
    "ws_auth_payload": "astra_trade.backend.modules.exchange.adapters.htx.common",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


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
    "HtxLiveTradingProvider",
    "HtxMarketProvider",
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
    "normalize_kline_period",
    "redact_auth_params",
    "sign",
    "signed_query",
    "ticker_topic",
    "trade_topic",
    "ws_auth_payload",
]
