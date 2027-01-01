"""阶段 3 单测：提示词清理、定时报告、提案自动应用/回滚、chat 权限与 Tools 标准化。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from astra_trade.backend.app import create_app
from astra_trade.backend.infra.db import Base
from astra_trade.backend.modules.agent.auto.service.gate_service import (
    register_gate_rollback_handler,
)
from astra_trade.backend.modules.agent.chat.service.proposal_service import (
    ProposalError,
    validate_proposal_security,
)
from astra_trade.backend.modules.agent.chat.service.report_service import (
    REPORT_PLACEHOLDER_SPECS,
    ReportService,
    ReportValidationError,
    _resolve_report_prompt,
    build_default_llm_summarizer,
    compute_next_run_ms,
)
from astra_trade.backend.modules.agent.models.entity import (  # noqa: F401
    GateConfigRow,
    ReportRunRow,
    ReportTaskRow,
)
from astra_trade.backend.modules.agent.prompts.loader import load_builtin_sections
from astra_trade.backend.modules.agent.repository import GateRepository, ReportRepository
from astra_trade.backend.modules.agent.tools.catalog import ExposedToolSpec, build_exposed_tools
from astra_trade.backend.modules.agent.tools.common.registry import ToolRegistry
from astra_trade.backend.modules.system.models.entity import ConfigChangeLog  # noqa: F401
from astra_trade.backend.modules.system.repository import ConfigChangeLogRepository
from astra_trade.backend.modules.system.service import config_change_service
from astra_trade.common.contracts.system import BackendStatusDTO, RuntimeStatusDTO

TOKEN = "stage3-test-token"
HEADERS = {"X-Astra-Token": TOKEN}


class _FakeManager:
    def set_listener(self, listener: Any) -> None:
        self.listener = listener

    async def start_all(self) -> None:
        return None

    async def stop_all(self) -> None:
        return None

    def status(self) -> BackendStatusDTO:
        return BackendStatusDTO(
            pid=1,
            version="0.2.3",
            state="healthy",
            started_at_ms=1000,
            runtimes=(RuntimeStatusDTO(name="agent", state="running", started_at_ms=1000),),
        )

    def job_statuses(self) -> list[dict[str, Any]]:
        return []


def test_obsolete_agent_prompts_removed_and_report_templates_loaded() -> None:
    """验证 9 份旧交易决策提示词已清除，且 4 份报告模板正常加载。"""
    legacy_dir = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "astra_trade"
        / "backend"
        / "modules"
        / "agent"
        / "prompts"
        / "builtin"
        / "agent"
    )
    assert list(legacy_dir.glob("*.md")) == []

    keys = {s.key for s in load_builtin_sections()}
    assert {
        "report.daily_review",
        "report.factor_health",
        "report.param_audit",
        "report.risk_anomaly",
    } <= keys
    assert "decision.role" not in keys
    assert "scenario.setup_review" not in keys


def test_compute_next_run_ms_and_validation() -> None:
    """验证 Cron + 时区计算及非法表达式拦截。"""
    base_ms = 1_700_000_000_000
    next_ms = compute_next_run_ms("0 9 * * *", "Asia/Shanghai", base_ms=base_ms)
    assert next_ms > base_ms
    with pytest.raises(ReportValidationError):
        compute_next_run_ms("invalid cron")


def test_proposal_security_boundaries() -> None:
    """验证提案硬红线、fee_rate 禁改、risk_per_trade_pct 仅 ask 与外部污染降级。"""
    with pytest.raises(ProposalError, match="fee_rate"):
        validate_proposal_security(
            {"target": "setup_config", "diff": [{"field": "fee_rate", "new": 0.0002}]},
            permission_mode="ask",
        )
    with pytest.raises(ProposalError, match="stop_loss_enabled"):
        validate_proposal_security(
            {"target": "risk_config", "diff": [{"field": "stop_loss_enabled", "new": False}]},
            permission_mode="auto",
        )
    with pytest.raises(ProposalError, match="仅允许 ask"):
        validate_proposal_security(
            {"target": "setup_config", "diff": [{"field": "risk_per_trade_pct", "new": 0.02}]},
            permission_mode="auto",
        )
    # auto 模式在外部内容污染下必须拒绝直通
    with pytest.raises(ProposalError, match="外部内容"):
        validate_proposal_security(
            {
                "target": "gate_config",
                "gate_code": "G6_HEADROOM",
                "diff": [{"field": "params.min_headroom_r", "new": 1.2}],
            },
            permission_mode="auto",
            has_external_content=True,
        )
    # ask 模式下合规提案通过
    validate_proposal_security(
        {
            "target": "gate_config",
            "gate_code": "G6_HEADROOM",
            "diff": [{"field": "params.min_headroom_r", "new": 1.2}],
        },
        permission_mode="ask",
    )


@pytest.mark.asyncio
async def test_reports_api_proposal_apply_and_rollback(monkeypatch: pytest.MonkeyPatch) -> None:
    """端到端验证 report_task CRUD、手动运行、提案确认修改 gate_config 与一键回滚。"""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, expire_on_commit=False)

    gate_repo = GateRepository(sf)
    report_repo = ReportRepository(sf)
    change_repo = ConfigChangeLogRepository(sf)
    monkeypatch.setattr(config_change_service, "_config_change_repository", lambda: change_repo)

    class _FakeSignalRepo:
        _session_factory = sf

        async def get_setup_config(
            self, *, exchange_id: int = 0, account_id: int = 0
        ) -> dict[str, Any]:
            _ = exchange_id, account_id
            return {"fee_rate": 0.0004, "gate_overrides": {"risk_per_trade_pct": 0.01}}

        async def summarize_performance(self, *, horizon: str = "24h") -> dict[str, Any]:
            return {"horizon": horizon, "count": 10, "avg_r": 0.35}

        async def list_signals(self, *, limit: int = 100) -> list[dict[str, Any]]:
            _ = limit
            return [{"reject_code": "G6_HEADROOM"}, {"reject_code": "G6_HEADROOM"}]

    class _FakeAgentRuntime:
        def __init__(self) -> None:
            self.gate_repository = gate_repo
            self.signal_repository = _FakeSignalRepo()
            self.reset_called = 0

        async def _resolve_account_scope(self) -> dict[str, int]:
            return {"exchange_id": 1, "account_id": 1}

        def reset_scanner_cache(self) -> None:
            self.reset_called += 1

    agent_rt = _FakeAgentRuntime()
    register_gate_rollback_handler(agent_rt)
    await gate_repo.ensure_defaults(exchange_id=1, account_id=1)

    app = create_app(
        _FakeManager(),  # type: ignore[arg-type]
        TOKEN,
        start_runtime=False,
        agent_runtime=agent_rt,
    )
    app.state.report_repository = report_repo

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/api/reports/tasks",
            headers=HEADERS,
            json={"name": "每日复盘", "template_type": "daily_review", "cron_expr": "0 9 * * *"},
        )
        assert created.status_code == 200
        task_id = created.json()["task_id"]

        run_resp = await client.post(f"/api/reports/tasks/{task_id}/run", headers=HEADERS)
        assert run_resp.status_code == 200
        run_id = run_resp.json()["run_id"]
        assert run_resp.json()["status"] == "succeeded"
        assert run_resp.json()["fact_snapshot"]["gate_reject_funnel"]["G6_HEADROOM"] == 2

        # 注入一条待确认的 gate_config 提案并测试应用 -> 回滚
        await report_repo.update_run(
            run_id,
            {
                "proposal_status": "pending",
                "proposals": [
                    {
                        "proposal_id": "prop_1",
                        "target": "gate_config",
                        "gate_code": "G6_HEADROOM",
                        "scope": {"exchange_id": 1, "account_id": 1},
                        "diff": [{"field": "params.min_headroom_r", "old": 1.5, "new": 0.9}],
                        "reason": "test",
                        "status": "pending",
                    }
                ],
            },
        )
        decided = await client.post(
            f"/api/reports/runs/{run_id}/proposals/prop_1/decision",
            headers=HEADERS,
            json={"action": "apply", "exchange_id": 1, "target_account_id": 1},
        )
        assert decided.status_code == 200
        assert decided.json()["proposal_status"] == "applied"
        updated_gate = await gate_repo.get_for_account("G6_HEADROOM", exchange_id=1, account_id=1)
        assert updated_gate is not None
        assert updated_gate["params"]["min_headroom_r"] == 0.9

        # 验证 proposal 已自动关联 change_log_id，可直接一键回滚
        assert decided.json()["proposals"][0]["change_log_id"] is not None

        rb = await client.post(
            f"/api/reports/runs/{run_id}/proposals/prop_1/rollback",
            headers=HEADERS,
        )
        assert rb.status_code == 200
        assert rb.json()["proposal_status"] == "rolled_back"
        reverted_gate = await gate_repo.get_for_account("G6_HEADROOM", exchange_id=1, account_id=1)
        assert reverted_gate is not None
        assert reverted_gate["params"]["min_headroom_r"] == 1.5

        deleted = await client.delete(f"/api/reports/tasks/{task_id}", headers=HEADERS)
        assert deleted.status_code == 200

        vars_resp = await client.get("/api/reports/variables", headers=HEADERS)
        assert vars_resp.status_code == 200
        var_items = vars_resp.json()
        assert len(var_items) == len(REPORT_PLACEHOLDER_SPECS)
        var_keys = {item["key"] for item in var_items}
        assert {"fact_snapshot", "generated_at", "gate_reject_funnel", "gate_configs"} <= var_keys

    # 确保 ReportService 直接运行正常
    svc = ReportService(report_repo, runtime=agent_rt)
    assert await svc.list_tasks() == []
    await engine.dispose()


def test_resolve_report_prompt_exact_placeholders_and_fallback() -> None:
    """验证单字段占位符精确替换（不重复追加整包快照）及无占位符时兜底追加。"""
    snapshot = {
        "template_type": "custom",
        "generated_at_ms": 1_700_000_000_000,
        "scope": {"exchange_id": 1, "account_id": 2},
        "recent_signals_count": 42,
        "signals_performance_24h": {"count": 10, "avg_r": 0.25},
        "gate_reject_funnel": {"G3_NET_RR": 5},
    }
    rendered = _resolve_report_prompt(
        "custom",
        snapshot,
        "时间：${generated_at}\n样本数：${recent_signals_count}\n拦截：${gate_reject_funnel}",
        timezone="Asia/Shanghai",
    )
    assert "2023-11-15" in rendered
    assert "样本数：42" in rendered
    assert '"G3_NET_RR": 5' in rendered
    assert "事实快照（JSON，严禁编造数字）" not in rendered
    assert "signals_performance_24h" not in rendered

    utc_rendered = _resolve_report_prompt(
        "custom", snapshot, "时间：${generated_at}", timezone="UTC"
    )
    assert "2023-11-14" in utc_rendered
    assert "UTC" in utc_rendered

    fallback = _resolve_report_prompt("custom", snapshot, "请帮我总结一下。", timezone="UTC")
    assert "事实快照（JSON，严禁编造数字）" in fallback
    assert '"recent_signals_count": 42' in fallback


@pytest.mark.asyncio
async def test_default_llm_summarizer_uses_adapters_and_disables_json_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证默认报告解读器正确从 llm.adapters 导入并以 response_format=False 请求 Markdown。"""
    from types import SimpleNamespace

    import astra_trade.backend.modules.llm.adapters as llm_adapters

    captured: dict[str, Any] = {}

    class _FakeClient:
        async def complete(self, messages: Any, **kwargs: Any) -> Any:
            captured["messages"] = messages
            captured["kwargs"] = kwargs
            return SimpleNamespace(
                content="## 参数审计报告\n\n一切正常。",
                model="test-model",
                prompt_tokens=120,
                completion_tokens=45,
            )

    monkeypatch.setattr(llm_adapters, "create_llm_client", lambda _p, _m: _FakeClient())

    class _ProvRepo:
        async def list(self, *, include_secret: bool = False) -> list[Any]:
            _ = include_secret
            return [SimpleNamespace(provider_id="p1", enabled=True)]

    class _ModelRepo:
        async def list(self) -> list[Any]:
            return [
                SimpleNamespace(
                    model_id="m1",
                    provider_id="p1",
                    model_name="test-model",
                    enabled=True,
                    is_default=True,
                    max_tokens=16384,
                )
            ]

    runtime = SimpleNamespace(provider_repository=_ProvRepo(), model_repository=_ModelRepo())
    summarizer = build_default_llm_summarizer(runtime)
    assert summarizer is not None

    md, proposals, model_name, tokens = await summarizer(
        "param_audit", {"recent_signals_count": 100}, "样本数：${recent_signals_count}", "UTC"
    )
    assert "参数审计报告" in md
    assert proposals == []
    assert model_name == "test-model"
    assert tokens == 165
    assert captured["kwargs"]["response_format"] is False
    assert captured["kwargs"]["max_tokens"] == 8192
    assert "样本数：100" in captured["messages"][1]["content"]

    # 指定不存在/不可用模型时应明确回退且不得静默换用默认模型
    fb_md, _, fb_model, _ = await summarizer(
        "param_audit", {"recent_signals_count": 100}, "测试", "UTC", "m_missing"
    )
    assert fb_model == "fact_snapshot"
    assert "指定模型不可用" in fb_md


def test_openai_client_formats_empty_timeout_exception() -> None:
    """httpx.ReadTimeout 空消息时应输出可读超时说明而非空白。"""
    from astra_trade.backend.modules.llm.adapters.openai_client import _format_httpx_error

    msg = _format_httpx_error(httpx.ReadTimeout(""))
    assert "请求超时" in msg
    assert "ReadTimeout" in msg


@pytest.mark.asyncio
async def test_standardized_tools_registry_validation_scope_timeout_truncate() -> None:
    """验证 Tools 共享 DTO 校验、report 硬拦截 L2、超时保护与统一 ToolResult 截断。"""

    class _QueryArgs(BaseModel):
        limit: int = Field(default=10, ge=1, le=50)

    async def _ok_handler(args: Any) -> dict[str, Any]:
        return {"payload": "x" * 200, "limit": args["limit"]}

    async def _slow_handler(_args: Any) -> dict[str, Any]:
        await asyncio.sleep(2.0)
        return {"ok": True}

    tools = build_exposed_tools(
        [
            ExposedToolSpec(
                name="read_items",
                description="读取数据",
                args_model=_QueryArgs,
                handler=_ok_handler,
                risk_level="L0",
                max_output_chars=80,
            ),
            ExposedToolSpec(
                name="write_gate",
                description="修改闸门",
                args_model=_QueryArgs,
                handler=_ok_handler,
                risk_level="L2",
                default_enabled_for=("chat", "report"),  # 即使误填 report 也必须被强制剥离
            ),
            ExposedToolSpec(
                name="slow_tool",
                description="超时工具",
                args_model=_QueryArgs,
                handler=_slow_handler,
                risk_level="L0",
                timeout_seconds=0.1,
            ),
        ]
    )
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)

    # write_gate 自动剥离 report 作用域
    assert "report" not in registry.get("write_gate").enabled_for

    # 参数越界被 Pydantic 校验拦截（统一返回 ToolResult）
    bad_args = await registry.call("read_items", {"limit": 999}, scope="chat")
    assert bad_args.ok is False
    assert "invalid arguments" in bad_args.error_message

    # report 作用域硬拦截 L2
    blocked = await registry.call("write_gate", {"limit": 5}, scope="report")
    assert blocked.ok is False
    assert (
        "not enabled for scope" in blocked.error_message or "exceeds limit" in blocked.error_message
    )

    # 超时返回失败 ToolResult
    slow_res = await registry.call("slow_tool", {"limit": 1}, scope="chat")
    assert slow_res.ok is False
    assert "timed out" in slow_res.error_message

    # 超长输出自动截断
    ok_res = await registry.call("read_items", {"limit": 5}, scope="report")
    assert ok_res.ok is True
    assert ok_res.truncated is True
    assert ok_res.data is not None and "preview" in ok_res.data
