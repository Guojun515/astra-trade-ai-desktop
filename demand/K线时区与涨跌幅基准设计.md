# AstraTrade AI — 涨跌幅与 K 线开盘时间（UTC / UTC+8 / 24h）设计方案

> **目标**：支持用户在系统内自由切换 **「24 小时制」**、**「UTC 00:00」**、**「UTC+8 00:00」** 三种时间基准，统一驱动行情中心涨跌幅展示、K 线图开盘/收盘切分，以及多周期扫盘引擎（`1d` 趋势过滤与收盘调度）。

---

## 一、三档模式业务语义定义

| 模式枚举值 | 界面名称 | 涨跌幅计算基准（`change_percent`） | 日线 K 线切分（`1d`） | 波段日线收盘时刻（北京时间） |
| :--- | :--- | :--- | :--- | :---: |
| `rolling_24h` | **24 小时制** | 当前最新价 vs 过去 24 小时前价格（交易所 24h Ticker 或 24 根前 `1h` 开盘价） | **UTC 00:00** | `08:00:20` |
| `utc_0` | **UTC 00:00** | 当前最新价 vs 当日 `UTC 00:00` 日线开盘价 | **UTC 00:00** | `08:00:20` |
| `utc_8` | **UTC+8 00:00** | 当前最新价 vs 当日 `UTC+8 00:00` 日线开盘价 | **UTC+8 00:00** | `00:00:20` |

> **周期影响说明**：
> - `1m / 5m / 15m / 30m / 1h / 4h`：由于 `8h` 可被 `4h` 及以下所有周期整除，**K 线切分边界在 UTC+0 与 UTC+8 下完全一致**，仅横轴时间标签按用户选定/本地时区展示。
> - `1d`（及 `12h / 1w`）：K 线开盘价、收盘价、最高/最低价与成交量会因 `UTC 00:00` 与 `UTC+8 00:00` 而不同，进而影响日线 `EMA50` 与涨跌幅。

---

## 二、核心技术架构：单一事实源 + `1h` 确定性重采样

### 2.1 存储层原则（不分裂数据库）
- **禁止**在 `market_kline` 表里按时区存多套 `1d` 数据（会造成缓存污染与缺口回源冲突）。
- **底层统一**：`market_kline` 中的 `1h`（`60min`）作为标准小时级事实源；HTX 原生返回的 `1d`（默认东八区 `UTC+8`）仅在 `utc_8` 模式下直接复用，其它模式统一由 `1h` K 线无损聚合生成。

### 2.2 零未来函数日线聚合算法（`resample_daily_from_1h`）
由于 `UTC 00:00`（`offset = 0h`）和 `UTC+8 00:00`（`offset = 8h`）均为 `1h`（`3,600,000 ms`）的整数倍，可按严格时间桶聚合：

1. 设 `DAY_MS = 86_400_000`，`offset_ms = 8 * 3_600_000`（`utc_8`）或 `0`（`utc_0` / `rolling_24h`）。
2. 对每根 `1h` K 线，计算所属日线桶开盘时间戳（UTC 毫秒）：
   $$\text{day\_open\_ms} = \left\lfloor \frac{\text{open\_time\_ms} + \text{offset\_ms}}{\text{DAY\_MS}} \right\rfloor \times \text{DAY\_MS} - \text{offset\_ms}$$
3. 同一 `day_open_ms` 桶内按 `open_time_ms` 升序聚合：
   - `open` = 首根 `1h` 的 `open`
   - `high` = `max(high)`
   - `low` = `min(low)`
   - `close` = 末根 `1h` 的 `close`
   - `volume` = `sum(volume)`
   - `closed` = `day_open_ms + DAY_MS <= now_ms`（严格保证未到新日线收盘时刻时 `closed=False`，绝不引入未来函数）
4. **回源深度要求**：若前端或扫描器请求 `N` 根 `1d` K 线（例如 `SetupScanner` 需 `220` 根算 `EMA200`，或图表显示 `120` 根），底层拉取 `min(N * 24 + 24, max_limit)` 根 `1h` K 线进行聚合（HTX 单次最大 `2000` 根 `1h` 可覆盖约 `83` 天；更长历史由 `market_kline` 本地库分段补齐回读）。

### 2.3 实时涨跌幅计算口径（`compute_session_change_pct`）
- **`rolling_24h`**：直接沿用交易所 `ticker.change_percent_24h`（或当前价与 `now_ms - 86_400_000` 处 `1h` 收盘价对比）。
- **`utc_0` / `utc_8`**：
  - 取当前时刻所在日线桶 `current_day_open_ms` 对应的开盘价 `day_open`（即该日线首根 `1h` 的 `open`）。
  - $\text{change\_pct} = \frac{\text{last\_price} - \text{day\_open}}{\text{day\_open}} \times 100$
  - 当实时 Ticker 推送到达 `MarketPage` / `ExchangeMarket` 时，内存缓存各币种当日 `day_open`，实现**毫秒级实时按 UTC 00:00 / UTC+8 00:00 刷新涨跌幅**，不额外增加 REST 请求。

---

## 三、对扫盘引擎与风控指标的影响对齐

### 3.1 图表与量化扫描同口径（关键约束）
- **配置统一**：`kline_timezone_mode` 作为全局配置存入 `sys_config`（键 `market.kline_session_mode`，默认 `utc_8` 保持与当前 HTX 默认行为兼容，可选 `rolling_24h` / `utc_0` / `utc_8`）。
- **行情与信号一致**：`ExchangeMarket` / `TradingAccountService.get_kline()` 读取该配置输出对应时区的 `1d` K 线，确保**行情中心 K 线图**与**后台 `SetupScanner` 日线 `EMA50` 趋势过滤**完全一致。

### 3.2 `BarCloseScheduler` 收盘偏移支持
- 现有 `next_bar_close_ms(now_ms, step_ms, delay_ms)` 与 `due_symbols_at(...)` 默认按 `now_ms // step_ms`（即 `UTC 00:00` 对齐）计算边界。
- 当 `trigger_tf` 为 `1d`（如 `position` 中长线预设）且模式为 `utc_8` 时，需传入 `offset_ms = 8 * 3_600_000`：
  $$\text{latest\_boundary} = \left\lfloor \frac{\text{now\_ms} + \text{offset\_ms}}{\text{step\_ms}} \right\rfloor \times \text{step\_ms} - \text{offset\_ms}$$
- 这样在 `utc_8` 模式下，`position` 预设会在北京时间 `00:00:20` 触发日线扫描；而在 `utc_0` / `rolling_24h` 模式下会在北京时间 `08:00:20` 触发。

### 3.3 缓存失效处理
- 用户切换 `market.kline_session_mode` 保存后：
  1. Supervisor 通知 Worker 刷新内存日线 `day_open` 缓存；
  2. 通知 Agent 清空 `SetupScanner._frame_cache` 中的 `1d` 缓存条目；
  3. 通过 WebSocket 广播 `ui_settings_updated`，桌面端行情中心立即重拉当前 K 线与行情列表涨跌幅。

---

## 四、各端改动清单（后续排期参考）

| 模块 | 改动内容 |
| :--- | :--- |
| **公共库 (`libs/market/`)** | 新增 `kline_session.py`（`KlineSessionMode` 枚举、`resample_daily_from_1h()`、`day_bucket_open_ms()`、`compute_session_change_pct()`）。 |
| **调度器 (`apps/agent/scanner/scheduler.py`)** | `next_bar_close_ms()` 与 `due_symbols_at()` 支持可选 `offset_ms` 参数，兼容 `1d` 在 `UTC+8` 下的 `00:00` 收盘触发。 |
| **交易所/行情服务 (`libs/exchange/market.py`, `apps/worker/`)** | 根据 `market.kline_session_mode` 聚合 `1d` K 线并计算对应口径的 `change_percent`；新增内存 `day_open` 缓存。 |
| **Supervisor API (`apps/supervisor/api.py`)** | 在 `GET/PUT /api/ui/settings` 中增加 `kline_session_mode` 字段校验与持久化，变更时联动清理 Worker/Agent 缓存。 |
| **桌面端 UI (`apps/desktop/`)** | 1. **系统设置 → 常规设置** 新增「涨跌幅与 K 线开盘时间」选择器（支持三张说明卡片样式或下拉+说明）；<br>2. **行情中心** 顶栏增加快捷切换入口（弹出同款三选一卡片弹窗），K 线横轴标注当前基准（`UTC` / `UTC+8`）。 |
| **测试 (`tests/unit/`)** | 1. 验证 `1h → 1d` 在 `utc_0` 与 `utc_8` 下的 OHLCV 聚合与零未来函数 `closed` 判定；<br>2. 验证 `rolling_24h` / `utc_0` / `utc_8` 三种涨跌幅数值；<br>3. 验证 `1d` 调度边界在 `offset_ms = +8h` 时准确落在 `00:00:20 CST`。 |
