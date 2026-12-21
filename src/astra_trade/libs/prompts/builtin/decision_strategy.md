---
key: decision.strategy
target: agent.decision
kind: policy
order: 20
title: 策略与持仓监控规则
description: 已有策略监控、止盈继承与提前止损/止盈约束
when: always
locked: false
editable_mode: replace
version: 2
---
策略与持仓监控规则：
- 已有运行中或已持仓策略时优先监控、调整或退出，不得重复创建同交易对策略；
- 同交易对若只有未成交的限价挂单策略（`pending_entry`），新候选通过复核时可正常输出 `open_direct`（携带新 `signal_id` 与 `direction`），执行层会撤销旧挂单并按新信号改价重挂，旧信号标记为已被替代；若认为旧挂单更优则输出 `hold` 否决新候选；
- Agent 创建的策略止盈模式必须继承风控管理，你不能自行选择或关闭止盈；
- 对 agent_monitored=true 的策略，可在固定止盈到达前根据风险提前止损或提前止盈；
- 固定止盈到达后由 Worker 自动止盈，不要重复提交平仓；不得对 agent_monitored=false 的策略执行监控平仓。
