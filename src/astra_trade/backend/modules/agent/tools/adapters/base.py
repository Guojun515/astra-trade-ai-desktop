"""外部工具源适配器协议（MCP / HTTP / 受控网页等统一入口）。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from astra_trade.backend.modules.agent.tools.common import ToolError


class ToolSourceAdapter(Protocol):
    """外部工具源统一适配协议。"""

    async def list_tools(self) -> list[dict[str, Any]]:
        """列出该工具源提供的工具描述（含 name/description/parameters）。"""
        ...

    async def call(self, name: str, args: Mapping[str, Any]) -> dict[str, Any]:
        """调用指定工具并返回 JSON 字典结果。"""
        ...

    async def test_connection(self) -> dict[str, Any]:
        """测试工具源连通性并返回诊断信息。"""
        ...

    async def aclose(self) -> None:
        """幂等关闭底层连接或子进程。"""
        ...


class ToolBackend(Protocol):
    """工具后端协议，由 Trading Worker / 服务层实现。"""

    async def get_market_data(self, symbol: str) -> dict[str, Any]:
        """获取实时行情。"""
        ...

    async def get_kline(self, symbol: str, timeframe: str, limit: int) -> list[dict[str, Any]]:
        """获取 K 线。"""
        ...

    async def get_account_scope(self) -> dict[str, Any]:
        """获取当前主账户的交易所/账户归属信息。"""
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


__all__ = ["ToolBackend", "ToolError", "ToolSourceAdapter"]
