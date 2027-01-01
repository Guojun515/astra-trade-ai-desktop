"""后台服务 业务数据代理 API 测试。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from test_backend_api import FakeManager

from astra_trade.backend.app import create_app
from astra_trade.backend.modules.llm.errors import LlmUnavailable
from astra_trade.backend.modules.llm.models.dto.model_response import ModelResponse
from astra_trade.common.domain.account import ExchangeAccountConfig, ExchangeConfig

TOKEN = "test-token"
HEADERS = {"X-Astra-Token": TOKEN}


class FakeWorkerRuntime:
    """最小交易运行时替身：具体行情与交易查询由各测试按需打桩。"""

    kline_session_mode = "rolling_24h"


class FakeAgentRuntime:
    """最小 Agent 运行时替身。"""

    def status(self) -> dict[str, Any]:
        """返回固定状态摘要。"""
        return {"ready": True}

    def reset_scanner_cache(self) -> None:
        """清空扫盘缓存（测试空操作）。"""
        return None


def build_client() -> tuple[TestClient, FakeWorkerRuntime]:
    """构造测试客户端与假交易运行时。"""
    manager = FakeManager()
    runtime = FakeWorkerRuntime()
    app = create_app(
        manager,  # type: ignore[arg-type]
        TOKEN,
        start_runtime=False,
        worker_runtime=runtime,
        agent_runtime=FakeAgentRuntime(),
    )
    return TestClient(app), runtime


def _patch_trading_queries(
    monkeypatch: Any,
    calls: list[tuple[str, Any]],
) -> None:
    """把交易查询服务打桩并记录调用参数。"""
    import astra_trade.backend.modules.trading.service.query_service as query_service

    async def fake_account_snapshot(runtime: Any, account: str | None = None) -> dict[str, Any]:
        calls.append(("account", account))
        return {"equity": "1000"}

    async def fake_account_pnl(runtime: Any, account: str | None, start_ms: int) -> dict[str, Any]:
        calls.append(("account_pnl", start_ms))
        return {
            "range_pnl": "500",
            "total_pnl": "-6.8",
            "latest_equity": "1500",
            "updated_at_ms": 1000,
        }

    async def fake_positions(runtime: Any, account: str | None = None) -> list[dict[str, Any]]:
        calls.append(("positions", account))
        return []

    async def fake_strategies(runtime: Any, account: str | None = None) -> list[dict[str, Any]]:
        calls.append(("strategies", account))
        return [{"strategy_id": "str_1", "status": "running"}]

    async def fake_events(
        runtime: Any, account: str | None = None, *, limit: int = 100
    ) -> list[dict[str, Any]]:
        calls.append(("events", limit))
        return []

    async def fake_risk_config(runtime: Any, account: str | None = None) -> dict[str, Any]:
        calls.append(("risk_config", account))
        return {"max_leverage": 10}

    async def fake_edit_strategy(
        runtime: Any,
        account: str | None,
        strategy_id: str,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        calls.append(("edit_strategy", {"strategy_id": strategy_id, **body}))
        return {"strategy_id": strategy_id, "status": "draft"}

    async def fake_kill_switch(
        runtime: Any,
        account: str | None,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        calls.append(("kill_switch", dict(body)))
        return {"enable_trading": False, **dict(body)}

    for name, func in {
        "get_account_snapshot": fake_account_snapshot,
        "get_account_pnl": fake_account_pnl,
        "list_positions": fake_positions,
        "list_strategies": fake_strategies,
        "list_events": fake_events,
        "get_risk_config": fake_risk_config,
        "edit_strategy_from_runtime": fake_edit_strategy,
        "set_kill_switch": fake_kill_switch,
    }.items():
        monkeypatch.setattr(query_service, name, func)


def _patch_market_queries(
    monkeypatch: Any,
    calls: list[tuple[str, Any]],
) -> None:
    """把行情查询服务打桩并记录调用参数。"""
    import astra_trade.backend.modules.market.service.market_query_service as query_service

    async def fake_tickers(
        runtime: Any,
        *,
        wanted: list[str],
        account: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        calls.append(("tickers", {"wanted": list(wanted), "account": account}))
        return {"BTC-USDT": {"last_price": "100"}}

    async def fake_market_data(
        runtime: Any,
        *,
        symbol: str,
        timeframe: str,
        limit: int,
        account: str | None = None,
    ) -> dict[str, Any]:
        calls.append(("market_data", {"symbol": symbol, "account": account}))
        return {"ticker": {"last_price": "100"}, "klines": []}

    monkeypatch.setattr(query_service, "market_tickers", fake_tickers)
    monkeypatch.setattr(query_service, "market_data", fake_market_data)


def test_business_api_requires_token() -> None:
    """验证业务接口需要内部令牌。"""
    client, _ = build_client()
    with client:
        assert client.get("/api/strategies").status_code == 401


def test_dashboard_aggregates(monkeypatch: object) -> None:
    """验证仪表盘聚合账户、持仓、策略与状态。"""
    calls: list[tuple[str, Any]] = []
    _patch_trading_queries(monkeypatch, calls)
    client, _ = build_client()
    with client:
        response = client.get("/api/dashboard", headers=HEADERS)
    assert response.status_code == 200
    payload = response.json()
    assert payload["account"]["equity"] == "1000"
    assert payload["strategies"][0]["strategy_id"] == "str_1"
    assert payload["backend"]["pid"] == 123


def test_dashboard_keeps_total_pnl_without_range(monkeypatch: object) -> None:
    """未指定区间时累计盈亏仍然返回，只有区间盈亏留空。"""
    calls: list[tuple[str, Any]] = []
    _patch_trading_queries(monkeypatch, calls)
    client, _ = build_client()
    with client:
        response = client.get("/api/dashboard", headers=HEADERS)
    assert response.status_code == 200
    pnl = response.json()["pnl"]
    # 累计盈亏与区间无关，不能因为缺 start_ms 就丢掉。
    assert pnl["total_pnl"] == "-6.8"
    assert pnl["range_pnl"] is None
    # 兜底用 0 请求全历史，避免漏传必填参数导致整个请求失败。
    assert ("account_pnl", 0) in calls


def test_strategy_and_risk_proxy(monkeypatch: object) -> None:
    """验证策略、风控与行情请求直调进程内服务。"""
    calls: list[tuple[str, Any]] = []
    _patch_trading_queries(monkeypatch, calls)
    _patch_market_queries(monkeypatch, calls)
    client, _ = build_client()
    with client:
        assert client.get("/api/strategies", headers=HEADERS).status_code == 200
        assert (
            client.post(
                "/api/risk/kill-switch",
                headers=HEADERS,
                json={"enabled": True, "reason": "test"},
            ).status_code
            == 200
        )
        assert client.get("/api/market/BTC-USDT", headers=HEADERS).status_code == 200
        assert (
            client.put(
                "/api/strategies/str_1",
                headers=HEADERS,
                json={"name": "修改后的策略"},
            ).status_code
            == 200
        )
    assert ("strategies", None) in calls
    assert ("kill_switch", {"enabled": True, "reason": "test"}) in calls
    assert any(name == "market_data" and args["symbol"] == "BTC-USDT" for name, args in calls)
    assert calls[-1] == (
        "edit_strategy",
        {"strategy_id": "str_1", "name": "修改后的策略"},
    )


def test_market_tickers_are_forwarded_with_symbols(monkeypatch: object) -> None:
    """验证批量行情按 symbols 参数查询，且不会命中单合约路由。"""
    calls: list[tuple[str, Any]] = []
    _patch_market_queries(monkeypatch, calls)
    client, _ = build_client()
    with client:
        response = client.get(
            "/api/market/tickers",
            headers=HEADERS,
            params={"symbols": "BTC-USDT,ETH-USDT"},
        )
    assert response.status_code == 200
    assert response.json()["tickers"]["BTC-USDT"]["last_price"] == "100"
    assert (
        "tickers",
        {"wanted": ["BTC-USDT", "ETH-USDT"], "account": None},
    ) in calls


def test_account_id_is_forwarded_as_worker_key(monkeypatch: object) -> None:
    """验证 account_id 解析为运行时键后传给行情/持仓服务，未指定时不附带。"""
    import astra_trade.backend.modules.exchange.service as exchange_service

    async def fake_account_key(account_id: int | None) -> str | None:
        return f"htx-1:futures-{account_id}" if account_id else None

    monkeypatch.setattr(exchange_service, "account_key", fake_account_key)  # type: ignore[attr-defined]
    calls: list[tuple[str, Any]] = []
    _patch_trading_queries(monkeypatch, calls)
    _patch_market_queries(monkeypatch, calls)
    client, _ = build_client()
    with client:
        assert (
            client.get(
                "/api/market/tickers",
                headers=HEADERS,
                params={"symbols": "BTC-USDT", "account_id": 5},
            ).status_code
            == 200
        )
        assert client.get("/api/positions", headers=HEADERS).status_code == 200
    assert (
        "tickers",
        {"wanted": ["BTC-USDT"], "account": "htx-1:futures-5"},
    ) in calls
    # 未指定账户时不应附带 account 键，保持与旧版 Worker 契约一致。
    assert ("positions", None) in calls


def test_exchange_status_has_no_secret() -> None:
    """验证交易所配置摘要不返回密钥字段。"""
    client, _ = build_client()
    with client:
        payload = client.get("/api/exchange/status", headers=HEADERS).json()
    assert "api_key" not in payload
    assert "api_secret" not in payload
    assert payload["exchange_code"] == "htx"


class FakeExchangeRepository:
    """内存版交易所仓储，只实现充值端点与资金流水端点用到的方法。"""

    def __init__(self) -> None:
        self.calls: list[tuple[int, Any]] = []
        self.flow_calls: list[tuple[int, int]] = []
        self.error: Exception | None = None

    async def deposit_demo_funds(self, account_id: int, amount: Any) -> ExchangeAccountConfig:
        """记录参数并返回模拟账户。"""
        if self.error is not None:
            raise self.error
        self.calls.append((account_id, amount))
        return ExchangeAccountConfig(
            exchange=ExchangeConfig(exchange_code="htx", exchange_no="htx-1", demo=True),
            id=account_id,
            account_code="htx-1-futures",
            account_name="模拟账户",
            demo_balance=Decimal("1500.000000000000000000"),
        )

    async def list_cash_flows(self, account_id: int, *, limit: int = 200) -> list[dict[str, Any]]:
        """记录参数并返回一条资金流水。"""
        if self.error is not None:
            raise self.error
        self.flow_calls.append((account_id, limit))
        return [
            {
                "flow_id": 7,
                "exchange_id": 1,
                "account_id": account_id,
                "flow_type": "deposit",
                "amount": "500.000000000000000000",
                "balance_after": "1500.000000000000000000",
                "currency": "USDT",
                "remark": "充入模拟资金",
                "created_at_ms": 1000,
            }
        ]


def test_deposit_demo_funds_endpoint(monkeypatch: object) -> None:
    """验证充值端点透传金额、返回最新余额并区分错误码。"""
    import astra_trade.backend.modules.exchange.service.account_service as account_service

    repository = FakeExchangeRepository()
    monkeypatch.setattr(account_service, "_exchange_repository", lambda: repository)  # type: ignore[attr-defined]
    client, _ = build_client()
    with client:
        response = client.post(
            "/api/exchange-accounts/11/deposit", headers=HEADERS, json={"amount": 500}
        )
        missing = client.post("/api/exchange-accounts/11/deposit", headers=HEADERS, json={})
        repository.error = ValueError("只有模拟交易所的账户可以充入金额")
        rejected = client.post(
            "/api/exchange-accounts/11/deposit", headers=HEADERS, json={"amount": 1}
        )
        repository.error = KeyError("账户不存在: 11")
        absent = client.post(
            "/api/exchange-accounts/11/deposit", headers=HEADERS, json={"amount": 1}
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["demo"] is True
    assert payload["demo_balance"] == "1500.000000000000000000"
    assert repository.calls == [(11, 500)]
    assert missing.status_code == 400
    assert rejected.status_code == 400
    assert absent.status_code == 404


def test_exchange_cash_flows_endpoint(monkeypatch: object) -> None:
    """验证资金流水端点透传账户与条数，账户不存在时返回 404。"""
    import astra_trade.backend.modules.exchange.service.account_service as account_service

    repository = FakeExchangeRepository()
    monkeypatch.setattr(account_service, "_exchange_repository", lambda: repository)  # type: ignore[attr-defined]
    client, _ = build_client()
    with client:
        response = client.get(
            "/api/exchange-accounts/11/cash-flows", headers=HEADERS, params={"limit": 50}
        )
        repository.error = KeyError("账户不存在: 11")
        absent = client.get("/api/exchange-accounts/11/cash-flows", headers=HEADERS)

    assert response.status_code == 200
    flows = response.json()
    assert len(flows) == 1
    assert flows[0]["flow_type"] == "deposit"
    assert flows[0]["amount"] == "500.000000000000000000"
    assert flows[0]["balance_after"] == "1500.000000000000000000"
    assert repository.flow_calls == [(11, 50)]
    assert absent.status_code == 404


class FakeAIModelRepository:
    """内存版模型仓储，只实现测试端点用到的方法。"""

    def __init__(self, *models: Any) -> None:
        self.models = list(models)

    async def get(self, model_id: str) -> Any | None:
        """按主键取模型。"""
        for model in self.models:
            if model.model_id == model_id:
                return model
        return None

    async def list(self, provider_id: str | None = None) -> list[Any]:
        """列出模型，可按供应商过滤。"""
        return [
            model
            for model in self.models
            if provider_id is None or model.provider_id == provider_id
        ]


class FakeAIProviderRepository:
    """内存版供应商仓储，可返回带明文 Key 的配置。"""

    def __init__(self, provider: Any | None) -> None:
        self.provider = provider

    async def get(self, provider_id: str, *, include_secret: bool = False) -> Any | None:
        """按主键取供应商。"""
        if self.provider is not None and self.provider.provider_id == provider_id:
            return self.provider
        return None


class FakeLlmClient:
    """返回预设结果或抛错的假模型客户端。"""

    model = "deepseek-chat"

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls = 0
        self.kwargs: dict[str, Any] = {}

    async def complete(self, messages: Any, **kwargs: Any) -> Any:
        """模拟一次最小编码请求。"""
        self.calls += 1
        self.kwargs = kwargs
        if self.error is not None:
            raise self.error
        return ModelResponse(content='{"ok": true}', model=self.model)


def _ai_fixtures(api_key: str = "sk-test") -> tuple[Any, Any]:
    """构造测试用的模型与供应商配置。"""
    from astra_trade.backend.modules.llm.models.dto.llm import AIModelConfig, AIProviderConfig

    provider = AIProviderConfig(
        provider_id="prov1",
        name="DeepSeek",
        provider_type="openai_compatible",
        base_url="https://api.deepseek.com",
        api_key=api_key,
    )
    model = AIModelConfig(model_id="m1", provider_id="prov1", model_name="deepseek-chat")
    return model, provider


def test_ai_model_test_endpoint(monkeypatch: object) -> None:
    """验证单模型测试返回成功信息与延迟，失败不抛 500。"""
    import astra_trade.backend.modules.llm.adapters as llm_adapters
    import astra_trade.backend.modules.llm.service.model_service as llm_model_service
    import astra_trade.backend.modules.llm.service.provider_service as llm_provider_service

    model, provider = _ai_fixtures()
    fake = FakeLlmClient()
    monkeypatch.setattr(
        llm_model_service, "_ai_model_repository", lambda: FakeAIModelRepository(model)
    )  # type: ignore[attr-defined]
    monkeypatch.setattr(
        llm_provider_service,
        "_ai_provider_repository",
        lambda: FakeAIProviderRepository(provider),
    )  # type: ignore[attr-defined]
    monkeypatch.setattr(llm_adapters, "create_llm_client", lambda p, m: fake)  # type: ignore[attr-defined]
    client, _ = build_client()
    with client:
        ok = client.post("/api/ai/models/m1/test", headers=HEADERS)
        missing = client.post("/api/ai/models/absent/test", headers=HEADERS)

    assert ok.status_code == 200
    payload = ok.json()
    assert payload["ok"] is True
    assert payload["model_name"] == "deepseek-chat"
    assert payload["provider_name"] == "DeepSeek"
    assert "连通正常" in payload["message"]
    assert payload["latency_ms"] >= 0
    assert fake.calls == 1
    # 推理模型会把预算先花在 reasoning 上：必须留足 token 并允许空正文，
    # 否则可用的模型会被误判为「响应缺少 content」。
    assert fake.kwargs["max_tokens"] >= 256
    assert fake.kwargs["allow_empty"] is True
    assert fake.kwargs["response_format"] is False
    assert missing.status_code == 404

    # 模型调用失败时返回 ok=false 与原因，界面直接展示。
    broken = FakeLlmClient(error=LlmUnavailable("DeepSeek HTTP 401: unauthorized"))
    monkeypatch.setattr(llm_adapters, "create_llm_client", lambda p, m: broken)  # type: ignore[attr-defined]
    client, _ = build_client()
    with client:
        failed = client.post("/api/ai/models/m1/test", headers=HEADERS)
    assert failed.status_code == 200
    assert failed.json()["ok"] is False
    assert "401" in failed.json()["message"]


def test_ai_provider_test_endpoint(monkeypatch: object) -> None:
    """验证供应商测试逐个模型真实请求并汇总结果。"""
    import astra_trade.backend.modules.llm.adapters as llm_adapters
    import astra_trade.backend.modules.llm.service.model_service as llm_model_service
    import astra_trade.backend.modules.llm.service.provider_service as llm_provider_service
    from astra_trade.backend.modules.llm.models.dto.llm import AIModelConfig

    _, provider = _ai_fixtures()
    first = AIModelConfig(model_id="m1", provider_id="prov1", model_name="deepseek-chat")
    second = AIModelConfig(model_id="m2", provider_id="prov1", model_name="deepseek-reasoner")
    broken = {"m2"}

    def factory(prov: Any, model: Any) -> FakeLlmClient:
        """按模型决定成功或失败。"""
        if model.model_id in broken:
            return FakeLlmClient(
                error=LlmUnavailable("DeepSeek HTTP 401 认证失败，请检查 API Key 是否正确或已过期")
            )
        return FakeLlmClient()

    monkeypatch.setattr(
        llm_model_service,
        "_ai_model_repository",
        lambda: FakeAIModelRepository(first, second),
    )  # type: ignore[attr-defined]
    monkeypatch.setattr(
        llm_provider_service,
        "_ai_provider_repository",
        lambda: FakeAIProviderRepository(provider),
    )  # type: ignore[attr-defined]
    monkeypatch.setattr(llm_adapters, "create_llm_client", factory)  # type: ignore[attr-defined]
    client, _ = build_client()
    with client:
        partial = client.post("/api/ai/providers/prov1/test", headers=HEADERS)
        missing = client.post("/api/ai/providers/absent/test", headers=HEADERS)

    payload = partial.json()
    assert payload["total"] == 2
    assert payload["passed"] == 1
    assert payload["ok"] is False
    assert "1/2 个模型连通正常" in payload["message"]
    assert "deepseek-reasoner" in payload["message"]
    assert [item["ok"] for item in payload["results"]] == [True, False]
    assert missing.status_code == 404

    # 全部模型通时返回 ok=true 与通过数。
    broken.clear()
    client, _ = build_client()
    with client:
        all_ok = client.post("/api/ai/providers/prov1/test", headers=HEADERS)
    assert all_ok.json()["ok"] is True
    assert all_ok.json()["message"] == "2/2 个模型连通正常"


def test_ai_provider_test_without_models(monkeypatch: object) -> None:
    """验证供应商下没有模型时不发请求，直接提示先新增模型。"""
    import astra_trade.backend.modules.llm.adapters as llm_adapters
    import astra_trade.backend.modules.llm.service.model_service as llm_model_service
    import astra_trade.backend.modules.llm.service.provider_service as llm_provider_service

    _, provider = _ai_fixtures()
    monkeypatch.setattr(llm_model_service, "_ai_model_repository", lambda: FakeAIModelRepository())  # type: ignore[attr-defined]
    monkeypatch.setattr(
        llm_provider_service,
        "_ai_provider_repository",
        lambda: FakeAIProviderRepository(provider),
    )  # type: ignore[attr-defined]
    calls: list[int] = []
    monkeypatch.setattr(llm_adapters, "create_llm_client", lambda p, m: calls.append(1))  # type: ignore[attr-defined]
    client, _ = build_client()
    with client:
        response = client.post("/api/ai/providers/prov1/test", headers=HEADERS)

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert response.json()["total"] == 0
    assert "还没有模型" in response.json()["message"]
    assert calls == []


def test_model_payload_formats_temperature() -> None:
    """验证模型 DTO 的温度是短浮点数，而不是 21 位小数字符串。"""
    from decimal import Decimal
    from types import SimpleNamespace

    from astra_trade.backend.modules.llm.service.model_service import _model_payload

    item = SimpleNamespace(
        model_id="m1",
        provider_id="prov1",
        model_name="deepseek-chat",
        display_name="",
        label="",
        max_tokens=2048,
        temperature=Decimal("0.200000000000000000"),
        enabled=True,
        is_default=True,
        extra={},
    )
    payload = _model_payload(item)
    assert payload["temperature"] == 0.2
    assert isinstance(payload["temperature"], float)


def test_ai_model_test_without_api_key(monkeypatch: object) -> None:
    """验证缺少 API Key 时直接返回可读原因（不发起请求）。"""
    import astra_trade.backend.modules.llm.service.model_service as llm_model_service
    import astra_trade.backend.modules.llm.service.provider_service as llm_provider_service

    model, provider = _ai_fixtures(api_key="")
    monkeypatch.setattr(
        llm_model_service, "_ai_model_repository", lambda: FakeAIModelRepository(model)
    )  # type: ignore[attr-defined]
    monkeypatch.setattr(
        llm_provider_service,
        "_ai_provider_repository",
        lambda: FakeAIProviderRepository(provider),
    )  # type: ignore[attr-defined]
    client, _ = build_client()
    with client:
        response = client.post("/api/ai/models/m1/test", headers=HEADERS)

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert "API Key" in response.json()["message"]


class FakeSystemConfigRepository:
    """内存版 sys_config 仓储。"""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def get(self, key: str, default: str | None = None) -> str | None:
        return self.values.get(key, default)

    async def get_prefix(self, prefix: str) -> dict[str, str]:
        return {key: value for key, value in self.values.items() if key.startswith(prefix)}

    async def set(self, key: str, value: str, *, description: str | None = None) -> str:
        self.values[key] = value
        return value


def test_ui_theme_settings_api(monkeypatch: object) -> None:
    """验证主题通过 后台服务 API 写入 sys_config。"""
    import astra_trade.backend.modules.system.service.system_service as system_service

    repository = FakeSystemConfigRepository()
    monkeypatch.setattr(system_service, "_system_config_repository", lambda: repository)  # type: ignore[attr-defined]
    client, _ = build_client()
    with client:
        default = client.get("/api/ui/settings", headers=HEADERS)
        saved = client.put("/api/ui/settings", headers=HEADERS, json={"theme": "dark"})
        loaded = client.get("/api/ui/settings", headers=HEADERS)

    assert default.json()["theme"] == "light"
    assert default.json()["close_action"] == "background"
    assert default.json()["close_prompt"] is True
    assert default.json()["sidebar_collapsed"] is False
    assert default.json()["market_side_collapsed"] is False
    assert saved.json()["theme"] == "dark"
    assert loaded.json()["theme"] == "dark"
    assert repository.values["ui.theme"] == "dark"

    client, _ = build_client()
    with client:
        saved_close = client.put(
            "/api/ui/settings",
            headers=HEADERS,
            json={"close_action": "exit", "close_prompt": False},
        )
        collapsed = client.put(
            "/api/ui/settings", headers=HEADERS, json={"sidebar_collapsed": True}
        )
        market_collapsed = client.put(
            "/api/ui/settings", headers=HEADERS, json={"market_side_collapsed": True}
        )
        restored = client.get("/api/ui/settings", headers=HEADERS)
    assert saved_close.json()["close_action"] == "exit"
    assert saved_close.json()["close_prompt"] is False
    # 导航栏收起状态与行情页盘口面板收起状态都落库，重启后可直接恢复。
    assert collapsed.json()["sidebar_collapsed"] is True
    assert restored.json()["sidebar_collapsed"] is True
    assert repository.values["ui.sidebar_collapsed"] == "true"
    assert market_collapsed.json()["market_side_collapsed"] is True
    assert restored.json()["market_side_collapsed"] is True
    assert repository.values["ui.market_side_collapsed"] == "true"


def test_ui_depth_color_settings_api(monkeypatch: object) -> None:
    """验证盘口配色方案的持久化与非法值拦截。"""
    import astra_trade.backend.modules.system.service.system_service as system_service

    repository = FakeSystemConfigRepository()
    monkeypatch.setattr(system_service, "_system_config_repository", lambda: repository)  # type: ignore[attr-defined]
    client, _ = build_client()
    with client:
        default = client.get("/api/ui/settings", headers=HEADERS)
        saved = client.put("/api/ui/settings", headers=HEADERS, json={"depth_color": "intl"})
        invalid = client.put("/api/ui/settings", headers=HEADERS, json={"depth_color": "rainbow"})
        loaded = client.get("/api/ui/settings", headers=HEADERS)

    # 默认 A股习惯（买红卖绿），切换后持久化为交易所习惯。
    assert default.json()["depth_color"] == "cn"
    assert saved.json()["depth_color"] == "intl"
    assert loaded.json()["depth_color"] == "intl"
    assert repository.values["ui.depth_color"] == "intl"
    assert invalid.status_code == 400


class FakeMarketRepository:
    """内存版 K 线仓储，只实现历史裁剪。"""

    def __init__(self) -> None:
        self.cutoffs: list[int] = []

    async def prune_closed(
        self,
        before_ms: int,
        *,
        batch_size: int = 5000,
        min_keep_per_series: int = 0,
    ) -> int:
        """记录截止时间并返回固定删除行数。"""
        _ = batch_size, min_keep_per_series
        self.cutoffs.append(before_ms)
        return 7


def _patch_shrink(monkeypatch: object) -> None:
    """把 SQLite 收缩替换成空操作，避免单元测试真的连库。"""
    import astra_trade.backend.infra.db.engine as db_module

    async def noop() -> None:
        return None

    monkeypatch.setattr(db_module, "shrink_memory", noop)  # type: ignore[attr-defined]


def test_system_cleanup_memory_scope(monkeypatch: object) -> None:
    """验证清理内存同步清理交易运行时缓存并返回前后内存快照。"""
    import astra_trade.backend.modules.system.service.system_service as system_service

    _patch_shrink(monkeypatch)
    repository = FakeSystemConfigRepository()
    monkeypatch.setattr(system_service, "_system_config_repository", lambda: repository)  # type: ignore[attr-defined]
    client, _ = build_client()
    with client:
        response = client.post("/api/system/cleanup", headers=HEADERS, json={"scope": "memory"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["scope"] == "memory"
    assert payload["released_bytes"] >= 0
    # 后台服务自身应出现在快照中。
    assert "backend" in payload["before"]
    assert payload["details"]["worker"] == {"deep": False, "expired_cache": 0}
    # 本次清理时间同时返回并写入 sys_config。
    assert payload["last_cleanup_ms"] > 0
    assert repository.values["system.last_cleanup_ms"] == str(payload["last_cleanup_ms"])


class _BrokenWorkerRuntime:
    """清理时抛出异常的运行时，验证 后台服务 仍能完成本地清理。"""

    kline_session_mode = "rolling_24h"

    @property
    def market_hub(self) -> Any:
        """在清理读取行情总线时抛错。"""
        raise RuntimeError("worker down")


def test_system_cleanup_survives_worker_failure(monkeypatch: object) -> None:
    """验证交易运行时清理失败时仍返回 200，并把失败写进细节。"""
    from astra_trade.backend.modules.system.common import CLEANUP_SCOPES

    _patch_shrink(monkeypatch)
    manager = FakeManager()
    app = create_app(  # type: ignore[arg-type]
        manager,
        TOKEN,
        start_runtime=False,
        worker_runtime=_BrokenWorkerRuntime(),
        agent_runtime=FakeAgentRuntime(),
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/system/cleanup", headers=HEADERS, json={"scope": "memory", "deep": True}
        )
    assert response.status_code == 200
    assert "error" in response.json()["details"]["worker"]
    assert CLEANUP_SCOPES == ("memory", "market_history")


def test_system_cleanup_market_history_scope(monkeypatch: object) -> None:
    """验证裁剪 K 线按保留天数计算截止时间，并拦截非法参数。"""
    import astra_trade.backend.modules.market.service.market_service as market_service

    _patch_shrink(monkeypatch)
    repository = FakeMarketRepository()
    archived_cutoffs: list[int] = []

    async def fake_archive(cutoff_ms: int) -> tuple[bool, int, str]:
        archived_cutoffs.append(cutoff_ms)
        return True, 7, "ok"

    monkeypatch.setattr(market_service, "_market_repository", lambda: repository)  # type: ignore[attr-defined]
    monkeypatch.setattr(market_service, "archive_closed_klines", fake_archive)  # type: ignore[attr-defined]
    client, _ = build_client()
    with client:
        response = client.post(
            "/api/system/cleanup",
            headers=HEADERS,
            json={"scope": "market_history", "keep_days": 30},
        )
        invalid_days = client.post(
            "/api/system/cleanup",
            headers=HEADERS,
            json={"scope": "market_history", "keep_days": 0},
        )
        bad_scope = client.post(
            "/api/system/cleanup", headers=HEADERS, json={"scope": "everything"}
        )

    assert response.status_code == 200
    details = response.json()["details"]
    assert details["deleted_rows"] == 7
    assert details["keep_days"] == 30
    assert details["cutoff_ms"] == repository.cutoffs[0]
    assert archived_cutoffs == repository.cutoffs
    assert invalid_days.status_code == 400
    assert bad_scope.status_code == 400
    # 被拦截的请求不应真的去删数据。
    assert len(repository.cutoffs) == 1


def test_system_info_reports_memory_and_wal(monkeypatch: object) -> None:
    """验证系统信息带上各进程内存与 WAL 体积字段。"""
    import astra_trade.backend.modules.system.service.system_service as system_service

    # 拦住 sys_config 读取，避免单元测试去连真实数据库。
    monkeypatch.setattr(  # type: ignore[attr-defined]
        system_service, "_system_config_repository", lambda: FakeSystemConfigRepository()
    )
    client, _ = build_client()
    with client:
        payload = client.get("/api/system/info", headers=HEADERS).json()
    assert "backend" in payload["memory"]
    assert payload["database_wal_size"] >= 0


def test_system_info_reports_persisted_cleanup_time(monkeypatch: object) -> None:
    """验证上次清理时间落库后，重启（新建 app）仍能读回。"""
    import astra_trade.backend.modules.system.service.system_service as system_service

    repository = FakeSystemConfigRepository()
    monkeypatch.setattr(system_service, "_system_config_repository", lambda: repository)  # type: ignore[attr-defined]

    # 从未清理过：字段为 None，界面显示「尚未执行」。
    client, _ = build_client()
    with client:
        assert client.get("/api/system/info", headers=HEADERS).json()["last_cleanup_ms"] is None

    repository.values["system.last_cleanup_ms"] = "1700000000000"
    # 新进程重新读库，模拟重启后回显。
    client, _ = build_client()
    with client:
        payload = client.get("/api/system/info", headers=HEADERS).json()
    assert payload["last_cleanup_ms"] == 1700000000000


def test_system_info_reports_job_statuses(monkeypatch: object) -> None:
    """验证系统信息接口原样上报受管 job 状态快照。"""
    import astra_trade.backend.modules.system.service.system_service as system_service

    monkeypatch.setattr(  # type: ignore[attr-defined]
        system_service, "_system_config_repository", lambda: FakeSystemConfigRepository()
    )

    class _JobManager(FakeManager):
        def job_statuses(self) -> list[dict[str, Any]]:
            return [{"name": "system.cleanup", "state": "running", "restarts": 0}]

    manager = _JobManager()
    app = create_app(
        manager,  # type: ignore[arg-type]
        TOKEN,
        start_runtime=False,
        worker_runtime=FakeWorkerRuntime(),
        agent_runtime=FakeAgentRuntime(),
    )
    with TestClient(app) as client:
        payload = client.get("/api/system/info", headers=HEADERS).json()
    assert payload["jobs"] == [{"name": "system.cleanup", "state": "running", "restarts": 0}]
