"""枚举编码 → 中文展示标签的统一映射。

数据库与 API 始终保存英文编码；界面展示统一走本模块，
未收录的编码原样返回，避免新增枚举时界面出现空白。
"""

from __future__ import annotations

from typing import Any

# 订单状态（trading.domain.OrderStatus）
ORDER_STATUS: dict[str, str] = {
    "pending_new": "待上报",
    "new": "待成交",
    "partially_filled": "部分成交",
    "filled": "已成交",
    "cancel_pending": "撤单中",
    "canceled": "已撤销",
    "rejected": "已拒绝",
    "unknown": "未知",
}

# 委托方向 / 类型
SIDE: dict[str, str] = {"buy": "买入", "sell": "卖出"}
ORDER_TYPE: dict[str, str] = {"limit": "限价", "market": "市价"}

# 持仓方向与 AI 决策方向
POSITION_SIDE: dict[str, str] = {"long": "多", "short": "空"}
DIRECTION: dict[str, str] = {"long": "做多", "short": "做空", "ai": "AI 决策"}

# 策略创建主体与模式
STRATEGY_SOURCE: dict[str, str] = {"MANUAL": "人工创建", "AGENT": "Agent 创建"}
STRATEGY_MODE: dict[str, str] = {"DIRECT": "直接交易", "GRID": "网格交易"}

# 策略状态：编码 → (中文文案, 语义色)
STRATEGY_STATUS: dict[str, tuple[str, str]] = {
    "running": ("运行中", "success"),
    "paused": ("已暂停", "warning"),
    "starting": ("启动中", "info"),
    "pending_entry": ("限价挂单中", "info"),
    "stopping": ("停止中", "warning"),
    "stopped": ("已停止", "neutral"),
    "expired": ("已过期", "neutral"),
    "error": ("异常", "danger"),
    "draft": ("草稿", "neutral"),
}
TAKE_PROFIT_MODE: dict[str, str] = {
    "NONE": "不启用",
    "MANUAL": "固定距离",
    "AGENT": "AI 决策",
}
# 风控管理与 Agent 策略可选的止盈模式；不启用止盈只能由人工策略使用。
RISK_TAKE_PROFIT_MODE: dict[str, str] = {
    "MANUAL": "固定距离",
    "AGENT": "AI 决策",
}
GRID_MODE: dict[str, str] = {"NEUTRAL": "中性", "LONG": "做多", "SHORT": "做空"}

# 保证金 / 持仓模式
# 现货账户没有保证金与持仓模式，映射中不再保留 spot。
MARGIN_MODE: dict[str, str] = {"cross": "全仓", "isolated": "逐仓"}
POSITION_MODE: dict[str, str] = {
    "single_side": "单向持仓",
    "dual_side": "双向持仓",
}

# 账户类型（storage.models.exchange.ACCOUNT_TYPES）
ACCOUNT_TYPE: dict[str, str] = {
    "spot": "现货账户",
    "futures": "合约账户",
    "margin": "杠杆账户",
    "option": "期权账户",
}

# 风控记录类型与状态（trading.risk.config.RiskRecordType）
RECORD_TYPE: dict[str, str] = {
    "check": "风控检查",
    "protection": "保护触发",
    "stop_trigger": "止损触发",
    "early_stop": "提前止损",
    "config_change": "配置变更",
    "global_stop": "全局停止",
}
RECORD_STATUS: dict[str, str] = {
    "rejected": "已拒绝",
    "allowed": "已通过",
    "triggered": "已触发",
    "skipped": "已跳过",
    "applied": "已生效",
    "saved": "已保存",
    "enabled": "已启用",
    "disabled": "已关闭",
    "requested": "已请求",
    "active": "生效中",
    "pending": "待生效",
    "closed": "已关闭",
    "failed": "失败",
    "unknown": "状态未知",
}

# 后台进程状态
PROCESS_STATE: dict[str, str] = {
    "healthy": "健康",
    "ok": "正常",
    "running": "运行中",
    "ready": "就绪",
    "starting": "启动中",
    "degraded": "降级",
    "error": "错误",
    "failed": "失败",
    "stopped": "已停止",
    "disabled": "未启用",
    "offline": "离线",
    "unavailable": "不可用",
}

# 后台服务显示名：API 返回内部小写编码，界面统一展示中文服务名称，
# 与顶栏状态灯、启动页模块、系统设置与退出提示保持一致。
PROCESS_NAME: dict[str, str] = {
    "supervisor": "后台服务",
    "agent": "AI 研判",
    "worker": "交易执行",
    "intel": "舆情采集",
    "desktop": "桌面界面",
}

# Agent 动作与工具调用状态（agent.contracts.AgentAction）
AGENT_ACTION: dict[str, str] = {
    "hold": "持有",
    "open_direct": "开仓",
    "create_grid": "创建网格",
    "update_strategy": "调整策略",
    "close_position": "平仓",
    "stop_strategy": "停止策略",
    "early_exit": "提前退出",
}
TOOL_STATUS: dict[str, str] = {"ok": "成功", "error": "失败", "timeout": "超时"}

# 交易事件（trading.domain.TradeEventType）
TRADE_EVENT_TYPE: dict[str, str] = {
    "order_created": "订单创建",
    "order_submitted": "订单已提交",
    "order_accepted": "订单已受理",
    "order_partially_filled": "部分成交",
    "order_filled": "订单成交",
    "order_canceled": "订单已撤销",
    "order_rejected": "订单被拒绝",
    "order_unknown": "订单状态未知",
    "position_updated": "持仓更新",
    "account_updated": "账户更新",
    "reconciled": "对账完成",
    "trading_paused": "交易已暂停",
    "trading_resumed": "交易已恢复",
}

# 策略事件（strategy.models.StrategyEventType）
STRATEGY_EVENT_TYPE: dict[str, str] = {
    "created": "策略已创建",
    "started": "策略已启动",
    "paused": "策略已暂停",
    "resumed": "策略已恢复",
    "stopped": "策略已停止",
    "plan_generated": "生成交易计划",
    "order_placed": "订单已下单",
    "position_opened": "开仓",
    "position_closed": "平仓",
    "filled": "成交",
    "replenished": "网格补单",
    "adjusted": "网格调整",
    "migrated": "策略迁移重挂",
    "error": "策略错误",
}

# 兼容历史事件与风控事件的补充映射
EVENT_TYPE: dict[str, str] = {
    **TRADE_EVENT_TYPE,
    **STRATEGY_EVENT_TYPE,
    **RECORD_TYPE,
    "strategy_paused": "策略已暂停",
    "strategy_started": "策略已启动",
    "risk_stop_loss": "风控止损",
    "risk_rejected": "风控拒单",
    "risk_stop_triggered": "止损触发",
}


def code_label(mapping: dict[str, str], code: Any) -> str:
    """把编码转换为中文标签；未收录或为空时原样返回。"""
    text = "" if code is None else str(code)
    return mapping.get(text, text)


# 下单方向 + 是否只平仓 → 期货开/平语义（买入开多、买入平空、卖出开空、卖出平多）
_ORDER_OPEN_CLOSE: dict[tuple[str, bool], str] = {
    ("buy", False): "开多",
    ("buy", True): "平空",
    ("sell", False): "开空",
    ("sell", True): "平多",
}


def order_action_label(side: Any, reduce_only: Any) -> str:
    """按下单方向与只平仓标志推导「开多/平空/开空/平多」。

    Args:
        side: 订单方向编码，``buy`` / ``sell``。
        reduce_only: 是否为只平仓单（bool 或 0/1）。

    Returns:
        开平仓语义文案；方向无法判定时回退到 ``买入/卖出``。
    """
    code = "" if side is None else str(side)
    label = _ORDER_OPEN_CLOSE.get((code, bool(reduce_only)))
    return label or code_label(SIDE, code)


def account_type_label(account_type: Any, *, demo: bool = False) -> str:
    """账户类型展示文案；模拟交易所的账户加「模拟」前缀。

    Args:
        account_type: 账户类型编码，如 ``futures``。
        demo: 是否为模拟交易所下的账户。

    Returns:
        形如 ``合约账户`` 或 ``模拟合约账户`` 的文案。
    """
    text = code_label(ACCOUNT_TYPE, account_type) or "账户"
    return f"模拟{text}" if demo else text


__all__ = [
    "ACCOUNT_TYPE",
    "AGENT_ACTION",
    "DIRECTION",
    "EVENT_TYPE",
    "GRID_MODE",
    "MARGIN_MODE",
    "ORDER_STATUS",
    "ORDER_TYPE",
    "POSITION_MODE",
    "POSITION_SIDE",
    "PROCESS_NAME",
    "PROCESS_STATE",
    "RECORD_STATUS",
    "RECORD_TYPE",
    "RISK_TAKE_PROFIT_MODE",
    "SIDE",
    "STRATEGY_EVENT_TYPE",
    "STRATEGY_MODE",
    "STRATEGY_SOURCE",
    "STRATEGY_STATUS",
    "TAKE_PROFIT_MODE",
    "TOOL_STATUS",
    "TRADE_EVENT_TYPE",
    "account_type_label",
    "code_label",
    "order_action_label",
]
