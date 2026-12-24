"""行情类内置工具：薄包装直调行情/交易服务层。

工具仅由 Agent（``auto`` / ``chat``）消费；本模块只定义工具契约与短名注册，
不实现业务逻辑——取价、ATR、网格计算均由 ``market`` / ``trading`` 服务层负责。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from astra_trade.backend.modules.agent.tools.common import ToolDefinition, ToolRegistry
from astra_trade.backend.modules.market.service import (
    BarFrame,
    normalize_timeframe,
    summarize_klines,
)

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.service import TradingAccountService


def build_market_tools(service: TradingAccountService) -> ToolRegistry:
    """构建行情类工具注册表。

    Args:
        service: 交易账户服务（提供行情、ATR 与网格计算能力）。

    Returns:
        仅含行情类工具的注册表。
    """
    registry = ToolRegistry()

    async def get_market_data(args: Mapping[str, Any]) -> dict[str, Any]:
        """获取实时行情。"""
        symbol = str(args.get("symbol") or "BTC-USDT")
        return await service.get_market_data(symbol)

    async def get_kline(args: Mapping[str, Any]) -> dict[str, Any]:
        """获取已完成 K 线。"""
        symbol = str(args.get("symbol") or "BTC-USDT")
        timeframe = normalize_timeframe(str(args.get("timeframe") or "1h"))
        limit = int(args.get("limit") or 100)
        items = await service.get_kline(symbol, timeframe, limit)
        frame = BarFrame.from_klines(items, symbol=symbol, timeframe=timeframe)
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "closed_bars_used": len(frame),
            "indicators": summarize_klines(items, timeframe=timeframe),
            "items": frame.tail_records(10),
        }

    async def calculate_atr(args: Mapping[str, Any]) -> dict[str, Any]:
        """计算 ATR。"""
        symbol = str(args.get("symbol") or "BTC-USDT")
        timeframe = str(args.get("timeframe") or "1h")
        period = int(args.get("period") or 14)
        return await service.calculate_atr(symbol, timeframe, period)

    async def calculate_grid(args: Mapping[str, Any]) -> dict[str, Any]:
        """计算网格参数。"""
        symbol = str(args.get("symbol") or "BTC-USDT")
        params = {key: value for key, value in args.items() if key != "symbol"}
        return await service.calculate_grid(symbol, **params)

    async def get_derivatives_sentiment(args: Mapping[str, Any]) -> dict[str, Any]:
        """获取衍生品情绪指标。"""
        symbol = str(args.get("symbol") or "BTC-USDT")
        return await service.get_derivatives_sentiment(symbol)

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
                    "symbol": {
                        "type": "string",
                        "description": "交易对代码，如 BTC-USDT、ETH-USDT（请勿只传 BTC 或带 -SWAP 后缀）",
                    },
                    "timeframe": {"type": "string", "enum": ["15m", "1h", "4h", "1d", "1w"]},
                    "limit": {"type": "integer", "minimum": 20, "maximum": 500},
                },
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
                    "symbol": {
                        "type": "string",
                        "description": "交易对代码，如 BTC-USDT、ETH-USDT（请勿只传 BTC 或带 -SWAP 后缀）",
                    },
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
    return registry


def _symbol_schema(*, required: bool = True) -> dict[str, Any]:
    """生成 symbol 参数 schema。"""
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "symbol": {
                "type": "string",
                "description": "交易对代码，如 BTC-USDT、ETH-USDT（请勿只传 BTC 或带 -SWAP 后缀）",
            }
        },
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


__all__ = ["build_market_tools"]
