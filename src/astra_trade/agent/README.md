# Agent 模块

Agent 是 AstraTrade AI 的 AI 决策核心。它观察行情、调用工具，并返回结构化交易决策。核心原则是 AI 只做决策，不直接执行交易；写操作统一交给 Trading Worker。

## 模块结构

```
agent/
|-- main.py                        # CLI 入口
|
|-- contracts/                     # 决策契约
|   |-- decision.py                # AgentDecision / AgentAction / MarketAnalysis
|   |-- context.py                 # AgentContext
|
|-- config/                        # 配置 DTO
|   |-- agent.py                   # AgentRuntimeConfig / AgentTradeMode
|   |-- models.py                  # AIProviderConfig / AIModelConfig / AITaskBindingConfig
|
|-- llm/                           # LLM 通信层
|   |-- client.py                  # LlmClient 协议
|   |-- model_response.py          # ModelResponse DTO
|   |-- errors.py                  # LLM 异常层级
|   |-- http_errors.py             # HTTP 错误详情解析
|   |-- openai_client.py           # OpenAIClient 实现 LlmClient
|   |-- factory.py                 # create_llm_client
|   |-- router.py                  # LlmRouter / TaskRoute
|
|-- prompts/                       # 提示词模板
|   |-- system.py                  # SYSTEM_PROMPT / REVERSE_PROBE_PROMPT / context_prompt
|
|-- tools/                         # 工具系统
|   |-- backend.py                 # ToolBackend 协议 / ToolError
|   |-- definition.py              # ToolDefinition / ToolHandler
|   |-- registry.py                # ToolRegistry
|   |-- builder.py                 # build_tool_registry
|   |-- remote.py                  # RemoteToolBackend 实现 ToolBackend
|   |-- server.py                  # MCP 风格工具 HTTP 入口
|
|-- workflow/                      # 工作流引擎
|   |-- runner.py                  # WorkflowRunner 协议
|   |-- result.py                  # WorkflowResult
|   |-- invocation.py              # ToolInvocation
|   |-- error.py                   # WorkflowError
|   |-- helpers.py                 # JSON 修复与 strategy id/symbol 辅助
|   |-- json_parser.py             # parse_json_object / parse_json_objects
|   |-- metadata.py                # collect_workflow_metadata
|   |-- agent_workflow.py          # AgentWorkflow 线性实现 WorkflowRunner
|   |-- langgraph_workflow.py      # LangGraphAgentWorkflow 实现 WorkflowRunner
|
|-- runtime/                       # 运行时编排
    |-- agent_runtime.py           # AgentRuntime
    |-- server.py                  # FastAPI 应用 + uvicorn 入口
    |-- app.py                     # 兼容性再导出
    |-- limits.py                  # 风控/上限辅助
    |-- service/
        |-- __init__.py            # AgentService / AgentRunResult 再导出
        |-- result.py              # AgentRunResult / 私有 _ModelUsage
        |-- context_builder.py     # build_context 混入
        |-- decision_executor.py   # 决策执行 / 风控混入
        |-- reverse_probe.py       # 反向研判混入
        |-- agent_service.py       # AgentService 编排
```

## 分层

```
+------------------------------------------------------------------+
| 运行时层 (runtime/)                                               |
|   AgentRuntime -> AgentService -> 风控/上限检查                    |
+------------------------------------------------------------------+
| 工作流层 (workflow/)                                              |
|   WorkflowRunner 协议 + AgentWorkflow + LangGraphAgentWorkflow    |
+------------------------------------------------------------------+
| 适配层 (llm/ + tools/ + prompts/)                                |
|   LLM 调用 + 工具注册 + 提示词组装                                 |
+------------------------------------------------------------------+
| 契约层 (contracts/ + config/)                                    |
|   决策 schema + Agent 上下文 + 配置 DTO                            |
+------------------------------------------------------------------+
```

## 执行流程

一次完整决策循环：

1. 在 `AgentService.build_context()` 中构建观察上下文，从 Worker 读取行情、账户、持仓、策略和风控配置。
2. 通过 `WorkflowRunner.run()` 运行工作流：
   - 组装系统提示词、工具规格和序列化后的 `AgentContext`
   - 调用 LLM
   - 按需执行只读工具，最多 `max_tool_calls` 次
   - 将最终输出校验为 `AgentDecision`
3. 在 `AgentService._execute_decision()` 中执行决策：
   - 校验模式与交易对
   - 执行金额、网格与风控检查
   - 将写操作交给 Worker
   - 平仓后可按需执行反向研判

## 安全边界

- `AgentDecision` 使用严格 Pydantic 校验，非法或缺失字段会被拒绝。
- LLM 在工作流循环内只能调用只读工具。写工具只能通过最终决策执行触达。
- 风控双重检查：Agent 侧上限，外加 Worker 侧 `check_strategy_risk`。
- Agent 不直接连接 SQLite 交易表、交易所 API 或原始凭证，而是通过 `RemoteToolBackend` 调用 Worker HTTP API。
- 止损保护保持严格。提示词 schema 防止 AI 放宽或移除强制止损配置。

## 关键模式

- **零占位符**：LLM 可空字段默认为 `0`；Pydantic 校验前会丢弃占位符。
- **JSON 截断修复**：检测到 `finish_reason=length` 时，提高 `max_tokens` 并让模型重试。
- **空 reasoning 修复**：推理类模型返回空 content 时会触发一次 token 上调。
- **模型路由**：行情分析、工具调用、策略决策可绑定不同模型路由。
- **LangGraph 兜底**：安装 LangGraph 时，`LangGraphAgentWorkflow` 使用 StateGraph 包装；否则回退到线性 `AgentWorkflow`。
