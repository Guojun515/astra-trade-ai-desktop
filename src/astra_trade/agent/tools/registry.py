"""Agent 工具注册表与默认 MCP 工具集。

工具分两类：
- 只读工具：行情、账户、持仓、订单、ATR、网格计算；
- 写工具：创建/调整/停止策略、交易、平仓。

写工具必须携带 ``strategy_id`` 并最终经过 Trading Worker 风控；
Agent 无法直接访问交易所或数据库。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from astra_trade.agent.config.agent import AgentTradeMode
from astra_trade.agent.tools.backend import ToolBackend, ToolError

ToolHandler = Callable[[Mapping[str, Any]], Awaitable[dict[str, Any]]]


class ToolError(RuntimeError):
    """工具调用失败。"""


class ToolBackend(Protocol):
    """工具后端协议，由 Trading Worker / 服务层实现。"""

    async def get_market_data(self, symbol: str) -> dict[str, Any]:
        """获取实时行情。"""
        ...

    async def get_kline(self, symbol: str, timeframe: str, limit: int) -> list[dict[str, Any]]:
        """获取 K 线。"""
        ...

    async def get_account_info(self) -> dict[str, Any]:
        """获取账户信息。"""
        ...

    async def get_risk_config(self) -> dict[str, Any]:
        """获取风控上限。"""
        ...

    async def get_strategies(self) -> list[dict[str, Any]]:
        """获取策略运行与止损监控状态。"""
        ...

    async def check_strategy_risk(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """预检策略计划，不创建策略或下单。"""
        ...

    async def get_position(self, symbol: str | None = None) -> list[dict[str, Any]]:
        """获取持仓。"""
        ...

    async def get_order(self, order_id: str) -> dict[str, Any] | None:
        """查询订单。"""
        ...

    async def calculate_atr(self, symbol: str, timeframe: str, period: int) -> dict[str, Any]:
        """计算 ATR。"""
        ...

    async def calculate_grid(self, symbol: str, **params: Any) -> dict[str, Any]:
        """计算网格参数。"""
        ...

    async def create_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """创建策略。"""
        ...

    async def update_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """调整策略。"""
        ...

    async def edit_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """编辑未启动策略。"""
        ...

    async def stop_strategy(self, strategy_id: str) -> dict[str, Any]:
        """停止策略。"""
        ...

    async def execute_trade(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """请求交易执行。"""
        ...

    async def close_position(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """请求平仓。"""
        ...


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """一个工具定义。"""

    name: str
    description: str
    handler: ToolHandler
    write: bool = False
    requires_strategy: bool = False
    schema: Mapping[str, Any] | None = None

    def spec(self) -> dict[str, Any]:
        """转换为模型可读的工具描述。"""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.schema or {"type": "object", "properties": {}},
        }


class ToolRegistry:
    """工具注册与调用。"""

    def __init__(self) -> None:
        """初始化空注册表。"""
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        """注册工具；重名直接拒绝。"""
        if tool.name in self._tools:
            raise ToolError(f"工具重复注册: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> ToolDefinition:
        """读取工具定义。"""
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ToolError(f"未知工具: {name}") from exc

    def specs(self, *, write: bool | None = None) -> list[dict[str, Any]]:
        """列出工具描述。"""
        return [
            tool.spec() for tool in self._tools.values() if write is None or tool.write is write
        ]

    async def call(self, name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """调用工具并返回 JSON 字典。

        Raises:
            ToolError: 工具不存在、缺少策略 ID 或执行失败。
        """
        tool = self.get(name)
        args = dict(arguments or {})
        if tool.requires_strategy and not str(args.get("strategy_id") or "").strip():
            raise ToolError(f"工具 {name} 必须提供 strategy_id")
        try:
            return await tool.handler(args)
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(f"工具 {name} 执行失败: {exc}") from exc


def build_tool_registry(
    backend: ToolBackend, *, trade_mode: AgentTradeMode = AgentTradeMode.AUTO
) -> ToolRegistry:
    """注册第一阶段全部 MCP 工具，并限制模型可直接创建的模式。"""
    registry = ToolRegistry()

    async def get_market_data(args: Mapping[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "BTC-USDT")
        return await backend.get_market_data(symbol)

    async def get_kline(args: Mapping[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "BTC-USDT")
        timeframe = str(args.get("timeframe") or "1h")
        limit = int(args.get("limit") or 100)
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "items": await backend.get_kline(symbol, timeframe, limit),
        }

    async def get_account_info(_: Mapping[str, Any]) -> dict[str, Any]:
        return await backend.get_account_info()

    async def get_risk_config(_: Mapping[str, Any]) -> dict[str, Any]:
        return await backend.get_risk_config()

    async def get_strategies(_: Mapping[str, Any]) -> dict[str, Any]:
        return {"items": await backend.get_strategies()}

    async def check_strategy_risk(args: Mapping[str, Any]) -> dict[str, Any]:
        return await backend.check_strategy_risk(args)

    async def get_position(args: Mapping[str, Any]) -> dict[str, Any]:
        symbol = args.get("symbol")
        return {"items": await backend.get_position(str(symbol) if symbol else None)}

    async def get_order(args: Mapping[str, Any]) -> dict[str, Any]:
        order = await backend.get_order(str(args.get("order_id") or ""))
        return {"order": order}

    async def calculate_atr(args: Mapping[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "BTC-USDT")
        timeframe = str(args.get("timeframe") or "1h")
        period = int(args.get("period") or 14)
        return await backend.calculate_atr(symbol, timeframe, period)

    async def calculate_grid(args: Mapping[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "BTC-USDT")
        params = {key: value for key, value in args.items() if key != "symbol"}
        return await backend.calculate_grid(symbol, **params)

    async def create_strategy(args: Mapping[str, Any]) -> dict[str, Any]:
        mode = AgentTradeMode.normalize(args.get("mode") or AgentTradeMode.DIRECT.value)
        if trade_mode is not AgentTradeMode.AUTO and mode is not trade_mode:
            raise ToolError(
                f"当前 Agent 交易模式为 {trade_mode.value}，不允许直接创建 {mode.value}"
            )
        checker = getattr(backend, "check_strategy_risk", None)
        if checker is None:
            raise ToolError("交易后端缺少策略风控预检能力，拒绝创建策略")
        preflight = await checker(args)
        if not preflight.get("approved"):
            retry = preflight.get("retry_after_ms")
            hint = f"；建议 {retry}ms 后重试" if retry else ""
            raise ToolError(f"策略风控预检拒绝: {preflight.get('reason') or '未知原因'}{hint}")
        params = dict(args)
        adjusted = preflight.get("adjusted")
        if isinstance(adjusted, Mapping):
            # 预检已把超限金额降到单笔上限，创建时必须用降额后的参数。
            params.update(adjusted)
        return await backend.create_strategy(params)

    async def update_strategy(args: Mapping[str, Any]) -> dict[str, Any]:
        return await backend.update_strategy(args)

    async def edit_strategy(args: Mapping[str, Any]) -> dict[str, Any]:
        return await backend.edit_strategy(args)

    async def stop_strategy(args: Mapping[str, Any]) -> dict[str, Any]:
        return await backend.stop_strategy(str(args.get("strategy_id") or ""))

    async def execute_trade(args: Mapping[str, Any]) -> dict[str, Any]:
        return await backend.execute_trade(args)

    async def close_position(args: Mapping[str, Any]) -> dict[str, Any]:
        return await backend.close_position(args)

    registry.register(
        ToolDefinition(
            "get_market_data",
            "获取交易对实时行情（价格、涨跌幅、24h 成交量）。",
            get_market_data,
            schema=_symbol_schema(),
        )
    )
    registry.register(
        ToolDefinition(
            "get_kline",
            "获取已完成 K 线，用于趋势与波动分析。",
            get_kline,
            schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "timeframe": {"type": "string", "enum": ["15m", "1h", "4h"]},
                    "limit": {"type": "integer", "minimum": 20, "maximum": 500},
                },
            },
        )
    )
    registry.register(
        ToolDefinition("get_account_info", "获取账户权益与可用保证金。", get_account_info)
    )
    registry.register(
        ToolDefinition(
            "get_risk_config",
            "获取最大杠杆、单笔与持仓上限、止损等风控配置；amount 是保证金，单笔上限是名义金额。",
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
            "calculate_atr",
            "基于已完成 K 线计算 ATR。",
            calculate_atr,
            schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "timeframe": {"type": "string", "enum": ["15m", "1h", "4h"]},
                    "period": {"type": "integer", "minimum": 2, "maximum": 200},
                },
            },
        )
    )
    registry.register(
        ToolDefinition(
            "calculate_grid",
            "按网格区间计算上下限、格数、间距、每格方向与整体止损，并返回合约面值与价格步长；"
            "只传 symbol 时返回按当前价 ± N×ATR 的建议区间（band_source=derived）。"
            "另返回 suggested_quantity_per_grid：按单笔上限与仓位上限反算的每格建议张数，"
            "可直接作为 create_grid 的 quantity_per_grid。",
            calculate_grid,
            schema=_calculate_grid_schema(),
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


def _calculate_grid_schema() -> dict[str, Any]:
    """生成 calculate_grid 参数 schema。

    区间参数均可选，缺失时后台按行情给出建议值；但 ``quantity_per_grid`` 必填，
    因为历史上模型总是不传，后台只能静默按 1 张计算，导致网格规模远小于
    风控允许的上限。必填后模型必须先用 ``suggested_quantity_per_grid``
    反算，再显式传入。
    """
    schema = _symbol_schema()
    schema["properties"].update(
        {
            "grid_mode": {"type": "string", "enum": ["NEUTRAL", "LONG", "SHORT"]},
            "lower_price": {"type": "number", "exclusiveMinimum": 0},
            "upper_price": {"type": "number", "exclusiveMinimum": 0},
            "grid_count": {"type": "integer", "minimum": 2, "maximum": 200},
            "quantity_per_grid": {"type": "number", "exclusiveMinimum": 0},
            "stop_atr_multiplier": {"type": "number", "exclusiveMinimum": 0, "maximum": 20},
        }
    )
    schema["required"] = ["symbol", "quantity_per_grid"]
    return schema


__all__ = [
        "ToolDefinition",
        "ToolRegistry",
    "build_tool_registry",
]
