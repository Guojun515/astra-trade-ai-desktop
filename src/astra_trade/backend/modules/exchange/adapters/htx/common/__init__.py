"""HTX 公共能力：签名、配置、错误、模型、限流与合约符号。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.exchange.adapters.htx.common.auth import (
        encode_params as encode_params,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.auth import (
        redact_auth_params as redact_auth_params,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.auth import sign as sign
    from astra_trade.backend.modules.exchange.adapters.htx.common.auth import (
        signed_query as signed_query,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.auth import (
        ws_auth_payload as ws_auth_payload,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.config import (
        HtxConfig as HtxConfig,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.config import (
        build_htx_config as build_htx_config,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.errors import (
        HtxApiError as HtxApiError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.errors import (
        HtxAuthError as HtxAuthError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.errors import (
        HtxConfigError as HtxConfigError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.errors import HtxError as HtxError
    from astra_trade.backend.modules.exchange.adapters.htx.common.errors import (
        HtxPermissionError as HtxPermissionError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.errors import (
        HtxProtocolError as HtxProtocolError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.errors import (
        HtxRateLimitError as HtxRateLimitError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.errors import (
        HtxTradingDisabledError as HtxTradingDisabledError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.errors import (
        HtxTransportError as HtxTransportError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.errors import (
        HtxValidationError as HtxValidationError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.errors import (
        ensure_success as ensure_success,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import (
        HtxAccountBalance as HtxAccountBalance,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import (
        HtxAssetMode as HtxAssetMode,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import (
        HtxCancelResult as HtxCancelResult,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import HtxFill as HtxFill
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import (
        HtxLeverage as HtxLeverage,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import HtxOrder as HtxOrder
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import (
        HtxOrderDetail as HtxOrderDetail,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import (
        HtxPlaceOrderResult as HtxPlaceOrderResult,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import (
        HtxPosition as HtxPosition,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import (
        HtxPositionMode as HtxPositionMode,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import (
        HtxRiskLimit as HtxRiskLimit,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import as_int as as_int
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import (
        as_mapping as as_mapping,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import (
        as_sequence as as_sequence,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.models import as_text as as_text
    from astra_trade.backend.modules.exchange.adapters.htx.common.rate_limit import (
        HtxRateLimiter as HtxRateLimiter,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.rate_limit import (
        RateLimitKind as RateLimitKind,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.symbols import (
        HtxContract as HtxContract,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.symbols import (
        HtxSymbolCache as HtxSymbolCache,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.common.symbols import (
        to_decimal as to_decimal,
    )

_EXPORT_MODULES: dict[str, str] = {
    "HtxAccountBalance": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "HtxApiError": "astra_trade.backend.modules.exchange.adapters.htx.common.errors",
    "HtxAssetMode": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "HtxAuthError": "astra_trade.backend.modules.exchange.adapters.htx.common.errors",
    "HtxCancelResult": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "HtxConfig": "astra_trade.backend.modules.exchange.adapters.htx.common.config",
    "HtxConfigError": "astra_trade.backend.modules.exchange.adapters.htx.common.errors",
    "HtxContract": "astra_trade.backend.modules.exchange.adapters.htx.common.symbols",
    "HtxError": "astra_trade.backend.modules.exchange.adapters.htx.common.errors",
    "HtxFill": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "HtxLeverage": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "HtxOrder": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "HtxOrderDetail": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "HtxPermissionError": "astra_trade.backend.modules.exchange.adapters.htx.common.errors",
    "HtxPlaceOrderResult": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "HtxPosition": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "HtxPositionMode": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "HtxProtocolError": "astra_trade.backend.modules.exchange.adapters.htx.common.errors",
    "HtxRateLimitError": "astra_trade.backend.modules.exchange.adapters.htx.common.errors",
    "HtxRateLimiter": "astra_trade.backend.modules.exchange.adapters.htx.common.rate_limit",
    "HtxRiskLimit": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "HtxSymbolCache": "astra_trade.backend.modules.exchange.adapters.htx.common.symbols",
    "HtxTradingDisabledError": "astra_trade.backend.modules.exchange.adapters.htx.common.errors",
    "HtxTransportError": "astra_trade.backend.modules.exchange.adapters.htx.common.errors",
    "HtxValidationError": "astra_trade.backend.modules.exchange.adapters.htx.common.errors",
    "RateLimitKind": "astra_trade.backend.modules.exchange.adapters.htx.common.rate_limit",
    "as_int": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "as_mapping": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "as_sequence": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "as_text": "astra_trade.backend.modules.exchange.adapters.htx.common.models",
    "build_htx_config": "astra_trade.backend.modules.exchange.adapters.htx.common.config",
    "encode_params": "astra_trade.backend.modules.exchange.adapters.htx.common.auth",
    "ensure_success": "astra_trade.backend.modules.exchange.adapters.htx.common.errors",
    "redact_auth_params": "astra_trade.backend.modules.exchange.adapters.htx.common.auth",
    "sign": "astra_trade.backend.modules.exchange.adapters.htx.common.auth",
    "signed_query": "astra_trade.backend.modules.exchange.adapters.htx.common.auth",
    "to_decimal": "astra_trade.backend.modules.exchange.adapters.htx.common.symbols",
    "ws_auth_payload": "astra_trade.backend.modules.exchange.adapters.htx.common.auth",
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
    "HtxOrder",
    "HtxOrderDetail",
    "HtxPermissionError",
    "HtxPlaceOrderResult",
    "HtxPosition",
    "HtxPositionMode",
    "HtxProtocolError",
    "HtxRateLimitError",
    "HtxRateLimiter",
    "HtxRiskLimit",
    "HtxSymbolCache",
    "HtxTradingDisabledError",
    "HtxTransportError",
    "HtxValidationError",
    "RateLimitKind",
    "as_int",
    "as_mapping",
    "as_sequence",
    "as_text",
    "build_htx_config",
    "encode_params",
    "ensure_success",
    "redact_auth_params",
    "sign",
    "signed_query",
    "to_decimal",
    "ws_auth_payload",
]
