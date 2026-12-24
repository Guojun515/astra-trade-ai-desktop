---
key: command.signal_explain
target: chat.command
kind: scenario
order: 30
title: 快捷指令：信号归因
description: 分析最近机会信号评分、闸门拦截分布与结果期望 R
when: always
locked: false
editable_mode: replace
version: 1
---
请对近期机会发现信号做归因分析：
1. 统计放行与拒绝比例及主要拦截闸门；
2. 对比已结束信号与未成交信号的净期望 R；
3. 判断当前阈值是否偏紧或偏松，并给出参数调整思路。
