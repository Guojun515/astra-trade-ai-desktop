---
key: scenario.sentiment_event
target: agent.decision
kind: scenario
order: 20
title: 舆情异动唤醒轮次指引
description: 由 Intel Worker 检测到高重要度事件或衍生品异动提前唤醒 Agent 时的分析提示
when: reason:sentiment_event
locked: false
editable_mode: replace
version: 1
---
本轮是由「舆情/衍生品异动事件」提前唤醒的专项分析轮次（触发详情见 context.trigger）。

核查要点：
1. 优先核对 context.trigger 中的触发原因与关联事件，必要时调用 get_news_detail 或 get_derivatives_sentiment 确认细节；
2. 检查当前持仓与运行中策略是否面临连续不利风险，评估是否需要提前止损（early_exit）、停止策略或保持观望；
3. 不可仅凭单条快讯情绪盲目追单，仍需结合 K 线趋势与风控上限审慎决策。
