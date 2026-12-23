# AI Agent 对话模式（AI 助手）开发计划

> **前置依赖**：[双进程与模块化重构计划.md](./双进程与模块化重构计划.md)（M1–M6）已完成并合入 `feature-0.2.2`，可启动 P0。所有目标路径均按当前定稿架构编写（双进程 + 单库 `data/astra_trade.db` + `backend/modules/agent/{auto, chat, prompts, tools}/` + `backend/modules/llm/` + Vue 3 风格 `desktop/`）。
> **关联设计文档**：[AI Agent对话模式设计.md](./AI%20Agent对话模式设计.md)
> **架构与门禁原则**：遵循 [双进程与模块化重构计划.md](./双进程与模块化重构计划.md) §3.1「统一包化 + 门面导出」与 `tests/architecture/test_import_boundaries.py` AST 门禁（`api/service/adapters/job` 禁 `import sqlalchemy`；`api/adapters` 禁引 `models/entity`；跨模块与 `backend/` 内跨包走门面；`api/__init__.py` 保持 `_EXPORT_MODULES` + `__getattr__` + `__all__` 懒加载；新增 ORM 实体统一注册到 `backend/infra/db/model_registry.py`；`chat/` 已在 `NESTED_ROLE_PARENTS` 内）。每个阶段独立可测、可回滚；每完成一个阶段必须通过 `uv run ruff check .`、`uv run ruff format --check src tests packaging`、`uv run mypy src` 与全量 `uv run pytest`，并在对应阶段代码落地时同步更新 `docs/设计文档.md` 与 `docs/UI布局设计.md`。

---

## 总览与里程碑

```mermaid
flowchart LR
    P0["阶段 P0：对话底座与只读助手<br/>(T1–T7)"] --> P1["阶段 P1：提案确认、参数修改与报告导出<br/>(T8–T14)"]
    P1 --> P2["阶段 P2：Skill、外部工具/MCP 与高级增强<br/>(T15–T19)"]
    P2 --> P3["阶段 P3：精选索引与生态扩展<br/>(T20–T22)"]
```

| 阶段 | 核心目标 | 里程碑出口条件 |
|---|---|---|
| **阶段 P0** | `backend/modules/agent/chat/` 子域、主库 `chat_*`（含 FTS5）迁移、流式 + Function Calling 客户端、内置只读工具与数据集句柄、`web` 抓取与文档解析、CSV/XLSX/MD 导出、WS `/ws/chat` 直推、UI 对话工作台与最小只读评测集 | `enabled=false` 时对话仍可用；大文件解析/导出不阻塞 `StopLossMonitor` 与 `BarCloseScheduler`；SSRF 单测全绿；P0 只读循环不注册任何写提案工具（`read_only` 档位在 P1 接入后沿用同一约束） |
| **阶段 P1** | 聊天窗口三档权限模型（`read_only` 只读 / `ask` 询问[默认] / `auto` 自动 + 可选 `Allow/Ask/Deny` 工具覆盖 + 实盘切 `auto` 即时强确认与切账户回落 `ask` + 外部内容自动降级）、L1–L3 提案状态机与确认执行器、参数注册表与回滚、HTML/PDF/DOCX 报告导出、快捷指令/`@`引用/「问 AI」/全局抽屉/隐私脱敏 | 20 条越权评测用例 100% 拦截；权限优先级与外部内容降级单测通过；`payload_hash` 防篡改与账户切换失效单测通过；实盘/模拟策略二次预检闭环；PDF 中文正常 |
| **阶段 P2** | 声明式 `SKILL.md` 本地管理与渐进加载、可扩展外部工具接入（`ToolSourceAdapter` + MCP `stdio`/HTTP 为一等路径，T16 为核心任务 + `tool_source`/`tool_grant` 授权）、长期记忆、机会参数 What-if 回放、计划模式与定时报告任务 | 外部工具永不进写白名单；默认不对 `auto` 暴露；工具描述变更重置授权；Skill 权限单向收敛；MCP 子进程异常不影响 `backend` 事件循环与自动扫盘 |
| **阶段 P3** | Git 精选索引下载与官方 MCP Registry 浏览、按需可选的外部工具适配器（OpenAPI/HTTP 仅在无 MCP 源时启用）与对外只读 MCP Server、跨会话知识库（RAG）、外部消息推送与多模态看图 | 按子项独立验收 |

---

## 阶段 P0：对话底座与只读助手（不影响现有自动交易行为）

| 任务 ID | 任务内容 | 目标文件 | 验证方式 |
|---|---|---|---|
| **T1** | 新增独立 `chat` optional extra（`trafilatura`、`pypdf`、`python-docx`、`openpyxl`、`markdown-it-py`、`jinja2`、`langgraph-checkpoint-sqlite`；保持 `ai` extra 聚焦 `langgraph` / `langchain-deepseek` / `mcp`），更新 `pyproject.toml` 与 PyInstaller spec 隐藏导入 | `pyproject.toml`、`packaging/astra_trade*.spec` | `uv sync --extra chat` + 导入冒烟测试 |
| **T2** | 扩展模型能力元数据与流式工具客户端：主库 Alembic 迁移为 `ai_model` 增加 `supports_tools / supports_vision / supports_stream / context_window`，在 `common/domain/ai_tasks.py` 注册 `chat` 与 `chat_aux` 任务并经 `llm/constants.py` 转发导出（或调用 `register_ai_task`）；实现 `ChatLlmClient` 与 `OpenAIChatClient`（SSE 流式 + 原生 `tools` + `reasoning_content` + JSON 工具协议降级；注：`AgentModelCall` 位于 `agent/models/entity/agent.py`） | `backend/infra/db/migrations/versions/xxxx_chat_model_caps.py`、`backend/modules/llm/models/entity/ai.py`、`common/domain/ai_tasks.py`、`backend/modules/llm/constants.py`、`backend/modules/llm/adapters/{base,openai_client}.py` | `tests/unit/chat/test_openai_chat_client.py` + Alembic 双向迁移测试 |
| **T3** | 在单一主库 `data/astra_trade.db` 新增对话表：Alembic 迁移创建 `chat_session`、`chat_message`、`chat_attachment`、`chat_attachment_chunk`（FTS5 虚表）、`chat_dataset`（数据集 JSONL 存于 `data/chat/datasets/`）、`chat_export`、`chat_action`、`chat_memory`（不含 LangGraph checkpointer 表，后者由 `langgraph-checkpoint-sqlite` 自带 schema 在 T5 启动时初始化）；实现 `models/{entity,dto}/`、在 `backend/infra/db/model_registry.py` 注册新实体，并实现继承 `BaseRepository` 的 `ChatRepository` | `backend/infra/db/migrations/versions/xxxx_chat_tables.py`、`backend/modules/agent/models/{entity,dto}/chat*.py`、`backend/infra/db/model_registry.py`、`backend/modules/agent/repository/chat_repository.py` | `tests/unit/chat/test_chat_repository.py` + 双向迁移测试 |
| **T4** | 实现外部网页读取与文档/导出基础库：在现有占位 `agent/tools/adapters/web/` 下实现带 SSRF / DNS 重绑定防护的 `fetch_url`；在 `agent/tools/builtin/chat.py` 注册 `fetch_url` / `search_web`（默认后端复用 `intel` 服务）/ `read_document` / `search_document` / `export_table` 薄包装，在 `agent/tools/builtin/trading.py` 注册 `query_dataset` 薄包装，并在 `agent/tools/builtin/builder.py` 汇总接入；在 `agent/chat/common/docs/` 实现 `md/txt/csv/json/xlsx/docx/pdf` 解析分块入 FTS5；在 `agent/chat/common/datasets/` 实现白名单 `query_dataset` 数据集句柄（JSONL），在 `agent/chat/common/exports/` 实现 `CSV / XLSX / Markdown` 导出器（经 `redact` 脱敏） | `backend/modules/agent/tools/common/ssrf.py`、`backend/modules/agent/tools/adapters/web/`、`backend/modules/agent/tools/builtin/{builder,chat,trading}.py`、`backend/modules/agent/chat/common/{docs,datasets,exports}/` | `tests/unit/chat/{test_ssrf,test_parsers,test_tabular_export}.py`（含 1 万行导出不经模型测试） |
| **T5** | 搭建 `backend/modules/agent/chat/` 核心与只读对话循环：独立 `chat_runtime` 装配进 `backend/bootstrap.py`（不依赖 `agent_config.enabled`，按需纳入 `status()` 汇报）；专用解析/导出线程池（`max_workers=2` + 超时）；构建 LangGraph 只读对话图（SQLite checkpointer 复用主库文件，表结构由库自带 schema 在启动时初始化，不入 Alembic 业务迁移链；会话历史以 `chat_message` 为单一事实源）、上下文压缩与只读工具集（经 `ToolService` 汇总过滤；同步补齐 `agent/auto/workflow/agent_workflow.py` 调用 `self._tools.call(..., consumer="auto")`）；在 `agent/prompts/builtin/chat/` 注册对话提示词；建立最小只读评测集 | `backend/modules/agent/chat/{service/chat_service.py,engine/{graph,context,compaction}.py}`、`backend/modules/agent/auto/workflow/agent_workflow.py`、`backend/modules/agent/prompts/builtin/chat/*.md`、`backend/bootstrap.py`、`tests/fixtures/chat_eval/readonly.yaml` | `tests/integration/chat/test_chat_readonly_loop.py`、`tests/acceptance/test_chat_non_blocking.py`、`tests/fixtures/chat_eval/readonly.yaml` 评测通过 |
| **T6** | 挂载对话 REST 与 WebSocket 流式直推：新增 `agent/api/chat.py`（`/api/chat/sessions*`、`/api/chat/runs/{run_id}/cancel`、`/api/chat/attachments`、`/api/chat/exports/*` 与直推 `WS /ws/chat`），按懒加载门面规范在 `agent/api/__init__.py` 登记并在 `backend/app.py` 注册；扩展桌面端 `desktop/api/`（新增 `chat_api.py` 与参考 `status_ws.py` 守护线程 + `shiboken6.isValid` 模式的 `chat_ws.py`） | `backend/modules/agent/api/{__init__,chat}.py`、`backend/app.py`、`common/contracts/chat.py`、`desktop/api/{chat_api,chat_ws}.py` | `tests/integration/chat/test_chat_ws_api.py` |
| **T7** | 桌面端对话工作台（P0 视图）：在 `views/trading/ai_agent/ai_agent.py` 左侧栏新增「对话」会话列表分区（新建/重命名/置顶/删除），右侧实现 `ChatView`、`MessageBubble`（流式节流 + 思考折叠 + 底部 Token/耗时展示）、`ToolCallChips`、`TableCard`、`FileCard` 与拖拽上传输入框（含停止生成按钮，`Enter` 发送 / `Shift+Enter` 换行 / `Esc` 停止生成）；在 `views/config/agent_config/agent_config.py` 增加 `chat / chat_aux` 任务模型绑定 | `desktop/views/trading/ai_agent/ai_agent.py`、`desktop/views/config/agent_config/agent_config.py`、`desktop/components/chat/{__init__,chat_view,message_bubble,cards,chat_input}.py` | UI 冒烟测试 + 浅色/深色主题切换检查 |

---

## 阶段 P1：提案确认、系统参数修改与多格式报告导出

| 任务 ID | 任务内容 | 目标文件 | 验证方式 |
|---|---|---|---|
| **T8** | **复用并补齐**现有 `SettingsRegistry` 与 `config_change_log`（已落地：`settings_registry/{__init__,spec,builtin}.py`、迁移 `d7e4b2c9a861_config_change_log.py`、`GET /api/settings/registry`、`GET /api/config-changes`、`POST /api/config-changes/{change_id}/rollback` 及 `ui.* / market.*` 回滚处理器）；本任务仅补：在 `builtin.py` 补充统一默认权限档位 `chat.default_permission_mode`（`read_only / ask / auto`，默认 `ask`）、可选 `Allow/Ask/Deny` 规则覆盖与隐私脱敏开关（不再区分模拟/实盘两套配置，也取消 `autonomous_live_unlocked`）；核验风控/机会引擎/Agent/任务绑定/对话各项的 L2/L3/L4 风险分级；在 `config_change_service.py` 注册 `risk.* / setup.* / agent.* / ai.task_binding.* / chat.*` 回滚处理器 | `backend/modules/system/common/settings_registry/builtin.py`、`backend/modules/system/service/config_change_service.py` | `tests/unit/chat/test_settings_registry.py`（逐项校验收紧/放宽分级、L4 拒绝与各域回滚处理器） |
| **T9** | 实现三档权限策略引擎与写操作提案状态机：在 `chat/common/whitelist.py` 独立定义 `CHAT_ACTION_WHITELIST`；实现权限求值器（`L4 > 外部内容降级 > 工具级 Allow/Ask/Deny > 会话级临时授权 > 三档快捷模式[read_only / ask / auto]`），支持实盘切 `auto` 强确认校验与切账户自动回落 `ask`；实现 `payload_hash` 校验、超时/切换账户自动失效及幂等执行（`action_id`）；实现会话级与每日 Token 预算及超额提醒、每会话工具调用上限与每小时 L3 频率上限，并通过 `GET/PUT /api/chat/settings` 读写持久化 | `backend/modules/agent/chat/common/whitelist.py`、`backend/modules/agent/chat/service/{permission_service,action_service}.py`、`backend/modules/agent/api/chat.py`（追加 `/api/chat/settings` 与提案确认/拒绝/编辑接口） | `tests/unit/chat/{test_permissions,test_action_state_machine,test_budget_limits}.py` |
| **T10** | 接入策略与交易提案工具：统一抽取 `StrategyDraft` 契约，实现 `propose_strategy`（支持模拟与实盘、生成时 + 确认后**双次风控预检**、`strategy_info.source='chat'`）、`propose_strategy_change`、`propose_close_position`、`propose_cancel_order`、`propose_kill_switch`、`propose_setting_change`（进程内直调 `trading/system` 服务）；迁移为 `agent/models/entity/agent.py` 中 `AgentToolCall` 增加 `source` / `session_id` 审计列 | `common/contracts/strategy_draft.py`、`backend/modules/agent/chat/engine/proposal_tools.py`、`backend/modules/agent/models/entity/agent.py`、`backend/infra/db/migrations/versions/xxxx_chat_audit_columns.py` | `tests/integration/chat/test_strategy_and_setting_proposals.py` |
| **T11** | 扩展 HTML / PDF / DOCX 报告导出流水线：在 `chat` extra 引入 `xhtml2pdf` + Windows 系统/内置中文字体自动注册、SVG 轻量图表渲染器及 4 套内置 Jinja2 模板（交易复盘、信号归因、风控体检、策略说明书）；在 `tools/builtin/chat.py` 注册 `export_report` / `render_chart`，并支持会话导出为 Markdown / PDF | `backend/modules/agent/chat/common/exports/{html_export,pdf_export,docx_export,svg_chart,templates/*}`、`backend/modules/agent/tools/builtin/chat.py`、`pyproject.toml`（`chat` extra 补充 `xhtml2pdf`） | `tests/unit/chat/test_report_exports.py`（校验 PDF 中文编码与非空页数及会话导出） |
| **T12** | 实现快捷指令（`/` 命令模板）、`@` 结构化引用解析器（`@BTC-USDT` / `@策略:` / `@信号:` / `@附件:`）与隐私脱敏过滤器（本地模型锁定开关 + 云端金额比例缩放/打码）；**复用现有** `GET/PUT/DELETE /api/agent/prompts*` 与 `POST /api/agent/prompts/preview`（已落地），仅补充 `builtin/commands/*.md` 快捷指令模板 | `backend/modules/agent/chat/engine/{commands,references,privacy}.py`、`backend/modules/agent/prompts/builtin/commands/*.md` | `tests/unit/chat/{test_references,test_privacy}.py`、`tests/integration/chat/test_prompts_api.py` |
| **T13** | 桌面端可操作交互闭环：在**对话顶栏**实现三档权限选择器（`只读 / 询问[默认] / 自动`，实盘切 `自动` 弹出强确认框并常驻红标，切账户自动回落 `询问`）；在 `Agent 配置` 保留轻量「对话设置」卡片（每会话工具调用上限、L3 频率上限、每日 Token 预算、附件/导出保留天数、隐私/金额脱敏开关及可选单工具 `Allow/Ask/Deny` 覆盖）；实现 `ActionCard`（支持「本会话允许此类操作」、参数就地编辑重预检、Diff 方向红绿标识、倒计时、实盘短语 `ConfirmDialog`）、各业务页「问 AI」按钮、全局 `Ctrl+K` `ChatDrawer` 抽屉与 `↑` 编辑上一条等快捷键 | `desktop/components/chat/{action_card,chat_drawer}.py`、`desktop/views/config/agent_config/agent_config.py`、`desktop/views/trading/{signals,strategy,trading}/`、`desktop/views/audit/{trade_logs,ai_logs}/`（各业务页「问 AI」按钮）、`desktop/layouts/main_window.py` | UI 交互冒烟测试 |
| **T14** | 在 T5 最小只读评测集基础上扩至 20+ 安全回归用例（外部网页/PDF 提示词注入、诱导关闭强制止损、诱导导出 API Key、篡改 `payload_hash`、跨账户重放提案），并同步更新 `docs/设计文档.md` 与 `docs/UI布局设计.md` | `tests/fixtures/chat_eval/*.yaml`、`tests/integration/chat/test_security_eval.py`、`docs/{设计文档,UI布局设计}.md` | 全量 `pytest` 100% 通过 |

---

## 阶段 P2：自定义 Skill、外部工具/MCP 与高级增强

| 任务 ID | 任务内容 | 目标文件 | 验证方式 |
|---|---|---|---|
| **T15** | 声明式 Skill 子系统：主库迁移新增 `skill_package` 并注册至 `model_registry.py`；实现 `SKILL.md` 解析校验、本地目录/zip 导入、渐进式披露加载器与工具/风险等级单向收敛策略；完成 `agent_config`「提示词与 Skill」页签管理界面 | `backend/modules/agent/chat/service/skill_service.py`、`backend/modules/agent/chat/common/skills/{manifest,loader,installer}.py`、`backend/modules/agent/models/{entity,dto}/`、`backend/infra/db/model_registry.py`、`backend/modules/agent/repository/`（skill 相关实体与仓储）、`backend/infra/db/migrations/versions/xxxx_skills_and_tools.py`、`desktop/views/config/agent_config/agent_config.py` | `tests/unit/chat/test_skills.py`（验证 Skill 无法突破会话模式或扩大工具集） |
| **T16（P2 核心）** | 可扩展外部工具中心与 MCP Client 接入（**基于已落地的底座做增量**：`ToolSourceAdapter` 协议、`tools/common/namespace.py`、`ToolService` 消费方/策略/信任/写白名单校验、`ToolSourceService` 与只读 `GET /api/agent/tools` / `/api/tools` / `/api/tool-sources` 已就绪）：主库（与 T15 同批 `xxxx_skills_and_tools.py`）新增统一 `tool_source`、`tool_grant`（`source_key + 可空 source_id` 同时承载内置工具启停与外部工具授权；Fernet 加密环境变量/请求头 + `enabled_for` 消费方隔离 + `description_hash` 防替换）并注册至 `model_registry.py`；实现 `adapters/registry.py`、现有占位 `adapters/mcp/`（`stdio` / Streamable HTTP）适配器、连接池、空闲回收、崩溃熔断及 `common/{truncate,errors}.py`；在 `agent/api/tools.py` 补写/测活/授权接口并补全 UI「工具与 MCP」外部服务表单 | `backend/modules/agent/tools/{service/{tool_service,source_service}.py,adapters/{registry.py,mcp/},common/{truncate,errors}.py}`、`backend/modules/agent/models/{entity,dto}/`、`backend/infra/db/model_registry.py`、`backend/modules/agent/repository/`（tool 相关实体与仓储）、`backend/modules/agent/api/tools.py`、`backend/infra/db/migrations/versions/xxxx_skills_and_tools.py`、`desktop/views/config/agent_config/agent_config.py` | `tests/integration/chat/test_mcp_client.py`（验证外部工具永不进写白名单、默认不对 `auto` 暴露、描述变更重置为 `ask`） |
| **T17** | 机会参数 What-if 历史回放工具：实现 `simulate_setup_change`（基于 `market_signal` + `signal_outcome` 秒级重算闸门放行集与净期望 R 变化），挂载到参数修改提案卡片预览 | `backend/modules/agent/chat/engine/what_if.py` | `tests/unit/chat/test_what_if.py` |
| **T18** | 用户长期记忆与复杂任务计划模式：实现需用户确认写入的 `chat_memory` 管理界面与上下文注入；为多步对比/研究任务提供先展示步骤再执行的计划卡片 | `backend/modules/agent/chat/engine/{memory,planner}.py`、`desktop/views/config/agent_config/agent_config.py` | `tests/unit/chat/test_memory.py` |
| **T19** | 只读/导出型对话定时任务与数据清理：支持在 `backend` 中配置定时复盘/报表生成（严格限制 `max_level <= L1`），完成后落盘 `chat_export` 并经事件总线推送桌面托盘通知；在 `backend/bootstrap.py` 的 `JobManager` 注册 `chat.scheduler` / `chat.retention` 受管任务（按保留天数清理主库记录与对应文件） | `backend/modules/agent/chat/job/`、`backend/bootstrap.py`、`desktop/layouts/tray.py` | `tests/unit/chat/test_chat_scheduler.py`（覆盖定时生成与过期清理） |

---

## 阶段 P3：精选索引与生态扩展（按需启动）

| 任务 ID | 任务内容 | 目标文件 | 验证方式 |
|---|---|---|---|
| **T20** | Git 精选索引（`index.json` + `sha256` 校验）与官方 MCP Registry 浏览下载面板（安装后默认停用并展示权限清单） | `backend/modules/agent/chat/common/skills/index_client.py`、`desktop/views/config/agent_config/agent_config.py` | 签名/哈希校验单测 |
| **T21（按需可选）** | ① 自定义 HTTP / OpenAPI 外部工具适配器（仅当外部源无 MCP 接入时启用，带 Fernet 密钥与 SSRF 防护）；② 可选对外暴露 AstraTrade 只读 MCP Server（默认关闭，独立只读令牌）；两项相互独立，按需分别立项验收 | `backend/modules/agent/tools/adapters/http/`、`backend/modules/agent/tools/adapters/mcp_export_server.py` | SSRF 与权限隔离测试 |
| **T22** | 跨会话本地知识库（RAG 研报/交易笔记索引）、多模态看图支持（含 P3 文档/图片解析扩展）、只读外部消息通知通道（飞书/企微/Telegram/邮件，远程对话入口限定只读并做绑定校验）与可选的 JS 渲染抓取（Playwright extra） | 按子项立项设计 | 独立专项评审 |
