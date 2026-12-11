# AstraTrade AI

AstraTrade AI 是一个基于 Python 的本地桌面 AI 自动交易系统。默认对接 HTX USDT 本位永续合约，模型与交易所均支持多 Provider/多账户扩展；交易执行、持仓管理和强制止损由独立的 Trading Worker 负责。

## 当前阶段

Phase 5–8 核心链路已完成：基础风控与强制止损、DIRECT、GRID、AI Agent 工作流与工具审计；
Phase 9 桌面 UI 八个页面与系统托盘；Phase 10 单元/集成测试、数据库备份恢复与 PyInstaller 配置。
Phase 11 增加多模型 Provider、多交易所账户、凭证加密与账户维度交易运行时。
真实 HTX / 模型凭证联调与 Windows 安装包实测仍待执行。

## 本地配置存储

所有配置都保存在本地 SQLite `data/astra_trade.db`（打包后位于 `%LOCALAPPDATA%\AstraTrade\data`）：

- 模型 Provider：`ai_provider`
- Agent 配置：`agent_config`
- 交易所账户：`exchange_info`
- 交易所凭证：`exchange_api_key`（Fernet 密文）
- UI 设置：`sys_config`，例如 `ui.theme`、`ui.close_action`、`ui.close_prompt`
- 风控与策略：`risk_config`、`strategy_*`

API Key/Secret 不明文入库。加密主密钥优先取 `ASTRA_SECRET_KEY`，否则自动生成 `data/.secret.key`。

HTX 与模型凭证不再从 `.env` 读取；没有配置时 Worker/Agent 保持待配置状态，不执行交易或模型分析，等待用户在 UI 中填写。

当前运行时已支持多个 HTX 账户；其他交易所账户可以先保存到 SQLite，但需要实现对应 Adapter 后才会被 Worker 加载。模型侧支持 DeepSeek、OpenAI、Ollama、自定义中转等 OpenAI Chat Completions 兼容协议。

## 初始化环境

Windows（默认安装核心 + UI + AI + 开发工具）：

```powershell
.\init.bat
```

只安装核心依赖：

```powershell
.\init.bat --minimal
```

只安装 UI 或 AI：

```powershell
.\init.bat --ui
.\init.bat --ai
```

Linux / macOS / WSL：

```bash
chmod +x init.sh
./init.sh
```

脚本会：

- 优先使用 `uv sync`；没有 uv 时回退到 `venv + pip`。
- 仅在 `.env` 不存在时从 `.env.example` 复制，不覆盖已有配置。
- 创建 `data/`、`logs/`。
- 执行 `alembic upgrade head` 等价的数据库迁移。
- 校验 `python -m astra_trade --version`。

## 快速开始

```powershell
uv sync
uv run pytest
uv run ruff check .
uv run mypy src
uv run alembic upgrade head
uv run python -m astra_trade --version
```

## 后台进程

```powershell
# 启动后台（Supervisor 会自动拉起 Agent Runtime 与 Trading Worker）
uv run python -m astra_trade.supervisor.main

# 或通过 Launcher：自动执行迁移、连接/启动 Supervisor，并打开桌面 UI
uv run python -m astra_trade.launcher.main

# 只启动后台，不打开 UI
uv run python -m astra_trade.launcher.main --no-ui

# 开机自启动管理（Windows）
uv run python -m astra_trade.launcher.main --install-autostart
uv run python -m astra_trade.launcher.main --autostart-status
uv run python -m astra_trade.launcher.main --uninstall-autostart
```

Supervisor 监听 `127.0.0.1:8765`，Agent/Worker API 分别使用 `8766/8767`。
管理接口需要 `X-Astra-Token`，令牌文件为 `data/supervisor.token`。

## 数据库备份

```powershell
uv run python -m astra_trade.storage.backup --status
uv run python -m astra_trade.storage.backup --backup
uv run python -m astra_trade.storage.backup --restore data/backups/astra_trade_xxx.db --force
```

恢复前必须先停止 Supervisor 与全部子进程。

## 打包

```powershell
uv sync --extra ui
uv run pyinstaller packaging/astra_trade.spec --clean --noconfirm
```

输出 `dist/AstraTrade/AstraTrade.exe`（onedir）。打包版按 `--role` 启动 Supervisor/Agent/Worker/Desktop。


## 可选依赖

```powershell
# 桌面 UI（PySide6 + pyqtgraph）
uv sync --extra ui

# AI Agent（LangGraph + DeepSeek + MCP）
uv sync --extra ai
```

## 文档

- `docs/设计文档.md`：系统架构与功能规划。
- `docs/HTX接口说明.md`：HTX V5 私有接口、签名、行情与 WebSocket 约定。
- `docs/UI布局设计.md`：桌面 UI 布局与交互规范。
- `docs/开发计划.md`：Phase 1–10 开发计划、验收标准与质量门禁。
- `docs/发布与实盘检查清单.md`：打包、安装、恢复与实盘前安全门禁。

## 安全说明

- 第一阶段优先使用模拟/测试环境。
- API Key/Secret 加密存储，日志脱敏。
- 不申请提现权限。
- 所有交易必须经过 Trading Worker 与 Risk Manager。
- AI 不能取消强制止损或绕过风控。
