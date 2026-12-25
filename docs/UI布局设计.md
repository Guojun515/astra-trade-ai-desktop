# AstraTrade AI — 桌面 UI 布局与交互规范（v0.2.2）

> 技术栈：PySide6（Qt Widgets）+ QSS + pyqtgraph  
> 默认窗口：1600 × 900；最小窗口：1280 × 800  
> 代码根目录：`src/astra_trade/desktop/`  
> 维护约定：本文按当前桌面代码事实记录 UI 结构与交互，并与目标设计原则冲突处明确标注“代码现状/偏差”。只维护文字规则、语义 token 与组件约束，不内嵌易过期的界面截图。

## 目录

- [一、设计决策](#一设计决策)
- [二、主窗口框架与菜单结构](#二主窗口框架与菜单结构)
- [三、总览模块](#三总览模块)
- [四、交易模块](#四交易模块)
- [五、审计模块](#五审计模块)
- [六、配置模块](#六配置模块)
- [七、主题与视觉规范](#七主题与视觉规范)
- [八、交互规范](#八交互规范)
- [九、UI 代码结构](#九ui-代码结构)
- [十、启动页](#十启动页)
- [十一、对话扩展边界与后续规划](#十一对话扩展边界与后续规划)

## 一、设计决策

| 项目 | 当前实现 / 决策 |
|---|---|
| 导航框架 | 左侧 **4 分组、整体可折叠** 侧边栏（分组标题本身不可单独折叠）+ 顶部全局状态栏 + 中部懒加载页面栈 |
| 菜单分层原则 | 看盘（总览）/ 交易与对话（交易）/ 留痕与统计（审计）/ 参数与连接（配置）分离；配置页只放表单与资源管理，不混入日志表 |
| 页签与筛选组件 | 配置页、审计页及行情底部联动面板一级切换使用 `UnderlineTabs`；交易管理主区域与策略详情弹窗当前使用 `QTabWidget`；工具栏/卡片内二级状态筛选通常用 `SegmentedControl`（机会信号状态筛选例外，使用下拉框） |
| 主题 | 浅色 / 深色可切换，默认浅色（`DEFAULT_THEME = "light"`），选择经后台 API 持久化；QSS 局部作用域下发 |
| 涨跌颜色 | 红涨绿跌，使用语义 token（少量硬编码例外见 7.2 节） |
| K 线图 | pyqtgraph 自绘蜡烛图与成交量 |
| UI 组件 | Qt Widgets + QSS，不引入 qfluentwidgets |
| 关闭主窗口 | 由 `ui.close_action`（默认 `background` 最小化到托盘）与 `ui.close_prompt`（默认 `True` 提醒）决定；选择持久化到 `sys_config`。选择“退出”会请求停止后台服务 |
| 语言 | 当前界面以中文硬编码文案为主，**尚未接入 `QTranslator` / `gettext` 等多语言切换机制**；国际化属于后续规划 |
| 手动交易范围 | 「交易管理」页不提供手动开仓下单表单，仅撤单与平仓；手工创建 DIRECT/GRID 策略并启动后策略可新开仓；对话工作台可通过提案卡确认写操作（或按权限档直接执行部分写工具） |
| 账户作用域 | 支持同一交易所对接下多个合约账户；顶部账户选择器联动账户级页面，并在选中账户后显示「实盘 / 模拟盘」环境徽章 |
| 盈亏分析 | 交易管理第 4 个页签，按成交与持仓维度汇总，含 KPI、趋势图、环图、按交易对与按交易日视图 |

## 二、主窗口框架与菜单结构

### 顶部状态栏（64px，固定展示）

- **左侧面包屑**：动态展示当前分组与页面（如 `交易 / AI Agent`、`配置 / 模型配置`）。
- **状态胶囊（可点击直达）**：文字实际为 **`后台服务`、`AI 研判`、`交易执行`、`HTX`**（不是 `Agent` / `Worker`）。点击前三个跳转「系统设置 → 运行维护」，`HTX` 跳转「交易所配置」。
- **环境徽章**：文字为 **`实盘`** 或 **`模拟盘`**，位于账户选择器左侧；在选中账户后显示，无已选账户时隐藏（不是无条件常驻）。实盘使用警示色胶囊，模拟盘使用浅蓝胶囊。
- **交易账户选择器**：支持多交易所多合约账户切换，切换需二次确认并联动账户级页面。
- **通知入口**：铃铛按钮点击后以顶部 Toast 展示最近一次后台错误（无记录时提示「暂无新通知」），完整记录见审计页面。
- **全局停止/恢复切换按钮**：未停止时为红色实心 `Danger` 按钮「全局停止」，点击需二次确认；停止后切换为强调色 `Primary` 按钮「恢复新开仓」，点击恢复**不弹二次确认**。两种状态下按钮始终显示在顶栏右侧。

### 左侧导航（展开 236px / 收起 64px）

品牌区右侧有显性折叠按钮（整体收起/展开并持久化状态）；选中态为胶囊高亮 + 左侧 `3px` 指示条，导航按钮高度 `34px`。分组标题是静态 `QLabel`，不支持单独折叠分组。当前 **4 个分组、15 个菜单项**（与 `main_window.py` 注册顺序一致）：

| 分组 | 页面 ID | 菜单名称 | `account_scoped` / `requires_account` | 核心职责 |
|---|---|---|---|---|
| **总览** | `dashboard` | 仪表盘 | `True` / `True` | 资产 KPI、持仓与策略快览、最近事件预览入口 |
|  | `market` | 行情中心 | `True` / `True` | 实时行情、K 线、盘口与实时成交，底部舆情与衍生品面板 |
| **交易** | `signals` | 机会信号 | `True` / `False` | 确定性结构扫描记录、入场闸门明细与 24h 复盘归因统计（无账户也可访问页面） |
|  | `ai_agent` | AI Agent | `True` / `False` | 自动研判流工作台 + 多会话对话工作台（无账户也可切换查看） |
|  | `strategy` | 策略管理 | `True` / `True` | 策略汇总、策略列表、单页创建/编辑表单与详情弹窗 |
|  | `trading` | 交易管理 | `True` / `True` | 当前委托、当前持仓、历史订单、盈亏分析（不含事件日志） |
| **审计** | `trade_logs` | 交易与风控日志 | `True` / `True` | 交易事件、风控事件（全部 / 拒单 / 止损）统一留痕 |
|  | `ai_logs` | 模型日志与审计 | `False` / `False` | 模型调用明细、工具调用、Token 用量统计 |
| **配置** | `exchange` | 交易所配置 | `False` / `False` | 交易所对接列表、下属账户与杠杆、连接凭证与限频重试 |
|  | `llm` | 模型配置 | `False` / `False` | 模型供应商列表、可用模型池与供应商连接配置（不含任务绑定） |
|  | `agent_config` | Agent 配置 | `False` / `False` | 运行与绑定（调度/任务绑定）、对话与记忆、提示词与 Skill、工具与 MCP（4 个纯 AI 页签） |
|  | `sentiment_config` | 舆情配置 | `False` / `False` | 全局舆情数据源启停、采集周期、预算、保留天数、API Key 与 RSS 地址 |
|  | `signal_config` | 信号配置 | `True` / `False` | 账户级机会引擎模式、扫盘预设、评分/RR/G6、以损定仓比例、启用形态与 13 项硬闸门 |
|  | `risk` | 风控配置 | `True` / `True` | 全局风控与交易对覆盖、全局停止入口 |
|  | `settings` | 系统设置 | `False` / `False` | 常规偏好（主题 / 配色 / K 线基准 / 托盘 / 关闭行为）与运行维护（目录 / 缓存 / 服务状态） |

> `BasePage` 默认 `account_scoped=True`、`requires_account=False`；只有上表 `requires_account=True` 的 6 个页面会在缺少账户时阻断内容区，其余账户作用域页可自行处理空账户态。

侧边栏底部展示后台运行状态灯与版本号（格式 `v{__version__} · 本地服务`，当前 `v0.2.2 · 本地服务`）。

## 三、总览模块

### 3.1 仪表盘（`dashboard`）

- **5 个 KPI 卡片**：账户权益、可用保证金、未实现盈亏、周期盈亏（第 4 张标题随周期显示「今日盈亏 / 7日盈亏 / 30日盈亏」）、累计盈亏；顶部支持 `今日 / 7日 / 30日` 周期切换，盈亏遵循红涨绿跌。周期控件为 `SegmentedControl`，页面无一级 Tab 栏。
- **中部等高双卡**：左卡「当前持仓」（右上角「查看全部 →」跳 `交易管理` 持仓），右卡「策略运行状态」（「查看全部 →」跳 `策略管理`）。
- **底部最近事件**：后端拉取最多 **100 条**事件，前端按 `全部 / 策略 / 交易 / 风控` 过滤并展示当前匹配结果（**当前未截断为 5 条**）；右上角「查看全部 →」跳 `交易与风控日志`。
- 空表使用 `EmptyStateWidget`；异常时内容区顶部显示错误横幅。

### 3.2 行情中心（`market`）

- **左侧市场列表（固定 270px）**：紧凑搜索框、币种圆形徽标、`BASE / USDT`、24H 成交量、最新价与涨跌胶囊；选中态柔和浅蓝底 + 左侧 3px 蓝条。
- **行情页头两行**：第一行交易对、交易所/类型、最新价与涨跌及刷新等操作；第二行左侧为 `24H 高 / 低 / 量` 摘要，右侧为默认选中 **`15m`** 的 `1m/5m/15m/30m/1h/4h/1d` 周期分段（`SegmentedControl`）。`ohlc_label` 标签对象保留更新逻辑但初始即 `.hide()`，默认不显示。图表仅保留右侧 Y 轴。
- **右侧盘口与实时成交（固定 270px）**：用 `SegmentedControl` 切换盘口/实时成交，面板可折叠收起并持久化状态。
- **底部联动面板**：3 个 `UnderlineTabs`——`舆情与简报 / 衍生品情绪 / 实时动态流`，随左侧选币联动，支持弹窗查看 3 天内完整新闻原文。
- **pyqtgraph 实现要点**：
  - 自定义 `Candles(pg.GraphicsObject)`（在 `components/charts/market_chart.py`）在**索引横轴上以固定数据宽度 `0.55`** 绘制蜡烛实体（相邻索引间距为 1）；影线为 cosmetic 1px 画笔。绘制时按纵轴缩放换算 1 逻辑像素对应的价格高度，仅用于判断实体高度是否不足 1px（不足时改画水平线），**不是用纵轴比例换算实体宽度**。
  - `PriceAxis` / `TimeAxis` / `Crosshair` 位于 `components/charts/plot.py`；蜡烛与成交量共用同一个画布与时间轴，成交量占底部约 18% 区间。
  - K 线请求目标约为 30 天，公式为 `clamp(ceil(30×24/周期小时) + 1, 30, 1000)`：`1m/5m/15m/30m` 分别请求 `1000` 根（实际覆盖约 16.7 小时 / 3.47 天 / 10.42 天 / 20.83 天，受 1000 根上限截断），`1h/4h/1d` 分别请求 `721 / 181 / 31` 根。
  - 默认可见窗口按画布可用像素宽度计算：`int((plot.width() - 112) / 10)`，夹在 `20` 与数据总数之间，右侧额外预留约 5 根位置（不是固定约 100 根）。支持滚轮缩放、拖动平移、双击复位与主题同步重绘。
  - 数据通过后台 HTTP + WebSocket 获取（`desktop/api/`），UI 不直连交易所。

## 四、交易模块

### 4.1 机会信号（`signals`）

- 纯记录与复盘看板：页头提供「问 AI」（预填上下文提示词到全局抽屉，不自动发送）、「去配置 → Agent 配置」、「立即扫描」与「刷新」。
- 顶部 4 张汇总卡：机会引擎与周期、信号流水统计、24h 归因统计、闸门 / 否决均值；附最近一次扫描摘要与逐币种明细入口（逐币种明细表显式行高 `36px`）。
- 信号流水按时间正序展示复合行卡片 `SignalRowCard`（固定高度 **80px**）；状态筛选使用**下拉 `ComboBox`**（不是分段控件），支持滚动加载更早记录与「新增 N 条信号」提示。
- 双击行或点击「闸门详情」打开明细弹窗，展示本次记录中已启用入场闸门的逐项明细与打分拆解。

### 4.2 AI Agent 工作台（`ai_agent`）

AI Agent 页把自动研判监控与多会话对话放在同一页面（导航当前共 15 页，含独立的「舆情配置」与「信号配置」）：

- **左侧工作流/会话栏**：位于 `QSplitter` 中，可拖拽宽度（最小 `220px`、最大 `280px`、初始约 **`236px`**），含搜索框、可折叠 **`工作流 (1)`** 分区（「自动研判分析流」入口卡，带运行状态徽章与研判计数）以及可折叠 **`对话 (n)`** 分区（`+ 新对话`、重命名、搜索、切换会话）。
- **右侧 `QStackedWidget` 在两个视图间切换**（不是页签组件）：
  1. **自动研判分析流**：
     - 顶栏显示会话标题、`Skill: 内置默认策略` 徽章（tooltip 明确多 Skill 模板切换暂未开放，**不是可切换 Skill 下拉**）、绑定模型徽章；右侧为只读 `自动调度` 状态按钮（点击跳 Agent 配置）与 `立即分析` 主按钮。
     - 筛选栏：币种 / 动作（含「仅交易与策略」）/ 时间范围下拉，附计数提示与一键重置。
     - 结构化消息流最新在底部，支持向上分页加载更早历史与跨天分隔；AI 卡片左对齐并折叠工具胶囊（点击展开入参/出参），底部展示置信度 / 耗时 / Token 与「查看完整调用日志 →」入口。
     - 「策略建议 / 关联策略」卡片显示动作、方向、置信度、策略 ID 或错误信息；**只有存在非空 `strategy_id` 时才显示「查看策略 →」按钮**，点击只导航到「策略管理」列表页，不自动打开指定策略详情或创建表单。
  2. **对话视图（`ChatView`）**：
     - 顶栏支持导出报告、重命名会话、清除历史（清除历史当前直接用 `QMessageBox.question`，属统一弹窗规范的已知例外）；支持会话级激活 Skill、模型选择、思考强度选择与权限三档切换。
     - **三档权限**：`只读`（`read_only`）/ `询问`（`ask`，默认）/ `自动`（`auto`）。桌面 UI 切实盘会话到「自动」时弹窗要求输入账户标识，取消则恢复原档位；切换成功后常驻「⚠ 实盘自动」红色徽章。
     - 流式回复节流渲染（约 55ms）、思考折叠、工具胶囊、Markdown、表格预览与导出文件卡片、`ActionCard` 写提案确认卡（外部内容警示、红绿 Diff、实盘 L3 确认短语、L1/L2 勾选框等 UI 元素存在；后端实际权限接线与已知缺口见《设计文档》第 15.3 节）。
     - 输入区支持附件拖拽、文件选择与 **`Ctrl+V` 粘贴图片**（支持 png/jpg/jpeg/webp），Enter 发送、Shift+Enter 换行；模型开启「图片视觉」（`supports_vision`）后图片会以多模态 `image_url` 发送。
- **全局抽屉与「问 AI」**：`Ctrl+K` 打开并置顶非模态 `ChatDrawer`；机会信号、策略管理、交易与风控日志、模型日志与审计 4 个页面页头均有「问 AI」按钮（预填提示词到抽屉，不自动发送）。

### 4.3 策略管理（`strategy`）

- 页头右侧有「问 AI」、`+ 创建策略` 与刷新；上方 4 列汇总卡依次为「运行中策略」「已暂停」「异常告警」「**总占用名义额**」（不是“总占用预算”），支持 `全部 / 运行中 / 已暂停` 的 `SegmentedControl` 筛选。
- 策略列表使用 `StrategyRowCard`（固定高 **80px**）：左侧名称/交易对/模式，中部预算·占用·健康度，右侧状态徽章与按状态决定的行内按钮：
  - `draft` / `error`：显示「启动、编辑、详情」；
  - `running` / `starting` 等运行态：显示「暂停、详情」（活跃可平仓状态另显示红色平仓入口）；
  - `stopped` / `expired`：**只显示「详情」，不显示「编辑」按钮**。
  - 前端 `open_edit_for()` 函数本身接受 `draft/stopped/error` 且不预检持仓/挂单，但正常从行按钮只能对 `draft`/`error` 点进编辑；后端对编辑条件另有校验时以后端返回为准。
- **创建/编辑表单（`StrategyWizard`）是单页模态表单，不是五步向导**：没有步骤栈或「下一步」，也没有账户下拉框（账户取当前顶部账户作用域 `context.account_id`）。字段包括策略名称、交易对、模式下拉（`DIRECT` / `GRID` 动态切换参数组）、只读风控预算、DIRECT 方向（多/空）/保证金金额/只读杠杆/自动合约面值与名义金额提示、GRID 区间/格数/单格数量/止损 ATR 倍数，以及非 Agent 策略的止盈模式与距离。强制止损默认开启不可关闭（副标题说明）。底部按钮为「取消」+「创建策略」（编辑时「保存修改」），合约规则就绪且名义金额未超限时才可提交。
- 详情弹窗 `StrategyDetailDialog` 使用 **`QTabWidget`**（不是 `UnderlineTabs`）包含 3 个页签：`参数 / AI 决策（仅限本策略）/ 执行日志`。参数区为分组只读单行输入框（支持选中复制），网格展示网格模式/数量/单格数量/整体止损 ATR 倍数，DIRECT 展示方向/杠杆/止盈模式/固定止盈距离及强制止损状态；数值清理浮点尾差后按普通十进制展示。

### 4.4 交易管理（`trading`）

- 顶部为 **`QTabWidget`**、交易对筛选与刷新按钮，4 个页签文本为 `当前委托 (n)`、`当前持仓 (n)`、`历史订单`、`盈亏分析`（注意 `(n)` 前有空格）。
- **当前持仓**：使用 `PositionRowCard`（高 **80px**），摘要条展示方向徽章、交易对、模式/杠杆与浮动盈亏/收益率；主体展示张数、持仓量(USDT)、保证金、保证金率、开仓均价、标记价、强平价；右侧固定宽度「平仓」危险操作（二次确认）。
- **当前委托**：行内仅「撤单」操作（二次确认）；历史订单只读。
- **盈亏分析**：纵向滚动分析页，包含：
  - 5 张 KPI（已实现盈亏、未实现盈亏——有持仓时才显示、成交笔数、手续费、胜率，已实现盈亏带迷你走势线）；
  - 「累计盈亏趋势（30日）」面积图与「交易对成交占比」环图；
  - 「按交易对」区块：搜索、数据导出、成交与胜率横向对比条及 `SymbolRowCard` 盈亏行卡列表；
  - 「按交易日」区块：`近7天 / 近30天 / 近90天` 分段（默认近30天）、每日盈亏双向柱图与每日汇总表。
- 本页不提供手动开仓下单表单。

## 五、审计模块

审计页高密度 `DataTable` 统一使用 `compact=True`，实际行高为 **28px**（表头 30px），不是旧文档写的 46px。交易、风控与模型配置页底部不重复堆放审计日志表。

### 5.1 交易与风控日志（`trade_logs`，账户级）

- 页头含「问 AI」按钮；一级 `UnderlineTabs`：`交易事件`、`风控事件`。
- **交易事件**：读取 `trade_events` 接口并支持交易对筛选；表格列为时间、类型、交易对、详情、参数。点击第 5 列的「参数」链接按钮通过 `MessageDialog` 弹出展示参数详情（无 `payload` 时按钮禁用），**不是点击整行就地展开面板**。
- **风控事件**：读取 `risk_records` 接口，右上角 `SegmentedControl`（`全部 / 拒单 / 止损`），表格列为时间、类型、状态、策略、交易对、原因。页内审计表均为 `compact=True`（28px）。

### 5.2 模型日志与审计（`ai_logs`，全局级）

3 个 `UnderlineTabs` 并列（决策记录另在 AI Agent 工作台与策略详情查看），页头有「问 AI」：

1. **模型调用**（`/api/ai/logs`）：
   - 上半区紧凑表（28px）列：时间、账户、任务、模型、状态徽章、**`输入 / 输出 Token`（合并为一列）**、耗时；右上角支持按模型与状态筛选。
   - 下半区 Request/Response 检视面板：渲染后默认选中首条过滤记录，点击表格行刷新左右分栏的格式化请求入参与模型返回（含错误信息与 `call_id`），提供「复制 JSON」按钮。
2. **工具调用**：表列只有 6 列——时间、来源、工具、状态、参数摘要（直接转字符串）、错误；当前**没有返回值列，也没有点击行展开完整参数/返回 JSON 的详情面板**（`cellClicked` 只连接在模型调用表上）。
3. **Token 用量**：`SegmentedControl` 切换 `总计 / 模型`、`每天`、`每月`，主体为「外层周期卡片 + 内嵌模型小行卡」（分组头与模型行高均为 **40px**，不是 `DataTable`），展示输入 Token、输出 Token、总 Token 与调用次数。当前「每天」只过滤**当前 UTC 年-月**（汇总条显示本月累计），「每月」只过滤**当前 UTC 年份**（显示本年累计），尚未开放更早历史窗口筛选；点击模型小行可跳回「模型调用」并按该模型过滤。

## 六、配置模块

所有配置页只保留表单与资源管理；全页级保存按钮固定在页头右上角，单卡/单页签保存按钮固定在卡片底部右对齐，字段改动未保存时显示脏标记提示并防止定时刷新覆盖脏表单。

> **未保存保护现状**：当前只实现「未保存」文字提示和刷新不覆盖脏表单，**没有**离开页面或切换页签前统一弹确认框的逻辑。切换主菜单、页内页签或直接切换左侧交易所/供应商条目时不会统一确认，部分切换会直接丢弃未保存编辑。

### 6.1 风控配置（`risk`，账户级）

- **页头右侧操作区**依次有：**`跟随周期：...` 状态徽章**（显示当前账户扫盘周期，风格参数与信号配置页联动）、全局停止状态徽章（`全局停止：正常` / `全局停止：已停止新开仓`，位于右侧操作区而非紧贴左侧标题）、实心红色 `Danger` 按钮 **`全局停止新开仓`**、`重置`、`保存风控配置`。保存风控配置时自动将风格参数记忆回当前周期对应的 `trading_profile`（`enable_trading`、`global_stop`、`stop_loss_enabled`、`max_leverage`、`max_total_position_amount` 等安全底线永不写入方案）。
- 一级 `UnderlineTabs`：**`全局风控`**、**`交易对覆盖`**（无 `(n)` 动态数量后缀，不是“币种覆盖 (n)”）。
- **全局风控页签**：
  - 上半区双卡：
    - 左卡「仓位与限额」：系统交易开关（`enable_trading`，默认关闭）、最大杠杆（只读派生值）、单策略最大名义仓位、总名义额度仓位，以及只读标签「单笔预估止损风险」（`max_position_amount × atr_multiplier × 1.25%` 粗估，不是 `risk_per_trade_pct` 输入项——该配置已删除）。
    - 右卡「止损与止盈」：浅蓝 `AlertBanner`「强制止损 · 由后台服务强制执行」+ `强制开启` 徽章、ATR 三参数（周期下拉仅 `15m/1h/4h`、根数、倍数）、止盈模式（`MANUAL` 固定距离 / `AGENT` AI 决策）与固定止盈距离（USDT）、「兜底止盈」倍数（`×ATR`，`0` 显示“不设兜底”），以及「保本与移动追踪止损」开关和保本触发、手续费缓冲（%）、追踪回撤参数。
  - 下半区紧凑通栏卡「AI 反向研判」：启用开关（UI 标签“允许平仓后反向研判”）、最低置信度、冷却时间（分钟）。
- **交易对覆盖页签**：顶部 `+ 新增覆盖` 按钮 + 表格（显式 `row_height=42`），首列为交易对，覆盖单策略名义上限、ATR 与止盈参数，留空继承账户默认，支持行内清除。

### 6.2 交易所配置（`exchange`，全局级）

- **左侧交易所列表（固定 270px）**：展示交易所名称、连接状态徽章（`已连接 / 未配置密钥 / 未启用 / 模拟盘`）和交易所代码标签（如 `HTX`，**不是 DIRECT/GRID 模式标签**）；选中态浅蓝底 + 左侧 3px 蓝条。
- **右侧主卡片**（`UnderlineTabs`：`下属账户`、`连接配置`）：
  - **下属账户（默认页签）**：卡头 `+ 新增账户`；账户行用 `StructuredRowCard`，展示类型徽章（`合约账户 / 模拟合约账户`）、默认与允许交易徽章、账户模式；非模拟账户本地余额位显示 `—`，模拟账户显示模拟余额。行内操作有 `编辑 / 杠杆 / 切换 / 设为默认 / 删除`；模拟账户另有 `充入金额` 和 **`资金流水`**（打开现金流弹窗）。
  - **连接配置**：内容放在 `CollapsibleCard` 中，默认收起，切到「连接配置」页签时自动展开。字段包括：只读交易所编号、名称、`模拟盘` 是/否下拉、`设为默认交易所` 是/否下拉、API Key（复制）、API Secret（显隐）、交易对 `TagInput` 管理、启用开关，以及折叠的「高级限频与重试」（8 项参数）。**此页没有 REST 地址输入框（保存时 `rest_host` 只从原记录透传），也没有 `DIRECT / GRID` 交易模式多选胶囊**。`测试连接` 与 `删除` 在折叠卡头部，`保存配置` 在底部 footer。

### 6.3 模型配置（`llm`，全局级）

管理供应商连接与模型资源池，不含 Agent 调度或任务模型绑定（任务绑定在 Agent 配置维护）：

- **左侧模型供应商（260px）**：搜索框 + 供应商卡片（名称、`已配置/未配置` 密钥状态徽章、`n 个模型` chip，**卡片不显示默认标记**）；页头右上角提供 `刷新` 与 `+ 新增供应商`。
- **右侧主卡片**（2 个 `UnderlineTabs`）：
  - **模型列表（默认页签）**：卡头 `测试连通` 与 `+ 新增模型`；表格使用紧凑 28px 行高，只列当前供应商下的模型，列为 `模型名称 / 模型标识 / 默认 / 状态 / 操作`（**没有“供应商”列**）；操作有 `编辑 / 测试 / 设为默认（仅非默认行显示）/ 删除`。模型编辑弹窗含「图片视觉」开关（`supports_vision`）等能力配置。
  - **供应商配置**：供应商名称、Base URL、API Key（掩码 + 显隐/复制）、超时秒数、启用开关；底部 `删除供应商` 与 `保存配置`（缺 Key 时顶部展示浅黄提示）。

### 6.4 Agent 配置（`agent_config`，全局级）

页头常驻 `刷新` 按钮，下方 **4 个纯 AI `UnderlineTabs`**：

1. **运行与绑定**（**2 张卡**）：
   - 「调度参数配置」：启用 Agent 开关、分析间隔（秒，默认 300，范围 10～86400）、交易模式（自动选择 / 直接交易 / 网格交易）、每次调用工具上限、监控交易对标签输入（默认 `BTC-USDT`、`ETH-USDT`，至少 1 个且属于交易所可用交易对），右下角 `保存调度配置`。
   - 「任务模型绑定」：**固定包含 5 个基础任务**——行情分析（`market_analysis`）、策略决策与持仓监控（`strategy_decision`）、工具调用（`tool_call`）、对话助手（`chat`）、对话辅助（摘要/标题，`chat_aux`）；并随后端 `register_ai_task()` 注册的扩展任务（例如启用 Intel 后的舆情任务）动态增加下拉行。留空回退全局默认模型；右下角有 `管理模型供应商 →` 与 `保存绑定`。
2. **对话与记忆**（**2 张卡**）：
   - 「对话设置」：每轮工具调用上限、每小时 L3 上限、每日 Token 预算、仅允许本地模型、云端金额脱敏。
   - 「记忆管理」：全局或账户级长期记忆的新增（`memory_dialog.py`）、编辑、启停和删除（运行时持久化在 `sys_config` 的 `chat.memories`）。
3. **提示词与 Skill**：顶部 `SegmentedControl` 切换两个二级视图：
   - 「系统提示词」：左侧提示词条目列表（带运行中与触发方式徽章），右侧支持 `编辑`、`保存覆盖`、`恢复默认`、`组合预览` 与 `复制`（通过 HTTP API 读写后端，不直接 import 后端模板）。
   - 「已安装 Skill」：管理已安装 Skill（版本/风险等级/描述、启用/停用开关、删除），支持导入本地 **`.zip`**，新包默认停用。启用的 Skill 可在 AI Agent 对话输入框中按会话勾选激活。
   - 「市场索引 / 市场」弹窗：默认内置源为 **`skills.sh`（不可删除）**，支持浏览、搜索与一键安装；通过「管理源」可添加 HTTPS `index.json` 索引地址或自定义 GitHub `owner/repo` 并删除自定义源。
4. **工具与 MCP**：
   - 二级胶囊切换 `内置工具` 与 `外部 MCP 服务`。
   - 「内置工具」只读展示内置工具清单及只读/写徽章。
   - 「外部 MCP 服务」可下拉选择 `本地命令（stdio）` 或 `远程 HTTP（Streamable）`（`streamable_http`），填写名称、命令/URL 后「添加工具源」，支持启停、删除与「官方 Registry」浏览添加。
   - **运行时边界**：当前 `ChatRuntime._build_tool_service` 只装配内置工具，尚未把外部 MCP 工具注入对话模型的工具表。

### 6.5 舆情配置（`sentiment_config`，全局级）

复用 `AgentSentimentTab` 独立为菜单页面（`account_scoped = False`）：左侧免费数据源列表，右侧编辑启用开关、采集周期、月度预算上限、完整正文保留天数（默认 3 天）、摘要/快照保留天数（默认 30 天）、API Key 以及 RSS 数据源的 **`RSS 订阅地址` 多行输入框**。

### 6.6 信号配置（`signal_config`，账户级）

独立菜单页面（`account_scoped = True`，`requires_account = True`），作为统一交易方案与扫盘周期的唯一联动入口。页头带模式徽章、「查看信号流水 →」、「刷新」「重置」「保存信号配置」；下方 **3 张卡**：

1. **扫盘与准入参数**：机会引擎模式（`shadow / live / off`）、扫盘周期预设（按周期由短到长排序：`日内 / 波段 / 中长线`，切换自动载入对应 `trading_profile` 并联动同步风控风格参数）、信号有效根数（`1..48`，带按触发周期动态换算的时长提示）、可编辑三层周期 `大势周期 (Trend) / 结构周期 (Structure) / 触发周期 (Trigger)`（可选 `15m / 30m / 1h / 4h / 1d / 1w`，须满足 `触发 < 结构 ≤ 大势`）、最低准入评分（G0）、最低扣费净 RR（G3）、同向并发上限（G11）、前方结构空间（G6）、**单笔以损定仓比例**（`gate_overrides.risk_per_trade_pct`，默认 `1.00%`，`0%` 退回名义上限）。卡片底部含说明提示与 **`恢复当前周期默认`** 按钮；保存后自动记忆回对应周期方案。
2. **启用的入场形态**：勾选 `S1 趋势回踩`、`S2 突破回踩`、`S3 震荡回归`（默认推荐 S1 + S3）。
3. **硬性入场闸门（G0–G12）**：13 项可视化勾选，「应用推荐组合」（默认 9 项：`G0/G1/G2/G3/G4/G5/G6/G9/G11`）与「全选」。

### 6.7 系统设置（`settings`，全局级）

使用 2 个 `UnderlineTabs`：

- **常规偏好**：主题（浅色/深色）、盘口配色方案、涨跌幅与 K 线基准、开机自启（注册 HKCU `Run` 的 Launcher `--no-ui`）、关闭窗口提醒、托盘气泡提示、默认关闭行为（最小化到托盘 / 退出）。默认值分别为浅色、`close_action=background`、`close_prompt=True`、`tray_notify=True`。
- **运行维护**（顶部状态栏点击 `后台服务` / `AI 研判` / `交易执行` 胶囊直达此页签）：
  - 上半区双卡：左卡「运行环境与目录」（版本、数据库路径与大小、数据/日志目录及「打开目录」）；右卡「内存与缓存」（常驻内存占用、手动清理内存与行情缓存）。
  - 下半区「服务状态」紧凑表格（服务 / 状态徽章 / PID / 重启次数 / 错误 / 操作），展示单后台进程及进程内运行时状态信息。

## 七、主题与视觉规范

### 7.1 语义颜色（`styles/tokens.py`）

业务配色原则上使用语义 token（路径为 `desktop/styles/tokens.py`）：深色采用 **Linear 暗黑极简**，浅色采用 **Stripe 浅色极简**，红绿涨跌色（`up` / `down` / `up_soft` / `down_soft`）参考百度股市通调整。21 个 token（含派生浅底色）及色值如下：

| Token | 用途 | 深色主题 (Linear) | 浅色主题 (Stripe) |
|---|---|---|---|
| `bg` | 窗口背景 | `#090A0C` | `#F6F9FC` |
| `surface` | 卡片/表格背景 | `#111215` | `#FFFFFF` |
| `elevated` | 浮层/抽屉/悬停 | `#1C1E23` | `#FFFFFF` |
| `surface_alt` | 次级表面/输入框底 | `#16181C` | `#F8FAFC` |
| `border` | 卡片边框/分割线 | `#1F2127` | `#E3E8EE` |
| `border_strong` | 输入框默认描边/悬停强边框 | `#2E313B` | `#CBD5E1` |
| `row_line` | 表格行底线 | `#181A1F` | `#F1F5F9` |
| `text` | 主文字 | `#F4F5F7` | `#0A2540` |
| `muted` | 次要文字 | `#8A8F98` | `#526071` |
| `accent` | 主操作/选中/Tab 指示线 | `#5E6AD2` | `#635BFF` |
| `accent_hover` | 强调色悬停 | `#6E7BF2` | `#5248E5` |
| `accent_soft` | 强调色浅底 | `#191C2E` | `#F1F0FF` |
| `on_accent` | 强调色上的文字/图标 | `#FFFFFF` | `#FFFFFF` |
| `up` | 上涨/盈利（红涨，参考百度股市通） | `#F54645` | `#EC3434` |
| `up_soft` | 上涨柔和胶囊浅底（派生属性） | `#2E1618` | `#FFF0F0` |
| `down` | 下跌/亏损（绿跌，参考百度股市通） | `#1AC470` | `#00A854` |
| `down_soft` | 下跌柔和胶囊浅底（派生属性） | `#0E281B` | `#ECF9F1` |
| `warning` | 警告/实盘警示 | `#F59E0B` | `#B54708` |
| `warning_soft` | 警告浅底 | `#292010` | `#FFFAEB` |
| `danger` | 危险操作/错误 | `#EF4444` | `#D92D20` |
| `danger_soft` | 错误横幅背景 | `#2B1518` | `#FEF3F2` |

> 聊天相关样式已从 `desktop/styles/styles.py` 拆分至 `desktop/styles/chat_styles.py`，主样式与对话样式共同遵循上述 token。

### 7.2 视觉与密度原则（含代码现状说明）

- **层次**：冷灰页面底 + 圆角卡片（12px 圆角、1px `border`），输入框采用 `border_strong` 描边并在聚焦时切换 `accent` 边框。
- **页签组件分工**：配置页、审计页与行情底部联动面板一级切换用 `UnderlineTabs`（底部 `2px accent` 下划线）；交易管理主区域和策略详情弹窗当前用 `QTabWidget`；工具栏/卡片内二级状态筛选主要用 `SegmentedControl`（机会信号状态筛选例外，用下拉框）。
- **真实行高**：
  - `DataTable` 常量：`ROW_HEIGHT = 34`（表头 32px），`compact=True` 时 `COMPACT_ROW_HEIGHT = 28`（表头 30px）。审计页表格与模型列表均传 `compact=True`，即 **28px**；`Token 用量` 为卡片嵌套行（40px）；风控交易对覆盖表为 `42px`；信号逐币种明细表与杠杆弹窗表为 `36px`。
  - 复合行卡 `StrategyRowCard`、`PositionRowCard`、`SignalRowCard` 固定高均为 **80px**（不是 60px）。通用 `structured_row_card.py` 基类默认 30+50，子类覆盖高度。
  - 数字/金额列右对齐，表头与单元格对齐同步。
- **危险色使用现状**：红涨绿跌下，实心红色 `Danger` 按钮目前用于顶栏全局停止、风控页「全局停止新开仓」以及对话生成中的「停止」按钮（并非只有顶栏一处）；表格行内的「平仓 / 删除」主要使用红色文字链接或描边样式。
- **硬编码颜色例外**：语义 token 是目标规范，但现有代码仍有少量硬编码颜色，例如 `market.py` 的币种徽标色板和个别弹窗边框色、`market_sentiment_panel.py` 的折线色、`ai_model_dialog.py` 的提示文字色。后续重构应逐步收敛到 token。
- **字体**：中文优先 Microsoft YaHei UI / Segoe UI / PingFang SC；数字使用无衬线字体右对齐，金额/价格/数量按 `utils/formatting.py` 的 Decimal 格式化展示。

### 7.3 主题切换与局部 QSS 作用域

- 主题 QSS 不通过 `QApplication.setStyleSheet` 全量下发，而是应用到侧栏、顶栏、当前可见页面与顶层弹窗；弹窗挂在页面下时继承页面样式，挂在主窗口或无父级时在显示阶段补应用当前主题。
- 页面按需懒加载创建；隐藏页面保留旧样式，切回显示前补应用当前主题 QSS，避免主题切换重刷全部已创建控件造成卡顿。
- 切换主题时遮罩先显示静态「正在切换主题…」，主题重绘完成后显示「正在切换中…」并旋转指示器；指示器主色通过 QSS `qproperty-loadingColor` 跟随 `tokens.accent`。

## 八、交互规范

- **危险操作确认现状**：全局停止（仅停止方向）、平仓、撤单、停止策略、切换账户、强制改杠杆、删除高风险资源、退出程序等路径有确认逻辑；但「恢复新开仓」直接执行不确认。确认弹窗的具体组件以各调用点为准（见下方弹窗规范例外）。
- **状态直达与通知**：点击顶栏前三个状态胶囊直达 `系统设置 → 运行维护`，点击 `HTX` 直达 `交易所配置`；点击铃铛通过 Toast 展示最近一次后台错误（无记录提示「暂无新通知」）。
- **未保存提示**：表单脏标记旁显示未保存提示，自动刷新和过期响应不覆盖脏表单；切换页面、页签或左侧列表项**不会统一弹确认**，离开前需用户自行保存（部分切换会丢弃未保存编辑）。
- **快捷键（实际注册情况）**：
  - `F5`：主窗口全局快捷键，调用当前页 `refresh_current(force=True)`；只有 `MarketPage` 实现了 `force_refresh()` 走强制忽略缓存间隔重拉，其余页面走常规 `page.refresh()`，在途请求仍会被基类跳过。
  - `Ctrl+K`：主窗口快捷键，打开并置顶非模态全局 `ChatDrawer`（不是搜索框或页面跳转器）。
  - `Esc`：**主窗口没有全局 `Esc` 快捷键**。普通 `QDialog` 使用 Qt 默认拒绝/关闭行为；当聊天输入框聚焦时优先处理 `Esc`：若斜杠/Skill 候选浮层打开则先关闭浮层，否则消费该按键——仅在正在生成回复时触发停止生成，空闲时不会冒泡关闭外层抽屉或弹窗。
- **关闭与托盘**：
  - `sys_config` 键：`ui.close_action`（默认 `background`）、`ui.close_prompt`（默认 `True`）、`ui.tray_notify`（默认 `True`）。
  - 选择最小化到托盘且托盘可见时，只隐藏主窗口，后台服务继续运行。若托盘不可用/不可见则回退为退出。
  - 选择「退出」或托盘菜单「退出程序」会请求后端 `POST /api/shutdown` 停止后台服务并退出桌面 UI。勾选「不再提醒」后按保存的默认动作直接执行（若保存动作为 `exit` 则不再弹确认）；托盘菜单主动点「退出程序」始终经确认。
  - 托盘使用静态应用图标（`app_icon.ico/png`），单击或双击恢复主窗口；菜单提供「显示主窗口」和「退出程序」。**托盘图标颜色不随系统健康状态变化**，健康状态看侧栏状态灯与顶栏状态胶囊。
- **弹窗规范与已知例外**：通用错误与确认原则上使用 `MessageDialog` / `confirm` 与 `format_api_error`。当前已知直接使用 Qt 原生弹窗的例外：AI Agent 对话「清除历史」使用 `QMessageBox.question`，实盘自动确认和会话重命名使用 `QInputDialog`；后续宜收敛到统一弹窗组件。

## 九、UI 代码结构

真实目录采用 Vue 风格的 `main.py + api + stores + layouts + components + styles + utils + views` 组织（旧 `theme/`、`widgets/`、`viewmodels/`、`services/`、`charts/` 顶层目录均已不存在）：

```text
desktop/                                          # src/astra_trade/desktop（省略各级 __init__.py）
├── main.py                                       # QApplication/Fusion、启动页、主题初始化、创建主窗口
├── api/                                          # HTTP / WebSocket 客户端（原 services/ 位置）
│   ├── api_client.py                             # BackendApiClient（REST）
│   ├── api_task.py                               # ApiTask 后台任务封装
│   ├── chat_api.py                               # ChatApiClient（/api/chat/*）
│   ├── chat_ws.py                                # ChatWebSocketThread（/ws/chat）
│   ├── market_ws.py                              # MarketWebSocketThread
│   └── status_ws.py                              # StatusWebSocketThread
├── assets/
│   ├── app_icon.ico
│   └── app_icon.png
├── layouts/
│   ├── main_window.py                            # create_main_window、15 页懒加载注册、顶栏/托盘/快捷键接线
│   ├── startup_loading.py                        # AstraSplashScreen 启动页
│   └── tray.py                                   # install_tray（静态应用图标）
├── stores/
│   └── context.py                                # DesktopContext、账户作用域、异步任务与 UI 设置解析
├── styles/
│   ├── tokens.py                                 # ThemeTokens、DARK_TOKENS、LIGHT_TOKENS（19 个 token）
│   ├── styles.py                                 # build_stylesheet(QSS)
│   ├── theme_manager.py                          # DEFAULT_THEME="light"、ThemeManager、局部发布与 QSS 缓存
│   ├── icons.py                                  # 线性图标与 Logo
│   ├── app_icon.py                               # 图标加载、标题栏明暗、AppUserModelID
│   └── assets.py
├── utils/
│   ├── labels.py                                 # 枚举、状态胶囊名称、动作中文映射
│   ├── formatting.py                             # Decimal / 价格 / 百分比 / 时间格式化
│   ├── event_format.py                           # 事件分类、摘要与参数文本
│   ├── error_formatter.py                        # format_api_error 等错误文案
│   └── wheel_guard.py                            # 鼠标滚轮误改表单控件防护
├── components/
│   ├── common/                                   # 通用组件（UnderlineTabs、SegmentedControl、DataTable 等）
│   │   ├── data_table.py                         # ROW_HEIGHT=34、COMPACT_ROW_HEIGHT=28
│   │   ├── underline_tabs.py / segmented_control.py
│   │   ├── panel.py / collapsible_card.py / kpi_card.py / summary_card.py
│   │   ├── structured_row_card.py / master_list.py / inline_actions.py
│   │   ├── forms.py / combo.py / chip_group.py / tag_input.py
│   │   ├── alert_banner.py / status_badge.py / status_dot.py
│   │   ├── empty_state.py / loading.py / event_log.py / event_params.py
│   │   └── message_dialog.py / confirm_dialog.py / toast.py
│   ├── layout/
│   │   ├── sidebar.py                            # 4 组 15 项导航、236/64px 折叠、版本号与状态灯
│   │   ├── top_status_bar.py                     # 64px 顶栏、状态胶囊、环境徽章、账户选择、全局停止/恢复
│   │   └── close_dialog.py                       # CloseDialog / CloseDecision
│   ├── trading/
│   │   ├── strategy_row_card.py                  # StrategyRowCard（80px）
│   │   ├── position_row_card.py                  # PositionRowCard（80px）
│   │   ├── signal_row_card.py                    # SignalRowCard（80px）
│   │   ├── symbol_row_card.py
│   │   └── market_row.py / depth_panel.py / trade_panel.py
│   ├── charts/
│   │   ├── plot.py                               # PriceAxis / TimeAxis / Crosshair / style_plot
│   │   ├── market_chart.py                       # MarketChart 与内部 Candles、成交量、均线、十字线
│   │   ├── countdown.py                          # 收线倒计时与周期秒数工具
│   │   └── pnl_charts.py                         # 盈亏面积图、占比环图、双向柱图
│   └── chat/
│       ├── chat_view.py                          # ChatView（流式节流、顶栏、消息列表）
│       ├── chat_input.py                         # 权限三档、模型/思考强度、Skill、附件、Enter/Esc 处理
│       ├── message_bubble.py                     # 消息气泡与流式内容
│       ├── cards.py                              # 研判报告、工具、表格、导出卡片
│       ├── action_card.py                        # 写提案确认卡
│       ├── markdown_renderer.py                  # Markdown -> Qt RichText
│       ├── chat_drawer.py                        # ChatDrawer（Ctrl+K 非模态抽屉，默认 520×680）
│       └── ask_ai.py                             # make_ask_ai_button（页头「问 AI」）
└── views/
    ├── base.py                                   # BasePage（account_scoped / requires_account / 主题延后刷新）
    ├── overview/
    │   ├── dashboard/dashboard.py                # DashboardPage
    │   └── market/
    │       ├── market.py                         # MarketPage、KlineSessionDialog、周期/请求根数
    │       └── market_sentiment_panel.py         # 舆情与简报 / 衍生品情绪 / 实时动态流
    ├── trading/
    │   ├── signals/signals.py                    # SignalsPage 与闸门明细弹窗
    │   ├── ai_agent/ai_agent.py                  # AiAgentPage（自动研判流 + 多会话 ChatView）
    │   ├── strategy/
    │   │   ├── strategy.py                       # StrategyPage
    │   │   ├── strategy_detail.py                # StrategyDetailDialog（QTabWidget 3 页）
    │   │   └── strategy_wizard.py                # StrategyWizard（单页表单）
    │   └── trading/trading.py                    # TradingPage（QTabWidget 4 页）
    ├── audit/
    │   ├── trade_logs/trade_logs.py              # TradeLogsPage
    │   └── ai_logs/ai_logs.py                    # AiLogsPage
    └── config/
        ├── exchange/
        │   ├── exchange.py                       # ExchangePage
        │   ├── exchange_account_dialog.py / account_leverage_dialog.py / cash_flow_dialog.py
        ├── llm/
        │   ├── llm.py                            # LlmPage（主窗口实际接线）
        │   ├── ai_provider_dialog.py / ai_model_dialog.py（含图片视觉开关）/ ai_model_logs_dialog.py
        │   └── ai.py                             # 旧 AI 聚合页类（文件存在，但 MainWindow 未导入挂载）
        ├── agent_config/
        │   ├── agent_config.py                   # AgentConfigPage（4 纯 AI 主签：运行与绑定 / 对话与记忆 / 提示词与 Skill / 工具与 MCP）
        │   ├── agent_sentiment_tab.py            # 舆情数据源配置子视图（被独立舆情配置页复用）
        │   ├── advanced_gates_dialog.py          # 共享闸门/形态常量与高级闸门弹窗
        │   ├── market_dialogs.py                 # Skill 市场/源管理、官方 MCP Registry 弹窗
        │   └── memory_dialog.py                  # 长期记忆新增/编辑弹窗
        ├── sentiment_config/
        │   └── sentiment_config.py               # SentimentConfigPage（全局级独立舆情配置页）
        ├── signal_config/
        │   └── signal_config.py                  # SignalConfigPage（账户级独立信号配置页）
        ├── risk/
        │   ├── risk.py                           # RiskPage
        │   └── risk_override_dialog.py
        └── settings/
            └── settings.py                       # SettingsPage（常规偏好 / 运行维护）
```

### 边界约束

- UI 只通过后台服务的 HTTP / WebSocket 网关访问业务数据，不直接访问业务 SQLite 或交易所 API（桌面启动会读取 `backend.token` 用于认证，并在导出文件对话框中把导出文件写到用户选择的本机路径）。
- **架构依赖门禁**（`tests/architecture/test_import_boundaries.py`）：`desktop` 内部可相互依赖，跨顶层包**仅可依赖 `common`**（含 `common.domain`、`common.contracts`、`common.utils` 等），**严禁 import 任何 `backend` 模块（包括 `backend.modules.agent.prompts`）或 `launcher`**；`launcher` 仅可依赖 `common` 与 `desktop`。
- 枚举编码在 `utils/labels.py` 统一映射为中文展示，存储与 API 请求体保留英文编码（旧 `viewmodels/labels.py` 路径已废弃）。
- 错误提示与确认弹窗原则上使用 `MessageDialog`、`confirm/error` 与 `format_api_error`；原生弹窗例外见第八节末尾。

## 十、启动页

- 窗口规格：`580 × 300` 无边框透明居中窗口，内含 `540 × 260` 深蓝黑渐变圆角主卡片（圆角 `_CARD_RADIUS=16`）与右侧低透明度网格/K 线装饰。
- 状态胶囊实际显示中文标签：**`后台服务`**（内部 key `backend`）、**`AI 研判`**（`agent`）、**`交易执行`**（`worker`）（不是英文 `Core Engine / AI Agent / Trading Worker`），支持 `pending / loading / ready` 与脉冲动效；单 `QTimer`（16ms）驱动平滑进度条。
- 关闭时机：组件本身支持三个状态全 `ready` 后自动进入退场淡出；桌面独立入口（`desktop/main.py`）在窗口构建完成后直接调用 `finish_and_close()`，该方法会把三个显示状态强制置为 `ready` 再淡出打开主窗口（并非独立入口等待真实后端模块全部 ready）。
- 打包：PyInstaller spec（`packaging/astra_trade.spec` 与开发包 spec）包含 `desktop/assets` 图标资源与多尺寸 `app_icon.ico`，源目录为 `src/astra_trade/desktop/assets`；Launcher 拉起桌面子进程时通过环境变量 `ASTRA_SKIP_SPLASH=1` 避免重复展示启动页。

## 十一、对话扩展边界与后续规划

对话工作台 UI、全局抽屉、三档权限 UI、提案卡、Skill 导入/市场管理、外部 MCP 工具源管理与 Registry 弹窗、记忆管理卡片均已落地，具体界面规则已合并写入上文 4.2、6.4 和第八节，不再重复维护两份清单。后端对话接口、存储与权限接线的真实状态（含外部 MCP 未注入对话工具表、`chat_action` 仅存内存等）见《设计文档》第十五章。

**暂不实现 / 后续按需规划**（以代码现状核对）：

- **T21（暂缓）**：自定义 HTTP / OpenAPI 外部工具适配器、对外只读 MCP Server。
- **T22 其余项（暂缓）**：跨会话本地知识库 RAG（现有的是会话内文档分块检索和简单长期记忆列表，不是跨会话向量知识库）、外部消息推送通道（飞书/企微/Telegram/邮件）与 Playwright JS 渲染抓取（仓库未集成 Playwright）。
  - **已从 T22 移除**：「多模态看图」已实现——聊天输入支持图片选择/拖拽/粘贴，模型开启 `supports_vision` 后后端构造 OpenAI `image_url` base64 消息，未开启视觉的模型会明确提示能力未开启。
- **外部 MCP 对话调用闭环**：管理端与适配器已有，待把外部工具注册进 `ChatRuntime` 工具表并接入实际权限判定。
- **国际化**：当前无多语言资源接线，后续如需支持英文需引入翻译机制并替换硬编码中文文案。

需求与专项设计文档见：

- [AI Agent对话模式设计.md](../demand/AI%20Agent对话模式设计.md) 与 [开发计划](../demand/AI%20Agent对话模式开发计划.md)（注意专项设计中的规划项以本文及代码实际接线状态核对）
- [二期架构演进与舆情接入设计.md](../demand/二期架构演进与舆情接入设计.md)
- [波段机会发现系统改造设计.md](../demand/波段机会发现系统改造设计.md)
- [双进程与模块化重构计划.md](../demand/双进程与模块化重构计划.md)
