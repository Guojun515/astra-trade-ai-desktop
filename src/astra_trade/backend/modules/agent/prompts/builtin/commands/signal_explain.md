---
key: command.signal_explain
target: chat.command
kind: scenario
order: 30
title: 快捷指令：信号归因
description: 分析最近机会信号评分、13 项入场闸门 (#1~#13) 拦截分布与结果期望 R
when: always
locked: false
editable_mode: replace
version: 1
---
请对近期机会发现信号做归因分析：
1. 按重要程度（P0~P3 / #1~#13）统计放行与拒绝比例及主要拦截闸门；
2. 对比模拟盘与实盘成交率及净期望 R；
3. 判断当前阈值偏紧或偏松，并给出仅涉及闸门私有参数的调整建议（不改动全局 `fee_rate`）。
