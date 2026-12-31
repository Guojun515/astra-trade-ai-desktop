"""HTX 精英多空比 REST 解析与 DerivativeCollector 单元测试。"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.agent.tools.builtin.market import build_market_tools
from astra_trade.backend.modules.exchange.adapters.htx.client.rest import HtxRestClient
from astra_trade.backend.modules.exchange.adapters.htx.common.config import HtxConfig
from astra_trade.backend.modules.market.job.derivative_collector import DerivativeCollector
from astra_trade.backend.modules.market.repository.derivative_repository import DerivativeRepository


async def test_htx_rest_elite_ratios() -> None:
    """HTX 精英账户与持仓多空比接口能正确解析最新一条采样。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/linear-swap-api/v1/swap_elite_account_ratio":
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "data": {
                        "list": [
                            {"buy_ratio": 0.52, "sell_ratio": 0.48, "ts": 1700000000000},
                            {"buy_ratio": 0.61, "sell_ratio": 0.39, "ts": 1700003600000},
                        ]
                    },
                },
            )
        if request.url.path == "/linear-swap-api/v1/swap_elite_position_ratio":
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "data": {
                        "list": [{"buy_ratio": 0.58, "sell_ratio": 0.42, "ts": 1700003600000}]
                    },
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(
        base_url="https://api.hbdm.com",
        transport=httpx.MockTransport(handler),
    ) as http:
        client = HtxRestClient(
            HtxConfig(rest_host="https://api.hbdm.com", rate_limit_enabled=False),
            http_client=http,
        )
        acc = await client.get_elite_account_ratio("BTC-USDT", "60min")
        pos = await client.get_elite_position_ratio("BTC-USDT", "60min")
        assert acc["buy_ratio"] == "0.61"
        assert pos["buy_ratio"] == "0.58"


async def test_derivative_collector_isolates_errors_and_serves_tool(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """衍生品采集器在单接口失败时隔离异常，已采集指标可通过工具查询。"""

    class _FakeMarket:
        async def funding_rate(self, symbol: str) -> Decimal:
            return Decimal("0.00015")

        async def open_interest(self, symbol: str) -> dict[str, str]:
            raise httpx.ReadTimeout("simulated timeout")

        async def elite_account_ratio(self, symbol: str, period: str) -> dict[str, str]:
            return {"buy_ratio": "0.62", "sell_ratio": "0.38"}

        async def elite_position_ratio(self, symbol: str, period: str) -> dict[str, str]:
            return {"buy_ratio": "0.55", "sell_ratio": "0.45"}

    repo = DerivativeRepository(session_factory)
    collector = DerivativeCollector(repo, lambda: _FakeMarket())
    saved = await collector.collect_once(["BTC-USDT"], exchange_id=1, now_ms=1_700_000_000_000)
    # open_interest 超时跳过，其余 3 项成功落库且不抛异常。
    assert saved == 3

    class _FakeBackend:
        async def get_derivatives_sentiment(self, symbol: str) -> dict[str, Any]:
            return await repo.summarize_symbol(symbol, exchange_id=1, now_ms=1_700_000_001_000)

        def __getattr__(self, name: str) -> Any:
            raise NotImplementedError(name)

    registry = build_market_tools(_FakeBackend())  # type: ignore[arg-type]
    tool_names = {item["name"] for item in registry.specs(max_risk_level="L1")}
    assert "get_derivatives_sentiment" in tool_names

    wrapped = await registry.call("get_derivatives_sentiment", {"symbol": "BTC-USDT"})
    assert wrapped.ok is True
    assert wrapped.data is not None
    result = wrapped.data
    assert result["funding_rate"] == "0.00015"
    assert result["open_interest"] is None
    assert result["elite_account_ls"] == "0.62"
    assert result["elite_position_ls"] == "0.55"
    # 确保返回值可 JSON 序列化。
    assert json.loads(json.dumps(result))["symbol"] == "BTC-USDT"
