# HTX 接口说明

本文记录 AstraTrade AI 对接 HTX USDT 本位永续合约时使用的接口、签名、数据解析与本地客户端约束。代码位于：

- `src/astra_trade/backend/modules/exchange/adapters/htx/`：`client/`（`HtxRestClient`、`HtxWebSocketClient`）、`trading/`（`HtxPerpAdapter`、`HtxLiveTradingProvider` 等上层适配）、`market/`（公共行情门面）、`common/`（签名、限频、模型、合约精度、错误类型与配置）。
- 本地模拟撮合位于 `src/astra_trade/backend/modules/exchange/adapters/simulated/`，**不是**调用 HTX 私有接口的模拟盘客户端。

> **口径说明**：REST/WS 端点、官方配额和推送频率描述的是代码所依据的 HTX 协议约定；本文以当前仓库代码实际发出的请求、解析模型与本地校验为准，不代表对 HTX 线上最新协议做了实时联网验证。下文明确定义“低层 `HtxRestClient` 方法覆盖”与“上层 `HtxPerpAdapter` / 业务链路实际调用”的区别。

## 1. 接口版本与分层边界

升级账户（`asset_mode = 1 / 2`）的账户与交易使用 **V5 私有接口**；行情使用公共接口：

- `GET /linear-swap-api/v1/swap_contract_info`：合约规则；
- `GET /linear-swap-ex/market/detail/merged`：单个 24h 行情快照；
- `GET /linear-swap-ex/market/detail/batch_merged`：批量/全市场 24h 行情快照；
- `GET /linear-swap-ex/market/history/kline`：历史 K 线；
- `GET /linear-swap-api/v1/swap_elite_account_ratio` 与 `swap_elite_position_ratio`：精英账户/持仓多空比。

> V5 无 K 线、Ticker 或合约规则公共接口，因此行情规则与 K 线/Ticker 走旧版公共接口。客户端本身**不会先查询或校验账户 `asset_mode` 是否为 1/2** 再调用 V5 方法；`asset_mode=0` 时能否调用成功由服务端决定。

分层约定：

- `HtxRestClient` 提供低层签名、限频、重试和接口方法，部分高级方法（如批量撤单、DMS、风险限额、设置资产模式）只在低层可用。
- `HtxPerpAdapter` 实现业务交易端口（下单、单笔撤单、查单、未完成订单自动翻页、成交回退查询、持仓、余额、杠杆等），并施加额外规则（例如市价单强制 `price_match="opponent"`）。
- 上层常规平仓（`TradingEngine.close_position`）通过构造普通 `place_order(reduce_only=True)` 完成，**不调用**低层 `POST /v5/trade/position` 的 `close_position` 方法。

## 2. 域名、配置优先级与环境变量

### 2.1 默认地址

| 用途 | 默认地址 | 环境变量 |
| --- | --- | --- |
| REST 根地址（私有 V5、公共 V5 和旧版公共行情 REST 全部共用 `_url(path)`） | `https://api.btcgateway.pro` | `ASTRA_HTX_REST_HOST` |
| 公共行情 WebSocket | `wss://api.btcgateway.pro/linear-swap-ws` | `ASTRA_HTX_WS_PUBLIC_URL` |
| 私有 V5 WebSocket | `wss://api.btcgateway.pro/ws/v5/notification` | `ASTRA_HTX_WS_PRIVATE_URL` |

覆盖优先级与作用范围：

- `Settings` 使用 `env_prefix="ASTRA_"`，读取环境变量 > `.env` > 默认值，`extra="ignore"`，`get_settings()` 有进程内缓存（修改环境变量后需重启进程或清理缓存）。
- **正常账户装配走 `build_htx_config`**：`exchange_info` 表中**非空**的 `rest_host`、`ws_public_url`、`ws_private_url` 优先于 `ASTRA_HTX_*` 环境变量；留空时才回退环境变量/默认值。账户非空 `margin_mode` / `position_mode` 同理优先于环境变量。
- **公共行情 WS 总线现状**：生产公共行情流默认直接构造 `HtxWebSocketClient(private=False)`，从全局 `Settings.htx_ws_public_url` 取 URL；数据库 `exchange_info.ws_public_url` 虽进入 `HtxConfig`，但当前公共 WS 总线不读它。
- `rest_host` 应配置为**源站根地址**（如 `https://api.btcgateway.pro`），不要附加额外 base path：代码直接用 `rest_host.rstrip("/") + path` 拼 URL，而签名串中的 host 取 `hostname`（不含端口）、path 用固定接口路径。

### 2.2 环境变量与 DB 参数来源对照

| 环境变量 | 默认值 | 正常账户（DB 装配）路径是否生效 |
| --- | --- | --- |
| `ASTRA_HTX_REST_HOST` | `https://api.btcgateway.pro` | DB `rest_host` 为空时生效 |
| `ASTRA_HTX_WS_PUBLIC_URL` | `wss://api.btcgateway.pro/linear-swap-ws` | 公共 WS 总线直接读全局 Settings；REST 以外的私有 `HtxConfig` 仅透传该字段 |
| `ASTRA_HTX_WS_PRIVATE_URL` | `wss://api.btcgateway.pro/ws/v5/notification` | DB 值为空时生效；私有 WS 鉴权签名 host/path 也从最终 URL 解析 |
| `ASTRA_HTX_MARGIN_MODE` | `cross` | 账户 `margin_mode` 为空时回退（通常默认已是 `cross`） |
| `ASTRA_HTX_POSITION_MODE` | `single_side` | 账户 `position_mode` 为空时回退 |
| `ASTRA_HTX_DEMO` | `false` | 只影响 `HtxConfig.from_settings()`、无默认账户状态摘要和占位配置；正常账户取 `exchange_info.demo` |
| `ASTRA_HTX_REQUEST_TIMEOUT_SECONDS` | `10.0` | 正常账户取 `exchange_info.request_timeout_seconds`（默认也是 10.0）；环境变量只直接影响 `from_settings()` |
| `ASTRA_HTX_RATE_LIMIT_ENABLED` | `true` | 正常账户取 `exchange_info.rate_limit_enabled` |
| `ASTRA_HTX_READ_RATE_LIMIT` / `TRADE_RATE_LIMIT` / `PUBLIC_RATE_LIMIT` | `72` / `72` / `240` | 正常账户取 `exchange_info` 同义字段 |
| `ASTRA_HTX_RATE_LIMIT_PERIOD_SECONDS` | `3.0` | 正常账户取 `exchange_info.rate_limit_period_seconds` |
| `ASTRA_HTX_MAX_RETRIES` / `RETRY_BACKOFF_SECONDS` | `2` / `0.5` | 正常账户取 `exchange_info.max_retries` / `retry_backoff_seconds` |

**凭证与开关不从环境变量读取**：`ASTRA_HTX_API_KEY`、`ASTRA_HTX_API_SECRET`、`ASTRA_HTX_TRADING_ENABLED` 都不是 `Settings` 字段（会被 `extra="ignore"` 忽略）。直接 `HtxRestClient()` 走 `from_settings()` 时凭证为空、`trading_enabled=False`。HTTP 客户端默认 `trust_env=False`（不继承系统代理环境变量），默认超时 10s，请求头含 `Accept: application/json`、`User-Agent: AstraTrade/0.1`（有 JSON Body 时加 `Content-Type: application/json`）。

## 3. V5 私有 REST 签名

V5 私有接口使用查询串签名：

| 基础鉴权参数 | 值 |
| --- | --- |
| `AccessKeyId` | API Key |
| `SignatureMethod` | `HmacSHA256` |
| `SignatureVersion` | `"2"` |
| `Timestamp` | UTC 时间，格式 `YYYY-MM-DDTHH:MM:SS`（无时区后缀） |

签名原文四行：

```text
METHOD\n
lowercase(hostname)\n
path\n
URL 编码并按参数名排序的查询串
```

编码与参数规则：

- 参数键排序；使用 `urllib.parse.quote(str(value), safe="")` 做 UTF-8 百分号编码，空格编码为 `%20`。
- `None` 参数被忽略；布尔值转小写 `"true"`/`"false"`；`Decimal` 转普通十进制避免科学计数法；列表/元组先用逗号拼接再编码。
- 签名算法为 `Base64(HMAC-SHA256(secret, payload))`，URL 安全与否不做额外处理（标准 Base64）。

`GET` 与 `POST` 的查询串差异：

- **`GET`**：业务参数与 4 个基础鉴权参数一起参与签名，最终 URL 查询串包含业务参数 + 4 个基础鉴权参数 + `Signature`。
- **`POST`**：签名计算只包含 **4 个基础鉴权参数**（业务参数不参与签名，放紧凑 JSON Body）；**实际发送的 URL 查询串包含 4 个基础参数和算出的 `Signature`，共 5 个鉴权参数**。

> 部分测试辅助函数会先 `pop("Signature")` 再断言“查询串 4 个参数”，那不代表线上请求不带 `Signature`。

## 4. V5 私有 REST 接口（`HtxRestClient` 覆盖范围）

以下表格只列客户端**已实现**的端点；未实现端点见 4.4 节。除非特别说明，接口模型都解析 `data` 字段。

### 4.1 账户

| 方法 | 路径 | 客户端方法与说明 |
| --- | --- | --- |
| GET | `/v5/account/asset_mode` | `get_asset_mode()`，解析响应 `asset_mode` |
| POST | `/v5/account/asset_mode` | `set_asset_mode(mode)`，Body `{"assets_mode": 0/1/2}`；设置响应解析字段为 **`assets_mode`**（与 GET 不同） |
| GET | `/v5/account/balance` | `get_balance()`，解析统一账户余额 |

资产模式：`0` = 单币种旧模式，`1` = 多币种，`2` = 单币种新模式。代码提供 `set_asset_mode` 方法但**没有业务自动调用方**，不会自动修改资产模式。

余额原始字段与 `HtxAccountBalance` / `HtxBalanceDetail` 模型映射：

- 模型顶层字段：`state`、`equity`、`available_margin`、`profit_unreal`、`initial_margin`、`maintenance_margin`、`created_time`、`updated_time`、`details`；原始字段 `maintenance_margin_rate`、`voucher_value` **未存为模型属性**。余额模型不保存 `raw` 字典。
- `details[]` 模型字段：`currency`、`equity`、`available`、`withdraw_available`、`profit_unreal`、`initial_margin`、`maintenance_margin`、`isolated_equity`；原始 `isolated_available`、`isolated_profit_unreal` 未建模。
- **本地 USDT 明细兜底**：当顶层 `equity` / `available_margin` / `profit_unreal` / `initial_margin` / `maintenance_margin` 为 `0` 且存在 USDT 明细时，会用 USDT 明细值修正（其中 `equity` 取 `usdt.equity + usdt.isolated_equity`）。
- **上层可用保证金口径**：`HtxPerpAdapter.get_balance()` 的可用余额不用 `available_margin`，而用 `free_margin() = max(equity - initial_margin, 0)`（代码注释说明实测持仓后 `available_margin` 可能等于权益而高估可用资金）。

### 4.2 持仓与杠杆/模式/风险限额

| 方法 | 路径 | 客户端方法与说明 |
| --- | --- | --- |
| GET | `/v5/trade/position/opens` | `get_positions(contract_code=None)`，当前持仓 |
| POST | `/v5/trade/position` | 低层 `close_position()`：市价全平指定方向持仓；Body 含 `contract_code`、默认 `margin_mode`、默认 `position_side="both"`、可选 `client_order_id`（不发 `side/volume/type`）。上层常规平仓不调用此方法 |
| GET | `/v5/position/lever` | 查询杠杆，可选 `contract_code` / `margin_mode` / `position_side`；可用档位响应字段为单数 `available_lever`（兼容逗号字符串或数组） |
| POST | `/v5/position/lever` | `set_leverage`：`lever_rate` 为 `>0` 整数，`margin_mode` 默认取配置（`cross`），`position_side` 可省略 |
| GET | `/v5/position/mode` | `get_position_mode()`，响应字段 `position_mode` |
| POST | `/v5/position/mode` | `set_position_mode`：设置 `single_side`（单边）或 `dual_side`（双向） |
| GET | `/v5/position/risk/limit` | 当前风险限额；模型含 `max_lever`、`maintenance_margin_rate`、`max_volume`、`min_volume`、`volume_unit` 等 |
| GET | `/v5/position/risk/limit_tier` | 风险限额档位；位置参数 `contract_code` 必填，`margin_mode` 可选 |

持仓关键原始/模型字段：`contract_code`、`position_side`、`direction`、`margin_mode`、`open_avg_price`、`volume`、`available`、`lever_rate`、`liquidation_price`、`initial_margin`、`maintenance_margin`、`profit_unreal`、`profit_rate`、`margin_rate`、`last_price`、`mark_price`、`state`。

### 4.3 订单与成交

| 方法 | 路径 | 客户端方法与说明 |
| --- | --- | --- |
| POST | `/v5/trade/order` | `place_order(...)` 下单（受交易开关保护） |
| GET | `/v5/trade/order` | `get_order(contract_code, order_id=None, client_order_id=None, ...)`：两种 ID 至少传一个；`margin_mode` 可选 |
| GET | `/v5/trade/order/opens` | 低层 `get_open_orders` 仅拉单页；自动翻页只在上层 `HtxPerpAdapter.get_open_orders` 实现（见下文） |
| GET | `/v5/trade/order/history` | 历史订单：`contract_code` 必填；`margin_mode` 不传时客户端补 `config.margin_mode`（默认 `cross`），线上请求始终携带；不自动翻页 |
| GET | `/v5/trade/order/details` | 订单及成交明细（官方约束最近 3 天，本地不校验时间窗）：`data` 兼容 dict 或 list（list 取首条），空数据抛 `HtxProtocolError`；不自动翻页 |
| POST | `/v5/trade/cancel_order` | 单笔撤单：Body `contract_code` + `order_id` 或 `client_order_id` 至少一个 |
| POST | `/v5/trade/cancel_batch_orders` | 批量撤单：`contract_code` 必填，`order_ids`/`client_order_ids` 合计 `<=10`；Body 键名为**单数** `"order_id": [...]` 和/或 `"client_order_id": [...]` 数组 |
| POST | `/v5/trade/cancel_all_orders` | 撤销全部未完成订单：可选 `contract_code`、`side`、`position_side` 过滤 |
| POST | `/v5/trade/cancel-after` | 自动撤单 DMS：参数 `on_off: bool` 发送字符串 `"1"`/`"0"`，倒计时字段名 **`time_out`**（来自 `timeout_seconds`）；只校验传入的 `timeout_seconds>0`，未强制开启时必须给；返回 `current_time`、`trigger_time`；关闭 DMS 同样受交易开关检查 |

`/v5/trade/order/opens` 翻页细节：

- 服务端默认页 10 条、上限 100；低层 `get_open_orders(..., offset=..., limit=..., direct=...)` 把 `offset` 原样作为查询参数 `from` 发送，不校验 `direct` 取值，也不翻页。
- 上层 `HtxPerpAdapter.get_open_orders` 自动翻页：每页 `limit=100`，第一页只传 `contract_code`（可空）与 `limit`，后续页传 `offset=cursor`（即 `from`）和 `direct="next"`。
- 游标优先取 `order.raw["id"]`，缺失才回退 `order.order_id`；按 `order_id or client_order_id` 去重；**最多拉 20 页**（上限约 2000 条，去重后可能更少）；遇到非满页、整页重复（`added==0`）、游标非法或游标不变时停止。

下单 Body 字段与客户端本地行为：

| 字段 | 客户端默认值 / 本地行为 |
| --- | --- |
| `contract_code` | 必填，例如 `BTC-USDT` |
| `side` | 必填，`buy` / `sell`（小写） |
| `type` | 必填参数 `order_type`：`market` / `limit` / `post_only` |
| `volume` | 张数，转普通十进制字符串；要求 `>0` |
| `price` | 非市价单必填且 `>0`，市价单传价格抛 `HtxValidationError`；转普通十进制字符串 |
| `margin_mode` | 默认取 `config.margin_mode`（`cross`） |
| `position_side` | 默认 `None`（`None` 被 `_compact` 从 Body 省略） |
| `price_match` | `opponent` / `optimal_5` / `optimal_10` / `optimal_20`，与 `price` 互斥；本地只校验集合与互斥，不限制只能用于市价单 |
| `client_order_id` | 可选，经 `int(str(value))` 规范化再转字符串（如 `"001"` → `"1"`），范围 `[1, 9223372036854775807]` |
| `reduce_only` | 默认 `False`，总是发送整数 `0` 或 `1` |
| `time_in_force` | 客户端参数默认 `None`（Body 省略，`gtc` 是**服务端默认值**，不是客户端填入值）；允许 `fok` / `ioc` / `gtc` / `rpi`。上层 `HtxPerpAdapter` 会从 `OrderRequest.time_in_force` 显式传入（领域枚举 `gtc/ioc/fok/rpi`） |
| `price_protect` / `self_match_prevent` | 低层支持（后者 `cancel_taker` / `cancel_maker` / `cancel_both`）；上层 `HtxPerpAdapter.place_order` 不透传这两个参数 |
| `tp_trigger_price` / `sl_trigger_price` | 止盈/止损触发价；有触发价但缺委托价和类型时，低层自动补 `tp_type`/`sl_type="market"` |
| `tp_order_price` / `sl_order_price` | 限价止盈/止损委托价（字符串） |
| `tp_type` / `sl_type` | 仅允许 `market` / `limit` / `optimal_5` / `optimal_10` / `optimal_20` |
| `tp_trigger_price_type` / `sl_trigger_price_type` | 客户端校验只接受 **`last` / `mark`**（标记价格）；传 `market` 直接抛 `HtxValidationError` |

**精度校验前提**：只有传入 `contract` 或进程内合约缓存已命中该合约时，才会按 `price_tick` 对齐价格（按方向选择取整方向）、把数量对齐为整数张并检查最小 1 张；缓存未命中时只校验 `volume>0` 和价格非空，不保证整数张或最小 1 张检查。

**上层 `HtxPerpAdapter.place_order` 的特殊处理**：

- 对所有 `market` 市价单强制设置 `price_match="opponent"`。
- 市价单不随单发送原生止盈止损字段（把 `tp_trigger_price` / `tp_order_price` / `sl_trigger_price` / `sl_order_price` 全部置 `None`，避免 HTX 市价开仓带触发价报 `1069 Invalid price`）；强制止损由本地 `StopLossMonitor` 执行。
- 非市价单可透传触发价等参数，但不传 `tp_type`/`sl_type`/`price_protect`/`self_match_prevent`。

订单状态与返回字段：

- 常见状态：`new`、`partially_filled`、`filled`、`partially_canceled`、`canceled`；`HtxOrder.state` 保留原始字符串。上层 `_status` 另兼容 `cancelled`、`partially_cancelled`、`partial_canceled`、`partial_cancelled` 等拼写为取消类，未识别状态映射为 `unknown`。
- `HtxOrder` 模型属性：`order_id`（字符串）、`client_order_id`、`contract_code`、`side`、`position_side`、`order_type`（对应原始 `type`）、`state`、`margin_mode`、`price`、`volume`、`trade_volume`、`trade_avg_price`、`trade_turnover`、`fee`、`profit`、`reduce_only`、`time_in_force`、`created_time_ms`、`updated_time_ms`、`raw`。
- 原始字段 `fee_currency`、`cancel_reason`、`order_source`、`price_match`、`self_match_prevent` **不是模型独立属性**，需从 `order.raw` 读取。

撤单返回与成交明细：

- 单笔/批量撤单结果兼容 `{"order_id": "...", "client_order_id": "..."}` 或 `{"successes": "id1,id2", "errors": [{"order_id": "...", "err_code": 1032, "err_msg": "..."}]}`；全部撤单的 `data` 为逐单结果数组。
- V5 没有客户端使用的独立 `/v5/trade/fills` 或 `/v5/trade/matchresults` 接口。`trades[]` 解析字段包括 `trade_id`、`order_id`、`contract_code`、`side`、`position_side`、`role`、`trade_price`、`trade_volume`、`trade_turnover`、`trade_fee`、`fee_currency`、`profit`、`created_time`。
- 上层 `HtxPerpAdapter.get_fills` 优先调一次 `get_order_details`（不翻页）；若**发生任何异常**、结果为空或没有有效 `trade_id` 的成交，会回退调用 `GET /v5/trade/order`：若订单 `trade_volume>0`，用 `trade_avg_price`、`trade_volume` 等汇总字段合成一条 `FillSnapshot`，`exchange_trade_id` 形如 `ord-<order_id>`（时间取 `updated_time or created_time`）。该回退结果**不是逐笔成交明细**。

### 4.4 本项目客户端未实现的参考端点

以下端点**未在 `HtxRestClient` 中实现**，不应与上面已支持方法混用（若需使用须先新增代码并核对官方现行路径）：

- `POST /v5/position/margin`（调整保证金）；
- `POST /v5/trade/batch_orders`（批量下单）。

## 5. 行情接口

### 5.1 合约规则

`GET /linear-swap-api/v1/swap_contract_info`：客户端 `get_contracts` 固定发送 `business_type="swap"`，本地再过滤非 `swap` 记录并刷新进程内合约缓存。

关键原始字段与模型规则：

- `contract_code`、`contract_size`（如 BTC-USDT 为 `0.001` BTC/张）、`price_tick`（最小价格变动单位）；
- `contract_status`（`1` 表示可交易；模型缺省默认 `1`）；
- `support_margin_mode`（`all` / `cross` / `isolated`；缺省默认 `all`）；
- `business_type`（`swap`）。

客户端 `HtxContract` 不读取最大下单量字段，`max_volume` 始终为 `None`；`min_volume` 固定为 `MIN_CONTRACT_VOLUME = Decimal("1")`（1 张），`volume_precision=0`。该合约 `min_volume` 与“无合约规则缓存时低层下单不查最小量”是两回事。

### 5.2 Ticker、批量行情与 K 线

- 单个 Ticker：`GET /linear-swap-ex/market/detail/merged?contract_code=BTC-USDT`。
- 批量快照：`GET /linear-swap-ex/market/detail/batch_merged`——客户端**不传任何 `contract_code`**（代码注释称传多个合约参数会被服务端判 `invalid-parameter`），拉取全市场后读取顶层 `ticks` 在本地按大写合约代码过滤；`symbols=None` 或空列表 `[]` 返回全部；结果字典键为大写合约代码。
- 历史 K 线：`GET /linear-swap-ex/market/history/kline?contract_code=BTC-USDT&period=15min&size=200`。客户端方法参数名为 `limit`（默认 `200`，本地校验 `1..2000`），发送时映射为查询参数 `size`。

周期与别名：

- 客户端 `KLINE_PERIODS`（REST 与 WS 共用 `normalize_kline_period`）：`1min`、`5min`、`15min`、`30min`、`60min`、`1hour`、`4hour`、`12hour`、`1day`、`1week`、`1mon`。
- 支持的别名：`1m/5m/15m/30m/1h/60m/4h/12h/1d/1w/1M/1mon`（注意 `1h` 映射为 `60min`，而直接传 `"1hour"` 会保留 `"1hour"`）。HTX 官方 WS K 线频道是否接受 `12hour` 以官方现行文档为准——**客户端本地不会拦截 `12hour`**，会照常发送对应主题。
- **两个本地解析细节**：`_PERIOD_SECONDS` 没有 `"1hour"` 键，因此 REST 传 `period="1hour"` 时最后一根 K 线的 `closed` 恒为 `False`；`1mon` 按固定 30 天近似判断最后一根是否完成。

原始字段与客户端模型差异：

- 原始 K 线：`id`（秒）、`open`、`close`、`high`、`low`、`amount`（币数量）、`vol`（张数）、`trade_turnover`、`count`。
  - 客户端 `Kline` 模型只保留：`open_time_ms = id * 1000`、OHLC、`volume`、`closed`，返回前按开盘时间升序排序；`vol`（张）、`trade_turnover`、`count` 被丢弃。
  - 模型 `volume` 优先取 **`amount`（币数量）**，缺失时才回退 `vol`（张数）——不是张数口径。
- 原始 Ticker tick 含 `close/open/high/low/amount/vol/trade_turnover/count/ts/ask/bid` 等，但客户端 `Ticker` 模型只保留 5 个字段：`symbol`、`last_price`（取 `close`）、`change_percent_24h`（本地算 `(close-open)/open*100`，`open<=0` 时为 0）、`volume_24h`（优先 `amount` 币数量，缺失才取 `vol`）、`timestamp_ms`。`ask/bid/high/low` 不进入 `Ticker` 模型。
- 公共 WS 推送解析出的 K 线模型 **`closed` 恒为 `False`**（即使某根已收盘）；指标计算与 ATR 应使用 REST 历史 K 线或收盘判断逻辑。
- 公共 WS 逐笔成交原始 `tick.data[]` 中 `amount` 为张数、`quantity` 为币数量、`direction` 为 taker 方向；客户端 `MarketTrade` 的 `volume` 反而优先取币数量 `quantity`（缺失才用 `amount`），张数另存 `contracts=amount`。

### 5.3 衍生品公共接口与服务器时间

已实现并在行情门面暴露的旧版公共接口：

- `GET /linear-swap-api/v1/swap_elite_account_ratio`（精英账户多空比）；
- `GET /linear-swap-api/v1/swap_elite_position_ratio`（精英持仓多空比）；
  - 两者均传 `contract_code` 和 `period`（默认 `60min`），从 `data.list`（或 `data` 本身）取列表的**最后一条**，返回字符串字典。

已实现的 V5 公共接口及客户端解析方式：

- `GET /v5/market/funding_rate`：要求 `data` 为非空列表，返回首条 `funding_rate` 的 `Decimal`；
- `GET /v5/market/open_interest`：客户端把 `data` 当**字典**处理并转成 `{str: str}`（若返回列表会得到空字典）；
- `GET /v5/market/price_limit`：取 `data[0]` 的 `low_limit` / `high_limit` 返回 `(Decimal, Decimal)`；
- `GET /api/v1/timestamp`：服务器时间，返回 `{"status": "ok", "ts": 毫秒}`（客户端返回整数毫秒）。

## 6. WebSocket

`HtxWebSocketClient(private=False/True)` 的通用连接行为：

- 帧解码 `decode_payload`：字符串原样返回；`bytes` 先尝试 gzip 解压，解压失败再按 UTF-8 容错解码（兼容文本或未压缩二进制帧）。
- 主动心跳间隔 `heartbeat_interval=20.0s`：公共连接定时发送 `{"ping": ms}`，私有连接定时发送 `{"op": "ping", "ts": ms}`。
- 重连：异常断开后按 `1s → 2s → 4s…` 指数退避、封顶 `30s` 无限重连直到 `stop()`，连接成功后重置退避；自动重新鉴权并重发仍登记的全部订阅。
- 私有鉴权超时 `auth_timeout_seconds=10.0s`（超时在内部构造 `HtxAuthError` 后进入重连循环）。
- `wait_connected(timeout=5.0)` 默认最多等 5 秒；`connected=True` 在连接建立、完成鉴权（私有）并发出重订阅帧后即设置，**不等订阅确认**。
- 订阅 `id` / `cid` 为随机 UUID 前 12 位十六进制字符串。
- 客户端没有实现任何 WS `req` 一次性请求方法，也没有 WS 本地限流器。

### 6.1 公共行情 WS

默认地址：`wss://api.btcgateway.pro/linear-swap-ws`。

订阅与退订：

```json
{"sub": "market.BTC-USDT.kline.15min", "id": "req-1"}
{"sub": "market.BTC-USDT.detail", "id": "req-2"}
{"sub": "market.BTC-USDT.depth.step6", "id": "req-3"}
{"sub": "market.BTC-USDT.trade.detail", "id": "req-4"}
{"unsub": "market.BTC-USDT.depth.step6", "id": "req-5"}
```

客户端只提供上述 4 类公共主题的订阅/退订辅助方法（退订发送与主题对应的 `unsub`）。

- **订阅确认解析差异**：客户端只把带 `op` 且 `op ∈ {"auth","sub","unsub"}` 的帧识别为 `kind="response"`。如果网关返回无 `op` 的旧式确认帧 `{"id": "...", "status": "ok", "subbed": "<主题>", "ts": ...}`，解析器没有 `ch/tick` 会把它归为 `kind="unknown"`（原帧保留在 `raw` 中），本地订阅登记仍会保留。
- 服务端心跳 `{"ping": ts}` 回复 `{"pong": ts}`；客户端同时每 20s 主动发 `{"ping": ts}`，收到 `pong` 忽略。

公共主题（USDT 本位永续）：

| 主题 | 内容 | 说明 |
| --- | --- | --- |
| `market.$contract_code.kline.$period` | K 线（形成中周期更新） | 客户端周期白名单见 5.2（含 `12hour`/`1hour`，官方频道支持情况以服务端为准）；模型 `closed` 恒 `False` |
| `market.$contract_code.detail` | 24h 行情与买一卖一 | 解析为行情快照 |
| `market.$contract_code.depth.$type` | 全量盘口快照，`bids/asks` 为 `[price, vol]`（vol 单位张） | `step` 本地只接受 `step0`–`step19`，默认 `step6`（20 档不合并）；非法档位抛 `HtxProtocolError`；每次整表替换，读取 `tick.version` 但不维护增量簿 |
| `market.$contract_code.trade.detail` | 公共逐笔成交 | 有成交即推 |

档位与未实现的增量主题：

- `step0`–`step5`、`step14`–`step17` 为 150 档；`step6`–`step13`、`step18`–`step19` 为 20 档。
- `depth.size_${size}.high_freq` 增量深度主题仅为官方协议参考，**本项目客户端未实现**：没有对应订阅辅助方法，`depth_topic` 遇到 `high_freq` 直接抛 `HtxProtocolError`，也没有增量订单簿维护或断序恢复逻辑。

### 6.2 私有 V5 WS

默认地址：`wss://api.btcgateway.pro/ws/v5/notification`。

鉴权消息：

```json
{
  "op": "auth",
  "type": "api",
  "AccessKeyId": "...",
  "SignatureMethod": "HmacSHA256",
  "SignatureVersion": "2",
  "Timestamp": "2026-12-07T01:02:03",
  "Signature": "..."
}
```

- 签名原文为 `GET\n<ws_private_url 的 hostname>\n<ws_private_url 的 path>\n<4 个基础鉴权参数排序编码串>`。若通过环境变量或 DB 覆盖了 `ws_private_url`，签名的 host 和 path 会随 URL 改变，不会硬编码默认值。
- 鉴权成功：`{"op": "auth", "type": "api", "ts": ..., "err-code": 0}`。鉴权失败或超时时 `_authenticate` 内部抛 `HtxAuthError`，外层捕获后放入队列 `HtxWsMessage(kind="error", error_code=异常类名, error_message=...)` 并重连，而不是让流消费者同步捕获异常。

订阅格式：

```json
{"op": "sub", "cid": "sub-1", "topic": "account"}
{"op": "sub", "cid": "sub-2", "topic": "positions", "contract_code": "BTC-USDT"}
{"op": "sub", "cid": "sub-3", "topic": "orders", "contract_code": "*"}
{"op": "sub", "cid": "sub-4", "topic": "trade", "contract_code": "*"}
```

- `account` 不带 `contract_code`；`positions` / `orders` / `trade` 默认 `contract_code="*"`，可指定具体合约。
- **私有退订**：客户端**没有私有退订方法**，也不会发送私有 `op:"unsub"`；退订辅助只存在于公共主题。
- **别名兼容**：入站推送 `topic` 为 `trade` 或 `match_orders` 都解析为成交，`orders` 或 `order` 解析为订单；但 `subscribe_fills()` 发出的订阅主题固定是 `"trade"`，没有订阅 `match_orders` 的方法。
- 推送帧格式：`{"op": "notify", "topic": "positions", "contract_code": "BTC-USDT", "ts": ..., "uid": "...", "event": "snapshot", "data": ...}`。`account` 的 `data` 是对象；`orders` 兼容单个对象或数组；`positions` 与 `trade` 的解析按数组处理（`trade` 收到单个 dict 会得到空成交列表）。
- 私有心跳：客户端每 20s 主动发 `{"op":"ping","ts":...}`；收到服务端 `{"ping": ts}` 时回复 `{"op":"pong","ts":...}`；收到 `pong` 忽略。
- 运行期 `op` 为 `auth`/`sub`/`unsub` 且 `err-code != 0` 时，客户端不抛同步异常，而是入队 `kind="error"` 消息并保留交易所错误码。

**生产接线现状**：私有 WS 客户端类虽完整实现，但当前生产实盘会话未实例化 `HtxWebSocketClient(private=True)`；实盘订单状态同步在账户运行时中通过轮询 `get_order` 完成，`HtxLiveTradingSession.poll_fills()` 当前返回空列表。生产实际使用的 WS 是公共行情 WS。

## 7. 限频与重试

### 7.1 服务端官方限额（协议参考）

| 范围 | 官方约束 |
| --- | --- |
| 私有接口总量 | 每 UID 每 3 秒 144 次 |
| 私有交易接口 | 每 UID 每 3 秒 72 次 |
| 私有查询接口 | 每 UID 每 3 秒 72 次 |
| 公共接口 | 每 IP 每 3 秒 240 次（客户端对行情 REST 也本地限流，见下） |
| 私有 WebSocket | 每 UID 最多 30 条连接，单连接每秒 50 条请求 |

以上 WS 连接数/发送速率以及公共 `req` 请求限频均为服务端规则，**客户端不做连接数或 WS 发送速率限制**。

### 7.2 本地滑动窗口限频器

- 只有三个独立滑动窗口桶（基于 `time.monotonic`），默认周期均为 `3.0s`：
  - `read`：默认 `72` 次/窗口；
  - `trade`：默认 `72` 次/窗口；
  - `public`：默认 `240` 次/窗口。
- 没有独立的“144 总量桶”（默认 72+72 在同一窗口合计不超过 144，但自定义配额后不再保证总量约束）。
- **所有公共 REST 都传 `kind="public"`**，包括合约规则、Ticker、批量 Ticker、K 线等行情 REST，因此同样受本地 `public` 桶限制。
- 私有请求的分桶由调用方法显式传 `kind="read"` 或 `kind="trade"`，不是机械按 GET/POST 区分（例如设置资产模式、杠杆、持仓模式这三个 POST 显式走 `trade` 桶）。
- 达到配额时 sleep 到最早一条请求滑出窗口（最短等待 0.001s）。每次重试都会重新 `limiter.acquire()`，额外消耗配额。
- 共享范围：`HtxLiveTradingProvider` 按 `exchange_id` 缓存共享同一个 `HtxRateLimiter`（同一交易所对接下多个实盘账户共享一套限频器，额度由首个创建者的配置决定）；公共行情 Provider 自建独立的 `HtxRateLimiter`。
- 配置边界坑：`HtxConfig.validate()` 只拒绝负数配额（放行 `0`），但启用限频时 `HtxRateLimiter` 构造 `AsyncRateLimiter(0)` 会抛 `ValueError("max_calls 必须大于 0")`。启用限频时三个配额应配置为 `>0`。

### 7.3 自动重试规则

- `retryable=None` 时按 HTTP 方法判断：**所有 GET 默认可重试，所有 POST 默认均不重试**（包括非交易 POST），除非内部调用显式传 `retryable`。
- `max_retries` 默认 `2`，表示首次之外最多额外重试 2 次（共 3 次尝试；`max_retries=0` 仍发 1 次）。
- 只对 `httpx.HTTPError`（网络/超时等）和 HTTP `>=500` 重试；退避间隔为 `retry_backoff_seconds * 2**attempt`（默认第 1、2 次额外重试前等待 `0.5s`、`1.0s`）。
- **不重试** HTTP 429、4xx、业务 JSON 错误码（即使 HTTP 200）、非 JSON/非对象协议错误。
- 签名 URL、查询串、`Timestamp`、`Signature` 和 JSON Body 都在重试循环外只生成一次，重试**不重新计算时间戳和签名**。

## 8. 错误码、异常类型与日志脱敏

### 8.1 REST 响应成功判定

`ensure_success` 按以下顺序判定：

1. 响应 JSON 含 `code`：整数 `200` 或字符串 `"200"` 均视为成功；有 `code` 就不再检查 `status`。
2. 无 `code` 但含 `status`：`status.lower() == "ok"` 视为成功。
3. `code` 和 `status` **两者都没有时直接视为成功**。

WebSocket 错误字段使用 `err-code` / `err-msg`，客户端解析兼容这类字段。

### 8.2 REST 异常分类与 HTTP 状态码的关系

本地异常层次（均继承 `HtxError`）：

- 独立子类：`HtxConfigError`（缺凭证/URL 非法等）、`HtxTransportError`（网络或无法按业务体解析的 HTTP 错误）、`HtxProtocolError`（非 JSON/非对象响应、深度档位或解析协议错误等）、`HtxValidationError`（本地参数/精度校验失败）、`HtxTradingDisabledError`（交易开关关闭，直接继承 `HtxError`）。
- `HtxApiError` 及其子类：`HtxAuthError`、`HtxPermissionError`、`HtxRateLimitError`。

业务 JSON 错误分类顺序（Auth → Permission → RateLimit → 其他 `HtxApiError`）：

- `HtxAuthError`：`code ∈ {401, 2002, 2003, 2004, 1002, 1003, 1004}` 或 message 含 `signature` / `access key`；
- `HtxPermissionError`：`code ∈ {403, 2005, 2006}` 或 message 含 `permission`；
- `HtxRateLimitError`：`code ∈ {429, 1042, 1043, 1300}` 或 message 含 `rate limit` / `too many` / `frequency` / `限频` / `频率` / `请求过多`。

**HTTP `>=400` 的包装规则**：只有响应 JSON 是对象且包含 `code` 或 `status` 字段时才调用 `ensure_success` 走上述映射；否则抛 `HtxTransportError`。因此纯文本 HTTP 429、或只带 `err-code` 而没有 `code/status` 的 HTTP 错误响应，都会成为 `HtxTransportError` 而不是 `HtxRateLimitError`/`HtxApiError`。异常对象保留原始响应/错误内容便于排查。

### 8.3 日志与脱敏边界

- 客户端在自身 `_request_json` 的请求 debug 日志中，对 `params` 字典里的 5 个鉴权字段（`AccessKeyId`、`Signature`、`SignatureMethod`、`SignatureVersion`、`Timestamp`）调用 `redact_auth_params` 做部分掩码（长度 `>8` 保留首尾各 4 位、中间 `...`；`<=8` 显示 `***`）。
- 下单拒绝日志记录业务 Body 与错误文本，不主动打印凭证。
- **不能承诺所有异常消息都自动脱敏**：`HtxTransportError` 会拼接底层 `str(exc)`，`HtxApiError` 直接格式化交易所返回的 `message`，WS 鉴权错误直接使用 `err-msg`；若底层网络错误或交易所回显文本中包含完整查询串/凭证，当前没有统一二次清洗。

## 9. 安全约束、交易开关与本地模拟盘

### 9.1 凭证存储

- HTX API Key / Secret 通过交易所管理页面录入，以 Fernet 密文存储在 SQLite `exchange_info.api_key_ciphertext` / `api_secret_ciphertext`，不写入 `.env` 或代码；接口只返回 `api_key_hint`（末尾提示）与 `has_credentials`，不返回 Secret 明文。
- 本地加密密钥来自 `ASTRA_SECRET_KEY` 或自动生成的 `<data_dir>/.secret.key`（`ASTRA_SECRET_KEY` 是本地 Fernet 密钥，不是 HTX API Secret）。

### 9.2 `exchange_account.trading_enabled` 的真实覆盖面（默认 `False`）

开关存于 **`exchange_account.trading_enabled`**（账户级，默认 `false`，不能通过环境变量开启；不在 `exchange_info` 上），经账户配置进入 `HtxConfig.trading_enabled`。在底层 `HtxRestClient` 中，`_require_trading()` **只检查以下 6 个方法**（先查开关再查凭证，开关关闭抛 `HtxTradingDisabledError`）：

1. `place_order`（**即使 `reduce_only=True` 的平仓单也会被拒**）；
2. `cancel_order`；
3. `cancel_batch_orders`；
4. `cancel_all_orders`；
5. `cancel_after`（含关闭 DMS）；
6. `close_position`（低层 `POST /v5/trade/position`）。

**不受客户端 `trading_enabled` 检查的签名 POST**（但仍计入本地 `trade` 限频桶）：

- `set_asset_mode`（代码无自动调用方）；
- `set_leverage`；
- `set_position_mode`。

**自动修改持仓模式与杠杆的真实行为**（不能笼统写“不会自动修改持仓模式或杠杆”）：

- **资产模式**：没有自动调用方，不会自动改。
- **持仓模式**：实盘会话启动对账时，只要有凭证且账户配置的 `position_mode` 与交易所当前模式不一致，就会**自动调用 `set_position_mode`**，不检查 `trading_enabled`，异常只记日志。
- **杠杆**：策略/网格执行路径在提交前会调用 `ensure_leverage` 确保杠杆一致（读当前杠杆失败时可能退化为直接 `set_leverage`），同样不受底层 `_require_trading()` 拦截。只有手动杠杆同步接口 `sync_leverage` 另有“实盘且交易开关关闭则失败”的检查，并对有持仓/挂单的合约默认跳过、`force=True` 才下发。

**不同调用层级的拒绝表现**：

- 直接调 `HtxRestClient` 受保护方法：抛 `HtxTradingDisabledError`。
- 经 `HtxPerpAdapter` 下单或撤单：捕获 `HtxTradingDisabledError` 后转为 `AdapterRejectedError`。
- 经 `OrderService.submit()` 提交订单：捕获 `AdapterRejectedError` 后**不再向外抛异常**，而是把本地订单状态更新为 `REJECTED` 并返回订单快照。
- 由于 `trading_enabled=False` 时实盘底层 `place_order` 连 `reduce_only=True` 都拒绝，上层常规平仓（走 `reduce_only` 下单）在实盘也会被拒。模拟账户行为不同（见下节）。

### 9.3 项目本地模拟盘（demo）不是 HTX 模拟盘 API

- 模拟标记持久化在 **`exchange_info.demo`**（交易所对接层），下属账户继承该标记；`exchange_account` 表没有自己的 `demo` 字段，虚拟资金存于 `exchange_account.demo_balance`（初始默认 `0`，新建后通过充值接口调整并记 `exchange_cash_flow`）。
- 当账户配置的 `demo=True` 时，Provider 注册表选择通配的本地模拟交易实现 `SimulatedTradingProvider`（`HtxLiveTradingProvider` 不会被选用）。它**不签名、不调用 HTX 私有 REST**，只共用公共行情做本地撮合。
- `HtxConfig.demo` 在 HTX REST 客户端内部只被原样放入连通性测试结果 `HtxConnectivityResult.demo`，不改写域名、不切换下单路由，也没有其他 HTX 客户端风控逻辑读取它。
- 本地模拟撮合规则：
  - 市价单立即全部成交；限价单价格穿越时成交，由 `poll_fills()` 周期撮合；
  - `reduce_only` 严格按本地持仓校验；关闭模拟账户 `trading_enabled` 时**仍允许 `reduce_only=True` 平仓**（与实盘底层客户端不同），只拒绝非只减仓单，适配层抛 `AdapterRejectedError`；
  - 余额基于虚拟本金 + 已实现盈亏 + 未实现盈亏；费率默认参考 VIP 0：Maker `0.0002`（0.02%）、Taker `0.0005`（0.05%）；
  - 订单、持仓、杠杆和已实现盈亏持久化到 `<data_dir>/demo/account_{account_id}.json`。
