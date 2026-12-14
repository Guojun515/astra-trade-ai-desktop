# Agent 模块

Agent 是 AstraTrade AI 的"大脑"——负责分析行情、调用工具、生成结构化的交易决策。
核心设计原则：**AI 只分析决策，不直接操作交易所**；所有写操作都通过 Trading Worker 的风控层执行。

## 包结构

```
agent/
├── main.py                 # 进程入口
│
├── contracts/              # 决策契约
│   ├── decision.py         #   AgentDecision / AgentAction / MarketAnalysis
│   └── context.py          #   AgentContext（只读上下文）
│
├── config/                 # 配置 DTO
│   ├── agent.py            #   AgentRuntimeConfig / AgentTradeMode
│   └── models.py           #   AIProviderConfig / AIModelConfig / AITaskBindingConfig
│
├── workflow.py             # 工作流引擎（AgentWorkflow / LangGraphAgentWorkflow）
│
├── llm/                    # LLM 通信层
│   ├── client.py           #   OpenAIClient（OpenAI 协议客户端）
│   ├── router.py           #   LlmRouter（任务→模型路由）
│   └── factory.py          #   create_llm_client（客户端工厂）
│
├── prompts/                # 提示词
│   └── system.py           #   SYSTEM_PROMPT / REVERSE_PROBE_PROMPT
│
├── tools/                  # 工具系统
│   ├── backend.py          #   ToolBackend Protocol（工具后端协议）
│   ├── registry.py         #   ToolRegistry / build_tool_registry
│   ├── remote.py           #   RemoteToolBackend（HTTP 转发到 Worker）
│   └── server.py           #   MCP 服务暴露
│
└── runtime/                # 运行时容器
    ├── app.py              #   AgentRuntime + FastAPI
    ├── service.py          #   AgentService（编排引擎）
    └── limits.py           #   风控计算（上限换算 / 金额收敛）
```

## 架构分层

```
┌──────────────────────────────────────────────────────────┐
│ 第四层：运行时容器  (runtime/)                            │
│   AgentRuntime → AgentService → 风控计算                  │
├──────────────────────────────────────────────────────────┤
│ 第三层：工作流引擎  (workflow.py)                         │
│   工具循环 → JSON 解析 → Pydantic 校验 → 最终决策         │
├──────────────────────────────────────────────────────────┤
│ 第二层：能力层  (llm/ + tools/ + prompts/)               │
│   LLM 调用 + 工具注册 + 提示词                            │
├──────────────────────────────────────────────────────────┤
│ 第一层：契约与配置  (contracts/ + config/)                │
│   决策 Schema + 配置 DTO                                  │
└──────────────────────────────────────────────────────────┘
```

## 核心流程

一次完整的分析→决策闭环：

1. **构建上下文** — `AgentService.build_context()` 向 Worker 拉取行情、账户、持仓、策略、风控数据
2. **运行工作流** — `AgentWorkflow.run()` ：
   - 构造 System Prompt + AgentContext JSON → 调用 LLM
   - 模型输出工具调用 → 执行只读工具 → 结果回填 → 循环（最多 max_tool_calls 轮）
   - 模型输出决策候选 → 换"策略决策"模型做最终定稿
   - Pydantic 严格校验 → 输出 `AgentDecision`
3. **执行决策** — `AgentService._execute_decision()`：
   - DIRECT/GRID → 金额/数量预收敛 → 风控预检 → 创建策略
   - 策略操作 → 委托 Worker
   - 平仓后可选反向研判

## 安全边界

- **LLM 输出校验**：`AgentDecision` 使用 `extra="forbid"` + `model_validator`，模型输出的任何非法/缺失字段都会导致整条决策被拒绝
- **工具循环限制**：LLM 在工具循环中只能调用只读工具，写操作必须通过最终决策
- **风控双重保险**：Agent 侧的金额收敛 + Worker 侧的 `check_strategy_risk` 预检
- **Agent 不直连**：不直连 SQLite、不直连交易所、不持有 API Key（仅通过 RemoteToolBackend HTTP 转发到 Worker）
- **止损不可取消**：System Prompt 和 Pydantic Schema 双重约束，Agent 无法放宽或取消强制止损

## 关键设计

- **零占位处理**：LLM 经常给无关字段填 0，`_drop_zero_placeholders` 在 Pydantic 校验前统一抹成 None
- **JSON 截断修复**：检测 `finish_reason=length` 自动放大 max_tokens 并提示 LLM 精简输出
- **推理模型兼容**：空正文（推理预算全花在 reasoning 上时）自动放大输出上限并重试
- **模型路由**：三个任务（行情分析 / 工具调用 / 策略决策）可分别绑定不同模型
- **LangGraph 降级**：安装时使用 StateGraph，未安装时自动退化为等效线性状态机
