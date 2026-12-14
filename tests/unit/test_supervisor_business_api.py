"""Supervisor 业务数据代理 API 测试。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx
from fastapi.testclient import TestClient
from test_supervisor_api import FakeManager

from astra_trade.apps.supervisor.api import create_app
from astra_trade.libs.domain.account import ExchangeAccountConfig, ExchangeConfig
from astra_trade.libs.llm.errors import LlmUnavailable
from astra_trade.libs.llm.model_response import ModelResponse

TOKEN = "test-token"
HEADERS = {"X-Astra-Token": TOKEN}


class FakeInternalClient:
    """记录请求并返回预设 JSON 的内部客户端。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any, Any]] = []

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        self.calls.append((method, path, json, params))
        if path == "/api/strategies":
            return [{"strategy_id": "str_1", "status": "running"}]
        if path == "/api/risk/config":
            return {"max_leverage": 10}
        if path == "/api/positions":
            return []
        if path == "/api/account":
            return {"equity": "1000"}
        if path == "/api/account/pnl":
            return {
                "range_pnl": "500",
                "total_pnl": "-6.8",
                "latest_equity": "1500",
                "updated_at_ms": 1000,
            }
        if path == "/api/status":
            return {"ready": True}
        if path == "/api/market/tickers":
            return {"tickers": {"BTC-USDT": {"last_price": "100"}}}
        if path.startswith("/api/market/"):
            return {"ticker": {"last_price": "100"}, "klines": []}
        return {"ok": True}


def build_client() -> tuple[TestClient, FakeInternalClient]:
    """构造测试客户端与假内部客户端。"""
    manager = FakeManager()
    fake = FakeInternalClient()
    app = create_app(
        manager,  # type: ignore[arg-type]
        TOKEN,
        start_processes=False,
        worker_client=fake,  # type: ignore[arg-type]
        agent_client=fake,  # type: ignore[arg-type]
    )
    return TestClient(app), fake


def test_business_api_requires_token() -> None:
    """验证业务接口需要内部令牌。"""
    client, _ = build_client()
    with client:
        assert client.get("/api/strategies").status_code == 401


def test_dashboard_aggregates() -> None:
    """验证仪表盘聚合账户、持仓、策略与状态。"""
    client, _ = build_client()
    with client:
        response = client.get("/api/dashboard", headers=HEADERS)
    assert response.status_code == 200
    payload = response.json()
    assert payload["account"]["equity"] == "1000"
    assert payload["strategies"][0]["strategy_id"] == "str_1"
    assert payload["supervisor"]["supervisor_pid"] == 123


def test_dashboard_keeps_total_pnl_without_range() -> None:
    """未指定区间时累计盈亏仍然返回，只有区间盈亏留空。"""
    client, fake = build_client()
    with client:
        response = client.get("/api/dashboard", headers=HEADERS)
    assert response.status_code == 200
    pnl = response.json()["pnl"]
    # 累计盈亏与区间无关，不能因为缺 start_ms 就丢掉。
    assert pnl["total_pnl"] == "-6.8"
    assert pnl["range_pnl"] is None
    # 兜底用 0 请求全历史，避免漏传必填参数导致整个请求失败。
    pnl_params = [call[3] for call in fake.calls if call[1] == "/api/account/pnl"]
    assert pnl_params and pnl_params[0]["start_ms"] == 0


def test_strategy_and_risk_proxy() -> None:
    """验证策略与风控请求被转发。"""
    client, fake = build_client()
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
    paths = [call[1] for call in fake.calls]
    assert "/api/strategies" in paths
    method, path, body, _ = fake.calls[-1]
    assert (method, path, body) == (
        "PUT",
        "/api/strategies/str_1",
        {"name": "修改后的策略"},
    )
    assert "/api/risk/kill-switch" in paths
    assert "/api/market/BTC-USDT" in paths


def test_market_tickers_are_forwarded_with_symbols() -> None:
    """验证批量行情请求被转发到 Worker，且不会命中单合约路由。"""
    client, fake = build_client()
    with client:
        response = client.get(
            "/api/market/tickers",
            headers=HEADERS,
            params={"symbols": "BTC-USDT,ETH-USDT"},
        )
    assert response.status_code == 200
    assert response.json()["tickers"]["BTC-USDT"]["last_price"] == "100"
    method, path, _, params = fake.calls[-1]
    assert (method, path) == ("GET", "/api/market/tickers")
    assert params == {"symbols": "BTC-USDT,ETH-USDT"}


def test_account_id_is_forwarded_as_worker_key(monkeypatch: object) -> None:
    """验证 account_id 解析为运行时键后透传给 Worker，未指定时不附带。"""
    import astra_trade.apps.supervisor.api as api_module

    async def fake_account_key(account_id: int | None) -> str | None:
        return f"htx-1:futures-{account_id}" if account_id else None

    monkeypatch.setattr(api_module, "_account_key", fake_account_key)  # type: ignore[attr-defined]
    client, fake = build_client()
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
    _, path, _, params = fake.calls[-2]
    assert path == "/api/market/tickers"
    assert params == {"symbols": "BTC-USDT", "account": "htx-1:futures-5"}
    # 未指定账户时不应附带 account 键，保持与旧版 Worker 契约一致。
    method, path, _, params = fake.calls[-1]
    assert (method, path, params) == ("GET", "/api/positions", None)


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
    import astra_trade.apps.supervisor.api as api_module

    repository = FakeExchangeRepository()
    monkeypatch.setattr(api_module, "_exchange_repository", lambda: repository)  # type: ignore[attr-defined]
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
    import astra_trade.apps.supervisor.api as api_module

    repository = FakeExchangeRepository()
    monkeypatch.setattr(api_module, "_exchange_repository", lambda: repository)  # type: ignore[attr-defined]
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
    from astra_trade.libs.llm.models import AIModelConfig, AIProviderConfig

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
    import astra_trade.apps.supervisor.api as api_module

    model, provider = _ai_fixtures()
    fake = FakeLlmClient()
    monkeypatch.setattr(api_module, "_ai_model_repository", lambda: FakeAIModelRepository(model))  # type: ignore[attr-defined]
    monkeypatch.setattr(
        api_module, "_ai_provider_repository", lambda: FakeAIProviderRepository(provider)
    )  # type: ignore[attr-defined]
    monkeypatch.setattr(api_module, "create_llm_client", lambda p, m: fake)  # type: ignore[attr-defined]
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
    monkeypatch.setattr(api_module, "create_llm_client", lambda p, m: broken)  # type: ignore[attr-defined]
    client, _ = build_client()
    with client:
        failed = client.post("/api/ai/models/m1/test", headers=HEADERS)
    assert failed.status_code == 200
    assert failed.json()["ok"] is False
    assert "401" in failed.json()["message"]


def test_ai_provider_test_endpoint(monkeypatch: object) -> None:
    """验证供应商测试逐个模型真实请求并汇总结果。"""
    import astra_trade.apps.supervisor.api as api_module
    from astra_trade.libs.llm.models import AIModelConfig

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
        api_module, "_ai_model_repository", lambda: FakeAIModelRepository(first, second)
    )  # type: ignore[attr-defined]
    monkeypatch.setattr(
        api_module, "_ai_provider_repository", lambda: FakeAIProviderRepository(provider)
    )  # type: ignore[attr-defined]
    monkeypatch.setattr(api_module, "create_llm_client", factory)  # type: ignore[attr-defined]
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
    import astra_trade.apps.supervisor.api as api_module

    _, provider = _ai_fixtures()
    monkeypatch.setattr(api_module, "_ai_model_repository", lambda: FakeAIModelRepository())  # type: ignore[attr-defined]
    monkeypatch.setattr(
        api_module, "_ai_provider_repository", lambda: FakeAIProviderRepository(provider)
    )  # type: ignore[attr-defined]
    calls: list[int] = []
    monkeypatch.setattr(api_module, "create_llm_client", lambda p, m: calls.append(1))  # type: ignore[attr-defined]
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

    import astra_trade.apps.supervisor.api as api_module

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
    payload = api_module._model_payload(item)
    assert payload["temperature"] == 0.2
    assert isinstance(payload["temperature"], float)


def test_ai_model_test_without_api_key(monkeypatch: object) -> None:
    """验证缺少 API Key 时直接返回可读原因（不发起请求）。"""
    import astra_trade.apps.supervisor.api as api_module

    model, provider = _ai_fixtures(api_key="")
    monkeypatch.setattr(api_module, "_ai_model_repository", lambda: FakeAIModelRepository(model))  # type: ignore[attr-defined]
    monkeypatch.setattr(
        api_module, "_ai_provider_repository", lambda: FakeAIProviderRepository(provider)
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
    """验证主题通过 Supervisor API 写入 sys_config。"""
    import astra_trade.apps.supervisor.api as api_module

    repository = FakeSystemConfigRepository()
    monkeypatch.setattr(api_module, "_system_config_repository", lambda: repository)  # type: ignore[attr-defined]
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
    import astra_trade.apps.supervisor.api as api_module

    repository = FakeSystemConfigRepository()
    monkeypatch.setattr(api_module, "_system_config_repository", lambda: repository)  # type: ignore[attr-defined]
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

    async def prune_closed(self, before_ms: int, *, batch_size: int = 5000) -> int:
        """记录截止时间并返回固定删除行数。"""
        self.cutoffs.append(before_ms)
        return 7


def _patch_shrink(monkeypatch: object) -> None:
    """把 SQLite 收缩替换成空操作，避免单元测试真的连库。"""
    import astra_trade.libs.storage.db as db_module

    async def noop() -> None:
        return None

    monkeypatch.setattr(db_module, "shrink_memory", noop)  # type: ignore[attr-defined]


def test_system_cleanup_memory_scope(monkeypatch: object) -> None:
    """验证清理内存转发 Worker 并返回前后内存快照。"""
    import astra_trade.apps.supervisor.api as api_module

    _patch_shrink(monkeypatch)
    repository = FakeSystemConfigRepository()
    monkeypatch.setattr(api_module, "_system_config_repository", lambda: repository)  # type: ignore[attr-defined]
    client, fake = build_client()
    with client:
        response = client.post("/api/system/cleanup", headers=HEADERS, json={"scope": "memory"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["scope"] == "memory"
    assert payload["released_bytes"] >= 0
    # 无论子进程是否运行，Supervisor 自身都应出现在快照中。
    assert "supervisor" in payload["before"]
    assert payload["details"]["worker"] == {"ok": True}
    # 本次清理时间同时返回并写入 sys_config。
    assert payload["last_cleanup_ms"] > 0
    assert repository.values["system.last_cleanup_ms"] == str(payload["last_cleanup_ms"])
    method, path, body, _ = fake.calls[-1]
    assert (method, path) == ("POST", "/api/system/cleanup")
    assert body == {"deep": False}


class _BrokenWorkerClient(FakeInternalClient):
    """清理接口返回 503 的 Worker，验证 Supervisor 仍能完成本地清理。"""

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        """对清理路径直接报错。"""
        if path == "/api/system/cleanup":
            raise httpx.HTTPStatusError(
                "worker down",
                request=httpx.Request(method, "http://127.0.0.1"),
                response=httpx.Response(503, text="worker down"),
            )
        return await super().request(method, path, **kwargs)


def test_system_cleanup_survives_worker_failure(monkeypatch: object) -> None:
    """验证 Worker 不可用时仍返回 200，并把失败写进细节。"""
    import astra_trade.apps.supervisor.api as api_module

    _patch_shrink(monkeypatch)
    manager = FakeManager()
    broken = _BrokenWorkerClient()
    app = create_app(  # type: ignore[arg-type]
        manager,
        TOKEN,
        start_processes=False,
        worker_client=broken,
        agent_client=broken,
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/system/cleanup", headers=HEADERS, json={"scope": "memory", "deep": True}
        )
    assert response.status_code == 200
    assert "error" in response.json()["details"]["worker"]
    assert api_module._CLEANUP_SCOPES == ("memory", "market_history")


def test_system_cleanup_market_history_scope(monkeypatch: object) -> None:
    """验证裁剪 K 线按保留天数计算截止时间，并拦截非法参数。"""
    import astra_trade.apps.supervisor.api as api_module

    _patch_shrink(monkeypatch)
    repository = FakeMarketRepository()
    monkeypatch.setattr(api_module, "_market_repository", lambda: repository)  # type: ignore[attr-defined]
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
    assert invalid_days.status_code == 400
    assert bad_scope.status_code == 400
    # 被拦截的请求不应真的去删数据。
    assert len(repository.cutoffs) == 1


def test_system_info_reports_memory_and_wal(monkeypatch: object) -> None:
    """验证系统信息带上各进程内存与 WAL 体积字段。"""
    import astra_trade.apps.supervisor.api as api_module

    # 拦住 sys_config 读取，避免单元测试去连真实数据库。
    monkeypatch.setattr(  # type: ignore[attr-defined]
        api_module, "_system_config_repository", lambda: FakeSystemConfigRepository()
    )
    client, _ = build_client()
    with client:
        payload = client.get("/api/system/info", headers=HEADERS).json()
    assert "supervisor" in payload["memory"]
    assert payload["database_wal_size"] >= 0


def test_system_info_reports_persisted_cleanup_time(monkeypatch: object) -> None:
    """验证上次清理时间落库后，重启（新建 app）仍能读回。"""
    import astra_trade.apps.supervisor.api as api_module

    repository = FakeSystemConfigRepository()
    monkeypatch.setattr(api_module, "_system_config_repository", lambda: repository)  # type: ignore[attr-defined]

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
