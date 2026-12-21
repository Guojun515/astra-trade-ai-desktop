# AstraTrade AI

AstraTrade AI 是一个基于 Python 的本地桌面 AI 自动交易系统。默认对接 HTX USDT 本位永续合约，模型与交易所均支持多 Provider/多账户扩展；交易执行、持仓管理和强制止损由独立的 Trading Worker 负责。

> **免责声明**：本软件仅供学习与研究，涉及真实资金的自动化交易。AI 模型输出、交易所接口与网络环境均可能异常，可能导致资金损失；使用者需自行承担实盘风险与盈亏，作者不对任何直接或者间接损失负责。请先在模拟环境充分验证。

## 本地配置存储

所有配置都保存在本地 SQLite `data/astra_trade.db`（打包后位于 `%LOCALAPPDATA%\AstraTrade\data`）：

- 模型 Provider：`ai_provider`
- Agent 配置：`agent_config`
- 交易所对接与账户：`exchange_info`、`exchange_account`（API Key/Secret 以 Fernet 密文存在 `exchange_info`）
- UI 设置：`sys_config`，例如 `ui.theme`、`ui.close_action`、`ui.close_prompt`
- 风控与策略：`risk_config`、`strategy_*`

API Key/Secret 不明文入库。加密主密钥优先取 `ASTRA_SECRET_KEY`，否则自动生成 `data/.secret.key`。

HTX 与模型凭证统一从 SQLite 读取，不从 `.env` 配置；没有配置时 Worker/Agent 保持待配置状态，不执行交易或模型分析，等待用户在 UI 中填写。

支持多个 HTX 账户；接入其他交易所需实现对应 Adapter 后才会被 Worker 加载。模型侧支持 DeepSeek、OpenAI、Ollama、自定义中转等 OpenAI Chat Completions 兼容协议。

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
# 启动后台（Supervisor 会自动拉起 Agent Runtime、Trading Worker 与 Intel Worker）
uv run python -m astra_trade.apps.supervisor.main

# 或通过 Launcher：自动执行迁移、连接/启动 Supervisor，并打开桌面 UI
uv run python -m astra_trade.apps.launcher.main

# 只启动后台，不打开 UI
uv run python -m astra_trade.apps.launcher.main --no-ui

# 先停止已在运行的 Supervisor（含 Agent/Worker/Intel），再拉起全新后端；
# IDE 调试时用，保证控制台能看到完整日志
uv run python -m astra_trade.apps.launcher.main --restart

# 开机自启动管理（Windows）
uv run python -m astra_trade.apps.launcher.main --install-autostart
uv run python -m astra_trade.apps.launcher.main --autostart-status
uv run python -m astra_trade.apps.launcher.main --uninstall-autostart
```

Supervisor 监听 `127.0.0.1:8765`，Agent/Worker/Intel API 分别使用 `8766/8767/8768`（Intel 默认开启，可通过 `ASTRA_INTEL_ENABLED=false` 关闭）。
管理接口需要 `X-Astra-Token`，令牌文件为 `data/supervisor.token`。

开发环境下 Supervisor/Agent/Worker 的日志直接汇入启动它们的控制台，
Launcher 拉起后端后会常驻（提示「Launcher 已常驻转发控制台日志」），
保证 IDE 运行会话持续接收输出；Ctrl+C 只退出 Launcher，后台仍在运行，
希望拉起后立即返回可设 `ASTRA_LOG_CONSOLE=false`。IDE 中再次运行会复用
旧实例（其日志属于上一次的控制台）；重新拉起全新后端用 `--restart`。
打包版拉起后即返回，行为不变。也可手动优雅停止：

```powershell
$token = (Get-Content data\supervisor.token -Raw).Trim()
Invoke-RestMethod -Uri http://127.0.0.1:8765/api/shutdown -Method Post -Headers @{ "X-Astra-Token" = $token }
```

## 数据库备份

```powershell
uv run python -m astra_trade.libs.storage.backup --status
uv run python -m astra_trade.libs.storage.backup --backup
uv run python -m astra_trade.libs.storage.backup --restore data/backups/astra_trade_xxx.db --force
```

恢复前必须先停止 Supervisor 与全部子进程。

## 打包

```powershell
uv sync --extra ui
uv run pyinstaller packaging/astra_trade.spec --clean --noconfirm
```

输出 `dist/AstraTrade/AstraTrade.exe`（onedir）。打包版按 `--role` 启动 Supervisor/Agent/Worker/Intel/Desktop。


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
- `docs/交易模式参数配置指南.md`：日内 / 波段 / 中长线扫盘与风控参数建议。
- `docs/代码规范.md`：Docstring、格式与静态检查约定。
- `docs/发布清单.md`：发布前的数据库、进程、风控、模拟盘、UI 与打包验收。

## 安全说明

- 第一阶段优先使用模拟/测试环境。
- API Key/Secret 加密存储，日志脱敏。
- 不申请提现权限。
- 所有交易必须经过 Trading Worker 与 Risk Manager。
- AI 不能取消强制止损或绕过风控。
