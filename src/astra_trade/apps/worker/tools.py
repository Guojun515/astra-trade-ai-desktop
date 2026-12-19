"""Trading Worker 本地工具宿主与注册器。

Worker 作为交易、行情、风控与策略工具的宿主进程，使用共享的
``libs.common.tools`` 注册全部本地工具，并通过 ``GET /api/tools``
与 ``POST /api/tools/{name}`` 对外提供服务。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from astra_trade.libs.common.tools import ToolDefinition, ToolError, ToolRegistry
from astra_trade.libs.domain.agent import AgentTradeMode
from astra_trade.libs.market.indicators.summary import summarize_klines


class WorkerToolHostBackend(Protocol):
    """Worker 本地工具后端协议。"""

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

    async def get_derivatives_sentiment(self, symbol: str) -> dict[str, Any]:
        """获取衍生品情绪指标（资金费率、持仓量、精英多空比及 30 天分位）。"""
        ...

    async def create_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """创建策略。"""
        ...

    async def migrate_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """迁移未成交限价挂单策略：撤销旧挂单并按新信号改价重挂。"""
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


def build_worker_tool_registry(
    backend: WorkerToolHostBackend, *, trade_mode: AgentTradeMode = AgentTradeMode.AUTO
) -> ToolRegistry:
    """构建 Worker 进程提供的全部交易与行情工具注册表。"""
    registry = ToolRegistry()

    async def get_market_data(args: Mapping[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "BTC-USDT")
        return await backend.get_market_data(symbol)

    async def get_kline(args: Mapping[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "BTC-USDT")
        timeframe = str(args.get("timeframe") or "1h")
        limit = int(args.get("limit") or 100)
        items = await backend.get_kline(symbol, timeframe, limit)
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "indicators": summarize_klines(items, timeframe=timeframe),
            "items": items,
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

    async def get_derivatives_sentiment(args: Mapping[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "BTC-USDT")
        return await backend.get_derivatives_sentiment(symbol)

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
            params.update(adjusted)
        return await backend.create_strategy(params)

    async def migrate_strategy(args: Mapping[str, Any]) -> dict[str, Any]:
        return await backend.migrate_strategy(args)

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
            "获取指定交易对的最新实时行情（价格、24H 成交量与涨跌幅）。",
            get_market_data,
            schema=_symbol_schema(),
        )
    )
    registry.register(
        ToolDefinition(
            "get_kline",
            "获取指定交易对的历史已完成 K 线。",
            get_kline,
            schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "timeframe": {"type": "string", "enum": ["15m", "1h", "4h", "1d", "1w"]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 500},
                },
                "required": ["symbol"],
            },
        )
    )
    registry.register(
        ToolDefinition(
            "get_account_info",
            "获取当前账户权益、可用保证金、已用保证金和交易状态。",
            get_account_info,
        )
    )
    registry.register(
        ToolDefinition(
            "get_risk_config",
            "获取当前风控上限（单笔名义上限、持仓名义上限、最大杠杆、止盈模式、币种覆盖）。",
            get_risk_config,
        )
    )
    registry.register(
        ToolDefinition(
            "get_strategies",
            "获取当前策略运行状态、止损保护状态和最近异常事件。",
            get_strategies,
        )
    )
    registry.register(
        ToolDefinition(
            "check_strategy_risk",
            "按当前风控上限与最新行情预检 DIRECT 或 GRID 策略计划，不创建策略也不下单；"
            "返回 approved、rejected_gates、adjusted（含名义上限 clamp 结果）和 market"
            "（行情新鲜度及自动续期详情）。因 market_freshness 被拒时是行情断流的暂时性失败，"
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
                    "timeframe": {"type": "string", "enum": ["15m", "1h", "4h", "1d", "1w"]},
                    "period": {"type": "integer", "minimum": 2, "maximum": 200},
                },
            },
        )
    )
    registry.register(
        ToolDefinition(
            "calculate_grid",
            "按网格区间计算上下限、格数、间距、每格方向与整体止损，并返回合约面值与价格步长；"
            "未传区间参数（lower_price/upper_price）时返回按当前价 ± N×ATR 的建议区间（band_source=derived）；"
            "quantity_per_grid 为必填参数，可先传估算张数再按返回的 suggested_quantity_per_grid 校准。",
            calculate_grid,
            schema=_calculate_grid_schema(),
        )
    )
    registry.register(
        ToolDefinition(
            "get_derivatives_sentiment",
            "获取指定交易对的 HTX 衍生品情绪指标（资金费率、持仓量 OI、精英账户/持仓多空比、"
            "24 小时变化及 30 天历史分位）。",
            get_derivatives_sentiment,
            schema=_symbol_schema(),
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
            "migrate_strategy",
            "迁移未成交的 DIRECT 限价挂单策略：撤销旧挂单并按新信号参数改价重挂。",
            migrate_strategy,
            write=True,
            requires_strategy=True,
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
    """生成 calculate_grid 参数 schema。"""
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


__all__ = ["WorkerToolHostBackend", "build_worker_tool_registry"]
