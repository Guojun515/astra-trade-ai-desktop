"""交易类内置工具：仅保留 L0 只读查询（0.2.3 已移除自主开/平/改单执行工具）。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from astra_trade.backend.modules.agent.tools.common import ToolDefinition, ToolRegistry

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.service import TradingAccountService


def build_trading_tools(
    service: TradingAccountService,
) -> ToolRegistry:
    """构建交易类 L0 只读工具注册表（供 ``chat`` 与 ``report`` 共享）。"""
    registry = ToolRegistry()

    async def get_account_info(_: Mapping[str, Any]) -> dict[str, Any]:
        """获取账户信息。"""
        return await service.get_account_info()

    async def get_risk_config(_: Mapping[str, Any]) -> dict[str, Any]:
        """获取风控上限。"""
        return await service.get_risk_config()

    async def get_strategies(_: Mapping[str, Any]) -> dict[str, Any]:
        """获取策略运行状态。"""
        return {"items": await service.get_strategies()}

    async def get_position(args: Mapping[str, Any]) -> dict[str, Any]:
        """获取持仓。"""
        symbol = args.get("symbol")
        return {"items": await service.get_position(str(symbol) if symbol else None)}

    async def get_order(args: Mapping[str, Any]) -> dict[str, Any]:
        """查询订单。"""
        order = await service.get_order(str(args.get("order_id") or ""))
        return {"order": order}

    async def list_orders(args: Mapping[str, Any]) -> dict[str, Any]:
        """查询历史订单列表。"""
        limit = max(1, min(500, int(args.get("limit") or 100)))
        items = await service.get_orders(limit=limit) if hasattr(service, "get_orders") else []
        return {"items": items}

    registry.register(
        ToolDefinition(
            "get_account_info",
            "获取账户权益与可用保证金。",
            get_account_info,
            risk_level="L0",
            enabled_for=("chat", "report"),
        )
    )
    registry.register(
        ToolDefinition(
            "get_risk_config",
            "获取最大杠杆、单策略最大名义仓位、总名义额度、止损等风控配置。",
            get_risk_config,
            risk_level="L0",
            enabled_for=("chat", "report"),
        )
    )
    registry.register(
        ToolDefinition(
            "get_strategies",
            "获取策略运行状态、最近事件与止损保护。",
            get_strategies,
            risk_level="L0",
            enabled_for=("chat", "report"),
        )
    )
    registry.register(
        ToolDefinition(
            "get_position",
            "获取当前持仓；可按交易对过滤。",
            get_position,
            risk_level="L0",
            enabled_for=("chat", "report"),
            schema=_symbol_schema(required=False),
        )
    )
    registry.register(
        ToolDefinition(
            "get_order",
            "按本地订单 ID 查询订单状态。",
            get_order,
            risk_level="L0",
            enabled_for=("chat", "report"),
            schema={
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        )
    )
    registry.register(
        ToolDefinition(
            "list_orders",
            "查询历史订单列表，用于分析成交率与挂单撤单情况。",
            list_orders,
            risk_level="L0",
            enabled_for=("chat", "report"),
            schema={
                "type": "object",
                "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 500}},
            },
        )
    )
    return registry


def _symbol_schema(*, required: bool = True) -> dict[str, Any]:
    """生成 symbol 参数 schema。"""
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {"symbol": {"type": "string"}},
    }
    if required:
        schema["required"] = ["symbol"]
    return schema


__all__ = ["build_trading_tools"]
