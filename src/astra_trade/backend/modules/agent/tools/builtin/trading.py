"""交易类内置工具：薄包装直调 ``trading`` 服务层。

工具仅由 Agent（``auto`` / ``chat``）消费；本模块只定义工具契约与短名注册，
策略写入的风控预检由 ``trading.service.strategy_service`` 负责。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from astra_trade.backend.modules.agent.tools.common import ToolDefinition, ToolError, ToolRegistry
from astra_trade.backend.modules.trading.service import (
    create_strategy as create_strategy_service,
)
from astra_trade.backend.modules.trading.service import (
    edit_strategy as edit_strategy_service,
)
from astra_trade.backend.modules.trading.service import (
    migrate_strategy as migrate_strategy_service,
)
from astra_trade.common.domain.agent import AgentTradeMode

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.service import TradingAccountService


def build_trading_tools(
    service: TradingAccountService,
    *,
    trade_mode: AgentTradeMode = AgentTradeMode.AUTO,
) -> ToolRegistry:
    """构建交易类工具注册表。

    Args:
        service: 交易账户服务（提供账户、风控、策略与交易操作）。
        trade_mode: Agent 交易模式；非 AUTO 时限制模型可直接创建的策略模式。

    Returns:
        仅含交易类工具的注册表。
    """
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

    async def check_strategy_risk(args: Mapping[str, Any]) -> dict[str, Any]:
        """预检策略计划。"""
        return await service.check_strategy_risk(args)

    async def get_position(args: Mapping[str, Any]) -> dict[str, Any]:
        """获取持仓。"""
        symbol = args.get("symbol")
        return {"items": await service.get_position(str(symbol) if symbol else None)}

    async def get_order(args: Mapping[str, Any]) -> dict[str, Any]:
        """查询订单。"""
        order = await service.get_order(str(args.get("order_id") or ""))
        return {"order": order}

    async def create_strategy(args: Mapping[str, Any]) -> dict[str, Any]:
        """创建策略草稿（先过风控预检）。"""
        mode = AgentTradeMode.normalize(args.get("mode") or AgentTradeMode.DIRECT.value)
        if trade_mode is not AgentTradeMode.AUTO and mode is not trade_mode:
            raise ToolError(
                f"当前 Agent 交易模式为 {trade_mode.value}，不允许直接创建 {mode.value}"
            )
        checker = getattr(service, "check_strategy_risk", None)
        if checker is None:
            raise ToolError("交易服务缺少策略风控预检能力，拒绝创建策略")
        return await create_strategy_service(service, args)

    async def update_strategy(args: Mapping[str, Any]) -> dict[str, Any]:
        """调整策略参数。"""
        return await service.update_strategy(args)

    async def edit_strategy(args: Mapping[str, Any]) -> dict[str, Any]:
        """编辑未启动策略。"""
        return await edit_strategy_service(service, args)

    async def stop_strategy(args: Mapping[str, Any]) -> dict[str, Any]:
        """停止策略并透传可选的离场原因与来源决策 ID。"""
        strategy_id = str(args.get("strategy_id") or "")
        reason = str(args.get("reason") or "").strip()
        exit_kind = str(args.get("exit_kind") or "").strip()
        source_decision_id = str(args.get("source_decision_id") or "").strip()
        if reason or exit_kind or source_decision_id:
            try:
                return await service.stop_strategy(
                    strategy_id,
                    reason=reason or "agent_stop_strategy",
                    exit_kind=exit_kind or "agent_stop",
                    source_decision_id=source_decision_id,
                )
            except TypeError:
                pass
        return await service.stop_strategy(strategy_id)

    async def execute_trade(args: Mapping[str, Any]) -> dict[str, Any]:
        """请求交易执行。"""
        return await service.execute_trade(args)

    async def close_position(args: Mapping[str, Any]) -> dict[str, Any]:
        """请求平仓。"""
        return await service.close_position(args)

    async def migrate_strategy(args: Mapping[str, Any]) -> dict[str, Any]:
        """迁移未成交限价挂单策略。"""
        return await migrate_strategy_service(service, args)

    registry.register(
        ToolDefinition(
            "get_account_info",
            "获取账户权益与可用保证金。",
            get_account_info,
        )
    )
    registry.register(
        ToolDefinition(
            "get_risk_config",
            "获取最大杠杆、单策略最大名义仓位、总名义额度、止损等风控配置；amount 是保证金。",
            get_risk_config,
        )
    )
    registry.register(
        ToolDefinition(
            "get_strategies",
            "获取策略运行状态、最近事件与止损保护，用于持续监控。",
            get_strategies,
        )
    )
    registry.register(
        ToolDefinition(
            "check_strategy_risk",
            "预检 DIRECT 或 GRID 策略计划；通过后才允许创建并启动策略，"
            "返回 limits.max_margin 为当前杠杆下最大可用保证金，"
            "limits.max_margin_by_leverage 为各杠杆档位的保证金上限（两种模式都有）。"
            "因 market_freshness=false 被拒时是行情断流的暂时性失败，"
            "按 retry_after_ms 等待后重试，不要立刻改金额硬撞。",
            check_strategy_risk,
        )
    )
    registry.register(
        ToolDefinition(
            "get_position",
            "获取当前持仓；可按交易对过滤。",
            get_position,
            schema=_symbol_schema(required=False),
        )
    )
    registry.register(
        ToolDefinition(
            "get_order",
            "按本地订单 ID 查询订单状态。",
            get_order,
            schema={
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        )
    )
    registry.register(
        ToolDefinition(
            "create_strategy",
            "创建 DIRECT 或 GRID 策略草稿。",
            create_strategy,
            write=True,
        )
    )
    registry.register(
        ToolDefinition(
            "update_strategy",
            "调整策略参数；不能放宽强制止损。",
            update_strategy,
            write=True,
            requires_strategy=True,
        )
    )
    registry.register(
        ToolDefinition(
            "edit_strategy",
            "编辑未启动或已停止且无持仓、无委托的策略参数。",
            edit_strategy,
            write=True,
            requires_strategy=True,
        )
    )
    registry.register(
        ToolDefinition(
            "stop_strategy",
            "停止策略，已有仓位的强制止损继续生效。",
            stop_strategy,
            write=True,
            requires_strategy=True,
        )
    )
    registry.register(
        ToolDefinition(
            "execute_trade",
            "请求开仓，必须携带 strategy_id，由 Worker 风控后执行。",
            execute_trade,
            write=True,
            requires_strategy=True,
        )
    )
    registry.register(
        ToolDefinition(
            "close_position",
            "请求平仓或提前止损，必须携带 strategy_id。",
            close_position,
            write=True,
            requires_strategy=True,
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
