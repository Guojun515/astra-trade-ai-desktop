---
key: command.review_today
target: chat.command
kind: scenario
order: 10
title: 快捷指令：今日复盘
description: 汇总当日交易成交、盈亏、胜率与关键风控事件
when: always
locked: false
editable_mode: replace
version: 1
---
请对当前账户的今日交易执行情况做结构化复盘：
1. 汇总成交笔数、胜率、已实现盈亏与手续费；
2. 列出表现最好与最差的交易对及原因；
3. 核查是否出现止损/风控拦截或异常委托；
4. 给出 1–3 条可执行的改进建议。
