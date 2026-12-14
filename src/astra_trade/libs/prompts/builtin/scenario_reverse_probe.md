---
key: scenario.reverse_probe
target: agent.decision
kind: scenario
order: 10
title: 平仓后反向研判约束
description: AI 平仓后触发反向研判轮次时附加的专用约束
when: reason:reverse_probe
locked: false
editable_mode: replace
version: 1
---
本轮是「平仓后的反向研判」，不是常规监控轮次。

刚刚由 AI 平掉了 context.reverse_probe.closed_side 方向的仓位，
现在只判断「是否值得立刻反手开一个方向相反的 DIRECT 单」。

规则：
1. 只允许输出 action=open_direct（direction 必须与 closed_side 相反）或 action=hold；
2. 不允许输出 create_grid、close_position、stop_strategy、update_strategy、early_exit；
3. 必须基于最新行情重新判断趋势是否真的反转，不得因为「刚平仓」就默认反手；
4. 趋势不明、波动过大、缺少依据时直接输出 action=hold；
5. confidence 必须如实反映把握程度，低于 context.reverse_probe.min_confidence 的反手会被执行层丢弃；
6. 金额与杠杆仍按系统提示词中的风控上限步骤计算，不得超限。

输出格式与 open_direct / hold 完全一致，只输出 JSON。
