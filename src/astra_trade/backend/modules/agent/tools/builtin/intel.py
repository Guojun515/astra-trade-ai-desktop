"""Intel 模块提供的只读舆情工具注册器。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from astra_trade.backend.modules.agent.tools.common import ToolDefinition, ToolRegistry

if TYPE_CHECKING:
    from astra_trade.backend.modules.intel.service import IntelRuntime


def build_intel_tool_registry(intel: IntelRuntime) -> ToolRegistry:
    """注册 Intel 对外暴露的全部只读舆情工具。"""
    registry = ToolRegistry()

    async def get_sentiment_snapshot(args: Mapping[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "BTC-USDT").strip().upper()
        return await intel.get_sentiment_snapshot(symbol)

    async def get_sentiment_history(args: Mapping[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "MARKET").strip().upper()
        metric = str(args.get("metric") or "fng")
        window = str(args.get("window") or "7d")
        return await intel.get_sentiment_history(symbol, metric, window)

    async def get_news(args: Mapping[str, Any]) -> dict[str, Any]:
        symbol = str(args["symbol"]).strip().upper() if args.get("symbol") else None
        since_hours = max(1, min(int(args.get("since_hours") or 6), 720))
        min_importance = max(0, min(int(args.get("min_importance") or 0), 5))
        lang = str(args["lang"]) if args.get("lang") else None
        limit = max(1, min(int(args.get("limit") or 20), 20))
        return await intel.get_news(
            symbol=symbol,
            since_hours=since_hours,
            min_importance=min_importance,
            lang=lang,
            limit=limit,
        )

    async def get_news_detail(args: Mapping[str, Any]) -> dict[str, Any]:
        item_id = str(args.get("item_id") or "").strip()
        if not item_id:
            return {"error": "缺少 item_id"}
        return await intel.get_news_detail(item_id)

    async def search_news(args: Mapping[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or "").strip()
        if not query:
            return {"error": "缺少搜索关键词 query"}
        since_hours = max(1, min(int(args.get("since_hours") or 6), 168))
        limit = max(1, min(int(args.get("limit") or 10), 10))
        return await intel.search_news(query, since_hours=since_hours, limit=limit)

    registry.register(
        ToolDefinition(
            "get_sentiment_snapshot",
            "获取指定币种的综合舆情分、市场态势简报 narrative、高重要度事件摘要与数据源新鲜度。",
            get_sentiment_snapshot,
            schema={
                "type": "object",
                "properties": {"symbol": {"type": "string"}},
                "required": ["symbol"],
            },
        )
    )
    registry.register(
        ToolDefinition(
            "get_sentiment_history",
            "查询市场恐惧贪婪指数等第三方情绪指标历史曲线。",
            get_sentiment_history,
            schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "metric": {"type": "string"},
                    "window": {"type": "string", "enum": ["24h", "7d", "30d"]},
                },
            },
        )
    )
    registry.register(
        ToolDefinition(
            "get_news",
            "查询本地舆情库中的新闻快讯摘要（仅含 ai_summary 与情绪打分，不含长正文）。",
            get_news,
            schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "since_hours": {"type": "integer", "minimum": 1, "maximum": 720},
                    "min_importance": {"type": "integer", "minimum": 0, "maximum": 5},
                    "lang": {"type": "string", "enum": ["zh", "en"]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                },
            },
        )
    )
    registry.register(
        ToolDefinition(
            "get_news_detail",
            "按 item_id 按需读取 3 天内的完整新闻正文（用于核对高重要度事件细节）。",
            get_news_detail,
            schema={
                "type": "object",
                "properties": {"item_id": {"type": "string"}},
                "required": ["item_id"],
            },
        )
    )
    registry.register(
        ToolDefinition(
            "search_news",
            "当本地快照无法解释盘面异动时，实时搜索最新加密新闻（受免费月度额度限制）。",
            search_news,
            schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "since_hours": {"type": "integer", "minimum": 1, "maximum": 168},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 10},
                },
                "required": ["query"],
            },
        )
    )
    return registry


__all__ = ["build_intel_tool_registry"]
