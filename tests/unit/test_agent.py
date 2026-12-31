"""Agent schema、工作流、服务与 DeepSeek 客户端测试。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.agent.auto.common.context import AgentContext
from astra_trade.backend.modules.agent.auto.common.decision import (
    AgentAction,
    AgentDecision,
    format_decision_error,
)
from astra_trade.backend.modules.agent.auto.service import AgentService
from astra_trade.backend.modules.agent.auto.workflow.agent_workflow import AgentWorkflow
from astra_trade.backend.modules.agent.auto.workflow.error import WorkflowError
from astra_trade.backend.modules.agent.auto.workflow.json_parser import (
    parse_json_object,
    parse_json_objects,
)
from astra_trade.backend.modules.agent.auto.workflow.result import WorkflowResult
from astra_trade.backend.modules.agent.repository.agent_repository import AgentRepository
from astra_trade.backend.modules.agent.tools.builtin.builder import build_tool_registry
from astra_trade.backend.modules.agent.tools.common.definition import ToolError
from astra_trade.backend.modules.llm.adapters.openai_client import OpenAIClient
from astra_trade.backend.modules.llm.errors import LlmInvalidResponse, LlmUnavailable
from astra_trade.backend.modules.llm.models.dto.model_response import ModelResponse
from astra_trade.backend.modules.llm.service.router_service import LlmRouter, TaskRoute
from astra_trade.backend.modules.trading.service import TradingAccountService


class FakeLlm:
    """按顺序返回预设内容的 LLM。"""

    model = "fake"

    def __init__(self, contents: Sequence[str]) -> None:
        self.contents = list(contents)
        self.calls: list[list[Mapping[str, str]]] = []

    async def complete(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 2048,
    ) -> ModelResponse:
        self.calls.append([dict(item) for item in messages])
        content = self.contents.pop(0)
        return ModelResponse(
            content=content, model=self.model, prompt_tokens=10, completion_tokens=5
        )


class FakeBackend:
    """Agent 工具后端替身。"""

    def __init__(self) -> None:
        self.created: list[Mapping[str, Any]] = []
        self.closed: list[Mapping[str, Any]] = []
        self.strategies: list[dict[str, Any]] = []
        self.create_status = "running"
        self.create_result: dict[str, Any] | None = None
        self.preflight_reason = ""

    async def get_market_data(self, symbol: str) -> dict[str, Any]:
        return {"symbol": symbol, "last_price": "100"}

    async def get_kline(self, symbol: str, timeframe: str, limit: int) -> list[dict[str, Any]]:
        return [{"open_time_ms": 1, "close": "100"}]

    async def get_account_info(self) -> dict[str, Any]:
        return {"equity": "1000"}

    async def get_position(self, symbol: str | None = None) -> list[dict[str, Any]]:
        return []

    async def get_order(self, order_id: str) -> dict[str, Any] | None:
        return None

    async def get_risk_config(self) -> dict[str, Any]:
        return {"max_position_amount": "1000", "max_total_position_amount": "5000"}

    async def get_strategies(self) -> list[dict[str, Any]]:
        return list(self.strategies)

    async def check_strategy_risk(self, params: Mapping[str, Any]) -> dict[str, Any]:
        return {"approved": not self.preflight_reason, "reason": self.preflight_reason}

    async def calculate_atr(self, symbol: str, timeframe: str, period: int) -> dict[str, Any]:
        return {"atr": "5"}

    async def calculate_grid(self, symbol: str, **params: Any) -> dict[str, Any]:
        return {"symbol": symbol, "spacing": "5"}

    async def create_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        self.created.append(params)
        if self.create_result is not None:
            return dict(self.create_result)
        return {"strategy_id": "str_ai_1", "status": self.create_status}

    async def update_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        return {"strategy_id": params.get("strategy_id"), "status": "updated"}

    async def stop_strategy(self, strategy_id: str) -> dict[str, Any]:
        return {"strategy_id": strategy_id, "status": "stopped"}

    async def execute_trade(self, params: Mapping[str, Any]) -> dict[str, Any]:
        return {"strategy_id": params.get("strategy_id")}

    async def close_position(self, params: Mapping[str, Any]) -> dict[str, Any]:
        self.closed.append(params)
        return {"orders": []}


class ClampingBackend(FakeBackend):
    """风控上限较小的后端替身，用于验证 Agent 预收敛。"""

    def __init__(self) -> None:
        super().__init__()
        self.preflight_calls: list[dict[str, Any]] = []

    async def get_risk_config(self) -> dict[str, Any]:
        return {"max_position_amount": "100", "max_total_position_amount": "500"}

    async def check_strategy_risk(self, params: Mapping[str, Any]) -> dict[str, Any]:
        self.preflight_calls.append(dict(params))
        return {"approved": True}


class LeverageBackend(FakeBackend):
    """风控最大杠杆为 20 的后端替身。"""

    async def get_risk_config(self) -> dict[str, Any]:
        return {
            "max_position_amount": "400",
            "max_total_position_amount": "600",
            "max_leverage": 20,
        }


def _direct_decision_json() -> str:
    """构造完整的直接交易决策。"""
    return json.dumps(
        {
            "action": "open_direct",
            "symbol": "BTC-USDT",
            "direction": "long",
            "amount": 100,
            "leverage": 2,
            "reason": "突破",
            "confidence": 0.8,
        }
    )


class BlockingWorkflow:
    """记录工作流并发数的测试替身。"""

    def __init__(self) -> None:
        self.active = 0
        self.max_active = 0

    async def run(self, context: AgentContext) -> Any:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0.01)
            return WorkflowResult(
                decision=AgentDecision.model_validate(
                    {"action": "hold", "reason": "震荡", "confidence": 0.5}
                )
            )
        finally:
            self.active -= 1


def test_parse_json_from_code_fence() -> None:
    """验证可从 Markdown 代码块提取 JSON。"""
    payload = parse_json_object('```json\n{"action": "hold"}\n```')
    assert payload["action"] == "hold"


def test_parse_json_takes_first_object_only() -> None:
    """JSON 之后还跟着工具结果时只取首个完整对象。"""
    payload = parse_json_object(
        '{"tool": "get_kline", "arguments": {"symbol": "BTC-USDT"}}\n\n'
        '<system>工具结果：\n[{"open_time": 1, "close": "100"}]'
    )
    assert payload == {"tool": "get_kline", "arguments": {"symbol": "BTC-USDT"}}


def test_parse_json_ignores_trailing_second_object() -> None:
    """模型连着输出两个对象时只取第一个。"""
    payload = parse_json_object('{"action": "hold"}\n{"action": "open_direct"}')
    assert payload == {"action": "hold"}


def test_parse_json_objects_collects_all_tool_calls() -> None:
    """一条消息里的多个工具调用全部按顺序提取，不丢弃后续对象。"""
    payloads = parse_json_objects(
        '{"tool": "calculate_atr", "arguments": {"symbol": "BTC-USDT"}}\n\n'
        '{"tool": "calculate_grid", "arguments": {"symbol": "BTC-USDT"}}'
    )
    assert [p["tool"] for p in payloads] == ["calculate_atr", "calculate_grid"]


def test_parse_json_objects_skips_unparsable_braces() -> None:
    """对象之间的噪声文本不影响合法对象提取。"""
    payloads = parse_json_objects('分析：{bad json} {"tool": "get_kline"}')
    assert payloads == [{"tool": "get_kline"}]


def test_decision_schema_rejects_incomplete_open() -> None:
    """验证 open_direct 缺少必要字段时拒绝。"""
    with pytest.raises(Exception):
        AgentDecision.model_validate(
            {"action": "open_direct", "symbol": "BTC-USDT", "direction": "long"}
        )


def test_decision_schema_accepts_valid_open() -> None:
    """验证完整 DIRECT 决策通过校验。"""
    decision = AgentDecision.model_validate(
        {
            "action": "open_direct",
            "symbol": "btc-usdt",
            "direction": "long",
            "amount": 100,
            "leverage": 3,
        }
    )
    assert decision.action is AgentAction.OPEN_DIRECT
    assert decision.symbol == "BTC-USDT"


def test_decision_schema_ignores_zero_placeholders() -> None:
    """模型输出的 0 占位参数按「未提供」处理，不再整条被拒。"""
    decision = AgentDecision.model_validate(
        {
            "action": "hold",
            "symbol": "BTC-USDT",
            "strategy_id": "str_1",
            "reason": "空仓等待",
            "confidence": 0.62,
            "direction": "short",
            "amount": 0,
            "leverage": 10,
            "grid_mode": "NEUTRAL",
            "lower_price": 0,
            "upper_price": 0,
            "grid_count": 0,
            "quantity_per_grid": 0,
            "stop_atr_multiplier": 2.0,
        }
    )

    assert decision.action is AgentAction.HOLD
    # 0 占位值不会进入执行层与审计 JSON。
    assert decision.amount is None
    assert decision.lower_price is None
    assert decision.grid_count is None
    assert decision.quantity_per_grid is None
    # 非 0 的参数保持原样。
    assert decision.leverage == 10
    assert decision.stop_atr_multiplier == pytest.approx(2.0)


def test_decision_schema_treats_string_zero_as_missing() -> None:
    """字符串 "0" 与数字 0 一样按未提供处理。"""
    decision = AgentDecision.model_validate(
        {"action": "hold", "amount": "0", "leverage": "0", "grid_count": "0"}
    )
    assert decision.amount is None
    assert decision.leverage is None
    assert decision.grid_count is None


def test_decision_schema_still_rejects_zero_open_amount() -> None:
    """open_direct 的 amount=0 仍然拒绝，并给出可读原因。"""
    with pytest.raises(ValidationError) as excinfo:
        AgentDecision.model_validate(
            {
                "action": "open_direct",
                "symbol": "BTC-USDT",
                "direction": "long",
                "amount": 0,
                "leverage": 3,
            }
        )

    message = format_decision_error(excinfo.value)

    assert "amount" in message
    assert "必须大于 0" in message
    assert "open_direct" in message


def test_decision_schema_still_rejects_incomplete_grid() -> None:
    """create_grid 的网格参数为 0 时拒绝，并逐项列出缺失字段。"""
    with pytest.raises(ValidationError) as excinfo:
        AgentDecision.model_validate(
            {
                "action": "create_grid",
                "symbol": "BTC-USDT",
                "grid_mode": "NEUTRAL",
                "lower_price": 0,
                "upper_price": 0,
                "grid_count": 0,
                "quantity_per_grid": 0,
            }
        )

    message = format_decision_error(excinfo.value)

    for name in ("lower_price", "upper_price", "grid_count", "quantity_per_grid"):
        assert name in message
    assert "For further information" not in message


def test_decision_error_translates_field_constraints() -> None:
    """字段级约束错误翻译成中文，便于直接展示。"""
    with pytest.raises(ValidationError) as excinfo:
        AgentDecision.model_validate({"action": "hold", "confidence": 1.5})

    message = format_decision_error(excinfo.value)

    assert message.startswith("confidence ")
    assert "必须小于等于 1" in message


async def test_workflow_executes_tool_then_decision() -> None:
    """验证工作流先调用工具再解析最终决策。"""
    backend = FakeBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm(
        [
            json.dumps({"tool": "get_market_data", "arguments": {"symbol": "BTC-USDT"}}),
            json.dumps({"action": "hold", "reason": "震荡"}),
        ]
    )
    workflow = AgentWorkflow(llm, registry)
    result = await workflow.run(AgentContext(symbols=["BTC-USDT"]))
    assert result.decision.action is AgentAction.HOLD
    assert result.tool_calls[0].name == "get_market_data"
    assert result.tool_calls[0].result["last_price"] == "100"


async def test_workflow_executes_multiple_tools_in_one_message() -> None:
    """一条消息返回多个工具时按顺序全部执行并合并返回，不再静默丢弃。"""
    registry = build_tool_registry(FakeBackend())  # type: ignore[arg-type]
    llm = FakeLlm(
        [
            '{"tool": "calculate_atr", "arguments": {"symbol": "BTC-USDT", '
            '"timeframe": "1h", "period": 14}}\n\n'
            '{"tool": "calculate_grid", "arguments": {"symbol": "BTC-USDT"}}',
            json.dumps({"action": "hold", "reason": "观望"}),
        ]
    )

    workflow = AgentWorkflow(llm, registry)
    result = await workflow.run(AgentContext(symbols=["BTC-USDT"]))

    # 两个工具都被执行，一轮完成，不再需要额外轮次重新请求。
    assert [call.name for call in result.tool_calls] == ["calculate_atr", "calculate_grid"]
    assert result.tool_calls[0].result["atr"] == "5"
    assert result.tool_calls[1].result["spacing"] == "5"
    # 合并后的工具结果以列表形式一次性回传给模型。
    tool_result_msg = llm.calls[1][-1]["content"]
    assert tool_result_msg.startswith("工具结果：")
    assert json.loads(tool_result_msg.removeprefix("工具结果：")) == [
        {"atr": "5"},
        {"symbol": "BTC-USDT", "spacing": "5"},
    ]


async def test_workflow_preserves_leading_decision_over_following_tool() -> None:
    """首个对象即为决策时，保留决策并忽略后续附带工具，不回退到工具分支。"""
    registry = build_tool_registry(FakeBackend())  # type: ignore[arg-type]
    llm = FakeLlm(
        [
            '{"action": "hold", "reason": "观望"}\n\n'
            '{"tool": "get_market_data", "arguments": {"symbol": "BTC-USDT"}}'
        ]
    )

    workflow = AgentWorkflow(llm, registry)
    result = await workflow.run(AgentContext(symbols=["BTC-USDT"]))

    assert result.decision.action is AgentAction.HOLD
    assert result.tool_calls == ()


async def test_workflow_caps_total_tool_calls_across_a_batch() -> None:
    """一轮多工具仍受 max_tool_calls 总次数硬闸约束。"""
    registry = build_tool_registry(FakeBackend())  # type: ignore[arg-type]
    three_tools = "\n\n".join(
        json.dumps({"tool": "get_market_data", "arguments": {"symbol": "BTC-USDT"}})
        for _ in range(3)
    )
    llm = FakeLlm([three_tools])

    with pytest.raises(WorkflowError, match="工具调用次数超过上限"):
        await AgentWorkflow(llm, registry, max_tool_calls=2).run(AgentContext(symbols=["BTC-USDT"]))


async def test_workflow_blocks_write_tools_and_injects_read_only_schema() -> None:
    """验证工具循环不能直接创建策略，系统消息只暴露只读工具。"""
    backend = FakeBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm(
        [
            json.dumps(
                {
                    "tool": "create_strategy",
                    "arguments": {"mode": "DIRECT", "symbol": "BTC-USDT"},
                }
            ),
            json.dumps({"action": "hold", "reason": "等待执行层处理"}),
        ]
    )

    workflow = AgentWorkflow(llm, registry)
    result = await workflow.run(AgentContext(symbols=["BTC-USDT"]))

    assert backend.created == []
    assert result.tool_calls[0].error
    assert "写操作" in result.tool_calls[0].error
    read_only_names = {spec["name"] for spec in workflow._tools.specs(write=False, consumer="auto")}
    assert "get_market_data" in read_only_names
    assert "create_strategy" not in read_only_names


async def test_create_strategy_tool_rejects_failed_preflight() -> None:
    """验证风控预检未通过时工具不会创建策略。"""
    backend = FakeBackend()
    backend.preflight_reason = "超出限额"
    registry = build_tool_registry(backend)  # type: ignore[arg-type]

    with pytest.raises(ToolError, match="超出限额"):
        await registry.call(
            "create_strategy",
            {"mode": "DIRECT", "symbol": "BTC-USDT", "direction": "long", "amount": 100},
        )

    assert backend.created == []


async def test_calculate_grid_tool_does_not_duplicate_symbol() -> None:
    """验证工具转发时 symbol 只传递一次。"""
    backend = FakeBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    result = await registry.call(
        "calculate_grid",
        {"symbol": "BTC-USDT", "grid_mode": "NEUTRAL", "lower_price": 90, "upper_price": 110},
    )
    assert result["symbol"] == "BTC-USDT"


def test_calculate_grid_tool_schema_exposes_grid_params() -> None:
    """网格工具要把区间参数暴露给模型，并要求显式给出每格张数。

    早期 schema 只声明 symbol，而后台计算需要上下限，导致模型每次调用
    该工具都失败，只能退化成 hold。现在 quantity_per_grid 也是必填：
    不填时后台会静默按 1 张落库，网格单笔名义只占风控预算的零头。
    """
    registry = build_tool_registry(FakeBackend())  # type: ignore[arg-type]
    spec = next(item for item in registry.specs() if item["name"] == "calculate_grid")

    assert spec["parameters"]["required"] == ["symbol", "quantity_per_grid"]
    properties = spec["parameters"]["properties"]
    assert {
        "grid_mode",
        "lower_price",
        "upper_price",
        "grid_count",
        "quantity_per_grid",
        "stop_atr_multiplier",
    } <= set(properties)
    assert "band_source" in spec["description"]
    assert "suggested_quantity_per_grid" in spec["description"]


async def test_scope_from_status_extracts_primary_account() -> None:
    """交易服务返回的账户归属能被 Agent 正确读取。"""
    from astra_trade.backend.modules.trading.service import TradingAccountService

    backend = TradingAccountService(
        market=None,  # type: ignore[arg-type]
        trading=None,  # type: ignore[arg-type]
        strategies=None,  # type: ignore[arg-type]
        strategy_repository=None,  # type: ignore[arg-type]
        trading_repository=None,  # type: ignore[arg-type]
        risk=None,  # type: ignore[arg-type]
        exchange_id=2,
        account_id=21,
        account_code="HTXG001 · guojun-futures",
    )

    scope = await backend.get_account_scope()
    assert scope == {
        "exchange_id": 2,
        "account_id": 21,
        "account_label": "HTXG001 · guojun-futures",
    }


async def test_workflow_rejects_invalid_schema() -> None:
    """验证非法决策不会进入执行层。"""
    registry = build_tool_registry(FakeBackend())  # type: ignore[arg-type]
    llm = FakeLlm(['{"action": "open_direct"}'])
    workflow = AgentWorkflow(llm, registry)
    with pytest.raises(Exception):
        await workflow.run(AgentContext(symbols=["BTC-USDT"]))


async def test_workflow_accepts_zero_placeholders_in_hold() -> None:
    """带全套 0 占位参数的行动决策仍能正常结束。"""
    registry = build_tool_registry(FakeBackend())  # type: ignore[arg-type]
    payload = {
        "action": "hold",
        "symbol": "BTC-USDT",
        "strategy_id": "str_1",
        "reason": "等待更好位置",
        "confidence": 0.62,
        "direction": "short",
        "amount": 0,
        "leverage": 10,
        "grid_mode": "NEUTRAL",
        "lower_price": 0,
        "upper_price": 0,
        "grid_count": 0,
        "quantity_per_grid": 0,
        "stop_atr_multiplier": 2.0,
    }

    result = await AgentWorkflow(FakeLlm([json.dumps(payload)]), registry).run(
        AgentContext(symbols=["BTC-USDT"])
    )

    assert result.decision.action is AgentAction.HOLD
    assert result.decision.amount is None


async def test_workflow_reports_readable_schema_error() -> None:
    """校验失败重试后仍不合法时，只给中文字段提示，不再倾倒 Pydantic 原文。"""
    registry = build_tool_registry(FakeBackend())  # type: ignore[arg-type]
    invalid = (
        '{"action": "open_direct", "symbol": "BTC-USDT", '
        '"direction": "long", "amount": 0, "leverage": 3}'
    )
    llm = FakeLlm([invalid, invalid])

    with pytest.raises(WorkflowError) as excinfo:
        await AgentWorkflow(llm, registry).run(AgentContext(symbols=["BTC-USDT"]))

    message = str(excinfo.value)
    assert message.startswith("AI 决策不合法：")
    assert "amount" in message
    assert "For further information" not in message


def test_agent_decision_strips_harmless_query_fields_only_with_action() -> None:
    """带 action 的决策自动忽略 timeframe/period 等查询残留；缺少 action 时仍拒绝。"""
    decision = AgentDecision.model_validate(
        {
            "action": "hold",
            "symbol": "BTC-USDT",
            "timeframe": "4h",
            "period": 14,
            "reason": "观望",
        }
    )
    assert decision.action is AgentAction.HOLD
    assert decision.symbol == "BTC-USDT"

    with pytest.raises(ValidationError):
        AgentDecision.model_validate({"symbol": "BTC-USDT", "timeframe": "4h", "period": 14})


async def test_workflow_repairs_invalid_decision_extra_fields() -> None:
    """模型决策携带 stop_loss_price 等不允许字段时自动纠错重试一次。"""
    registry = build_tool_registry(FakeBackend())  # type: ignore[arg-type]
    llm = FakeLlm(
        [
            json.dumps(
                {
                    "action": "open_direct",
                    "symbol": "BTC-USDT",
                    "direction": "long",
                    "amount": 100,
                    "leverage": 5,
                    "stop_loss_price": 85000,
                }
            ),
            json.dumps(
                {
                    "action": "open_direct",
                    "symbol": "BTC-USDT",
                    "direction": "long",
                    "amount": 100,
                    "leverage": 5,
                    "reason": "已移除 stop_loss_price",
                }
            ),
        ]
    )

    workflow = AgentWorkflow(llm, registry)
    result = await workflow.run(AgentContext(symbols=["BTC-USDT"]))

    assert len(llm.calls) == 2
    assert "stop_loss_price" in llm.calls[1][-1]["content"]
    assert result.decision.action is AgentAction.OPEN_DIRECT
    assert result.decision.amount == 100


async def test_workflow_retries_once_when_output_lacks_json() -> None:
    """模型首次未输出 JSON 时自动追问一轮格式纠偏；仍失败再抛 WorkflowError。"""
    registry = build_tool_registry(FakeBackend())  # type: ignore[arg-type]
    llm = FakeLlm(
        [
            "当前市场观望为主，暂不操作。",
            json.dumps({"action": "hold", "reason": "震荡观望"}),
        ]
    )

    workflow = AgentWorkflow(llm, registry)
    result = await workflow.run(AgentContext(symbols=["BTC-USDT"]))

    assert result.decision.action is AgentAction.HOLD
    assert len(llm.calls) == 2

    failing_llm = FakeLlm(["无 JSON 文本", "仍然无 JSON 文本"])
    with pytest.raises(WorkflowError, match="模型输出不包含 JSON 对象"):
        await AgentWorkflow(failing_llm, registry).run(AgentContext(symbols=["BTC-USDT"]))
    assert len(failing_llm.calls) == 2


async def test_agent_service_creates_strategy_and_records(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证 open_direct 决策经工具后端创建策略并写审计记录。"""
    backend = FakeBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm(
        [
            json.dumps(
                {
                    "action": "open_direct",
                    "symbol": "BTC-USDT",
                    "direction": "long",
                    "amount": 100,
                    "leverage": 2,
                    "reason": "突破",
                    "confidence": 0.8,
                }
            )
        ]
    )
    workflow = AgentWorkflow(llm, registry)
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, workflow)  # type: ignore[arg-type]

    result = await service.run_cycle(
        ["BTC-USDT"],
        account_scope={
            "exchange_id": 2,
            "account_id": 21,
            "account_label": "HTXG001 · guojun-futures",
        },
    )

    assert result.executed is True
    assert result.stage == "monitoring"
    assert backend.created and backend.created[0]["auto_start"] is True
    assert backend.created[0]["source"] == "AGENT"
    assert backend.created[0]["source_execution_id"] == result.execution_id
    assert backend.created[0]["source_decision_id"]
    # 幂等键必须带上决策 ID，同一轮多次开仓时互不复用。
    assert backend.created[0]["idempotency_key"] == (
        f"agent_create_{result.execution_id}_{backend.created[0]['source_decision_id']}"
    )
    decisions = await repository.list_decisions()
    assert decisions[0]["action"] == "open_direct"
    assert decisions[0]["strategy_id"] == "str_ai_1"
    # 决策与工具调用都要带上交易所账户归属。
    assert decisions[0]["exchange_id"] == 2
    assert decisions[0]["account_id"] == 21
    assert decisions[0]["account_label"] == "HTXG001 · guojun-futures"
    tool_calls = await repository.list_tool_calls()
    assert tool_calls and all(
        item["account_label"] == "HTXG001 · guojun-futures" for item in tool_calls
    )
    executions = await repository.list_executions()
    assert executions[0]["status"] == "executed"


@pytest.mark.parametrize(
    "created",
    [
        {"strategy_id": "str_ai_1", "status": "draft"},
        {"status": "running"},
    ],
)
async def test_agent_service_requires_confirmed_running_strategy(
    session_factory: async_sessionmaker[AsyncSession],
    created: dict[str, Any],
) -> None:
    """验证 Worker 未确认运行中策略时不得报告执行成功。"""
    backend = FakeBackend()
    backend.create_status = str(created.get("status") or "")
    backend.create_result = dict(created)
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([_direct_decision_json()])
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is False
    assert result.stage == "start_failed"
    executions = await repository.list_executions()
    assert executions[0]["status"] == "failed"


async def test_agent_service_clamps_direct_amount_to_risk_limit(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Agent 给出的保证金超过单策略最大名义仓位时，提前收敛到风控上限。"""
    backend = ClampingBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    repository = AgentRepository(session_factory)
    service = AgentService(
        repository, backend, AgentWorkflow(FakeLlm([_direct_decision_json()]), registry)
    )  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is True
    # 100 保证金 × 2 杠杆 = 200 名义；单策略上限 100 ⇒ 收敛到 50 保证金。
    assert len(backend.preflight_calls) == 1
    assert backend.preflight_calls[0]["amount"] == pytest.approx(50.0)
    assert backend.created[0]["amount"] == pytest.approx(50.0)


async def test_agent_context_exposes_margin_limits(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """上下文把单笔名义上限换算成各杠杆下的最大保证金，建议杠杆跟随风控。"""
    service = AgentService(AgentRepository(session_factory), FakeBackend(), BlockingWorkflow())  # type: ignore[arg-type]

    context = await service.build_context(["BTC-USDT"])

    limits = context.risk["limits"]
    assert limits["max_margin_by_leverage"]["3"] == "333.33333333"
    assert limits["suggested_leverage"] == 10
    assert limits["suggested_amount"] == "100.00000000"
    assert limits["by_symbol"]["BTC-USDT"]["max_margin_by_leverage"]["3"] == "333.33333333"
    assert limits["by_symbol"]["BTC-USDT"]["suggested_amount"] == "100.00000000"
    assert "by_symbol" in limits["note"]


async def test_agent_context_suggested_leverage_follows_max_leverage(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """建议杠杆取风控最大杠杆。"""
    service = AgentService(AgentRepository(session_factory), LeverageBackend(), BlockingWorkflow())  # type: ignore[arg-type]

    context = await service.build_context(["BTC-USDT"])

    limits = context.risk["limits"]
    assert limits["suggested_leverage"] == 20
    assert limits["suggested_amount"] == "20.00000000"
    assert limits["max_margin_by_leverage"]["20"] == "20.00000000"
    assert limits["by_symbol"]["BTC-USDT"]["suggested_leverage"] == 20


def test_position_notional_prefers_exchange_fields() -> None:
    """持仓名义优先用交易所口径，退路依次是保证金反推、张数乘面值。"""
    from astra_trade.backend.modules.agent.common.limits import _position_notional

    base = {"symbol": "BTC-USDT", "volume": "8", "mark_price": "47749.1", "leverage": 20}
    # 交易所口径最可信
    assert _position_notional({**base, "notional": "381.9928"}) == Decimal("381.9928")
    # 没有 notional 时用 initial_margin × leverage 反推
    assert _position_notional({**base, "initial_margin": "19.09964"}) == Decimal("381.9928")
    # 再退一步：张数 × 价格 × 合约面值
    assert _position_notional({**base, "contract_size": "0.001"}) == Decimal("381.9928")
    # 一条可用字段都没有时保持旧的兜底行为，不抛异常
    assert _position_notional(base) == Decimal("381992.8")
    assert _position_notional({}) == Decimal("0")


def test_margin_limits_not_zeroed_by_contract_size() -> None:
    """有持仓时各档保证金上限不能被合约面值放大成 0。

    回归 ``volume × price`` 漏乘 ``contract_size`` 的缺陷：BTC 面值是
    0.001，漏乘会把 381.99 的名义算成 381992.8，剩余仓位额度变负，
    于是每一档 ``max_margin_by_leverage`` 都返回 0，模型据此误判
    「额度已耗尽」并平掉健康持仓。
    """
    from astra_trade.backend.modules.agent.common.limits import _margin_limits_context

    risk_config = {
        "max_leverage": 20,
        "max_position_amount": "2000",
        "max_total_position_amount": "5000",
    }
    account = {"available": "84.90477941"}
    position = {
        "symbol": "BTC-USDT",
        "position_side": "long",
        "volume": "8",
        "entry_price": "47745.2",
        "mark_price": "47749.1",
        "leverage": 20,
        "notional": "381.9928",
        "initial_margin": "19.09964",
    }

    limits = _margin_limits_context(risk_config, [position], account, ["BTC-USDT"])
    caps = limits["by_symbol"]["BTC-USDT"]["max_margin_by_leverage"]

    # 1/2/3/5/10 档受可用保证金约束；20 档受单策略剩余仓位 (2000-381.9928)/20 约束
    for level in ("1", "2", "3", "5", "10"):
        assert caps[level] == "84.90477941", f"杠杆 {level} 档不应为 0"
    assert caps["20"] == "80.90036000"
    assert limits["suggested_amount"] == "84.90477941"

    # 没有持仓的币种不该被这笔持仓影响
    other = _margin_limits_context(risk_config, [position], account, ["ETH-USDT"])
    assert other["by_symbol"]["ETH-USDT"]["max_margin_by_leverage"]["1"] == "84.90477941"


async def test_worker_get_position_exposes_notional() -> None:
    """Worker 后端必须把 notional / initial_margin 暴露给上层。

    只返回 ``volume`` 与 ``mark_price`` 时，调用方无法还原名义金额，
    只能退回漏乘合约面值的估算。
    """
    from astra_trade.common.domain.trading import PositionSide, PositionSnapshot

    position = PositionSnapshot(
        symbol="BTC-USDT",
        position_side=PositionSide.LONG,
        margin_mode="cross",
        volume=Decimal("8"),
        available=Decimal("8"),
        entry_price=Decimal("47745.2"),
        mark_price=Decimal("47749.1"),
        unrealized_pnl=Decimal("0.3"),
        leverage=20,
        notional=Decimal("381.9928"),
        initial_margin=Decimal("19.09964"),
    )

    class _Trading:
        async def positions(self) -> list[PositionSnapshot]:
            return [position]

    backend = TradingAccountService.__new__(TradingAccountService)
    backend._trading = _Trading()  # type: ignore[attr-defined]

    items = await backend.get_position("BTC-USDT")

    assert items[0]["notional"] == "381.9928"
    assert items[0]["initial_margin"] == "19.09964"
    assert items[0]["volume"] == "8"


async def test_agent_service_rejects_preflight_before_create(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证服务层预检拒绝时不创建策略。"""
    backend = FakeBackend()
    backend.preflight_reason = "敞口超限"
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    repository = AgentRepository(session_factory)
    service = AgentService(
        repository, backend, AgentWorkflow(FakeLlm([_direct_decision_json()]), registry)
    )  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.stage == "risk_rejected"
    assert result.executed is False
    assert backend.created == []


async def test_agent_service_rejects_close_for_unmonitored_strategy(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """不启用止盈（NONE）的策略不纳入监控，Agent 平仓被拒绝。"""
    backend = FakeBackend()
    backend.strategies = [
        {"strategy_id": "str_none", "take_profit_mode": "NONE", "status": "running"}
    ]
    llm = FakeLlm(
        [
            json.dumps(
                {
                    "action": "close_position",
                    "symbol": "BTC-USDT",
                    "strategy_id": "str_none",
                    "reason": "提前离场",
                }
            )
        ]
    )
    repository = AgentRepository(session_factory)
    service = AgentService(
        repository,
        backend,
        AgentWorkflow(llm, build_tool_registry(backend)),  # type: ignore[arg-type]
    )  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is False
    assert result.stage == "monitoring_rejected"
    assert backend.closed == []


async def test_agent_service_allows_close_for_monitored_strategy(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """启用止盈的被监控策略允许 Agent 提前平仓。"""
    backend = FakeBackend()
    backend.strategies = [{"strategy_id": "str_ok", "agent_monitored": True}]
    llm = FakeLlm(
        [
            json.dumps(
                {
                    "action": "early_exit",
                    "symbol": "BTC-USDT",
                    "strategy_id": "str_ok",
                    "reason": "风险上升",
                }
            )
        ]
    )
    repository = AgentRepository(session_factory)
    service = AgentService(
        repository,
        backend,
        AgentWorkflow(llm, build_tool_registry(backend)),  # type: ignore[arg-type]
    )  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is True
    assert result.stage == "monitoring"
    assert backend.closed and backend.closed[0]["strategy_id"] == "str_ok"


async def test_agent_service_monitoring_snapshot_counts_monitored(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """监控快照区分纳入与未纳入 Agent 监控的策略数量。"""
    backend = FakeBackend()
    backend.strategies = [
        {"strategy_id": "str_a", "agent_monitored": True},
        {"strategy_id": "str_b", "take_profit_mode": "MANUAL"},
        {"strategy_id": "str_c", "take_profit_mode": "NONE"},
    ]
    calls: list[dict[str, Any]] = []

    async def on_call(payload: dict[str, Any]) -> None:
        calls.append(payload)

    llm = FakeLlm([json.dumps({"action": "hold", "reason": "观望"})])
    repository = AgentRepository(session_factory)
    service = AgentService(
        repository,
        backend,  # type: ignore[arg-type]
        AgentWorkflow(llm, build_tool_registry(backend)),  # type: ignore[arg-type]
        on_call=on_call,
    )

    result = await service.run_cycle(["BTC-USDT"])

    assert result.status == "observed"
    monitoring = calls[0]["monitoring"]
    assert monitoring["strategy_count"] == 3
    assert monitoring["agent_monitored"] == 2


async def test_agent_service_serializes_concurrent_cycles(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证周期与手动运行不会同时进入模型工作流。"""
    workflow = BlockingWorkflow()
    repository = AgentRepository(session_factory)
    service = AgentService(repository, FakeBackend(), workflow)  # type: ignore[arg-type]

    results = await asyncio.gather(service.run_cycle(["BTC-USDT"]), service.run_cycle(["BTC-USDT"]))

    assert workflow.max_active == 1
    assert len(results) == 2


async def test_agent_service_logs_cycle_lifecycle(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证分析周期在运行日志中留下开始/决策/完成三条记录。"""
    from structlog.testing import capture_logs

    backend = FakeBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([json.dumps({"action": "hold", "reason": "震荡", "confidence": 0.5})])
    workflow = AgentWorkflow(llm, registry)
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, workflow)  # type: ignore[arg-type]

    with capture_logs() as cap_logs:
        result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is False
    events = {
        item["event"]: item
        for item in cap_logs
        if isinstance(item.get("event"), str) and item["event"].startswith("agent.")
    }
    assert "agent.cycle_started" in events
    assert events["agent.cycle_started"]["symbols"] == ["BTC-USDT"]
    assert "agent.decision_made" in events
    assert events["agent.decision_made"]["action"] == "hold"
    assert "agent.cycle_finished" in events
    assert events["agent.cycle_finished"]["status"] == "observed"
    assert events["agent.cycle_finished"]["model"] == "fake"


async def test_deepseek_client_parses_response() -> None:
    """验证 DeepSeek 客户端解析 choices 与 usage。"""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer key"
        return httpx.Response(
            200,
            json={
                "model": "deepseek-chat",
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 2},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        deepseek = OpenAIClient("key", client=client)
        response = await deepseek.complete([{"role": "user", "content": "hi"}])

    assert response.content == '{"ok": true}'
    assert response.prompt_tokens == 3
    assert response.completion_tokens == 2


async def test_deepseek_client_requires_key() -> None:
    """验证缺少 Key 时明确失败。"""
    with pytest.raises(LlmUnavailable):
        await OpenAIClient("").complete([{"role": "user", "content": "hi"}])


async def test_deepseek_client_accepts_empty_content_when_probing() -> None:
    """验证推理模型正文为空时可作为连通信号，但默认仍要求正文。

    ``deepseek-flash`` 这类推理模型会先把 token 预算花在 ``reasoning_content``
    上；``max_tokens`` 偏小时 ``content`` 为空、``finish_reason=length``，
    旧逻辑会报「响应缺少 content」，把可用的模型误判为不可用。
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "choices": [
                    {
                        "message": {"content": "", "reasoning_content": "思考中"},
                        "finish_reason": "length",
                    }
                ],
                "usage": {"prompt_tokens": 3, "completion_tokens": 32},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        deepseek = OpenAIClient("key", client=client)
        # 真实分析场景拿不到正文就该失败，不能被探测开关放宽，并保留已消耗 Token。
        with pytest.raises(LlmInvalidResponse) as exc_info:
            await deepseek.complete([{"role": "user", "content": "ping"}], max_tokens=32)
        assert exc_info.value.prompt_tokens == 3
        assert exc_info.value.completion_tokens == 32
        assert "finish_reason=length" in str(exc_info.value)
        probed = await deepseek.complete(
            [{"role": "user", "content": "ping"}],
            max_tokens=32,
            allow_empty=True,
        )

    assert probed.content == ""
    assert probed.model == "deepseek-flash"


async def test_deepseek_client_http_error() -> None:
    """验证非 2xx 响应转换为不可用异常。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        deepseek = OpenAIClient("key", client=client)
        with pytest.raises(LlmUnavailable):
            await deepseek.complete([{"role": "user", "content": "hi"}])


async def test_deepseek_client_http_error_is_readable() -> None:
    """验证网关返回的 JSON 诊断不会被原样搬进提示。"""
    body = (
        '{"error":{"attempts":[{"account":"蓝天白云","reason":"401/403 凭据被拒",'
        '"status":401,"uid":"5852d777-9813-4cf1"}],"code":"client","message":"\\n\\n\\n"}}'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        deepseek = OpenAIClient("key", client=client)
        with pytest.raises(LlmUnavailable) as excinfo:
            await deepseek.complete([{"role": "user", "content": "hi"}])

    message = str(excinfo.value)
    assert "HTTP 400" in message
    assert "认证失败" in message
    # 内部诊断（重试记录、账号名、uid）不应出现在提示里。
    assert "attempts" not in message
    assert "uid" not in message
    assert "蓝天白云" not in message


def test_describe_http_error_keeps_short_detail() -> None:
    """验证可读的错误说明会被保留并限制长度。"""
    from astra_trade.backend.modules.llm.http_errors import describe_http_error

    readable = describe_http_error(404, '{"error":{"message":"model not found"}}')
    assert "HTTP 404" in readable
    assert "model not found" in readable

    noisy = describe_http_error(500, "x" * 300)
    assert len(noisy) < 200
    assert noisy.endswith("…）")

    with_param = describe_http_error(
        400,
        '{"error":{"code":"400","message":"Param Incorrect",'
        '"param":"max_tokens is too large: 1000000. This model supports at most 131072"}}',
    )
    assert "Param Incorrect" in with_param
    assert "max_tokens is too large: 1000000" in with_param
    assert "131072" in with_param


class FailingWorkflow:
    """始终失败的模型工作流。"""

    async def run(self, context: AgentContext) -> object:
        raise RuntimeError("timeout")


class CalledThenFailingWorkflow:
    """先落库一次模型调用审计再抛错，模拟调用后决策不合法的失败路径。"""

    def __init__(self, repository: AgentRepository, model: str) -> None:
        self._repository = repository
        self._model = model
        self._execution_id = ""

    def set_execution(self, execution_id: str) -> None:
        self._execution_id = execution_id

    async def run(self, context: AgentContext) -> object:
        await self._repository.add_model_call(
            execution_id=self._execution_id,
            model_id="model_1",
            model=self._model,
            task="market_analysis",
            request={"messages": []},
            status="error",
            error="AI 决策不合法",
        )
        raise RuntimeError("AI 决策不合法：交易类动作必须提供 symbol")


async def test_agent_failure_does_not_break_worker(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证模型异常被记录，服务返回失败而不抛出。"""
    repository = AgentRepository(session_factory)
    service = AgentService(repository, FakeBackend(), FailingWorkflow())  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.status == "failed"
    assert "timeout" in result.error
    executions = await repository.list_executions()
    assert executions[0]["status"] == "failed"
    # 未发生过模型调用时不回填，model 保持为空。
    assert executions[0]["model"] == ""


async def test_agent_failure_backfills_called_model(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """失败收尾时回填已调用的模型名，避免空 model 运行记录持续积累。"""
    repository = AgentRepository(session_factory)
    service = AgentService(
        repository,
        FakeBackend(),
        CalledThenFailingWorkflow(repository, "deepseek-chat"),  # type: ignore[arg-type]
    )  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.status == "failed"
    executions = await repository.list_executions()
    assert executions[0]["status"] == "failed"
    assert executions[0]["model"] == "deepseek-chat"


async def test_list_strategy_decisions_only_returns_own_records(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """策略决策历史只包含归属本策略的记录，同交易对或无归属的决策不计入。"""
    repository = AgentRepository(session_factory)
    execution_id = await repository.start_execution(model="fake")
    await repository.add_decision(
        execution_id=execution_id,
        action="open_direct",
        symbol="BTC-USDT",
        direction="long",
        strategy_id="str_1",
    )
    await repository.add_decision(
        execution_id=execution_id, action="hold", symbol="BTC-USDT", strategy_id="str_1"
    )
    # 同交易对但无归属、以及指向其它策略的决策都不应混入。
    await repository.add_decision(execution_id=execution_id, action="hold", symbol="BTC-USDT")
    await repository.add_decision(
        execution_id=execution_id, action="hold", symbol="BTC-USDT", strategy_id="str_other"
    )

    decisions = await repository.list_strategy_decisions(strategy_id="str_1")

    assert len(decisions) == 2
    assert {item["action"] for item in decisions} == {"open_direct", "hold"}
    assert {item["strategy_id"] for item in decisions} == {"str_1"}


async def test_agent_limits_open_amount_to_risk_limit(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Agent 给出的保证金超单笔上限时自动收敛，避免预检被拒。"""
    backend = FakeBackend()

    async def risk_config() -> dict[str, object]:
        return {"max_position_amount": "100", "max_total_position_amount": "5000"}

    backend.get_risk_config = risk_config  # type: ignore[method-assign]
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm(
        [
            json.dumps(
                {
                    "action": "open_direct",
                    "symbol": "BTC-USDT",
                    "direction": "long",
                    "amount": 100,
                    "leverage": 5,
                    "reason": "突破",
                    "confidence": 0.8,
                }
            )
        ]
    )
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is True
    # 100 保证金 × 5 杠杆 = 500 名义；收敛到 100 / 5 = 20 保证金。
    assert backend.created[0]["amount"] == pytest.approx(20.0)
    decisions = await repository.list_decisions()
    payload = decisions[0]["decision"]
    assert payload["amount_limited"] is True
    assert Decimal(payload["amount_requested"]) == Decimal("100")
    assert Decimal(payload["amount_effective"]) == Decimal("20")


async def test_agent_limits_grid_quantity_to_risk_limits(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """网格每格数量按单笔上限收敛，避免挂单被预检拒绝。"""
    backend = FakeBackend()

    async def risk_config() -> dict[str, object]:
        return {"max_position_amount": "600", "max_total_position_amount": "5000"}

    async def calculate_grid(symbol: str, **params: Any) -> dict[str, object]:
        return {
            "symbol": symbol,
            "level_notional": "150",
            "max_exposure": "900",
            "leverage": 3,
            "contract_size": "0.001",
        }

    backend.get_risk_config = risk_config  # type: ignore[method-assign]
    backend.calculate_grid = calculate_grid  # type: ignore[method-assign]
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm(
        [
            json.dumps(
                {
                    "action": "create_grid",
                    "symbol": "BTC-USDT",
                    "grid_mode": "NEUTRAL",
                    "lower_price": 90000,
                    "upper_price": 100000,
                    "grid_count": 10,
                    "quantity_per_grid": 5,
                    "reason": "震荡",
                    "confidence": 0.7,
                }
            )
        ]
    )
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is True
    # 单策略上限 600 / 整网敞口 900 = 2/3；5 张向下收敛为 3 张。
    assert backend.created[0]["quantity_per_grid"] == pytest.approx(3.0)
    decisions = await repository.list_decisions()
    payload = decisions[0]["decision"]
    assert payload["grid_quantity_limited"] is True
    assert Decimal(payload["grid_quantity_requested"]) == Decimal("5")
    assert Decimal(payload["grid_quantity_effective"]) == Decimal("3")


async def test_agent_raises_grid_quantity_up_to_risk_limits(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """模型给 1 张时，按上限上调到风控允许的张数，而不是长期只占预算零头。"""
    backend = FakeBackend()

    async def risk_config() -> dict[str, object]:
        return {"max_position_amount": "5000", "max_total_position_amount": "10000"}

    async def calculate_grid(symbol: str, **params: Any) -> dict[str, object]:
        return {
            "symbol": symbol,
            "level_notional": "15",
            "max_exposure": "75",
            "leverage": 3,
            "contract_size": "0.001",
        }

    async def account_info() -> dict[str, object]:
        return {"equity": "1000", "available": "1000"}

    backend.get_risk_config = risk_config  # type: ignore[method-assign]
    backend.calculate_grid = calculate_grid  # type: ignore[method-assign]
    backend.get_account_info = account_info  # type: ignore[method-assign]
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm(
        [
            json.dumps(
                {
                    "action": "create_grid",
                    "symbol": "BTC-USDT",
                    "grid_mode": "NEUTRAL",
                    "lower_price": 90000,
                    "upper_price": 100000,
                    "grid_count": 10,
                    "quantity_per_grid": 1,
                    "reason": "震荡",
                    "confidence": 0.7,
                }
            )
        ]
    )
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is True
    # 单策略上限 5000 / 整网敞口 75 = 66.7，保证金 1000×3 / 75 = 40，
    # 最小者为 40 张。
    assert backend.created[0]["quantity_per_grid"] == pytest.approx(40.0)
    decisions = await repository.list_decisions()
    payload = decisions[0]["decision"]
    assert payload["grid_quantity_limited"] is True
    assert Decimal(payload["grid_quantity_requested"]) == Decimal("1")
    assert Decimal(payload["grid_quantity_effective"]) == Decimal("40")


async def test_agent_caps_grid_quantity_raise(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """上调每格张数有硬上限，避免单格张数被推到离谱量级。"""
    backend = FakeBackend()

    async def risk_config() -> dict[str, object]:
        return {"max_position_amount": "1000000", "max_total_position_amount": "10000000"}

    async def calculate_grid(symbol: str, **params: Any) -> dict[str, object]:
        return {
            "symbol": symbol,
            "level_notional": "1",
            "max_exposure": "5",
            "leverage": 3,
            "contract_size": "0.001",
        }

    async def account_info() -> dict[str, object]:
        return {"equity": "10000000", "available": "10000000"}

    backend.get_risk_config = risk_config  # type: ignore[method-assign]
    backend.calculate_grid = calculate_grid  # type: ignore[method-assign]
    backend.get_account_info = account_info  # type: ignore[method-assign]
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm(
        [
            json.dumps(
                {
                    "action": "create_grid",
                    "symbol": "BTC-USDT",
                    "grid_mode": "NEUTRAL",
                    "lower_price": 90000,
                    "upper_price": 100000,
                    "grid_count": 10,
                    "quantity_per_grid": 1,
                    "reason": "震荡",
                    "confidence": 0.7,
                }
            )
        ]
    )
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    await service.run_cycle(["BTC-USDT"])

    # 各项上限允许数百万张，但硬上限把建议值收敛到 10000 张。
    assert backend.created[0]["quantity_per_grid"] == pytest.approx(10000.0)


async def test_agent_limits_grid_quantity_by_both_side_margin(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """每格张数必须按买卖两侧合计的保证金反算，而不是最大单侧。

    旧口径 ``available × leverage / max_exposure`` 把中性网格的保证金需求
    低估近一半，会把张数放大到账户承接不了的水平，随后被交易所以
    1047（可用保证金不足）逐条拒单。
    """
    backend = FakeBackend()

    async def risk_config() -> dict[str, object]:
        return {"max_position_amount": "100000", "max_total_position_amount": "1000000"}

    async def calculate_grid(symbol: str, **params: Any) -> dict[str, object]:
        return {
            "symbol": symbol,
            "level_notional": "500",
            "max_exposure": "500",
            "both_side_exposure": "1400",
            "required_margin": "1400",
            "leverage": 1,
            "contract_size": "1",
        }

    async def account_info() -> dict[str, object]:
        return {"equity": "1500", "available": "1500"}

    backend.get_risk_config = risk_config  # type: ignore[method-assign]
    backend.calculate_grid = calculate_grid  # type: ignore[method-assign]
    backend.get_account_info = account_info  # type: ignore[method-assign]
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm(
        [
            json.dumps(
                {
                    "action": "create_grid",
                    "symbol": "BTC-USDT",
                    "grid_mode": "NEUTRAL",
                    "lower_price": 90000,
                    "upper_price": 100000,
                    "grid_count": 10,
                    "quantity_per_grid": 1,
                    "reason": "震荡",
                    "confidence": 0.7,
                }
            )
        ]
    )
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    await service.run_cycle(["BTC-USDT"])

    # 旧口径：1500 × 1 / 500 = 3 张（会放大到 3 张）。
    # 新口径：1500 / 1400 = 1.07 张，向下取整仍是 1 张，保持原请求。
    assert backend.created[0]["quantity_per_grid"] == pytest.approx(1.0)


async def test_agent_raises_grid_quantity_within_both_side_margin(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """双边保证金充裕时仍按上限上调，只是幅度受整网需求约束。"""
    backend = FakeBackend()

    async def risk_config() -> dict[str, object]:
        return {"max_position_amount": "100000", "max_total_position_amount": "1000000"}

    async def calculate_grid(symbol: str, **params: Any) -> dict[str, object]:
        return {
            "symbol": symbol,
            "level_notional": "500",
            "max_exposure": "500",
            "both_side_exposure": "1400",
            "required_margin": "1400",
            "leverage": 1,
            "contract_size": "1",
        }

    async def account_info() -> dict[str, object]:
        return {"equity": "3000", "available": "3000"}

    backend.get_risk_config = risk_config  # type: ignore[method-assign]
    backend.calculate_grid = calculate_grid  # type: ignore[method-assign]
    backend.get_account_info = account_info  # type: ignore[method-assign]
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm(
        [
            json.dumps(
                {
                    "action": "create_grid",
                    "symbol": "BTC-USDT",
                    "grid_mode": "NEUTRAL",
                    "lower_price": 90000,
                    "upper_price": 100000,
                    "grid_count": 10,
                    "quantity_per_grid": 1,
                    "reason": "震荡",
                    "confidence": 0.7,
                }
            )
        ]
    )
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    await service.run_cycle(["BTC-USDT"])

    # 旧口径会放大到 3000 × 1 / 500 = 6 张；新口径 3000 / 1400 = 2.14 → 2 张。
    assert backend.created[0]["quantity_per_grid"] == pytest.approx(2.0)
    decisions = await repository.list_decisions()
    payload = decisions[0]["decision"]
    assert payload["grid_quantity_limited"] is True
    assert Decimal(payload["grid_quantity_requested"]) == Decimal("1")
    assert Decimal(payload["grid_quantity_effective"]) == Decimal("2")


class ReverseBackend(FakeBackend):
    """平仓前有持仓、平仓后清空持仓并停止策略的反向研判后端。"""

    def __init__(self) -> None:
        super().__init__()
        self.positions: list[dict[str, Any]] = [
            {
                "symbol": "BTC-USDT",
                "position_side": "long",
                "volume": "2",
                "available": "2",
            }
        ]
        self.strategies = [
            {
                "strategy_id": "str_ok",
                "symbol": "BTC-USDT",
                "agent_monitored": True,
                "status": "running",
            }
        ]
        self.risk_config: dict[str, Any] = {
            "max_position_amount": "1000",
            "max_total_position_amount": "5000",
            "reverse_probe_enabled": True,
            "reverse_min_confidence": "0.6",
            "reverse_cooldown_seconds": 900,
        }

    async def get_risk_config(self) -> dict[str, Any]:
        return dict(self.risk_config)

    async def get_position(self, symbol: str | None = None) -> list[dict[str, Any]]:
        return [dict(item) for item in self.positions]

    async def close_position(self, params: Mapping[str, Any]) -> dict[str, Any]:
        self.closed.append(params)
        self.positions = []
        self.strategies = [
            {
                "strategy_id": "str_ok",
                "symbol": "BTC-USDT",
                "agent_monitored": True,
                "status": "stopped",
            }
        ]
        return {"orders": []}


def _close_decision_json() -> str:
    """构造 AI 平仓决策。"""
    return json.dumps(
        {
            "action": "early_exit",
            "symbol": "BTC-USDT",
            "strategy_id": "str_ok",
            "reason": "风险上升",
        }
    )


def _reverse_decision_json(**overrides: Any) -> str:
    """构造反向研判给出的反手开仓决策。"""
    payload: dict[str, Any] = {
        "action": "open_direct",
        "symbol": "BTC-USDT",
        "direction": "short",
        "amount": 50,
        "leverage": 2,
        "reason": "趋势反转",
        "confidence": 0.8,
    }
    payload.update(overrides)
    return json.dumps(payload)


async def test_agent_reverse_probe_opens_opposite_position(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """平仓后反向研判给出反向开仓时直接建仓，并写入反向审计。"""
    backend = ReverseBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([_close_decision_json(), _reverse_decision_json()])
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is True
    assert backend.created and backend.created[0]["direction"] == "short"
    decisions = await repository.list_decisions()
    reverse = next(item for item in decisions if item["decision"].get("reverse"))
    assert reverse["decision"]["reverse_of"] == "str_ok"
    assert reverse["decision"]["reverse_closed_side"] == "long"
    assert reverse["decision"]["reverse_executed"] is True
    # 幂等键必须带上反向决策 ID，避免同一轮多次开仓互相复用。
    assert backend.created[0]["idempotency_key"] == (
        f"agent_reverse_{result.execution_id}_{reverse['decision_id']}"
    )


async def test_agent_reverse_probe_skipped_when_disabled(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """风控未开启反向研判时只平仓，不再追加模型调用。"""
    backend = ReverseBackend()
    backend.risk_config["reverse_probe_enabled"] = False
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([_close_decision_json()])
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is True
    assert backend.created == []
    assert len(llm.calls) == 1


async def test_agent_reverse_probe_rejects_low_confidence(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """反向研判置信度低于风控阈值时不反手。"""
    backend = ReverseBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([_close_decision_json(), _reverse_decision_json(confidence=0.4)])
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    await service.run_cycle(["BTC-USDT"])

    assert backend.created == []
    decisions = await repository.list_decisions()
    reverse = next(item for item in decisions if item["decision"].get("reverse"))
    assert reverse["decision"]["reverse_executed"] is False


async def test_agent_reverse_probe_rejects_same_direction(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """反向研判给出同向单时不执行。"""
    backend = ReverseBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([_close_decision_json(), _reverse_decision_json(direction="long")])
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    await service.run_cycle(["BTC-USDT"])

    assert backend.created == []


async def test_agent_reverse_probe_skipped_while_position_open(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """平仓后该交易对仍有持仓时跳过反向研判。"""
    backend = ReverseBackend()

    async def close_position(params: Mapping[str, Any]) -> dict[str, Any]:
        backend.closed.append(params)
        backend.strategies = [
            {
                "strategy_id": "str_ok",
                "symbol": "BTC-USDT",
                "agent_monitored": True,
                "status": "stopped",
            }
        ]
        return {"orders": []}

    backend.close_position = close_position  # type: ignore[method-assign]
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([_close_decision_json()])
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is True
    assert backend.created == []
    assert len(llm.calls) == 1


_ACCOUNT_SCOPE: dict[str, Any] = {
    "exchange_id": 1,
    "account_id": 1,
    "account_label": "1 主账户",
}


class FailingCooldownRepository(AgentRepository):
    """冷却查询抛异常，用于验证平仓结果不被反向研判改写。"""

    async def latest_reverse_decision(self, **kwargs: Any) -> dict[str, Any] | None:
        raise RuntimeError("审计库不可用")


class FailingAnnotateRepository(AgentRepository):
    """决策标注抛异常，用于验证模型调用之后的意外不影响平仓结果。"""

    async def annotate_decision(self, decision_id: str, extra: Mapping[str, Any]) -> None:
        raise RuntimeError("审计写入失败")


async def test_agent_reverse_probe_respects_cooldown(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """同一账户冷却期内不再反手。"""
    backend = ReverseBackend()
    repository = AgentRepository(session_factory)
    execution_id = await repository.start_execution(model="fake")
    await repository.add_decision(
        execution_id=execution_id,
        action="open_direct",
        symbol="BTC-USDT",
        direction="short",
        decision={"reverse": True, "reverse_executed": True},
        exchange_id=1,
        account_id=1,
        account_label="1 主账户",
    )
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([_close_decision_json()])
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"], account_scope=_ACCOUNT_SCOPE)

    assert result.executed is True
    assert backend.created == []
    assert len(llm.calls) == 1


async def test_agent_reverse_probe_cooldown_is_account_scoped(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """其它账户的反向开仓记录不计入本账户冷却。"""
    backend = ReverseBackend()
    repository = AgentRepository(session_factory)
    execution_id = await repository.start_execution(model="fake")
    await repository.add_decision(
        execution_id=execution_id,
        action="open_direct",
        symbol="BTC-USDT",
        direction="short",
        decision={"reverse": True, "reverse_executed": True},
        exchange_id=1,
        account_id=2,
        account_label="1 备用账户",
    )
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([_close_decision_json(), _reverse_decision_json()])
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"], account_scope=_ACCOUNT_SCOPE)

    assert result.executed is True
    assert backend.created and backend.created[0]["direction"] == "short"
    assert len(llm.calls) == 2


async def test_agent_reverse_probe_skipped_when_other_strategy_active(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """同交易对还有其它活跃策略（即使无持仓）时跳过反向研判。"""
    backend = ReverseBackend()

    async def close_position(params: Mapping[str, Any]) -> dict[str, Any]:
        backend.closed.append(params)
        backend.positions = []
        backend.strategies = [
            {
                "strategy_id": "str_ok",
                "symbol": "BTC-USDT",
                "agent_monitored": True,
                "status": "stopped",
            },
            {
                "strategy_id": "str_grid",
                "symbol": "BTC-USDT",
                "agent_monitored": True,
                "status": "running",
            },
        ]
        return {"orders": []}

    backend.close_position = close_position  # type: ignore[method-assign]
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([_close_decision_json()])
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is True
    assert backend.created == []
    assert len(llm.calls) == 1


async def test_agent_reverse_probe_error_keeps_close_result(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """反向研判护栏阶段的意外不得把已完成的平仓改写成失败。"""
    backend = ReverseBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([_close_decision_json()])
    repository = FailingCooldownRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is True
    assert result.status == "executed"
    assert result.error == ""
    assert backend.closed
    assert backend.created == []
    assert len(llm.calls) == 1


async def test_agent_reverse_probe_audit_error_keeps_close_result(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """反向研判模型调用之后的审计意外同样不影响平仓结果。"""
    backend = ReverseBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([_close_decision_json(), _reverse_decision_json()])
    repository = FailingAnnotateRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is True
    assert result.status == "executed"
    assert result.error == ""
    assert backend.closed
    assert backend.created == []
    assert len(llm.calls) == 2


@pytest.mark.parametrize(
    ("raw_switch", "expected_calls"),
    [("false", 1), ("0", 1), ("true", 2), ("ON", 2), (True, 2), (False, 1)],
)
async def test_agent_reverse_probe_parses_switch_value(
    session_factory: async_sessionmaker[AsyncSession],
    raw_switch: object,
    expected_calls: int,
) -> None:
    """风控开关以字符串返回时按常见真值解析，"false" 不会被当成开启。"""
    backend = ReverseBackend()
    backend.risk_config["reverse_probe_enabled"] = raw_switch
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([_close_decision_json(), _reverse_decision_json()])
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is True
    assert len(llm.calls) == expected_calls
    assert bool(backend.created) is (expected_calls == 2)


async def test_latest_reverse_decision_filters_executed_in_sql(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """冷却查询在 SQL 层只取已执行的反向记录，被拒绝的记录不会挤掉它。"""
    repository = AgentRepository(session_factory)
    execution_id = await repository.start_execution(model="fake")
    executed_id = await repository.add_decision(
        execution_id=execution_id,
        action="open_direct",
        symbol="BTC-USDT",
        direction="short",
        decision={"reverse": True, "reverse_executed": True},
        exchange_id=1,
        account_id=1,
    )
    # 之后写入大量被拒绝的反向决策与一条普通开仓决策，都不应影响冷却取数。
    for _ in range(60):
        await repository.add_decision(
            execution_id=execution_id,
            action="open_direct",
            symbol="BTC-USDT",
            direction="short",
            decision={"reverse": True, "reverse_executed": False},
            exchange_id=1,
            account_id=1,
        )
    await repository.add_decision(
        execution_id=execution_id,
        action="open_direct",
        symbol="BTC-USDT",
        direction="long",
        exchange_id=1,
        account_id=1,
    )

    latest = await repository.latest_reverse_decision(
        symbol="btc-usdt", exchange_id=1, account_id=1
    )

    assert latest is not None
    assert latest["decision_id"] == executed_id
    assert latest["decision"]["reverse_executed"] is True


async def test_agent_reverse_probe_cooldown_ignores_rejected_records(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """被拒绝的反向记录不触发冷却，冷却只统计真正执行过的反手。"""
    backend = ReverseBackend()
    repository = AgentRepository(session_factory)
    execution_id = await repository.start_execution(model="fake")
    await repository.add_decision(
        execution_id=execution_id,
        action="open_direct",
        symbol="BTC-USDT",
        direction="short",
        decision={"reverse": True, "reverse_executed": False},
        exchange_id=1,
        account_id=1,
        account_label="1 主账户",
    )
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([_close_decision_json(), _reverse_decision_json()])
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"], account_scope=_ACCOUNT_SCOPE)

    assert result.executed is True
    assert len(llm.calls) == 2
    assert backend.created and backend.created[0]["direction"] == "short"


async def test_agent_reverse_probe_usage_counted_in_execution(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """反向研判追加的模型用量计入本次运行的执行记录。"""
    backend = ReverseBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([_close_decision_json(), _reverse_decision_json()])
    repository = AgentRepository(session_factory)
    service = AgentService(repository, backend, AgentWorkflow(llm, registry))  # type: ignore[arg-type]

    result = await service.run_cycle(["BTC-USDT"])

    executions = await repository.list_executions()
    record = next(item for item in executions if item["execution_id"] == result.execution_id)
    # 两轮模型调用各消耗 10 prompt / 5 completion。
    assert record["prompt_tokens"] == 20
    assert record["completion_tokens"] == 10


async def test_agent_reverse_probe_hold_reported_as_skipped(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """模型选择观望时按跳过上报，而不是被记成拒绝。"""
    backend = ReverseBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm(
        [
            _close_decision_json(),
            json.dumps({"action": "hold", "reason": "方向不明", "confidence": 0.3}),
        ]
    )
    repository = AgentRepository(session_factory)
    events: list[dict[str, Any]] = []

    async def on_call(payload: dict[str, Any]) -> None:
        events.append(payload)

    service = AgentService(
        repository,
        backend,
        AgentWorkflow(llm, registry),  # type: ignore[arg-type]
        on_call=on_call,
    )

    result = await service.run_cycle(["BTC-USDT"])

    assert result.executed is True
    assert backend.created == []
    reverse_event = next(item for item in events if item.get("event") == "reverse")
    assert reverse_event["status"] == "skipped"
    assert reverse_event["reason"] == "反向研判选择观望，不反手"
    decisions = await repository.list_decisions()
    reverse = next(item for item in decisions if item["decision"].get("reverse"))
    assert reverse["decision"]["reverse_executed"] is False


class ModelTaggedWorkflow:
    """返回带模型信息的结果，用于验证决策记录写入模型。"""

    async def run(self, context: AgentContext) -> WorkflowResult:
        return WorkflowResult(
            decision=AgentDecision.model_validate(
                {"action": "hold", "reason": "震荡", "confidence": 0.5}
            ),
            model="deepseek-chat",
            model_id="model_1",
        )


async def test_workflow_result_carries_decision_model_id() -> None:
    """路由带模型 ID 时，工作流结果保留产出决策的模型 ID。"""
    backend = FakeBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    llm = FakeLlm([json.dumps({"action": "hold", "reason": "震荡"})])
    router = LlmRouter({}, default=TaskRoute(client=llm, model_id="model_1"))  # type: ignore[arg-type]

    result = await AgentWorkflow(router, registry).run(AgentContext(symbols=["BTC-USDT"]))

    assert result.model_id == "model_1"


async def test_decision_record_stores_model(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """决策记录写入产出该决策的模型 ID 与名称。"""
    repository = AgentRepository(session_factory)
    service = AgentService(repository, FakeBackend(), ModelTaggedWorkflow())  # type: ignore[arg-type]

    await service.run_cycle(["BTC-USDT"])

    decisions = await repository.list_decisions()
    assert decisions[0]["model_id"] == "model_1"
    assert decisions[0]["model"] == "deepseek-chat"


async def test_model_call_logs_match_by_model_id_only(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """模型日志只按模型 ID 匹配，网关返回的模型名与配置不同也能查到。"""
    repository = AgentRepository(session_factory)
    execution_id = await repository.start_execution(model="")
    await repository.add_model_call(
        execution_id=execution_id,
        model_id="model_1",
        model="deepseek-v4.1-flash",
        task="market_analysis",
        request={"messages": []},
        response='{"action": "hold"}',
        prompt_tokens=10,
        completion_tokens=5,
    )

    calls = await repository.list_model_calls(model_id="model_1")

    assert len(calls) == 1
    assert calls[0]["model"] == "deepseek-v4.1-flash"
    assert calls[0]["prompt_tokens"] == 10


async def test_token_summary_nests_per_model_subtotals_in_period_buckets(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """日/月桶内嵌套每模型小计，按 Token 量降序，与总计保持一致。"""
    repository = AgentRepository(session_factory)
    execution_id = await repository.start_execution(model="")
    for model_id, model, prompt, completion in (
        ("model_1", "deepseek-chat", 100, 20),
        ("model_2", "glm-flash", 40, 10),
        ("model_1", "deepseek-chat", 30, 5),
    ):
        await repository.add_model_call(
            execution_id=execution_id,
            model_id=model_id,
            model=model,
            task="market_analysis",
            request={"messages": []},
            prompt_tokens=prompt,
            completion_tokens=completion,
        )

    summary = await repository.token_summary()

    day_models = summary["daily"][0]["models"]
    assert [item["model_id"] for item in day_models] == ["model_1", "model_2"]
    assert day_models[0]["total_tokens"] == 155
    assert day_models[0]["calls"] == 2
    assert day_models[1]["total_tokens"] == 50
    month_models = summary["monthly"][0]["models"]
    assert (
        sum(item["total_tokens"] for item in month_models) == (summary["daily"][0]["total_tokens"])
    )
    assert summary["total"]["total_tokens"] == 205
    assert [item["model_id"] for item in summary["models"]] == ["model_1", "model_2"]


async def test_fail_stale_executions_marks_running_failed(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """僵尸对账只处理 running，已收尾的运行记录不受影响。"""
    repository = AgentRepository(session_factory)
    stale_a = await repository.start_execution(model="")
    stale_b = await repository.start_execution(model="deepseek-chat")
    finished = await repository.start_execution(model="deepseek-chat")
    await repository.finish_execution(finished, status="executed", model="deepseek-chat")

    count = await repository.fail_stale_executions(error="服务重启，上次运行未完成")

    assert count == 2
    executions = {row["execution_id"]: row for row in await repository.list_executions()}
    assert executions[stale_a]["status"] == "failed"
    assert executions[stale_a]["error"] == "服务重启，上次运行未完成"
    assert executions[stale_b]["status"] == "failed"
    # 已回填的模型名与终态保持不变。
    assert executions[stale_b]["model"] == "deepseek-chat"
    assert executions[finished]["status"] == "executed"
    # 幂等：再次对账无新僵尸。
    assert await repository.fail_stale_executions(error="服务重启，上次运行未完成") == 0


async def test_agent_runtime_allows_manual_run_when_auto_schedule_disabled(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """自动调度关闭但模型可用时，后台不启动周期循环，手动 run_once 仍可执行。"""
    import astra_trade.backend.modules.agent.auto.service.agent_runtime as runtime_api
    from astra_trade.backend.infra.security.secrets import SecretBox, generate_fernet_key
    from astra_trade.backend.modules.agent.auto.service.agent_runtime import AgentRuntime
    from astra_trade.backend.modules.llm.repository.llm_repository import AIProviderRepository
    from astra_trade.common.domain.agent import AgentRuntimeConfig

    class _RemoteBackendStub(FakeBackend):
        """适配 AgentRuntime 注入参数的工具后端替身。"""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__()

        async def get_account_scope(self) -> dict[str, Any]:
            return {}

    llm = FakeLlm(
        [
            json.dumps({"action": "hold", "reason": "观望", "confidence": 0.6}),
            json.dumps({"action": "hold", "reason": "观望", "confidence": 0.6}),
        ]
    )

    async def _noop_publish(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(runtime_api, "get_sessionmaker", lambda: session_factory)
    monkeypatch.setattr(runtime_api, "create_llm_client", lambda *_args, **_kwargs: llm)
    monkeypatch.setattr(AgentRuntime, "_publish_event", _noop_publish)

    runtime = AgentRuntime()
    runtime.attach_services(
        trading_service=_RemoteBackendStub(),
        intel_runtime=_RemoteBackendStub(),
    )
    runtime.provider_repository = AIProviderRepository(
        session_factory, secret_box=SecretBox(generate_fernet_key())
    )
    provider = await runtime.provider_repository.save(
        name="DeepSeek",
        provider_type="openai_compatible",
        base_url="https://api.deepseek.com",
        api_key="sk-test-1234",
    )
    await runtime.model_repository.save(
        provider_id=provider.provider_id,
        model_name="deepseek-chat",
        is_default=True,
    )
    await runtime.agent_config_repository.save(
        AgentRuntimeConfig(enabled=False, symbols=["BTC-USDT"])
    )

    await runtime.start()
    assert runtime.enabled is False
    assert runtime._task is None
    assert runtime.service is not None
    assert runtime.configuration_error == ""

    result = await runtime.run_once()
    assert result.status == "observed"
    assert result.error == ""
    assert result.decision is not None
    assert runtime.last_result is result

    await runtime.agent_config_repository.save(
        AgentRuntimeConfig(enabled=True, interval_seconds=300.0, symbols=["BTC-USDT"])
    )
    await runtime.reload()
    assert runtime.enabled is True
    assert runtime._task is not None
    await runtime.stop()


async def test_agent_runtime_start_reconciles_stale_executions(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """启动对账：遗留的 running 僵尸运行在 start 时被标记为 failed。"""
    from astra_trade.backend.modules.agent.auto.service.agent_runtime import AgentRuntime

    monkeypatch.setattr(
        "astra_trade.backend.modules.agent.auto.service.agent_runtime.get_sessionmaker",
        lambda: session_factory,
    )
    repository = AgentRepository(session_factory)
    stale_id = await repository.start_execution(model="")
    finished_id = await repository.start_execution(model="deepseek-chat")
    await repository.finish_execution(finished_id, status="executed", model="deepseek-chat")

    runtime = AgentRuntime()
    # 未配置模型时 _configure 会提前返回，不影响对账先行执行。
    await runtime.start()

    executions = {row["execution_id"]: row for row in await repository.list_executions()}
    assert executions[stale_id]["status"] == "failed"
    assert "服务重启" in executions[stale_id]["error"]
    assert executions[finished_id]["status"] == "executed"


async def test_list_decisions_cursor_pagination_and_filters(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证决策列表游标分页（含同时间戳 id 消歧）与多维筛选。"""
    from astra_trade.backend.modules.agent.models.entity.agent import AgentDecision

    repository = AgentRepository(session_factory)
    async with session_factory() as session:
        session.add_all(
            [
                AgentDecision(
                    decision_id="dec-1",
                    execution_id="agx-1",
                    symbol="BTC-USDT",
                    action="hold",
                    reason="d1",
                    created_at_ms=1_000,
                ),
                AgentDecision(
                    decision_id="dec-2",
                    execution_id="agx-2",
                    symbol="ETH-USDT",
                    action="open_direct",
                    reason="d2",
                    created_at_ms=2_000,
                ),
                AgentDecision(
                    decision_id="dec-3",
                    execution_id="agx-3",
                    symbol="BTC-USDT",
                    action="hold",
                    reason="d3-same-ts-a",
                    created_at_ms=3_000,
                ),
                AgentDecision(
                    decision_id="dec-4",
                    execution_id="agx-4",
                    symbol="BTC-USDT",
                    action="create_grid",
                    reason="d4-same-ts-b",
                    created_at_ms=3_000,
                ),
                AgentDecision(
                    decision_id="dec-5",
                    execution_id="agx-5",
                    symbol="ETH-USDT",
                    action="hold",
                    reason="d5-newest",
                    created_at_ms=4_000,
                ),
            ]
        )
        await session.commit()

    collected: list[str] = []
    before_ms: int | None = None
    before_id: int | None = None
    while True:
        page = await repository.list_decisions(
            limit=2,
            before_ms=before_ms,
            before_id=before_id,
        )
        if not page:
            break
        assert all("id" in row for row in page)
        collected.extend(row["decision_id"] for row in page)
        before_ms = int(page[-1]["created_at_ms"])
        before_id = int(page[-1]["id"])

    assert collected == ["dec-5", "dec-4", "dec-3", "dec-2", "dec-1"]

    btc_rows = await repository.list_decisions(symbol="btc-usdt")
    assert [row["decision_id"] for row in btc_rows] == ["dec-4", "dec-3", "dec-1"]

    trade_rows = await repository.list_decisions(action="trade_only")
    assert [row["decision_id"] for row in trade_rows] == ["dec-4", "dec-2"]

    open_rows = await repository.list_decisions(action="open_direct")
    assert [row["decision_id"] for row in open_rows] == ["dec-2"]

    recent_rows = await repository.list_decisions(since_ms=3_000)
    assert [row["decision_id"] for row in recent_rows] == ["dec-5", "dec-4", "dec-3"]


async def test_list_tool_calls_filters_by_execution_ids(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证工具调用记录支持按 execution_ids 精准批量查询。"""
    repository = AgentRepository(session_factory)
    await repository.add_tool_call(execution_id="agx-1", tool_name="get_market_data")
    await repository.add_tool_call(execution_id="agx-2", tool_name="get_kline")
    await repository.add_tool_call(execution_id="agx-3", tool_name="get_position")

    matched = await repository.list_tool_calls(execution_ids=["agx-1", "agx-3"])
    assert {row["execution_id"] for row in matched} == {"agx-1", "agx-3"}
    assert await repository.list_tool_calls(execution_ids=[]) == []


def test_decision_schema_allows_strategy_action_without_symbol() -> None:
    """按 strategy_id 管理已有策略时允许省略 symbol，仍要求提供 strategy_id。"""
    decision = AgentDecision.model_validate(
        {
            "action": "stop_strategy",
            "strategy_id": "str_1",
            "reason": "清理异常策略",
            "confidence": 0.9,
        }
    )
    assert decision.action is AgentAction.STOP_STRATEGY
    assert decision.strategy_id == "str_1"
    assert decision.symbol == ""

    with pytest.raises(ValidationError):
        AgentDecision.model_validate({"action": "stop_strategy", "reason": "缺少策略 ID"})


async def test_workflow_backfills_symbol_from_context_strategy() -> None:
    """工作流自动从上下文策略表回填缺失的 symbol。"""
    backend = FakeBackend()
    registry = build_tool_registry(backend)
    llm = FakeLlm(
        [
            json.dumps(
                {
                    "action": "stop_strategy",
                    "strategy_id": "str_err_1",
                    "reason": "清理异常策略",
                    "confidence": 0.9,
                }
            )
        ]
    )
    context = AgentContext(
        symbols=["LINK-USDT"],
        strategies=[{"strategy_id": "str_err_1", "symbol": "LINK-USDT", "status": "error"}],
    )

    result = await AgentWorkflow(llm, registry).run(context)

    assert result.decision.action is AgentAction.STOP_STRATEGY
    assert result.decision.strategy_id == "str_err_1"
    assert result.decision.symbol == "LINK-USDT"


async def test_workflow_retries_truncated_strategy_decision_with_larger_max_tokens() -> None:
    """策略决策阶段因 max_tokens 截断 JSON 时，自动提高上限并纠偏重试。"""
    from astra_trade.backend.modules.llm.constants import TASK_STRATEGY_DECISION, TASK_TOOL_CALL

    class RecordingLlm:
        def __init__(self, model: str, responses: Sequence[ModelResponse]) -> None:
            self.model = model
            self._responses = list(responses)
            self.max_tokens_seen: list[int] = []

        async def complete(
            self,
            messages: Sequence[Mapping[str, str]],
            *,
            temperature: float = 0.2,
            max_tokens: int = 4096,
        ) -> ModelResponse:
            self.max_tokens_seen.append(max_tokens)
            return self._responses.pop(0)

    tool_llm = RecordingLlm(
        "tool-model",
        [
            ModelResponse(
                content='{"tool": "get_market_data", "arguments": {"symbol": "DOGE-USDT"}}',
                model="tool-model",
                prompt_tokens=10,
                completion_tokens=10,
            ),
            ModelResponse(
                content='{"action": "hold", "symbol": "DOGE-USDT", "reason": "ok"}',
                model="tool-model",
                prompt_tokens=10,
                completion_tokens=10,
            ),
        ],
    )
    decision_llm = RecordingLlm(
        "decision-model",
        [
            ModelResponse(
                content='{"action":"early_exit","symbol":"DOGE-USDT","strategy_id":"str_1","analysis":"截断中',
                model="decision-model",
                prompt_tokens=100,
                completion_tokens=2048,
                raw={"choices": [{"finish_reason": "length"}]},
            ),
            ModelResponse(
                content='{"action":"early_exit","symbol":"DOGE-USDT","strategy_id":"str_1","reason":"精简后完整","confidence":0.8}',
                model="decision-model",
                prompt_tokens=100,
                completion_tokens=60,
            ),
        ],
    )
    router = LlmRouter(
        {
            TASK_TOOL_CALL: TaskRoute(client=tool_llm, max_tokens=2048),
            TASK_STRATEGY_DECISION: TaskRoute(client=decision_llm, max_tokens=2048),
        },
        default=TaskRoute(client=tool_llm, max_tokens=2048),
    )
    registry = build_tool_registry(FakeBackend())

    result = await AgentWorkflow(router, registry).run(AgentContext(symbols=["DOGE-USDT"]))

    assert result.decision.action is AgentAction.EARLY_EXIT
    assert result.decision.strategy_id == "str_1"
    assert decision_llm.max_tokens_seen == [2048, 4096]


async def test_workflow_retries_once_on_empty_content_error() -> None:
    """推理模型低 max_tokens 触发空正文时，自动放大上限补试一次。"""

    class EmptyThenOkLlm:
        model = "deepseek-v4.1-flash"

        def __init__(self) -> None:
            self.max_tokens_seen: list[int] = []

        async def complete(
            self,
            messages: Sequence[Mapping[str, str]],
            *,
            temperature: float = 0.2,
            max_tokens: int = 4096,
        ) -> ModelResponse:
            self.max_tokens_seen.append(max_tokens)
            if len(self.max_tokens_seen) == 1:
                raise LlmInvalidResponse("DeepSeek 响应缺少 content")
            return ModelResponse(
                content='{"action": "hold", "symbol": "DOGE-USDT", "reason": "重试成功", "confidence": 0.7}',
                model=self.model,
                prompt_tokens=10,
                completion_tokens=30,
            )

    llm = EmptyThenOkLlm()
    router = LlmRouter.single(llm, max_tokens=2048)
    registry = build_tool_registry(FakeBackend())

    result = await AgentWorkflow(router, registry).run(AgentContext(symbols=["DOGE-USDT"]))

    assert result.decision.action is AgentAction.HOLD
    assert llm.max_tokens_seen == [2048, 4096]


class SplitBackend(FakeBackend):
    """可注入持仓与策略的监控/扫描分离测试后端。"""

    def __init__(self) -> None:
        super().__init__()
        self.position_items: list[dict[str, Any]] = []

    async def get_position(self, symbol: str | None = None) -> list[dict[str, Any]]:
        return [
            item for item in self.position_items if symbol is None or item.get("symbol") == symbol
        ]


class RecordingHoldWorkflow:
    """记录每次上下文并输出 hold 决策的工作流替身。"""

    def __init__(self) -> None:
        self.contexts: list[AgentContext] = []

    async def run(self, context: AgentContext) -> WorkflowResult:
        self.contexts.append(context)
        symbol = context.symbols[0] if context.symbols else ""
        payload: dict[str, Any] = {"action": "hold", "reason": "观望", "confidence": 0.5}
        if symbol:
            payload["symbol"] = symbol
        return WorkflowResult(decision=AgentDecision.model_validate(payload))


async def test_agent_cycle_monitors_mandatory_and_scans_one_pool_symbol(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """有运行策略/持仓的币种每轮必查，其余币种按轮询每次扫描一个。"""
    backend = SplitBackend()
    backend.strategies = [{"strategy_id": "str_btc", "symbol": "BTC-USDT", "status": "running"}]
    backend.position_items = [{"symbol": "ETH-USDT", "volume": "1", "notional": "100"}]
    workflow = RecordingHoldWorkflow()
    service = AgentService(
        AgentRepository(session_factory),
        backend,
        workflow,  # type: ignore[arg-type]
    )
    configured = ["BTC-USDT", "ETH-USDT", "SOL-USDT", "DOGE-USDT"]

    first = await service.run_cycle(configured)

    assert [item.symbol for item in first.results] == ["BTC-USDT", "ETH-USDT", "SOL-USDT"]
    assert [item.status for item in first.results] == ["observed", "observed", "observed"]
    # 每个目标上下文只暴露自己的行情/持仓/策略，且只携带目标币种。
    assert [ctx.symbols for ctx in workflow.contexts] == [
        ["BTC-USDT"],
        ["ETH-USDT"],
        ["SOL-USDT"],
    ]
    assert list(workflow.contexts[1].market) == ["ETH-USDT"]
    assert [item["symbol"] for item in workflow.contexts[1].positions] == ["ETH-USDT"]
    assert [item["symbol"] for item in workflow.contexts[0].strategies] == ["BTC-USDT"]
    assert workflow.contexts[2].strategies == []
    # 每个子运行各有一条 execution 记录。
    executions = await AgentRepository(session_factory).list_executions()
    assert len(executions) == 3

    workflow.contexts.clear()
    second = await service.run_cycle(configured)
    assert [item.symbol for item in second.results] == ["BTC-USDT", "ETH-USDT", "DOGE-USDT"]

    # 舆情触发指定扫描池币种时优先扫描触发币种，不消耗轮询游标。
    workflow.contexts.clear()
    triggered = await service.run_cycle(
        configured,
        trigger={"reason": "sentiment_event", "symbols": ["SOL-USDT"]},
    )
    assert [item.symbol for item in triggered.results] == [
        "BTC-USDT",
        "ETH-USDT",
        "SOL-USDT",
    ]


async def test_agent_cycle_rejects_decision_for_unrelated_symbol(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """单币种子运行中模型输出其它币种决策时被拒绝，不进入执行层。"""
    backend = FakeBackend()

    class WrongSymbolWorkflow:
        async def run(self, context: AgentContext) -> WorkflowResult:
            return WorkflowResult(
                decision=AgentDecision.model_validate(
                    {
                        "action": "open_direct",
                        "symbol": "ETH-USDT",
                        "direction": "long",
                        "amount": 100,
                        "leverage": 2,
                        "reason": "越权",
                    }
                )
            )

    service = AgentService(
        AgentRepository(session_factory),
        backend,
        WrongSymbolWorkflow(),  # type: ignore[arg-type]
    )
    result = await service.run_cycle(["BTC-USDT", "ETH-USDT"])

    btc_result = next(item for item in result.results if item.symbol == "BTC-USDT")
    assert btc_result.executed is False
    assert btc_result.stage == "symbol_rejected"
    assert "ETH-USDT" in btc_result.error
    assert backend.created == []


async def test_agent_cycle_continues_monitoring_unconfigured_active_symbols(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """取消币种监控后，仍在运行的策略或未平仓持仓仍会继续监控，但不允许新开仓。"""
    backend = SplitBackend()
    backend.strategies = [{"strategy_id": "str_eth", "symbol": "ETH-USDT", "status": "running"}]
    backend.position_items = [{"symbol": "SOL-USDT", "volume": "1", "notional": "100"}]
    workflow = RecordingHoldWorkflow()
    service = AgentService(
        AgentRepository(session_factory),
        backend,
        workflow,  # type: ignore[arg-type]
    )

    result = await service.run_cycle(["BTC-USDT"])

    assert [item.symbol for item in result.results] == ["ETH-USDT", "SOL-USDT", "BTC-USDT"]
    ctx_by_symbol = {ctx.symbols[0]: ctx for ctx in workflow.contexts}
    # 已移出监控配置的 ETH/SOL 仅允许管理/平仓/观望，不允许新开仓。
    assert "open_direct" not in ctx_by_symbol["ETH-USDT"].allowed_actions
    assert "create_grid" not in ctx_by_symbol["ETH-USDT"].allowed_actions
    assert "close_position" in ctx_by_symbol["ETH-USDT"].allowed_actions
    assert "open_direct" not in ctx_by_symbol["SOL-USDT"].allowed_actions
    # 仍在配置内的 BTC-USDT 允许新开仓。
    assert "open_direct" in ctx_by_symbol["BTC-USDT"].allowed_actions
    assert "create_grid" in ctx_by_symbol["BTC-USDT"].allowed_actions
