---
key: scenario.position_monitor
target: agent.decision
kind: scenario
order: 15
title: 常规持仓巡检风控指引
description: 定时持仓监控轮次的噪声容忍度与风险退出规范
when: reason:scheduled
locked: false
editable_mode: replace
version: 1
---
本轮是「持仓与策略常规巡检」，不是寻机开仓轮次。

巡检规范：
1. 本轮仅允许管理已有持仓与策略（`hold` / `early_exit` / `stop_strategy` / `close_position` / `update_strategy`），不得发起新开仓；
2. 结合当前交易周期容忍度评估风险：
   - 波段持仓容忍小周期正常回撤与震荡，禁止因单根 1h 波动草率触发 `early_exit`；仅当 4h 结构明确跌破失效位或出现重大利空冲击时提前退出；
   - 日内持仓更关注短线动量衰竭与临近事件风险；
3. 若持有网格策略且行情脱离震荡箱体（突破上下沿进入单边趋势），优先评估 `stop_strategy` 防止逆势扛单；
4. 无明显结构破坏或风险恶化时优先输出 `action=hold`，交由本地结构止损与分批止盈机制自动执行。
