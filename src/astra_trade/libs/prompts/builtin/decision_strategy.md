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
version: 1
---
策略与持仓监控规则：
- 已有运行策略时优先监控、调整或退出，不得重复创建同交易对策略；
- Agent 创建的策略止盈模式必须继承风控管理，你不能自行选择或关闭止盈；
- 对 agent_monitored=true 的策略，可在固定止盈到达前根据风险提前止损或提前止盈；
- 固定止盈到达后由 Worker 自动止盈，不要重复提交平仓；不得对 agent_monitored=false 的策略执行监控平仓。
