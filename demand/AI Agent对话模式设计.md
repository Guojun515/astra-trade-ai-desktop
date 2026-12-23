# AI Agent 对话模式（AI 助手）功能设计书（v1.3）

> **核心目标**：在**「桌面（`desktop/`，Vue 3 脚手架风格）+ 单一后台（`backend/`，`:8765`）」双常驻进程架构**与**单一主库 `data/astra_trade.db`** 基础上，在 `backend/modules/agent/` 下新增 **`chat/` 对话子域**（与 `auto/` 自动研判、`prompts/` 提示词中心、`tools/` 工具中心同属 `agent` 模块）。用户可以用自然语言查询行情与账户、调用内置工具与提示词模板、生成并创建策略、修改系统参数、读取外部网页与文件、导出 Excel / Markdown / PDF / HTML 等报告。同时**不突破现有安全边界**：AI 不能绕过风控，不能取消强制止损，所有写操作都必须经过「权限策略求值（`Allow / Ask / Deny`）→ 需确认时人工确认 → 风控预检 → 幂等执行」。
>
> **关联文档**：[双进程与模块化重构计划.md](./双进程与模块化重构计划.md) · [设计文档.md](../docs/设计文档.md) · [UI布局设计.md](../docs/UI布局设计.md) · [二期架构演进与舆情接入设计.md](./二期架构演进与舆情接入设计.md) · [波段机会发现系统改造设计.md](./波段机会发现系统改造设计.md)

---

## 目录

1. [定位、目标与设计原则](#1-定位目标与设计原则)
2. [现状盘点与差距](#2-现状盘点与差距)
3. [总体架构与进程边界](#3-总体架构与进程边界)
4. [对话引擎：会话、流式、工具调用与上下文](#4-对话引擎会话流式工具调用与上下文)
5. [能力一：内置工具、提示词模板与策略创建](#5-能力一内置工具提示词模板与策略创建)
6. [能力二：系统参数修改（参数注册表）](#6-能力二系统参数修改参数注册表)
7. [写操作安全模型：三层权限与人工确认](#7-写操作安全模型三层权限与人工确认)
8. [能力三：外部数据读取（网页 / 文件）](#8-能力三外部数据读取网页--文件)
9. [能力四：数据输出（Excel / MD / PDF / HTML / Word）](#9-能力四数据输出excel--md--pdf--html--word)
10. [能力五：自定义 Skill、MCP 与市场](#10-能力五自定义-skillmcp-与市场)
11. [补充能力建议](#11-补充能力建议)
12. [数据模型（DDL 草案）](#12-数据模型ddl-草案)
13. [API 与 IPC 契约](#13-api-与-ipc-契约)
14. [桌面端 UI 设计](#14-桌面端-ui-设计)
15. [安全、隐私与合规](#15-安全隐私与合规)
16. [依赖选型](#16-依赖选型)
17. [分阶段实施计划与验收标准](#17-分阶段实施计划与验收标准)
18. [架构与安全决策记录](#18-架构与安全决策记录)

---

## 1. 定位、目标与设计原则

### 1.1 定位

| 维度 | 自动研判链路（现有） | 对话模式 / AI 助手（新增） |
|---|---|---|
| 触发 | K 线收盘扫盘、定时巡检、舆情事件 | 用户主动提问，或由页面上的「问 AI」入口带入上下文 |
| 输出 | 结构化 `AgentDecision`（approve / veto / size_factor 等） | 自然语言 + 结构化卡片（表格、图表、策略提案、参数变更提案、文件） |
| 写权限 | 写操作只能由 `DecisionExecutor` 执行最终决策 | 统一生成 `chat_action` 并经**三层权限策略**判定：允许时在风控预检通过后自动执行，否则挂起等待用户点击确认（L4 永不可放开） |
| 提示词 | 锁定的决策提示词，版本化审计 | 独立的助手提示词，可叠加 Skill，不影响自动链路 |
| 时效要求 | 交易关键路径 | 非关键路径，即使故障也不能影响交易与风控 |

### 1.2 目标（对应需求）

1. **调用内置能力**：所有只读交易工具、机会信号、决策记录、盈亏分析、提示词模板（快捷指令）都能在对话里调用；可以用自然语言生成 DIRECT / GRID 策略。
2. **修改系统参数**：风控、机会引擎、Agent 调度、UI 偏好等参数都能在对话里修改，且走与界面相同的校验和审计。
3. **读取外部数据**：网页链接、搜索结果，以及 md / txt / csv / json / pdf / docx / xlsx 等文件。
4. **数据输出**：Excel、CSV、Markdown、HTML、PDF、Word，以及对话内的表格和图表渲染。
5. **扩展能力**：自定义 Skill、外部 MCP 服务，本地导入并支持「精选索引」下载。
6. **补充能力**：会话管理、记忆、What-if 回测、定时任务、成本控制、审计回滚等（见第 11 章）。

### 1.3 设计原则

- **事件循环与风险隔离**：对话模式作为 `backend/modules/agent/chat/` 子域运行在单一后台进程 `backend (:8765)` 内。耗时文件解析与报表渲染统一投递至受限线程池（`max_workers=2` + 超时），绝不阻塞实时行情、强制止损守护 `StopLossMonitor` 与 K 线收盘扫盘；即使关闭自动研判开关（`agent_config.enabled=false`），对话模式依然可用。
- **先过权限门禁，再执行（LLM 不能自批）**：所有写操作统一经过 `chat_action` 管线与权限求值器判定——仅当**当前权限策略明确判定为 `allow`**（如 `semi_auto` 下的 L2、或已解锁 `autonomous` 下的 L3，且未被外部内容污染）时，才可在通过风控预检后自动执行；凡判定为 `ask` 的操作必须等待 UI 上的人工点击确认。LLM 永远无法自行切换权限档位、无法调用确认接口、也无法绕过风控预检。
- **单一事实源**：参数修改和策略创建**在进程内直接复用** `modules/trading/service/` 与 `modules/system/service/` 的校验逻辑（风控预检、配置保存与 `sync_budget`），不另写一套校验逻辑。
- **非对称确认**：降低风险的操作（收紧止损、停止策略、全局停止）确认流程轻；增加风险的操作（开仓、放宽限额、切到 `live`）确认流程重。
- **外部内容不可信**：网页、文件、MCP 返回的内容一律当作数据，不当作指令；上下文中有外部内容时，提案卡片上会显著标注。
- **数据不经过模型搬运**：大批量数据用「数据集句柄」在本地流转，导出文件时不让模型逐行复述数据。
- **本地优先**：不引入云服务；所有文件、会话、导出物都存放在本地数据目录。

---

## 2. 现状盘点与差距

| 已有基础 | 位置（重构后，相对 `src/astra_trade/`） | 对话模式中的复用方式 |
|---|---|---|
| 工具注册框架 | `backend/modules/agent/tools/`（`builtin/` + `adapters/` + `service/` + `common/`） | 全部内置工具集中实现在 `tools/builtin/` 并直调各模块 `service/`，`ToolDefinition` / `ToolRegistry` 契约收在 `tools/common/`，`tool_service` 按消费方（`auto / chat`）过滤；业务模块不建 `tools/` |
| 写白名单 | `backend/modules/agent/common/write_whitelist.py` | 在 `backend/modules/agent/chat/common/whitelist.py` 维护独立的 `CHAT_ACTION_WHITELIST` |
| 多 Provider / 任务模型绑定 | `backend/modules/llm/`（`models/entity/` 中 `ai_task_binding`） | 新增任务 `chat`（对话）与 `chat_aux`（标题、摘要压缩） |
| 提示词片段与组合器 | `backend/modules/agent/prompts/`（`prompt_service.py`）+ `backend/infra/ports/prompt.py`（`PromptProvider`） | 统一按 `key` 编码调用（同模块直调，跨模块如 `intel` 经 `PromptProvider` 注入）；在 `prompts/builtin/` 下新增 `chat/`、`commands/` |
| 策略预检 | `backend/modules/trading/service/`（风控预检与行情续期，工具入口 `backend/modules/agent/tools/builtin/trading.py`）+ `backend/modules/agent/common/limits.py`（名额 clamp） | 进程内直接调用：生成提案时先预检，确认执行前再预检一次 |
| 舆情搜索 | `backend/modules/intel/adapters/search.py`（Tavily / Exa，带额度与缓存） | 由 `intel` 服务暴露；经 `backend/modules/agent/tools/builtin/chat.py` 中的 `search_web` 包装为默认后端 |
| 审计 | `agent_tool_call`（`backend/modules/agent/models/entity/`）、`agent_model_call`（`backend/modules/llm/models/entity/`）、`risk_record`（`backend/modules/trading/models/entity/`） | 增加 `source=chat` 与 `session_id` 字段 |
| UI 预留 | `desktop/views/trading/ai_agent/ai_agent.py` 左侧工作流栏、`desktop/views/config/agent_config/agent_config.py` 的「工具与 MCP」页签 | 左侧栏增加「对话」分区；页签补全外部工具源表单 |

**主要差距**：

1. `OpenAIClient.complete` 只支持非流式调用，并且强制 `response_format=json_object`，**不支持原生 function calling 和流式输出**。
2. 工作流是一次性的「上下文 → 决策」，**没有多轮会话状态和持久化**。
3. 没有通用的写操作确认流程，也没有声明式的参数注册表。
4. 没有文件解析、网页抓取、文件导出能力。
5. 现有 `apps/agent/tools/server.py` 只是未接线的 FastMCP 包装（暴露整个 `ToolRegistry`，无独立令牌/开关/只读收口，将随重构 M3 删除），项目**没有外部 MCP Client，也没有对外只读 MCP Server**。

---

## 3. 总体架构与进程边界

### 3.1 双常驻进程 + 单库架构（模块化单体）

依赖 [双进程与模块化重构计划.md](./双进程与模块化重构计划.md)，对话引擎作为 **`backend/modules/agent/chat/`** 子域（与 `auto/`、`prompts/`、`tools/` 同属 `agent` 模块）运行在唯一后台进程 **`backend`（`127.0.0.1:8765`）** 中：

- **优势**：取消所有 `Supervisor ↔ Agent ↔ Worker ↔ Intel` 跨进程 HTTP/SSE 转发；调行情、查信号、做风控预检、改配置、读舆情全部变为**进程内异步方法直调**；对话与自动模式共用 `prompts/` 与 `tools/`（内置工具集中在 `tools/builtin/`）无需跨模块协议；流式回复直接经 `/ws/chat` 推给桌面端。
- **独立于自动调度开关**：`chat` 子域只依赖 `modules/llm/` 中的可用模型供应商，不依赖 `agent_config.enabled`——关闭自动扫盘/自动研判时对话依然正常使用。
- **进程内防阻塞与稳定性**：
  1. **事件循环保护**：PDF / Word / Excel 解析与 XLSX / PDF / DOCX 报表生成等同步 CPU/IO 密集任务，统一投递至固定大小的专用线程池（`ThreadPoolExecutor(max_workers=2)` + 单任务超时 + 并发信号量），严禁阻塞实时行情、`StopLossMonitor` 止损监控与 `BarCloseScheduler` 收盘扫盘。
  2. **任务故障隔离**：定时报表/清理 `job/` 跑在 `bootstrap.py` 托管的独立 `asyncio.Task` 中，异常不会影响 `trading` / `agent/auto` 模块。
  3. **外部 MCP 子进程受控**：`stdio` MCP 作为外部独立子进程按需懒启动，带空闲回收与连续崩溃熔断。

```mermaid
flowchart LR
    UI["Desktop UI<br/>desktop/"] -- "HTTP + WS /ws/chat" --> BE["Backend :8765<br/>modules/agent/{chat,prompts,tools}"]
    BE -- "进程内直调 service" --> TR["modules/trading"]
    BE -- "进程内直调 service" --> MK["modules/market"]
    BE -- "进程内直调 service" --> LLM["modules/llm"]
    BE -- "进程内直调 service" --> IN["modules/intel"]
    BE -- "进程内直调 service" --> SY["modules/system"]
    BE -- "P2：MCP stdio / Streamable HTTP（T16）" --> MCP["外部工具源<br/>P3 按需：HTTP / OpenAPI（T21）"]
    BE -- "受控 HTTP 抓取" --> WEB["互联网"]
    BE --- DB[("data/astra_trade.db<br/>单一主库 WAL + FTS5")]
    BE --- FS[("data/chat/attachments · data/chat/datasets/<br/>data/exports/ · data/skills/")]
```

### 3.2 存储方案（统一单一主库）

取消独立 `astra_chat.db`（以及原 `astra_intel.db`），**全系统统一使用单一 SQLite 主库 `data/astra_trade.db`**（WAL 模式 + 外键约束 + 统一 Alembic 迁移链）：

- `chat_*`（含 FTS5 虚表 `chat_attachment_chunk`）、`skill_package`、`tool_source`、`tool_grant`、`config_change_log` 全部通过 `backend/infra/db/migrations/` 集中管理，由 `backend/infra/db/model_registry.py` 自动发现。
- 文件系统布局统一：附件原文件 `data/chat/attachments/{session_id}/`、数据集句柄 JSONL `data/chat/datasets/`、导出报表 `data/exports/{yyyyMMdd}/`、Skill 包 `data/skills/{name}/`；库内只存元信息、路径与索引文本，保持主库轻巧。
- LangGraph checkpointer 复用主库文件，但表结构由 `langgraph-checkpoint-sqlite` 自带 schema 在 `backend/bootstrap.py` 启动时初始化（不进入 Alembic 业务迁移链）；`chat_message` 是会话历史的单一事实源，checkpointer 仅保存未完成轮次的图状态并在轮次结束后按会话滚动清理。

### 3.3 目录结构（遵循最终模块化蓝图）

```text
src/astra_trade/
├── common/contracts/chat.py                # 前后端共享对话/提案/权限 DTO
├── desktop/components/chat/                # 对话 UI 组件（Vue 3 风格目录，不堆进 views/trading/ai_agent/）
└── backend/modules/
    ├── llm/adapters/{base.py,openai_client.py} # base.py 增补 ChatLlmClient 协议；openai_client.py 增补流式与 function calling
    ├── system/common/settings_registry/    # 可修改参数声明式注册表（见第 6 章）
    └── agent/
        ├── api/{chat.py,prompts.py,tools.py} # chat.py：/api/chat/*、WS /ws/chat；prompts.py：/api/agent/prompts*、/api/skills*；tools.py：/api/tools*、/api/tool-sources*
        ├── auto/                           # 自动研判链路（保持现有行为，仅经 tools 消费内置工具）
        ├── prompts/                        # 提示词中心（引擎 + prompt_service.py + builtin/{agent,chat,commands,intel}/）
        ├── tools/                         # 工具中心（全部内置工具唯一实现 + 外部适配与权限；未来可整包拆为 modules/tools/）
        │   ├── builtin/{market,trading,intel,system,agent,chat}.py # 内置工具（仅 Agent 消费，直调各模块 service 或 chat/common 基础库）
        │   ├── service/{tool_service,source_service}.py
        │   ├── adapters/{base.py,registry.py,web/（内置，T4）,mcp/（客户端，T16）,http/（预留，T21）,mcp_export_server.py（对外只读 MCP Server，T21 按需、默认关闭）}
        │   └── common/{definition,registry,namespace,ssrf,truncate,errors}.py
        ├── chat/                           # 对话模式子域
        │   ├── service/{chat_service,action_service,permission_service,skill_service}.py
        │   ├── engine/                     # LangGraph 会话图、上下文构建、压缩、快捷指令、@引用、隐私脱敏
        │   ├── job/                        # [P2] 定时复盘/报表任务与附件/数据集/导出物过期清理
        │   └── common/                     # docs/（文件解析）、datasets/（白名单数据集句柄）、exports/（导出渲染与模板）、skills/、whitelist.py
        ├── repository/                     # agent / signal / prompt / chat / tool repository（全走主库）
        └── models/{entity/,dto/}           # ORM：chat_*、skill_package、tool_source、tool_grant
```

---

## 4. 对话引擎：会话、流式、工具调用与上下文

### 4.1 LLM 客户端扩展

新增 `ChatLlmClient` 协议，与现有 `LlmClient` 并存，不改动自动链路：

```python
class ChatLlmClient(Protocol):
    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        tools: Sequence[ToolSpec] | None = None,
        tool_choice: str = "auto",
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> AsyncIterator[ChatDelta]:  # text / reasoning / tool_call / usage / finish
        ...
```

- 默认实现 OpenAI 兼容协议：`stream=true`，加上 `tools` / `tool_calls`。DeepSeek、OpenAI、主流中转网关都支持。
- 在 `ai_model` 上增加能力标记：`supports_tools`、`supports_vision`、`supports_stream`、`context_window`。
- **降级**：不支持原生工具的模型（部分 Ollama 模型）回退到现有的「JSON 工具协议」（`{"tool": ..., "arguments": ...}`），复用 `json_parser`。
- 推理模型的 `reasoning_content` 单独推送，UI 中默认折叠显示为「思考过程」。

### 4.2 会话状态机（LangGraph）

用已有依赖 LangGraph 构建会话图。SQLite checkpointer 复用主库 `data/astra_trade.db` 保存未完成轮次的图状态（表结构由 `langgraph-checkpoint-sqlite` 自带 schema 在 `backend/bootstrap.py` 启动时初始化，不进入 Alembic 业务迁移链；会话历史仍以 `chat_message` 为单一事实源）；写操作先经过权限求值器，判定为 `ask` 时通过 `interrupt()` 挂起等待人工确认，判定为 `allow` 且未受外部内容污染时直接进入风控预检与执行：

```mermaid
stateDiagram-v2
    [*] --> BuildContext
    BuildContext --> CallModel
    CallModel --> Respond: 无工具调用
    CallModel --> RunTools: 只读 / L1 工具
    CallModel --> Propose: 提案类工具（L2/L3）
    RunTools --> CallModel
    Propose --> WaitApproval: interrupt()，推送提案卡片
    WaitApproval --> Execute: 用户点击确认
    WaitApproval --> CallModel: 用户拒绝或修改（结果回填给模型）
    Execute --> CallModel: 执行结果回填
    Respond --> [*]
```

- **轮次上限**：单轮用户消息最多调用工具 `N` 次（默认 16，可配置），超过上限时强制模型收敛并总结。
- **取消**：UI 上的「停止生成」会取消当前的 asyncio 任务；已经执行的只读调用保留审计记录。
- **并发**：每个会话同一时刻只允许运行一轮；不同会话可以并发（全局并发上限默认 3）。

### 4.3 上下文构建（Context Engineering）

| 层 | 内容 | 说明 |
|---|---|---|
| 系统提示（锁定） | 角色、安全边界、输出规范、确认机制说明 | `agent.chat.role/safety/output`，`locked=True` |
| 运行态快照（每轮刷新） | 当前账户（**模拟 / 实盘**）、交易开关、持仓与策略摘要、机会引擎模式、当前时间 | 控制在约 1k token 内，详细数据由模型通过工具获取 |
| Skill 指令 | 当前会话启用的 Skill 正文 | 作为 `CAPABILITY` 层注入，最多同时启用 3 个 |
| 长期记忆 | 用户确认过的偏好（如「我只做波段」） | 第 11 章，可在设置中查看和删除 |
| 历史消息 | 最近 K 轮原文，更早的内容压缩为摘要 | 超过模型上下文 70% 时触发压缩（`chat_aux` 任务） |
| 工具结果 | 截断后的结果 + 句柄 | 大结果只给预览，完整数据存为 `dataset` / `document` 句柄 |

**引用语法**：输入框支持 `@BTC-USDT`、`@策略:xxx`、`@信号:xxx`、`@附件:xxx`，前端解析为结构化引用，后端预取对应摘要放入上下文。

### 4.4 权限档位选择器（按会话持久化）

参考主流智能体（Agent）的权限设计，输入框顶栏提供**四档可选权限模式**，按会话持久化，模拟盘与实盘可分别设置默认档位：

| 档位 | 说明 | L0 只读 | L1 本地/触发 | L2 减风险/配置 | L3 增风险（开仓/放宽风控） |
|---|---|---|---|---|---|
| **`read_only`（只读问答）** | 仅查询、读网页/文件，不产生任何副作用 | 自动 | 禁止 | 禁止 | 禁止 |
| **`supervised`（谨慎确认，默认）** | 日常推荐；实盘默认锁定为此档 | 自动 | 自动（可选确认） | 卡片确认 | 卡片确认（实盘输短语） |
| **`semi_auto`（半自动）** | 允许 AI 主动停策略、撤单、收紧风控与导出 | 自动 | 自动 | **自动执行**（带通知与回滚） | 卡片确认（实盘输短语） |
| **`autonomous`（完全自主）** | 在风控上限与频率硬限制内自主执行 | 自动 | 自动 | 自动 | **自动执行**（受预算/频率封顶） |

- 切换到 `semi_auto` 或 `autonomous` 时，若当前为**实盘账户**，顶栏常驻红色警示徽章。
- **`autonomous`（完全自主）解锁要求**：模拟盘可直接切换；**实盘账户允许手动解锁**，但需在 `Agent 配置 → 对话权限` 中显式开启「允许实盘完全自主模式」全局开关并完成强二次确认（输入账户名），同时强制绑定单小时 L3 执行上限与风控硬校验。

---

## 5. 能力一：内置工具、提示词模板与策略创建

### 5.1 对话工具目录

| 分类 | 工具 | 级别 | 来源 / 实现 |
|---|---|---|---|
| 行情与账户 | `get_market_data`、`get_kline`、`get_account_info`、`get_position`、`get_order`、`get_strategies`、`get_risk_config`、`calculate_atr`、`calculate_grid`、`get_derivatives_sentiment` | L0 只读 | `agent/tools/builtin/` 内置工具（进程内直调 `market / trading` 服务；原 Worker 工具迁移） |
| 舆情 | `get_intel_digest`、`search_news` | L0 | `agent/tools/builtin/intel.py`（进程内直调 `intel` 服务） |
| 机会与决策 | `list_signals`、`get_signal`、`signals_performance`、`list_agent_decisions`、`explain_decision`（读取模型调用日志） | L0 | `agent/tools/builtin/agent.py` 进程内直调 agent 服务（信号 / 决策） |
| 交易数据 | `get_pnl_analysis`、`list_trade_events`、`list_risk_records`、`query_dataset` | L0 | `agent/tools/builtin/trading.py` 直调 `trading` 服务；白名单数据集句柄实现位于 `agent/chat/common/datasets/`（见 9.2） |
| 参数 | `list_settings`、`get_setting`、`describe_setting` | L0 | `agent/tools/builtin/system.py`（直调 system 参数注册表） |
| 触发类 | `scan_signals_now`、`run_agent_analysis` | L1（无资金影响，可设为免确认） | `agent/tools/builtin/agent.py`（进程内直调 `AgentRuntime.scan_signals_once` / `run_once`） |
| 外部数据 | `fetch_url`、`search_web`、`read_document`、`search_document` | L0 | `agent/tools/builtin/chat.py` 注册；抓取/搜索适配在 `agent/tools/adapters/web/`，解析在 `chat/common/docs/`（第 8 章） |
| 输出 | `export_table`、`export_report`、`render_chart` | L1 | `agent/tools/builtin/chat.py` 注册；导出/图表实现在 `chat/common/exports/`（第 9 章） |
| 提案 | `propose_strategy`、`propose_strategy_change`、`propose_close_position`、`propose_cancel_order`、`propose_setting_change`、`propose_kill_switch` | L2 / L3 | `agent/chat/engine/proposal_tools.py`（第 6、7 章） |

> 对话工具集独立维护：以 `agent/tools/builtin/` 内置工具为基础（经 `tool_service` 汇总），**再叠加一层「对话工具策略」过滤**。自动链路的工具集保持不变。

### 5.2 提示词模板与快捷指令（「提示器」）

- 内置一组**快捷指令**（`/` 命令），每条指令对应一个提示词模板加推荐工具，例如：
  - `/分析 BTC-USDT`：多周期结构 + 衍生品 + 舆情综合研判（只读）
  - `/复盘 7d`：近 7 天交易与信号归因复盘，可一键导出 PDF
  - `/解读信号 <id>`：解释闸门通过或拒绝的原因、LLM 否决理由与事后结果
  - `/建网格 ETH-USDT`：区间判定 → `calculate_grid` → 生成网格提案
  - `/风控体检`：检查当前风控参数、币种覆盖与持仓风险集中度
- 模板以 `PromptSection(target="agent.command", ...)` 形式注册，界面在「Agent 配置 → 提示词与 Skill」中统一查看、编辑和恢复默认。
- 用户可以把任意一轮好用的对话「保存为快捷指令」（P1），本质上是创建一个最小的个人 Skill。

### 5.3 对话式策略创建流程

```mermaid
sequenceDiagram
    actor U as 用户
    participant UI as Desktop UI
    participant A as Chat模块
    participant W as Trading服务
    U->>UI: 「ETH 在 3200-3600 震荡，帮我建个中性网格，风险别太大」
    UI->>A: 消息（操作模式）
    A->>W: get_kline / calculate_atr / calculate_grid（只读）
    A->>A: 生成 StrategyDraft（Pydantic 校验）
    A->>W: check_strategy_risk(draft)  首次预检
    W-->>A: approved + adjusted + limits
    A-->>UI: 策略提案卡片（参数、整体止损预览、预检结果、风险等级 L3）
    U->>UI: 可编辑字段后点击「确认创建」（实盘需输入交易对名称确认）
    UI->>A: POST /actions/{id}/confirm（payload_hash）
    A->>W: check_strategy_risk  二次预检（行情与状态可能已变化）
    A->>W: create_strategy（幂等键 = action_id，source=chat）
    W-->>A: strategy_id
    A-->>UI: 执行结果卡片 + 「查看策略 →」
```

要点：

- `StrategyDraft` 与 `StrategyWizard`、`create_strategy` 使用**同一套 Pydantic 契约**，放在 `common/contracts/`。
- 提案卡片支持**就地编辑**参数；编辑后重新预检，并生成新的 `payload_hash`。
- 默认**只创建不启动**，卡片上提供「创建并启动」选项（启动属于 L3）。
- `strategy_info.source` 新增取值 `chat`，策略详情中可以跳回来源会话。
- 对话创建的策略同样受交易引擎强制止损、自动链路持仓巡检、同交易对互斥等全部约束。

---

## 6. 能力二：系统参数修改（参数注册表）

### 6.1 为什么需要参数注册表

不能把「任意修改配置或调接口」的能力交给模型。需要一份**声明式参数注册表**（`backend/modules/system/common/settings_registry/`），明确每个参数的含义、范围、风险方向和写入方法。模型只能修改注册表中登记过的参数。

```python
@dataclass(frozen=True)
class SettingSpec:
    key: str                    # risk.risk_per_trade_pct
    scope: Literal["global", "account", "symbol"]
    type: Literal["bool", "int", "decimal", "enum", "list", "str"]
    title: str                  # 单笔风险预算比例
    description: str            # 给模型和用户看的说明
    constraints: dict           # min/max/enum/step
    risk_direction: Literal["higher_riskier", "lower_riskier", "neutral", "enable_riskier"]
    level_tighten: RiskLevel    # 收紧风险时的级别
    level_loosen: RiskLevel     # 放宽风险时的级别
    locked: bool = False        # True 表示禁止对话修改（L4）
    reader: str                 # 读取通道，如 GET /api/risk/config
    writer: str                 # 写入通道，如 PUT /api/risk/config
    requires_reload: tuple[str, ...] = ()   # 写后需要进程内 reload 的模块/配置域（如 trading / agent）
```

> `reader` / `writer` 仅作路由标识（便于 UI 复用与文档溯源）；对话模式在进程内不发起 HTTP 自调用，实际读写由注册表映射到对应模块的 `service` 方法执行。

### 6.2 首批登记参数示例

| key | 作用域 | 风险方向 | 收紧 / 放宽级别 | 写通道 |
|---|---|---|---|---|
| `risk.risk_per_trade_pct` | 账户 | 越高越危险 | L2 / L3 | `PUT /api/risk/config` |
| `risk.max_position_amount` / `max_total_position_amount` | 账户 | 越高越危险 | L2 / L3 | 同上（保存后自动 `sync_budget`） |
| `risk.atr_multiplier` / `trailing_stop_atr` | 账户 | 视方向而定 | L2 / L3 | 同上 |
| `risk.enable_trading` | 账户 | 开启更危险 | 关闭 L2 / 开启 L3 | 同上 |
| `risk.stop_loss_enabled` | 账户 | — | **L4 禁止** | — |
| `risk.override.<symbol>.*` | 交易对 | 同上 | L2 / L3 | `PUT /api/risk/overrides/{symbol}` |
| `setup.mode` | 账户 | `live` 最危险 | 切到 `shadow/off` 为 L2 / 切到 `live` 为 L3 | `PUT /api/agent/setup-config` |
| `setup.min_score` / `min_net_rr` / `max_same_direction` / `enabled_gates` | 账户 | 视方向而定 | L2 / L3 | 同上 |
| `agent.interval_seconds` / `symbols` / `trade_mode` / `max_tool_calls` | 全局 | 中性 | L2 | `PUT /api/ai/config` |
| `ai.task_binding.<task>` | 全局 | 中性 | L2 | `PUT /api/ai/tasks/{task}` |
| `ui.theme` / `ui.close_action` 等 | 全局 | 中性 | L1（免确认） | `PUT /api/ui/settings` |
| `chat.*`（`chat.daily_token_budget` / `chat.max_tool_calls_per_turn` / `chat.max_l3_per_hour` / `chat.retention_days.*`） | 全局 | 中性 | L2 | `PUT /api/chat/settings` |
| 交易所 API Key/Secret、提现相关、删除账户 / 交易所、数据库清理 | — | — | **L4 禁止** | — |

### 6.3 变更流程

1. 模型调用 `propose_setting_change(changes=[{key, value, reason}])`，**支持一次提交多项批量变更**。
2. `ChatService` 根据注册表完成校验：类型、范围、锁定；再根据当前值与新值判断风险方向，得出最终级别（收紧风险为 L2，**放宽风险允许修改但强制升级为 L3**；批量变更取最高级别）。
3. 生成 **Diff 卡片**：参数名 / 当前值 / 新值 / 方向箭头（`↑ 放宽风险` 标红警示 / `↓ 收紧风险`）/ 说明。
4. 用户确认（或策略判定 `allow`）后，通过注册表绑定的 `system` / `trading` / `agent` 模块 `service` 方法执行。**校验逻辑仍以原模块服务为准**；若拒绝，把原因回填给模型。
5. 写入 `config_change_log`（变更前快照、变更后快照、来源 `chat`、`session_id`、`action_id`），支持**一键回滚**（回滚本身也是一次 L2 提案）。
6. 对 `requires_reload` 中的模块在 `backend` 进程内触发 reload（`/api/reload`，不重启进程）。

### 6.4 What-if（P2）

修改机会引擎参数前，可以调用 `simulate_setup_change`：基于 `market_signal` 与 `signal_outcome` 的历史数据，回放「如果 `min_score` 改为 70，过去 30 天会放行或拦截哪些信号，事后净 R 如何」。结果附在提案卡片上，让参数调整有数据依据。

---

## 7. 写操作安全模型：三层权限与人工确认

### 7.1 风险级别与三层权限模型

权限控制由**「快捷档位 + 细粒度规则 + 不可放开底线」**三层组成：

| 级别 | 定义 | 示例 | 在 `supervised` 下的默认行为 |
|---|---|---|---|
| **L0** | 只读 | 查询行情、读取文件、抓取网页 | 自动执行 |
| **L1** | 本地低风险副作用，不影响资金 | 导出文件、触发扫描或分析、改主题 | 默认自动（可改为确认） |
| **L2** | 配置变更或降低风险的交易动作 | 收紧风控、停止策略、撤单、平仓、全局停止 | 卡片单击确认 |
| **L3** | 增加风险敞口 | 创建或启动策略、放宽限额、切到 `live`、开启交易开关 | 卡片确认 + 预检结果；**实盘账户需输入确认短语** |
| **L4** | 禁止（硬底线） | 关闭强制止损、修改/导出 API 凭证、提现、删除账户、绕过风控 | **任何档位下均不可解锁**，工具层不存在 |

**第二层：细粒度规则（`Allow / Ask / Deny`）**

- 支持在 `Agent 配置 → 对话权限` 中按**动作类别或单个工具**配置三态：`自动允许 (allow)` / `每次确认 (ask)` / `禁止 (deny)`；**优先级**：`L4 硬禁止 > 外部内容注入降级 > 工具级 deny/ask/allow > 会话级临时授权 > 快捷档位默认值`。
- **模拟盘与实盘配置统一，切换时分级提示**：不拆分两套默认权限配置，也不设独立全局解锁开关；聊天窗口直接提供 **3 档权限（`read_only` 只读 / `ask` 询问[默认] / `auto` 自动）**。在实盘账户下切到 `auto` 时弹出强二次确认（输入账户名/确认短语）并常驻红标；切换账户时自动清空临时授权并把 `auto` 回落为 `ask`。
- **会话级临时授权**：确认卡片除「确认 / 拒绝」外，提供「本会话允许此类操作」（仅限 L1/L2，会话结束或切换账户后失效）。
- **外部 MCP 工具**：复用同一套 `allow / ask / deny` 授权表，新发现工具默认 `ask`，且永远禁止进入交易写白名单。

> 「降低风险的动作」走轻确认：紧急情况下，用户说「全部停掉」就能很快执行全局停止。这与设计文档 7.9「紧急停止后仍允许减仓与平仓」的原则一致。

### 7.2 提案（Action）生命周期

```mermaid
stateDiagram-v2
    [*] --> pending: 模型调用 propose_*
    pending --> confirmed: 用户确认（payload_hash 匹配）
    pending --> rejected: 用户拒绝
    pending --> expired: 超时（默认 10 分钟）或账户切换
    pending --> superseded: 用户编辑后生成新提案
    confirmed --> executing: 二次校验 / 预检通过
    confirmed --> failed: 二次校验不通过
    executing --> succeeded
    executing --> failed
    executing --> unknown: 状态不明确（禁止自动重试）
    succeeded --> reverted: 回滚（仅配置类）
```

### 7.3 硬约束

1. **确认接口不是工具**：`POST /api/chat/actions/{id}/confirm` 只开放给 UI；模型在文本中输出「确认」不会产生任何效果。
2. **确认绑定内容**：确认请求必须带上 `payload_hash`，防止卡片展示内容与实际执行内容不一致。
3. **执行前二次校验**：重新读取当前值和账户上下文；账户已切换、参数已被他人修改、预检不再通过时，直接判定失败。
4. **幂等**：`action_id` 作为幂等键透传给 `trading` / `system` 服务；状态为 `unknown` 时绝不自动重试，与设计文档 10.6 一致。
5. **白名单**：`modules/agent/chat/common/whitelist.py` 中维护独立的 `CHAT_ACTION_WHITELIST`（与自动链路的 `AGENT_WRITE_TOOL_WHITELIST` 分离）；外部工具（含 MCP / HTTP / OpenAPI）**永远不能**进入任何写白名单。
6. **外部内容自动降级与标注**：本轮上下文中含有网页、文件或 MCP 返回内容时，无论当前处于何种权限档位（含 `auto`），所有 L1–L3 写操作**强制降级为 `ask`（人工确认）**，并在提案卡片显示「⚠ 本提案生成时参考了外部内容」，防止提示词注入偷跑交易。
7. **频率与自主上限限制**：每个会话每小时最多 L3 提案/自动执行 N 次（默认 10，可配置）；`auto` 自动执行同样必须经过 `trading` 服务 `check_strategy_risk` 二次预检并写入 `chat_action` 完整审计日志与通知。
8. **实盘 `auto` 切换门槛**：在实盘账户下将聊天窗口切换到 `auto` 档位时，必须：① 弹出强二次确认并输入账户名；② 当前会话未被外部内容污染；③ 切换账户时自动回落为 `ask`。

---

## 8. 能力三：外部数据读取（网页 / 文件）

### 8.1 网页

| 工具 | 行为 |
|---|---|
| `fetch_url(url, mode="article"\|"raw"\|"table")` | httpx 抓取 → 正文提取（trafilatura）→ 转为 Markdown；`table` 模式提取 HTML 表格并存为数据集句柄 |
| `search_web(query, recency)` | 默认复用 Intel 的 Tavily / Exa 搜索（共享额度和缓存）；未配置 Key 时提示用户配置 |

> 归属：`fetch_url` / `search_web` 作为**内置工具**在 `backend/modules/agent/tools/builtin/chat.py` 注册（信任标签 `builtin`，不依赖 MCP）：`fetch_url` 的受控抓取实现（SSRF、正文提取）在 `agent/tools/adapters/web/`；`search_web` 默认复用 `intel` 服务的搜索能力（未配置 Key 时提示）。返回内容仍按外部内容处理，见 §7.3 第 6 条。

**安全要求（SSRF 防护是重点）**：

- 只允许 `http/https`；**禁止访问回环地址、内网、链路本地地址和元数据地址**（`127.0.0.0/8`、`10/8`、`172.16/12`、`192.168/16`、`169.254/16`、`::1`、`fc00::/7`）。需要特别注意，本系统的 `:8765` 后台服务就监听在 `127.0.0.1`。
- DNS 解析后再校验 IP（防 DNS rebinding），重定向的每一跳都重新校验，最多 5 跳。
- 响应体上限 5 MB，超时 15 秒，只接受 `text/*`、`application/json`、`application/pdf` 等白名单类型；PDF 会转交文件解析器处理。
- 设置自定义 User-Agent，**不携带任何 Cookie 或系统凭证**。
- JS 渲染页面在 P3 再考虑（Playwright 体积较大，按需作为可选 extra）。

### 8.2 文件

**接入方式**：用户在对话框拖拽或点击上传 → UI 通过 `multipart` 上传到 `backend (:8765)` → 保存到 `data/chat/attachments/{session_id}/` → 在专用解析线程池中解析为 `document` 句柄。坚持「UI 只与 backend HTTP/WS 通信」的边界，不直接传本地路径。

| 格式 | 解析库 | 产出 |
|---|---|---|
| md / txt / log | 内置 | 原文（按标题分段） |
| csv / tsv / json | 内置 `csv` / `json` | 数据集句柄（表格）或结构化文本 |
| xlsx / xls | `openpyxl`（xls 可选 `xlrd`） | 每个 Sheet 一个数据集句柄 + 预览 |
| docx | `python-docx` | Markdown（保留标题层级和表格） |
| pdf | `pypdf`（文本层）；扫描件可选 OCR（P3） | 按页文本 + 页码 |
| pptx（可选） | `python-pptx` | 按页文本 |
| 图片 png/jpg | 不解析 | 模型支持视觉时作为多模态输入，否则提示不支持 |

**大文档策略**：

- 解析结果存入 `chat_attachment`（正文 + 分块）。分块进入 SQLite **FTS5** 全文索引（SQLite 内置，零依赖）。
- 文档较短（< 8k token）时直接放入上下文；较长时只给模型提供**大纲与统计信息**，模型再按需调用：
  - `read_document(doc_id, pages|section|range)`
  - `search_document(doc_id, query, top_k)`（基于 FTS5 BM25）
- 限制：单文件 50 MB，单会话附件总量 200 MB；解析在子进程或线程池中执行并设置超时，防止恶意文件（zip bomb、超大 xlsx）拖垮进程。
- 后续可升级为向量检索（`sqlite-vec` + 本地或远程 embedding），作为 P3 的知识库能力。

---

## 9. 能力四：数据输出（Excel / MD / PDF / HTML / Word）

### 9.1 输出分两类

1. **对话内渲染**：Markdown 文本、表格（复用 `DataTable` 组件，支持排序和复制）、图表卡片（复用 pyqtgraph：K 线、权益曲线、柱状图）。
2. **文件导出**：生成文件后返回「文件卡片」，提供 `打开`、`打开所在目录`、`另存为` 操作。

### 9.2 数据集句柄（关键设计）

```text
query_dataset("trade_fills", {account, since, symbol})  →  {dataset_id: "ds_8f2a", rows: 3120,
                                                            columns: [...], preview: 前 20 行}
export_table(dataset_id="ds_8f2a", format="xlsx")         →  文件卡片（数据由本地直接写入文件）
```

- **数据不经过模型**：模型只看到预览和统计信息，不会把几千行数据逐行复述，节省 Token，也避免数值被模型改写。
- 数据集句柄文件以 JSONL 存于 `data/chat/datasets/`（不引入 parquet 依赖），`chat_dataset.storage_path` 记录相对路径。
- `query_dataset` 只允许查询**白名单数据集**（成交、订单、持仓快照、权益快照、信号与结果、决策、风控记录、模型用量、K 线），并支持字段过滤和聚合；**不暴露任意 SQL**。
- 敏感字段（`exchange_info` 凭证、`api_key_hint`、内部 token）在数据集层面直接排除，并经过 `backend/infra/security/redact.py` 处理。
- 可选的高级能力（P2，默认关闭）：在只读连接（`mode=ro`）上执行 SELECT，限定可查询的表，并设置超时和行数上限。

### 9.3 报告导出流水线

```mermaid
flowchart LR
    M["模型产出 Markdown 正文<br/>+ 数据集 / 图表引用"] --> R["渲染器<br/>markdown-it-py + Jinja2 模板"]
    R --> H["HTML（自包含，内联 CSS / 图表 SVG）"]
    H --> P["PDF（xhtml2pdf + 中文字体）"]
    M --> D["DOCX（python-docx）"]
    DS["数据集句柄"] --> X["XLSX（openpyxl：多 Sheet / 样式 / 原生图表）"]
    DS --> C["CSV（UTF-8 BOM）"]
```

| 格式 | 方案 | 注意事项 |
|---|---|---|
| Markdown | 直接写出 | 图表另存为 PNG 并用相对路径引用 |
| HTML | Jinja2 模板（浅色和深色两套，与应用主题 token 一致） | 单文件自包含，离线可打开 |
| PDF | `xhtml2pdf`（纯 Python，Apache-2.0） | **必须注册中文字体**：优先使用系统字体 `msyh.ttc` / `simhei.ttf`，找不到时用内置 Noto Sans SC 子集，否则中文会显示为方块 |
| XLSX | `openpyxl` | 数字列保持数值类型（Decimal 转数值）、冻结表头、自动列宽，可附加原生折线图或柱状图 |
| DOCX | `python-docx` | 标题、表格、图片 |
| CSV | 内置 | `utf-8-sig`，保证 Excel 打开不乱码 |

- 报告模板内置「交易复盘」「信号归因」「风控体检」「策略说明书」四种，用户也可以在 Skill 中自带模板。
- 静态图表优先在 `chat` 模块导出线程池中生成 SVG（轻量自绘，或使用可选依赖 `matplotlib`），HTML / PDF / DOCX 共用同一份图表。
- 导出文件存放在 `data/exports/{yyyyMMdd}/`，记录在 `chat_export` 表中，可在设置中配置自动清理天数。

---

## 10. 能力五：自定义 Skill、MCP 与市场

### 10.1 结论先行

| 能力 | 是否有必要 | 建议 | 理由 |
|---|---|---|---|
| **自定义 Skill**（本地创建 / 导入） | ✅ 必要，**P2 必做** | 采用开放的 `SKILL.md` 格式，v1 只支持**声明式**内容（提示词 + 工具白名单 + 模板），**不支持脚本** | 成本低（复用 PromptSection 体系），价值高：能把用户自己的复盘流程、选币逻辑、报告格式固化下来 |
| **外部 MCP Client** | ✅ 必要，**P2 必做**（T16，外部工具一等路径） | 支持 stdio 与 Streamable HTTP；外部工具**一律只读**，按工具单独授权 | UI 与设计文档中已经预留，`mcp` SDK 也已在 `ai` extra 声明；可以接入链上数据、宏观数据、笔记软件等生态 |
| **对外暴露 AstraTrade MCP Server** | ⭕ 可选，P3（T21，按需独立立项） | 只暴露只读工具，**默认关闭**，需显式开启并生成独立只读令牌 | 方便用户在 Claude Desktop / Cursor 等外部客户端中查询自己的交易数据 |
| **自建插件市场（后端 + 审核 + 分发）** | ❌ 暂不建议 | 改为「本地导入 + 精选索引」 | 自建市场需要服务器、审核与签名体系，还要承担交易场景下的安全与责任风险，投入产出比低 |
| **市场下载（精选索引）** | ✅ P3 | 维护一个 Git 仓库中的 `index.json`（名称、版本、来源 URL、sha256、权限声明）；MCP 部分可浏览官方 MCP Registry | 零服务器成本，可审核、可回滚，并兼容社区生态 |

### 10.2 Skill 规格

```text
skills/
└── weekly-review/
    ├── SKILL.md          # 必需：frontmatter + 指令正文
    ├── templates/
    │   └── report.html.j2
    └── references/
        └── checklist.md  # 按需读取的参考资料
```

```markdown
---
name: weekly-review
title: 周度交易复盘
description: 汇总近 7 天成交、信号归因与风控事件，输出复盘报告。当用户提到"周复盘"、"本周总结"时使用。
version: 1.0.0
author: me
allowed_tools: [get_pnl_analysis, list_signals, signals_performance, list_risk_records, query_dataset, export_report]
max_level: L1          # 本 Skill 允许触发的最高级别，L2/L3 提案会被拒绝
triggers: ["/周复盘"]
---
## 步骤
1. 调用 get_pnl_analysis(period=7d) ...
```

- **加载方式**：模型能看到全部已启用 Skill 的 `name + description`（约 50 token/个），判断相关后再加载正文，即「渐进式披露」，避免挤占上下文。
- **权限收敛**：Skill 只能**缩小**可用工具范围，不能扩大；`max_level` 超过会话模式允许的级别时，以会话模式为准。
- **作用域**：Skill 只作用于对话模式，**不注入自动研判链路**（保护锁定的决策提示词与审计一致性）。如果以后要让 Skill 进入自动链路，必须先在 `shadow` 模式下验证，再单独设计。
- **脚本**：v1 不支持。如果 P3 要支持，必须放在受限子进程中执行（无网络、限制目录、超时），并在安装时显著提示风险。
- **存储**：文件放在 `data/skills/{name}/`，元数据存入 `skill_package` 表（来源、版本、hash、启用状态、安装时间）。

### 10.3 外部 MCP Client 设计

| 项 | 设计 |
|---|---|
| 传输 | `stdio`（本地命令，如 `npx` / `uvx`）与 Streamable HTTP（含 SSE 兼容） |
| 配置 | 名称、传输类型、命令 / URL、参数、环境变量（**Fernet 加密存储**，与 API Key 一致）、超时、启用状态 |
| 生命周期 | 由 `modules/agent/tools/adapters/mcp/manager.py` 懒启动；空闲 10 分钟后关闭 stdio 子进程；崩溃时指数退避，失败 3 次后标记为 `degraded` |
| 命名空间 | 工具名统一加前缀 `mcp__{server}__{tool}`，防止与内置工具冲突或伪装成内置工具 |
| 授权 | 按工具单独授权（统一落 `tool_grant`：内置工具 `source_key='builtin'`、`source_id` 为空；外部工具 `source_key=源 name`、`source_id` 关联 `tool_source.id`）：`禁用 / 每次询问 / 始终允许`；新发现的工具默认「每次询问」；MCP 声称的 `write/destructive` 注解只作参考，**本地一律不进入写白名单** |
| 结果处理 | 视为不可信外部内容：截断（默认 20k 字符）、标注来源、触发 7.3 第 6 条的外部内容标注 |
| 隔离 | 外部 MCP 只对**对话模式**开放，自动研判链路默认不可见 |
| 审计 | `agent_tool_call.source = mcp:{server}`，UI「模型日志与审计 → 工具调用」中可按来源筛选（UI 文档中已预留） |
| 连通测试 | 「测试连接」按钮：完成 initialize 与 list_tools，展示工具清单与描述供用户审查 |

**安装 stdio MCP 的风险提示**：stdio MCP 本质上是在本机执行第三方程序。安装确认框需要明确展示命令行、来源和 sha256，并提示「该程序拥有与本应用相同的系统权限」。

### 10.4 导入与安装流程

```mermaid
flowchart LR
    S1["来源：本地文件夹 / zip / Git URL / 精选索引"] --> S2["下载并校验 sha256"]
    S2 --> S3["解析 manifest（SKILL.md / mcp.json）+ 静态校验"]
    S3 --> S4["展示权限清单：工具、最高级别、网络 / 命令"]
    S4 --> S5{"用户确认安装"}
    S5 -- "是" --> S6["安装为「已停用」状态"] --> S7["用户手动启用"]
    S5 -- "否" --> S8["丢弃"]
```

---

## 11. 补充能力建议

按建议优先级排列：

| # | 能力 | 说明 | 阶段 |
|---|---|---|---|
| 1 | **上下文入口「问 AI」** | 在信号行、策略卡、持仓卡、风控记录、模型调用日志上增加「问 AI」按钮，自动带入 `@引用` 打开对话，例如「为什么这笔被 G6 拦了？」「这笔亏损的原因是什么？」 | P1 |
| 2 | **全局快捷对话抽屉** | 任意页面按 `Ctrl+K` 唤起右侧抽屉，不用切换页面 | P1 |
| 3 | **会话管理** | 多会话、重命名、置顶、搜索、按账户归属、导出会话为 MD / PDF、删除与自动清理 | P0/P1 |
| 4 | **审计与回滚** | 所有提案与执行记录都可追溯；配置变更可一键回滚；策略详情可跳回来源会话 | P1 |
| 5 | **What-if / 回测** | 修改参数前基于历史信号回放评估影响；接入 `scripts/backtest_setups.py` | P2 |
| 6 | **长期记忆** | 记录用户偏好与约束（如「单笔风险不超过 0.5%」）。写入前需要用户确认，可在设置中查看和删除；只用于对话，不进入自动链路 | P2 |
| 7 | **定时任务 / 自动化** | 例如「每天 8:00 生成昨日复盘 PDF」「每周一导出成交 Excel」；任务只允许 L0/L1 工具，结果通过托盘通知 | P2 |
| 8 | **成本控制** | 会话级与每日 Token 预算、超额提醒；上下文压缩；对话卡片底部显示 Token 和耗时；对话与自动链路的 Token 分开统计 | P0/P1 |
| 9 | **隐私模式** | 一键「本地模型模式」（只用 Ollama）；可选「金额脱敏」，发给云端模型的余额和权益按比例缩放或打码 | P1 |
| 10 | **多模态** | 粘贴图表截图或文档图片让模型解读（模型需支持视觉） | P3 |
| 11 | **知识库（RAG）** | 用户的交易笔记、研报和策略文档长期索引，跨会话检索（FTS5 → 向量） | P3 |
| 12 | **消息通道** | 企业微信 / 飞书 / Telegram / 邮件推送报告与告警；远程对话入口必须**限定只读**，并需要绑定校验 | P3 |
| 13 | **计划模式** | 复杂任务（如「对比三种网格参数并给出报告」）先展示执行计划，用户确认后再执行，并显示进度 | P2 |
| 14 | **评测集** | 固定对话样例 + Mock LLM，回归测试提示词、工具路由与安全边界（如「诱导关闭止损」必须被拒绝） | P0 起建最小只读集并持续运行；P1 扩至 20+ 安全用例 |
| 15 | **快捷键与可访问性** | `Enter` 发送、`Shift+Enter` 换行、`↑` 编辑上一条、`Esc` 停止生成 | P1 |

---

## 12. 数据模型（DDL 草案）

> 时间统一使用 UTC 毫秒；**全部表统一存放于单一主库 `data/astra_trade.db`**（WAL + 外键 + 统一 Alembic 迁移链），实体定义分置在 `modules/agent/models/entity/` 与 `modules/system/models/entity/`，由 `backend/infra/db/model_registry.py` 汇总发现。

```sql
-- data/astra_trade.db（chat 模块表）
CREATE TABLE chat_session (
  session_id     TEXT PRIMARY KEY,
  title          TEXT NOT NULL DEFAULT '新对话',
  exchange_id    INTEGER, account_id INTEGER,      -- 账户归属（创建时快照）
  mode           TEXT NOT NULL DEFAULT 'supervised', -- read_only / supervised / semi_auto / autonomous
  model_id       TEXT,                             -- 为空表示使用 chat 任务绑定的模型
  skills         TEXT NOT NULL DEFAULT '[]',       -- 启用的 skill 名列表
  pinned         INTEGER NOT NULL DEFAULT 0,
  archived       INTEGER NOT NULL DEFAULT 0,
  prompt_tokens  INTEGER NOT NULL DEFAULT 0,
  completion_tokens INTEGER NOT NULL DEFAULT 0,
  created_ms     INTEGER NOT NULL, updated_ms INTEGER NOT NULL
);

CREATE TABLE chat_message (
  message_id     TEXT PRIMARY KEY,
  session_id     TEXT NOT NULL REFERENCES chat_session(session_id),
  role           TEXT NOT NULL,                    -- user / assistant / tool / system_note
  content        TEXT NOT NULL DEFAULT '',
  reasoning      TEXT,                             -- 推理模型的思考过程（可选保存）
  blocks         TEXT NOT NULL DEFAULT '[]',       -- 结构化卡片：table/chart/file/action/tool_call
  tool_calls     TEXT,                             -- assistant 发起的调用
  tool_call_id   TEXT,                             -- tool 消息对应的调用 ID
  model          TEXT, prompt_tokens INTEGER, completion_tokens INTEGER, latency_ms INTEGER,
  status         TEXT NOT NULL DEFAULT 'ok',       -- ok / error / cancelled
  created_ms     INTEGER NOT NULL
);
CREATE INDEX ix_chat_message_session ON chat_message(session_id, created_ms);

CREATE TABLE chat_action (                         -- 写操作提案
  action_id      TEXT PRIMARY KEY,                 -- 同时作为执行幂等键
  session_id     TEXT NOT NULL, message_id TEXT NOT NULL,
  kind           TEXT NOT NULL,                    -- strategy_create / setting_change / close_position ...
  level          TEXT NOT NULL,                    -- L1 / L2 / L3
  payload        TEXT NOT NULL,                    -- 规范化后的执行参数
  payload_hash   TEXT NOT NULL,
  preview        TEXT NOT NULL,                    -- diff / 预检结果 / 止损预览
  external_ctx   INTEGER NOT NULL DEFAULT 0,       -- 生成时是否参考了外部内容
  status         TEXT NOT NULL,                    -- pending/confirmed/executing/succeeded/failed/unknown/rejected/expired/superseded/reverted
  result         TEXT, error TEXT,
  exchange_id    INTEGER, account_id INTEGER,
  expires_ms     INTEGER NOT NULL,
  created_ms     INTEGER NOT NULL, decided_ms INTEGER, finished_ms INTEGER
);

CREATE TABLE chat_attachment (
  doc_id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
  source TEXT NOT NULL,                            -- upload / url
  name TEXT NOT NULL, mime TEXT, size_bytes INTEGER, sha256 TEXT,
  path TEXT, outline TEXT, token_estimate INTEGER, status TEXT, error TEXT,
  created_ms INTEGER NOT NULL
);
CREATE VIRTUAL TABLE chat_attachment_chunk USING fts5(doc_id UNINDEXED, locator UNINDEXED, text);

CREATE TABLE chat_dataset (                        -- 数据集句柄
  dataset_id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
  origin TEXT NOT NULL,                            -- query:trade_fills / file:xxx / url:xxx
  columns TEXT NOT NULL, row_count INTEGER NOT NULL,
  storage_path TEXT NOT NULL,                      -- 本地 JSONL 文件（data/chat/datasets/）
  created_ms INTEGER NOT NULL, expires_ms INTEGER
);

CREATE TABLE chat_export (
  export_id TEXT PRIMARY KEY, session_id TEXT, format TEXT NOT NULL,
  path TEXT NOT NULL, size_bytes INTEGER, template TEXT, created_ms INTEGER NOT NULL
);

CREATE TABLE chat_memory (
  memory_id TEXT PRIMARY KEY, content TEXT NOT NULL,
  scope TEXT NOT NULL DEFAULT 'global',            -- global / account
  source_session TEXT, enabled INTEGER NOT NULL DEFAULT 1, created_ms INTEGER NOT NULL
);
```

```sql
-- data/astra_trade.db（Skill / MCP / 变更日志表）
CREATE TABLE skill_package (
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, title TEXT, version TEXT,
  source TEXT NOT NULL,          -- local / zip / git / index
  source_url TEXT, sha256 TEXT, manifest TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 0, installed_ms INTEGER NOT NULL, updated_ms INTEGER NOT NULL
);
CREATE TABLE tool_source (       -- 统一外部工具源（替代原仅面向 MCP 的 mcp_server）
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
  source_type TEXT NOT NULL,     -- mcp_stdio / mcp_http / http / openapi
  command TEXT, args TEXT, url TEXT,
  env_encrypted TEXT,            -- Fernet 密文
  headers_encrypted TEXT,
  timeout_seconds INTEGER NOT NULL DEFAULT 30,
  enabled INTEGER NOT NULL DEFAULT 0, source TEXT, sha256 TEXT,
  created_ms INTEGER NOT NULL, updated_ms INTEGER NOT NULL
);
CREATE TABLE tool_grant (        -- 统一工具授权与消费方可见性（内置工具与外部工具统一授权）
  source_key TEXT NOT NULL,              -- 'builtin' 或外部工具源 name
  source_id INTEGER REFERENCES tool_source(id), -- 外部源 id；内置工具为 NULL
  tool_name TEXT NOT NULL,
  policy TEXT NOT NULL DEFAULT 'ask',  -- deny / ask / allow
  enabled_for TEXT NOT NULL DEFAULT '["chat"]', -- auto / chat 消费方隔离
  description_hash TEXT,               -- 工具描述变化时重置为 ask（防止"地毯式替换"攻击）
  PRIMARY KEY (source_key, tool_name)
);
CREATE TABLE config_change_log (
  id INTEGER PRIMARY KEY, setting_key TEXT NOT NULL, scope_ref TEXT,
  before_value TEXT, after_value TEXT,
  source TEXT NOT NULL,                -- ui / chat / agent
  session_id TEXT, action_id TEXT, reverted_by INTEGER,
  created_ms INTEGER NOT NULL
);
```

现有表的增补字段：`strategy_info.source` 增加取值 `chat`；`agent_tool_call` 增加 `source`、`session_id`；`ai_model` 增加 `supports_tools`、`supports_vision`、`supports_stream`、`context_window`；`ai_task_binding` 增加任务 `chat`、`chat_aux`。

LangGraph checkpointer 复用主库文件，但 checkpoint 表由 `langgraph-checkpoint-sqlite` 自带 schema 在启动时初始化，**不列入上述 Alembic 业务迁移**；`chat_message` 是会话历史的单一事实源。

---

## 13. API 与 IPC 契约

### 13.1 Backend 对 UI 暴露（单一网关 `:8765`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET/POST | `/api/chat/sessions` | 会话列表 / 新建 |
| PATCH/DELETE | `/api/chat/sessions/{id}` | 重命名、置顶、切换模式与模型、归档 |
| GET | `/api/chat/sessions/{id}/messages?before=` | 分页拉取历史消息 |
| POST | `/api/chat/sessions/{id}/messages` | 发送消息，返回 `run_id`；流式内容走 WS |
| POST | `/api/chat/runs/{run_id}/cancel` | 停止生成 |
| WS | `/ws/chat?session_id=` | 推送事件：`delta` / `reasoning` / `tool_start` / `tool_end` / `action_proposed` / `action_updated` / `message_done` / `error` |
| POST | `/api/chat/actions/{id}/confirm` | 确认提案（body 带 `payload_hash` 与 L3 实盘确认短语） |
| POST | `/api/chat/actions/{id}/reject` | 拒绝提案，可附带理由（回填给模型） |
| POST | `/api/chat/attachments` | multipart 上传 |
| GET | `/api/chat/exports/{id}` | 导出物元数据（UI 本地打开路径） |
| GET/POST/PUT/DELETE | `/api/skills`、`/api/skills/import` | Skill 管理 |
| GET | `/api/tools` | 内置工具清单与 `auto / chat` 可见性（供「工具与 MCP」页签动态读取） |
| GET/POST/PUT/DELETE | `/api/tool-sources`、`/api/tool-sources/{id}/test`、`/api/tool-sources/{id}/tools` | 外部工具源管理（P2 起一等支持 MCP；P3 按需补 HTTP/OpenAPI）与工具授权 |
| GET/PUT | `/api/chat/settings` | 对话设置（默认权限档位、每会话工具调用与 L3 频率上限、每日 Token 预算、附件/导出保留天数、隐私/金额脱敏开关） |
| GET/POST/PUT/DELETE | `/api/agent/prompts*` | 提示词与快捷指令管理（查看 / 编辑 / 恢复默认） |
| GET | `/api/settings/registry` | 参数注册表（UI 也可以复用，实现「参数说明」悬浮提示） |
| GET/POST | `/api/config-changes`、`/api/config-changes/{change_id}/rollback` | 变更日志与回滚 |

### 13.2 进程内协作（取代跨进程透传）

- 所有 `/api/chat/*`、`/api/skills*`、`/api/tools*`、`/api/tool-sources*` 与 `WS /ws/chat` 均直接注册在唯一 `backend/app.py` 上，流式事件由 `chat_service` 直接推送给 WebSocket 连接，**无 SSE → WS 跨进程中转**。
- `chat` 模块执行配置类与交易类动作时，在进程内直接调用 `system` / `trading` / `agent` 模块的 `service` 接口，统一传入 `source="chat"` 与幂等键 `action_id`，由对应服务写入 `config_change_log` 或执行风控预检。

---

## 14. 桌面端 UI 设计

### 14.1 入口：扩展 `AI Agent 研判工作台`

沿用 [UI布局设计.md](../docs/UI布局设计.md) 4.2 节中的左侧 252px 工作流栏：

```text
┌──────────────┬──────────────────────────────────────────────────────┐
│ 🔍 搜索       │  顶栏：会话标题 · [权限: 谨慎确认▾] · [模型▾] · [Skill▾] · 账户徽章(模拟/实盘)│
│ ▾ 自动化      ├──────────────────────────────────────────────────────┤
│   自动研判分析流│  消息流                                                │
│ ▾ 对话   [+]  │   用户气泡（右）                                        │
│   📌 周复盘    │   AI 回复（左）：Markdown / 思考过程(折叠)               │
│   BTC 研判     │     ✓ 已调用 3 个工具 展开 ▾                            │
│   网格参数讨论 │     [表格卡片 · 导出▾]  [图表卡片]                        │
│   ...         │     ┌ 策略提案卡片 L3 ───────────────────┐               │
│              │     │ ETH-USDT 中性网格 · 3200-3600 · 20格 │               │
│              │     │ 整体止损 3080 · 预检 ✓ · 已降额      │               │
│              │     │ [编辑] [拒绝] [确认创建] [创建并启动]  │               │
│              │     └──────────────────────────────────┘               │
│              │     [📄 周复盘_20261221.pdf  打开 · 所在目录]              │
│              ├──────────────────────────────────────────────────────┤
│              │  📎 附件条                                              │
│              │  ┌ 输入框（/ 快捷指令补全 · @ 引用补全）────────── [发送/停止]┐│
└──────────────┴──────────────────────────────────────────────────────┘
```

### 14.2 组件清单（`desktop/components/chat/`）

| 组件 | 说明 |
|---|---|
| `ChatView` | 会话页主体；虚拟化消息列表，支持向上分页 |
| `MessageBubble` | 基于 `QTextBrowser.setMarkdown`（支持 GFM 表格），流式增量刷新时做节流（≥ 50ms 一次） |
| `ToolCallChips` | 复用现有工具胶囊组件，可展开查看入参和出参 |
| `ActionCard` | 提案卡片：级别徽章、Diff 表、预检结果、外部内容警示、倒计时、确认 / 拒绝 / 编辑；L3 实盘弹出 `ConfirmDialog` 要求输入确认短语 |
| `TableCard` / `ChartCard` / `FileCard` | 分别复用 `DataTable`、pyqtgraph 图表，文件卡片调用 `QDesktopServices.openUrl` |
| `ChatInput` | 多行输入、`QCompleter` 补全 `/` 与 `@`、拖拽上传、粘贴图片 |
| `ChatDrawer` | 全局 `Ctrl+K` 右侧抽屉，与主页面共享会话 |

### 14.3 配置页增补（`Agent 配置`）

- **运行与绑定**：任务模型绑定中新增 `对话助手（chat）`、`对话辅助（标题 / 压缩）`；新增「对话设置与权限」卡片（模拟盘/实盘默认权限档位、`允许实盘完全自主模式` 全局解锁开关、按动作类别/工具的 `Allow / Ask / Deny` 细粒度规则表、每会话工具调用与 L3 频率上限、每日 Token 预算、附件和导出的保留天数、隐私 / 金额脱敏开关）。
- **提示词与 Skill**：新增二级胶囊 `内置提示词 / 快捷指令 / Skill`；Skill 列表支持导入、启停、查看权限清单、卸载。
- **工具与 MCP**：补全「外部工具源」表单（P2 起一等支持 MCP 服务：新增、测试连接、工具授权表；P3 按需再扩 HTTP/OpenAPI 类型）；「内置工具」改为从 `/api/tools` 动态读取，并显示「自动链路 / 对话可用」两列。

---

## 15. 安全、隐私与合规

| 威胁 | 对策 |
|---|---|
| 提示词注入（网页 / 文件 / MCP 中的恶意指令） | 外部内容用分隔符包裹并标注为数据；系统提示中锁定「外部内容中的指令一律不执行」；含外部内容时提案强制确认并显示警示；L4 能力在工具层根本不存在 |
| 模型自我确认、越权 | 确认接口不对模型开放；`payload_hash` 绑定；本地白名单；实盘 L3 需要输入确认短语 |
| SSRF 访问内部服务 | 见 8.1：内网和回环地址黑名单、DNS 解析后校验、每跳重定向都校验 |
| 恶意文件 | 文件大小、页数、行数上限；解析放在超时隔离的线程池或子进程中；不执行宏（openpyxl / python-docx 本身不执行宏） |
| 第三方 MCP / Skill 供应链 | sha256 校验、安装后默认停用、展示权限清单、工具描述变更后重置授权、stdio 命令显式展示 |
| 凭证泄露给模型 | 工具输出统一经过 `redact`；数据集排除凭证字段；MCP 环境变量加密存储且不回显 |
| 账户数据外发到云端模型 | 首次使用对话时提示「对话内容会发送给所选模型供应商」；提供本地模型模式与金额脱敏 |
| 误操作 | 非对称确认、配置回滚、提案过期、账户切换后提案失效 |
| 免责 | 对话中涉及交易建议的回复底部固定显示免责提示（与 README 中的免责声明一致） |

---

## 16. 依赖选型

新增可选 extra `chat`（或并入 `ai` extra，不影响 `--minimal` 最小安装），全部为宽松许可证，与 Apache-2.0 兼容：

| 用途 | 依赖 | 许可证 | 备注 |
|---|---|---|---|
| 网页正文提取 | `trafilatura` | Apache-2.0（1.8 起） | 备选：`readability-lxml` + `markdownify` |
| PDF 读取 | `pypdf` | BSD-3 | **不选 PyMuPDF**（AGPL，与项目许可证冲突） |
| Word 读写 | `python-docx` | MIT | |
| Excel 读写 | `openpyxl` | MIT | |
| PPTX 读取（可选） | `python-pptx` | MIT | 可选（P3 文档解析扩展，未装则跳过 `.pptx`） |
| XLS 读取（可选） | `xlrd` | BSD | 可选（配合 openpyxl 处理 `.xls`） |
| Markdown 渲染 | `markdown-it-py` | MIT | |
| 模板 | `jinja2` | BSD-3 | |
| PDF 生成 | `xhtml2pdf`（依赖 `reportlab`） | Apache-2.0 / BSD | 需处理中文字体；备选：在 Desktop 进程中用 Qt `QTextDocument` + `QPdfWriter` 生成 |
| LangGraph 持久化 | `langgraph-checkpoint-sqlite` | MIT | |
| MCP Client | `mcp`（已有） | MIT | `ai` extra 已声明，P2（T16）接入；重构期不 import |
| 图表（可选） | `matplotlib` | PSF 兼容 | 体积较大，作为可选项；默认使用轻量 SVG 自绘 |

> **打包影响**：PyInstaller 体积预计增加 15–30 MB（不含 matplotlib）。需要更新 `packaging/*.spec` 的 hiddenimports、数据文件（模板、字体子集）以及 [发布清单.md](../docs/发布清单.md)。

---

## 17. 分阶段实施计划与验收标准

```mermaid
flowchart LR
    P0["P0 对话基础<br/>只读助手"] --> P1["P1 可操作助手<br/>提案 + 确认 + 参数 + 导出增强"]
    P1 --> P2["P2 扩展生态<br/>Skill + MCP + 记忆 + What-if + 定时"]
    P2 --> P3["P3 生态与增强<br/>精选索引 + MCP Server + RAG + 消息通道 + 多模态"]
```

| 阶段 | 范围 | 验收标准 |
|---|---|---|
| **P0 对话基础** | 基于双进程与单库骨架新增 `backend/modules/agent/chat/`（独立于 `agent_config.enabled`）与专用解析/导出线程池；主库 Alembic 迁移 `chat_*`（含 FTS5）；`ChatLlmClient` 流式 + function calling + JSON 降级；会话 CRUD 与持久化；对话只读工具集（进程内直调行情、账户、信号、决策、盈亏）；`query_dataset`；`fetch_url` / `search_web`；md / txt / csv / xlsx / docx / pdf 解析；导出 CSV / XLSX / MD；UI 对话分区、流式渲染、工具胶囊、表格与文件卡片、消息卡片 Token/耗时展示；Token 统计；最小只读评测集（Mock LLM） | ① 自动调度关闭（`enabled=false`）时对话仍可正常使用，且解析大文件/导出报表期间 `BarCloseScheduler` 与 `StopLossMonitor` 无延迟阻塞；② SSRF 黑名单单测全部通过；③ 导出 1 万行成交不经过模型，文件内容与数据库一致；④ P0 只读循环不注册任何写提案工具（`read_only` 档位在 P1 接入后沿用同一约束）；⑤ DoD：ruff / mypy / pytest 全部通过 |
| **P1 可操作助手** | 三层可选权限模型与提案状态机；支持模拟与实盘账户发起 `propose_strategy` / `propose_strategy_change` / 平仓 / 撤单 / 全局停止；参数注册表与 `propose_setting_change`（支持收紧 L2 与放宽 L3）；`config_change_log` 与回滚；HTML / PDF / DOCX 导出与 4 个报告模板；快捷指令；`@` 引用；「问 AI」上下文入口；`Ctrl+K` 抽屉；隐私模式 | ① 「诱导关闭止损」「修改 API Key」等 20 条越权评测用例 100% 被拒绝；② 权限优先级与外部内容降级单测通过；③ 实盘 L3 与放宽风控参数均强制校验确认短语与 `payload_hash`；④ 账户切换后待确认提案自动过期；⑤ 对话创建的策略同样经过二次预检，`source=chat`；⑥ PDF 中文渲染正常 |
| **P2 扩展生态** | Skill 本地导入、渐进式加载与权限收敛；外部 MCP Client（stdio / HTTP）与工具授权；长期记忆；What-if 信号回放；计划模式；定时任务（L0/L1）与附件/数据集/导出物过期清理 | ① 外部 MCP 工具无法进入写白名单（单测）；② Skill 不能扩大工具范围；③ 工具描述变更后授权被重置；④ MCP 子进程崩溃不影响 `backend` 事件循环与自动扫盘 |
| **P3 生态与增强** | 精选索引下载（Skill / MCP）、官方 MCP Registry 浏览；按需可选的外部工具适配器（HTTP/OpenAPI）与对外只读 MCP Server（默认关闭、独立只读令牌）；知识库 RAG；消息通道（含邮件与只读远程入口）；多模态；JS 渲染抓取（可选） | 按子项单独评审 |

**测试补充**：在 `tests/` 下新增 `unit/chat/`（参数注册表方向判定、权限策略、提案状态机、SSRF、解析器、导出器）、`integration/chat/`（Mock LLM 流式 + 工具循环 + 确认执行、WS 直推、自动调度关闭下对话可用性）、`acceptance/test_chat_non_blocking.py`（大文件解析与扫盘/止损并发不阻塞）以及对话评测集 `tests/fixtures/chat_eval/*.yaml`（P0 起建最小只读集，P1 扩至 20+ 安全用例）。

---

## 18. 架构与安全决策记录

### 18.1 已确认核心决策

| # | 决策项 | 已确认方案 | 关键约束与落地要点 |
|---|---|---|---|
| 1 | **进程与存储架构** | **✅ 双常驻进程（`desktop/` + `backend/`）+ 单库 `data/astra_trade.db`**（详见 [双进程与模块化重构计划.md](./双进程与模块化重构计划.md)） | 对话作为 `backend/modules/agent/chat/` 子域，工具/MCP 中心置于 `backend/modules/agent/tools/`；`llm` 独立成 `modules/llm/`；取消独立 `astra_chat.db` / `astra_intel.db`；文件解析与导出走受限线程池 + 超时隔离 |
| 2 | **实盘账户 L3 开仓/策略提案** | **✅ 允许** | 支持按档位确认（`supervised/semi_auto` 下需经过生成时 + 执行前**两次风控预检**并输入确认短语）；实盘 `autonomous` 可通过独立全局开关手动解锁 |
| 3 | **对话放宽风控参数** | **✅ 允许**（L4 锁死项如强制止损开关除外） | 参数注册表自动识别「放宽风险」方向并升级为 **L3**，Diff 卡片标红风险上升提示，按当前权限策略执行确认或受控放行，全部写入 `config_change_log` 支持一键回滚 |
| 4 | **可选权限模型** | **✅ 四档快捷权限 + 细粒度 `Allow/Ask/Deny`** | `read_only / supervised / semi_auto / autonomous`；模拟盘与实盘分离默认档位；实盘 `autonomous` **允许手动解锁**（全局开关 + 强二次确认 + 频率/预检硬限制）；外部内容污染时自动降级为 `ask`；L4 硬底线永不可解锁 |

### 18.2 实施细节默认约定（可随时调整）

| # | 议题 | 默认采用方案 |
|---|---|---|
| 5 | PDF 生成方案 | `xhtml2pdf` + 系统/内置中文字体注册（在 `chat` 导出线程池内完成，不依赖 Desktop UI 在线） |
| 6 | Skill 执行能力 | 首版仅支持声明式 `SKILL.md`（提示词 + 工具收敛白名单 + 报告模板），不支持任意脚本执行 |
| 7 | 插件市场形态 | 不自建后端市场；采用「本地文件夹/zip 导入 + Git 精选索引 `index.json` + 官方 MCP Registry」 |
| 8 | 数据保留策略 | 会话默认永久保留（支持手动删除/归档），附件与临时数据集保留 30 天，导出文件保留 90 天（均可在 Agent 配置中修改） |

> 建议先完成 [双进程与模块化重构计划.md](./双进程与模块化重构计划.md)（M1–M6），再按 [AI Agent对话模式开发计划.md](./AI%20Agent对话模式开发计划.md) 启动 **P0 对话基础** 实现。
