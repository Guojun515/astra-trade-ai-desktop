"""Agent 工具后端协议。

定义 Agent 可通过工具系统调用的全部后端能力接口。
具体实现由 RemoteToolBackend（HTTP 到 Worker）或其他后端提供。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from astra_trade.libs.common.tools import ToolError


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

    async def migrate_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """迁移未成交的 DIRECT 限价挂单策略（撤旧挂单并按新信号重挂）。"""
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


__all__ = ["ToolBackend", "ToolError"]
