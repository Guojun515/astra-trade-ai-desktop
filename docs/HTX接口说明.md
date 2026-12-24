# HTX 接口说明

本文记录 AstraTrade AI 对接 HTX USDT 本位永续合约使用的接口、签名方式、数据格式
与限频规则。所有内容以 HTX 官方文档为准；实现代码位于
`src/astra_trade/backend/modules/exchange/adapters/htx/`（`client/` 传输层、`market/` 行情、`trading/` 交易、`common/` 签名与限频）。

## 1. 接口版本

升级账户（`asset_mode = 1 / 2`）的账户与交易使用 **V5 私有接口**；行情使用公共接口：

- `GET /linear-swap-api/v1/swap_contract_info`：合约规则（精度、状态）；
- `GET /linear-swap-ex/market/detail/merged`：24h 行情快照；
- `GET /linear-swap-ex/market/detail/batch_merged`：批量行情快照；
- `GET /linear-swap-ex/market/history/kline`：历史 K 线。

> 账户与交易走 V5，行情走公共接口。V5 不提供 K 线、Ticker 或合约规则接口。

## 2. 域名

| 用途 | 地址 |
| --- | --- |
| V5 私有 REST | `https://api.btcgateway.pro` |
| 公共行情 WebSocket | `wss://api.btcgateway.pro/linear-swap-ws` |
| 私有 V5 WebSocket | `wss://api.btcgateway.pro/ws/v5/notification` |

默认使用 `api.btcgateway.pro`，可通过 `ASTRA_HTX_REST_HOST`、
`ASTRA_HTX_WS_PUBLIC_URL`、`ASTRA_HTX_WS_PRIVATE_URL` 覆盖。
HTX 未公开独立的模拟盘域名，模拟盘凭证仍使用上述官方域名，因此不要编造
demo URL；`ASTRA_HTX_DEMO` 仅用于标记环境和风控提示。

## 3. V5 私有 REST 签名

V5 私有接口使用 **查询串签名**，不是请求头签名。

公共鉴权参数：

| 参数 | 值 |
| --- | --- |
| `AccessKeyId` | API Key |
| `SignatureMethod` | `HmacSHA256` |
| `SignatureVersion` | `2` |
| `Timestamp` | UTC 时间，格式 `YYYY-MM-DDTHH:MM:SS` |
| `Signature` | Base64(HMAC-SHA256(secret, payload)) |

签名原文：

```
METHOD\n
lowercase(host)\n
path\n
URL 编码并按参数名排序的查询串
```

规则：

- `GET`：业务参数与鉴权参数一起参与签名，并全部放在查询串；
- `POST`：只有四个鉴权参数参与签名并放在查询串，业务参数放在 JSON Body；
- 参数值使用 UTF-8 百分号编码，空格编码为 `%20`；
- 时间戳必须使用 UTC，避免本地时区误差导致签名失败。

示例（伪代码）：

```python
payload = f"GET\napi.btcgateway.pro\n/v5/account/balance\nAccessKeyId=...&SignatureMethod=HmacSHA256&SignatureVersion=2&Timestamp=..."
signature = base64.b64encode(hmac.new(secret, payload.encode(), sha256).digest()).decode()
```

## 4. V5 私有 REST 接口

### 4.1 账户

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/v5/account/asset_mode` | 查询资产模式，返回 `asset_mode` |
| POST | `/v5/account/asset_mode` | 设置资产模式，Body `{"assets_mode": 0/1/2}` |
| GET | `/v5/account/balance` | 查询统一账户余额 |

资产模式：`0` = 单币种旧模式，`1` = 多币种，`2` = 单币种新模式。
设置资产模式会影响整个账户，代码只提供方法，不自动调用。

余额字段：

- 顶层：`state`、`equity`、`available_margin`、`profit_unreal`、
  `initial_margin`、`maintenance_margin`、`maintenance_margin_rate`、
  `voucher_value`、`created_time`、`updated_time`；
- `details[]`：`currency`、`equity`、`isolated_equity`、`available`、
  `isolated_available`、`withdraw_available`、`profit_unreal`、
  `isolated_profit_unreal`、`initial_margin`、`maintenance_margin` 等。

### 4.2 持仓

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/v5/trade/position/opens` | 当前持仓，可选 `contract_code` |
| POST | `/v5/trade/position` | 市价全平指定方向持仓 |
| GET | `/v5/position/lever` | 查询杠杆 |
| POST | `/v5/position/lever` | 设置杠杆 |
| GET | `/v5/position/mode` | 查询持仓模式 |
| POST | `/v5/position/mode` | 设置持仓模式 |
| GET | `/v5/position/risk/limit` | 当前风险限额 |
| GET | `/v5/position/risk/limit_tier` | 风险限额档位 |
| POST | `/v5/position/margin` | 调整保证金 |

持仓关键字段：`contract_code`、`position_side`、`direction`、`margin_mode`、
`open_avg_price`、`volume`、`available`、`lever_rate`、`liquidation_price`、
`initial_margin`、`maintenance_margin`、`profit_unreal`、`profit_rate`、
`margin_rate`、`last_price`、`mark_price`。

持仓模式：`single_side`（单边）或 `dual_side`（双向）。

### 4.3 订单

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/v5/trade/order` | 下单 |
| GET | `/v5/trade/order` | 查询单个订单 |
| GET | `/v5/trade/order/opens` | 未完成订单（默认仅返回 10 条，单页上限 100，支持 `from` + `direct` 游标翻页） |
| GET | `/v5/trade/order/history` | 历史订单（`contract_code`、`margin_mode` 必填） |
| GET | `/v5/trade/order/details` | 订单及成交明细（最近 3 天） |
| POST | `/v5/trade/cancel_order` | 撤单 |
| POST | `/v5/trade/cancel_batch_orders` | 批量撤单，单次最多 10 单 |
| POST | `/v5/trade/cancel_all_orders` | 撤销全部未完成订单 |
| POST | `/v5/trade/cancel-after` | 自动撤单（Dead Man's Switch） |
| POST | `/v5/trade/batch_orders` | 批量下单 |

下单 Body 关键字段：

| 字段 | 说明 |
| --- | --- |
| `contract_code` | 例如 `BTC-USDT` |
| `margin_mode` | `cross` / `isolated` |
| `position_side` | `long` / `short` / `both` |
| `side` | `buy` / `sell` |
| `type` | `market` / `limit` / `post_only` |
| `price_match` | `opponent` / `optimal_5` / `optimal_10` / `optimal_20`，与 `price` 互斥 |
| `client_order_id` | `[1, 9223372036854775807]` |
| `price` | 限价单必填，字符串 |
| `volume` | 张数，字符串，最小 1 张 |
| `reduce_only` | `0` / `1` |
| `time_in_force` | `fok` / `ioc` / `gtc` / `rpi`，默认 `gtc` |
| `price_protect` | 是否启用价格保护 |
| `self_match_prevent` | `cancel_taker` / `cancel_maker` / `cancel_both` |

止盈止损字段：

- `tp_trigger_price` / `sl_trigger_price`：触发价；
- `tp_order_price` / `sl_order_price`：委托价（限价时使用）；
- `tp_type` / `sl_type`：`market` / `limit` / `optimal_5` / `optimal_10` / `optimal_20`；
- `tp_trigger_price_type` / `sl_trigger_price_type`：`last` / `market`。

订单状态：`new`、`partially_filled`、`filled`、`partially_canceled`、`canceled`。

> 订单对账必须翻完全部未完成订单：`/v5/trade/order/opens` 默认页仅 10 条，
> 本项目按订单 ID 游标（`from` + `direct=next`）逐页拉全并去重，
> 避免挂单超过 10 笔时把其余在途挂单误判为未知状态。

订单返回关键字段：`order_id`（字符串）、`client_order_id`、`side`、
`position_side`、`type`、`price`、`volume`、`state`、`margin_mode`、
`lever_rate`、`reduce_only`、`time_in_force`、`trade_avg_price`、
`trade_volume`、`trade_turnover`、`fee_currency`、`fee`、`profit`、
`cancel_reason`、`created_time`、`updated_time`、`order_source`、
`price_match`、`self_match_prevent`。

撤单返回：

- 单笔/批量：`{"order_id": "...", "client_order_id": "..."}` 或
  `{"successes": "id1,id2", "errors": [{"order_id": "...", "err_code": 1032, "err_msg": "..."}]}`；
- 全部撤单：`data` 为逐单结果数组。

> V5 **没有** `/v5/trade/fills` 或 `/v5/trade/matchresults`。
> 成交明细统一使用 `GET /v5/trade/order/details` 的 `trades[]`，字段包括
> `trade_id`、`order_id`、`role`、`trade_price`、`trade_volume`、
> `trade_turnover`、`trade_fee`、`profit`。

## 5. 行情接口

### 5.1 合约规则

`GET /linear-swap-api/v1/swap_contract_info`，可选 `contract_code`、`business_type=swap`。

关键字段：

- `contract_code`、`contract_size`（例如 BTC-USDT 为 `0.001` BTC/张）；
- `price_tick`（例如 `0.1`）；
- `contract_status`（`1` 表示可交易）；
- `support_margin_mode`（`all` / `cross` / `isolated`）；
- `business_type`（`swap`）。

> 接口没有显式最小下单量字段，最小下单量按 **1 张** 处理。

### 5.2 Ticker 与 K 线

- `GET /linear-swap-ex/market/detail/merged?contract_code=BTC-USDT`；
- `GET /linear-swap-ex/market/history/kline?contract_code=BTC-USDT&period=15min&size=200`。

K 线周期：`1min`、`5min`、`15min`、`30min`、`60min`、`4hour`、`1day`、`1week`、`1mon`；
最大 `size = 2000`。

K 线字段：`id`（秒）、`open`、`close`、`high`、`low`、`amount`（币）、`vol`（张）、
`trade_turnover`、`count`。

Ticker 字段：`close`、`open`、`high`、`low`、`amount`、`vol`、
`trade_turnover`、`count`、`ts`、`ask`、`bid`。

### 5.3 V5 公共行情

以下公共接口可用：

- `GET /v5/market/funding_rate`；
- `GET /v5/market/open_interest`；
- `GET /v5/market/price_limit`。

V5 **没有** K 线、Ticker 或合约规则公共接口。

### 5.4 服务器时间

- `GET /api/v1/timestamp`，返回 `{"status": "ok", "ts": 毫秒}`。

## 6. WebSocket

### 6.1 公共行情

地址：`wss://api.btcgateway.pro/linear-swap-ws`。

订阅格式：

```json
{"sub": "market.BTC-USDT.kline.15min", "id": "req-1"}
{"sub": "market.BTC-USDT.detail", "id": "req-2"}
{"sub": "market.BTC-USDT.depth.step6", "id": "req-3"}
{"sub": "market.BTC-USDT.trade.detail", "id": "req-4"}
```

退订格式（订阅与退订主题一一对应）：

```json
{"unsub": "market.BTC-USDT.depth.step6", "id": "req-5"}
```

订阅/退订确认：`{"id": "...", "status": "ok", "subbed" | "unsubbed": "<主题>", "ts": ...}`。

公共主题（USDT 本位永续）：

| 主题 | 内容 | 推送频率 |
| --- | --- | --- |
| `market.$contract_code.kline.$period` | K 线（形成中每秒更新） | 周期：`1min` `5min` `15min` `30min` `60min` `4hour` `1day` `1week` `1mon`；无 `12hour` |
| `market.$contract_code.detail` | 24h 行情（open/close/high/low/vol/amount/count + 买一 bid/卖一 ask） | 约 1 秒 |
| `market.$contract_code.depth.$type` | 盘口深度全量快照（bids/asks 为 `[price, vol]` 数组，vol 单位为张） | 100ms 检查、有更新才推、至少 1 秒一推 |
| `market.$contract_code.depth.size_${size}.high_freq` | 盘口深度增量（20/150 档不合并，`event: snapshot/update`，version 单连接递增） | 30ms 检查、有更新才推 |
| `market.$contract_code.trade.detail` | 公共逐笔成交（`tick.data[]`：`id`/`ts`/`price`/`amount` 张/`quantity` 币/`direction` taker 方向） | 有成交即推 |

深度档位约定：

- `step0`-`step5`、`step14`-`step17`：150 档；`step6`-`step13`、`step18`-`step19`：20 档；
- 官方提示 150 档全量每 100ms 一推数据量大，低带宽端易断连，展示场景建议 20 档；
- 本项目盘口默认 `step6`（20 档不合并全量快照），整表替换、不做增量对账；
- 增量通道 `depth.size_${size}.high_freq` 需维护本地订单簿并在 version 跳变时重订阅，
  UI 展示暂不使用。

服务端心跳为 `{"ping": ts}`，客户端需回复 `{"pong": ts}`。
公共与私有推送均为 gzip 压缩二进制帧。
`req` 一次性请求限频 50 次；`sub`/`unsub` 不限频（服务端主动推送）。

### 6.2 私有 V5

地址：`wss://api.btcgateway.pro/ws/v5/notification`。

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

签名原文：

```
GET\n
api.btcgateway.pro\n
/ws/v5/notification\n
AccessKeyId=...&SignatureMethod=HmacSHA256&SignatureVersion=2&Timestamp=...
```

鉴权成功：`{"op": "auth", "type": "api", "ts": ..., "err-code": 0}`。

订阅格式：

```json
{"op": "sub", "cid": "sub-1", "topic": "account"}
{"op": "sub", "cid": "sub-2", "topic": "positions", "contract_code": "BTC-USDT"}
{"op": "sub", "cid": "sub-3", "topic": "orders", "contract_code": "*"}
{"op": "sub", "cid": "sub-4", "topic": "trade", "contract_code": "*"}
```

主题说明：

- `account`：不需要 `contract_code`；
- `positions` / `orders` / `trade`：需要 `contract_code`，`*` 表示全部；
- 部分文档使用 `match_orders` 作为成交主题别名，客户端同时兼容。

推送格式：

```json
{"op": "notify", "topic": "positions", "contract_code": "BTC-USDT", "ts": 1700000000000, "uid": "...", "event": "snapshot", "data": [...]}
```

- `account` 的 `data` 是对象；
- `positions` / `orders` / `trade` 的 `data` 是数组；
- 推送帧为 **gzip 压缩的二进制帧**，客户端需解压后解析 JSON。

私有心跳：客户端发送 `{"op": "ping", "ts": ...}`，服务端回复 `{"op": "pong", "ts": ...}`。

## 7. 限频

| 范围 | 限制 |
| --- | --- |
| 私有接口总量 | 每 UID 每 3 秒 144 次 |
| 私有交易接口 | 每 UID 每 3 秒 72 次 |
| 私有查询接口 | 每 UID 每 3 秒 72 次 |
| 公共非行情接口 | 每 IP 每 3 秒 240 次 |
| 私有 WebSocket | 每 UID 最多 30 条连接，单连接每秒 50 条请求 |

实现使用异步滑动窗口限频器，按 `read` / `trade` / `public` 分桶；
`GET` 默认允许指数退避重试，交易类 `POST` 默认不重试，避免重复下单。

## 8. 错误码约定

- V5：响应体 `code == 200` 表示业务成功；
- 公共行情接口：响应体 `status == "ok"` 表示成功；
- 鉴权失败通常返回 `code = 401`（Access Key 错误）或签名相关错误；
- 权限不足返回 `403`；
- 触发限频返回 `429`；
- WebSocket 使用 `err-code` / `err-msg` 表达错误。

客户端将这些情况映射为 `HtxError` 子类，并保留原始响应内容便于排查。
所有日志与异常信息中的 `AccessKeyId`、`Signature` 都会脱敏。

## 9. 安全约束

- API Key / Secret 通过交易所管理页面录入，以 Fernet 密文存储在 SQLite `exchange_info`，不写入 `.env`、日志或代码；
- 下单与撤单受账户级交易开关控制（`exchange_account.trading_enabled`，交易所管理页面配置），默认关闭；
- 关闭时调用交易方法会抛出 `HtxTradingDisabledError`；
- 交易类 `POST` 不自动重试；
- 不在未经确认的情况下自动修改资产模式、持仓模式或杠杆。
