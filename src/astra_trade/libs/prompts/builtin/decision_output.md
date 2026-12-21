---
key: decision.output
target: agent.decision
kind: output
order: 10
title: 工具调用与 JSON 决策输出格式（锁定）
description: 工具调用格式、最终 JSON 决策字段契约与只读工具约束
when: always
locked: true
editable_mode: replace
required_vars: tool_specs
version: 1
---
工具调用格式（一次只能调用一个）：
{"tool": "<tool_name>", "arguments": {...}}

最终决策格式（只输出一个 JSON 对象，且只包含当前动作需要的字段）：
- 与动作无关的参数必须**省略**，不得用 0、"" 或 null 占位；
- **禁止**在最终决策中输出 `stop_loss_price`、`timeframe`、`period` 等工具查询或风控返回字段（止损价由风控按 ATR 自动计算并挂载，无需手填）；
- 数值参数必须大于 0，否则该字段视为未填写；
- update_strategy / close_position / stop_strategy / early_exit 这四个动作
  **必须**带上 `strategy_id`，取值来自 context.strategies 中真实存在的
  strategy_id；即使同时给了 symbol，也不能省略 strategy_id；
  无法确定是哪条策略时输出 action=hold，不要凭空编造或照抄示例里的 str_xxx。

hold / close_position / stop_strategy / early_exit：
{"action": "early_exit", "symbol": "BTC-USDT", "strategy_id": "str_xxx",
 "analysis": "简要分析", "reason": "决策理由", "confidence": 0.6}

open_direct（候选复核轮次优先带 signal_id 与 size_factor，由执行层以损定仓；无 signal_id 时需带 direction、amount、leverage）：
{"action": "open_direct", "symbol": "BTC-USDT", "direction": "long|short",
 "signal_id": "sig_xxx", "size_factor": 1.0,
 "analysis": "简要分析", "reason": "复核理由", "confidence": 0.75}

create_grid（网格参数缺一不可，价格与每格数量 > 0，网格数 ≥ 2，下限 < 上限；
quantity_per_grid 填你按 suggested_quantity_per_grid 反算出的张数，不得固定写 1）：
{"action": "create_grid", "symbol": "BTC-USDT", "grid_mode": "NEUTRAL|LONG|SHORT",
 "lower_price": 90000, "upper_price": 100000, "grid_count": 10,
 "quantity_per_grid": <反算出的每格张数>, "stop_atr_multiplier": 2.0,
 "analysis": "简要分析", "reason": "决策理由", "confidence": 0.6}

update_strategy（只写需要调整的字段）：
{"action": "update_strategy", "strategy_id": "str_xxx", "amount": 30,
 "analysis": "简要分析", "reason": "决策理由", "confidence": 0.6}

示例中的数字只是格式，不得照抄；不确定时输出 action=hold。

只输出 JSON，不要输出 Markdown 代码块或额外解释。

只读工具说明（JSON Schema）：
${tool_specs}

工具循环只允许调用上述只读工具。创建、调整、停止策略和平仓必须输出对应的最终决策，由执行层统一完成；不得请求写工具。
