---
key: command.risk_check
target: chat.command
kind: scenario
order: 20
title: 快捷指令：风控体检
description: 体检风控参数、仓位集中度、杠杆与强制止损覆盖率
when: always
locked: false
editable_mode: replace
version: 1
---
请对当前账户做一次全面风控体检：
1. 对比当前风控上限与在途持仓占用比例；
2. 检查是否存在同向仓位过度集中或杠杆偏高；
3. 确认所有持仓策略均有有效强制止损保护；
4. 按严重度输出问题清单与收紧建议。
