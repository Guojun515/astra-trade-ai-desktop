"""Exchange service exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        LeverageConfigService as LeverageConfigService,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        account_key as account_key,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        delete_exchange as delete_exchange,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        delete_exchange_account as delete_exchange_account,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        demo_balance_provider as demo_balance_provider,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        deposit_demo_funds as deposit_demo_funds,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        get_exchange_status as get_exchange_status,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        leverage_service_for as leverage_service_for,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        list_account_cash_flows as list_account_cash_flows,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        list_account_configs as list_account_configs,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        list_exchange_accounts as list_exchange_accounts,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        list_exchanges as list_exchanges,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        list_selectable_accounts as list_selectable_accounts,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        save_exchange as save_exchange,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        save_exchange_account as save_exchange_account,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        set_default_exchange as set_default_exchange,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        set_default_exchange_account as set_default_exchange_account,
    )
    from astra_trade.backend.modules.exchange.service.exchange_service import (
        switch_account as switch_account,
    )

_EXPORT_MODULES: dict[str, str] = {
    "LeverageConfigService": "astra_trade.backend.modules.exchange.service.exchange_service",
    "account_key": "astra_trade.backend.modules.exchange.service.exchange_service",
    "delete_exchange": "astra_trade.backend.modules.exchange.service.exchange_service",
    "delete_exchange_account": "astra_trade.backend.modules.exchange.service.exchange_service",
    "demo_balance_provider": "astra_trade.backend.modules.exchange.service.exchange_service",
    "deposit_demo_funds": "astra_trade.backend.modules.exchange.service.exchange_service",
    "get_exchange_status": "astra_trade.backend.modules.exchange.service.exchange_service",
    "leverage_service_for": "astra_trade.backend.modules.exchange.service.exchange_service",
    "list_account_cash_flows": "astra_trade.backend.modules.exchange.service.exchange_service",
    "list_account_configs": "astra_trade.backend.modules.exchange.service.exchange_service",
    "list_exchange_accounts": "astra_trade.backend.modules.exchange.service.exchange_service",
    "list_exchanges": "astra_trade.backend.modules.exchange.service.exchange_service",
    "list_selectable_accounts": "astra_trade.backend.modules.exchange.service.exchange_service",
    "save_exchange": "astra_trade.backend.modules.exchange.service.exchange_service",
    "save_exchange_account": "astra_trade.backend.modules.exchange.service.exchange_service",
    "set_default_exchange": "astra_trade.backend.modules.exchange.service.exchange_service",
    "set_default_exchange_account": "astra_trade.backend.modules.exchange.service.exchange_service",
    "switch_account": "astra_trade.backend.modules.exchange.service.exchange_service",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "LeverageConfigService",
    "account_key",
    "delete_exchange",
    "delete_exchange_account",
    "demo_balance_provider",
    "deposit_demo_funds",
    "get_exchange_status",
    "leverage_service_for",
    "list_account_cash_flows",
    "list_account_configs",
    "list_exchange_accounts",
    "list_exchanges",
    "list_selectable_accounts",
    "save_exchange",
    "save_exchange_account",
    "set_default_exchange",
    "set_default_exchange_account",
    "switch_account",
]
