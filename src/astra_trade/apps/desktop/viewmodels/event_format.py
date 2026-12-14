"""交易与策略事件的展示格式化：payload 转人话摘要与参数行。

仪表盘与交易管理页共用；这里只做纯文本格式化，不依赖任何 Qt 组件。
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any

from astra_trade.apps.desktop.viewmodels.formatting import decimal_text
from astra_trade.apps.desktop.viewmodels.labels import (
    AGENT_ACTION,
    DIRECTION,
    EVENT_TYPE,
    ORDER_STATUS,
    ORDER_TYPE,
    POSITION_SIDE,
    RECORD_STATUS,
    SIDE,
    code_label,
)

# 摘要与参数弹窗里 payload 字段的中文标签；字典顺序即摘要展示顺序。
PAYLOAD_FIELD_LABELS: dict[str, str] = {
    "symbol": "交易对",
    "side": "方向",
    "volume": "数量",
    "price": "价格",
    "order_type": "委托类型",
    "status": "订单状态",
    "filled_volume": "已成交",
    "avg_price": "成交均价",
    "stop_loss_price": "止损价",
    "take_profit_price": "止盈价",
    "position_side": "持仓方向",
    "level": "网格档位",
    "overall_stop_price": "整体止损价",
    "trade_id": "成交编号",
    "reason": "原因",
    "message": "说明",
    "detail": "详情",
    "currency": "币种",
    "equity": "账户权益",
    "available": "可用保证金",
    "count": "持仓笔数",
    "orders": "订单笔数",
    "positions": "持仓笔数",
}

# 需要按金额/数量格式化的 payload 字段（小数全零保留两位，否则保留 8 位）。
NUMERIC_PAYLOAD_KEYS: frozenset[str] = frozenset(
    {
        "amount",
        "avg_price",
        "available",
        "budget",
        "equity",
        "fee",
        "filled_volume",
        "margin",
        "notional",
        "overall_stop_price",
        "price",
        "realized_pnl",
        "stop_loss_price",
        "take_profit_price",
        "unrealized_pnl",
        "volume",
    }
)


# 枚举编码字段的中文映射：摘要与参数弹窗都不直接展示英文编码。
ENUM_PAYLOAD_LABELS: dict[str, dict[str, str]] = {
    "side": SIDE,
    "order_type": ORDER_TYPE,
    "position_side": POSITION_SIDE,
    "status": ORDER_STATUS,
}


def payload_value_text(key: str, value: Any) -> str:
    """把 payload 标量值转成展示文本；枚举转中文，金额/数量统一精度。"""
    mapping = ENUM_PAYLOAD_LABELS.get(key)
    if mapping is not None:
        return code_label(mapping, value)
    if key in NUMERIC_PAYLOAD_KEYS and not isinstance(value, bool):
        try:
            Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            return str(value)
        return decimal_text(value)
    return str(value)


def detail_summary(value: Any) -> str:
    """处理 payload ``detail`` 字段的摘要文本；嵌套键值继续转人话。"""
    if isinstance(value, dict):
        return payload_summary(value)
    return str(value).strip()


def payload_summary(payload: dict[str, Any]) -> str:
    """生成 payload 关键字段的人话摘要；结构化内容留到参数弹窗查看。"""
    parts: list[str] = []
    for key, field_label in PAYLOAD_FIELD_LABELS.items():
        value = payload.get(key)
        if value is None or value == "":
            continue
        if key == "detail":
            text = detail_summary(value)
            if text:
                parts.append(text)
            continue
        # 列表与字典是结构化内容，摘要里只保留可读的标量字段。
        if isinstance(value, (dict, list)):
            continue
        parts.append(f"{field_label} {payload_value_text(key, value)}")
    checks = payload.get("checks")
    if isinstance(checks, dict):
        failed = sorted(str(name) for name, ok in checks.items() if not ok)
        if failed:
            parts.append(f"未通过检查：{'、'.join(failed)}")
        else:
            parts.append(f"{len(checks)} 项风控检查全部通过")
    orders = payload.get("orders")
    if isinstance(orders, list) and orders:
        parts.append(f"涉及 {len(orders)} 笔订单")
    unknown = payload.get("unknown_orders")
    if isinstance(unknown, list) and unknown:
        parts.append(f"状态不明订单：{'、'.join(str(item) for item in unknown)}")
    return "，".join(parts)[:160]


# AI 动态流结果文本的上限：决策行保留可读摘要，其他任务直接截断。
_AI_RESULT_LIMIT = 120
_AI_REASON_LIMIT = 48
# 非决策返回里优先展示的文本字段（越靠前越像人话）。
_AI_TEXT_FIELDS = ("analysis", "summary", "conclusion", "reason", "message", "content", "text")


def _json_object(text: str) -> dict[str, Any] | None:
    """从文本中截取第一个 JSON 对象；解析失败返回 None。"""
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        payload = json.loads(text[start : end + 1])
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _clip_ai_text(text: str) -> str:
    """截断到动态流可接受的长度。"""
    clean = " ".join(str(text).split())
    return clean[:_AI_RESULT_LIMIT] + ("…" if len(clean) > _AI_RESULT_LIMIT else "")


def _decision_line(decision: dict[str, Any]) -> str:
    """决策 JSON 渲染为「动作 · 方向 · 置信度 · 理由」。"""
    parts = [f"动作={code_label(AGENT_ACTION, decision.get('action'))}"]
    direction = str(decision.get("direction") or "")
    if direction in DIRECTION:
        parts.append(f"方向={DIRECTION[direction]}")
    confidence = decision.get("confidence")
    try:
        if confidence is not None:
            parts.append(f"置信度 {float(confidence) * 100:.0f}%")
    except (TypeError, ValueError):
        pass
    reason = str(decision.get("reason") or "").strip()
    if reason:
        suffix = "…" if len(reason) > _AI_REASON_LIMIT else ""
        parts.append(f"理由 {reason[:_AI_REASON_LIMIT]}{suffix}")
    return " · ".join(parts)


def _structured_line(payload: dict[str, Any]) -> str:
    """把结构化返回压成人话，不直接抛 JSON 花括号。

    Args:
        payload: 已解析的返回对象。

    Returns:
        决策、工具调用或普通结构化结果的一句话描述。
    """
    if "action" in payload:
        return _decision_line(payload)
    tool = payload.get("tool")
    if isinstance(tool, str) and tool:
        arguments = payload.get("arguments")
        keys = ", ".join(list(arguments)[:3]) if isinstance(arguments, dict) else ""
        return f"调用工具 {tool}" + (f"（参数：{keys}）" if keys else "")
    for key in _AI_TEXT_FIELDS:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return _clip_ai_text(value)
    pairs = [
        f"{key}={value}"
        for key, value in payload.items()
        if isinstance(value, (str, int, float, bool))
    ]
    if pairs:
        return _clip_ai_text(" · ".join(pairs[:4]))
    return "已返回结构化结果"


def agent_result_text(data: dict[str, Any]) -> str:
    """把一次 AI 调用的返回压缩成一行结果，不拼接完整入参也不输出 JSON。

    Args:
        data: Agent 推送的模型调用事件（含 ``response`` / ``error``）。

    Returns:
        决策类返回为「动作 · 方向 · 置信度 · 理由」；工具调用为「调用工具 …」；
        其他结构化或文本返回统一截断到 120 字。
    """
    if data.get("status") == "error" and data.get("error"):
        return _clip_ai_text(data["error"])
    raw = data.get("response")
    if raw is None:
        return "（无返回）"
    parsed = raw if isinstance(raw, dict) else _json_object(str(raw))
    if parsed is not None:
        return _structured_line(parsed)
    text = str(raw).strip()
    if not text:
        return "（无返回）"
    return _clip_ai_text(text)


def event_category(event: dict[str, Any]) -> str:
    """事件类别：优先采用后端分类，旧事件按类型与内容推断。"""
    category = event.get("category")
    categories = {"strategy": "策略", "trade": "交易", "risk": "风控", "other": "其他"}
    if category in categories:
        return categories[str(category)]
    if category in {"策略", "交易", "风控", "其他"}:
        return str(category)
    text = f"{event.get('event_type', '')} {event.get('payload', '')}".lower()
    if any(key in text for key in ("risk", "stop_loss", "kill")):
        return "风控"
    if "strategy" in text:
        return "策略"
    if any(key in text for key in ("order", "fill", "trade", "position", "cancel")):
        return "交易"
    return "其他"


def event_summary(event: dict[str, Any]) -> str:
    """事件详情摘要：策略名称、类型中文标签与业务消息。"""
    label = code_label(EVENT_TYPE, event.get("event_type"))
    strategy_name = str(event.get("strategy_name") or "").strip()
    if strategy_name:
        label = f"{strategy_name} · {label}"
    if event_category(event) == "风控" and event.get("status"):
        label = f"{label} · {code_label(RECORD_STATUS, event['status'])}"
    message = str(event.get("message") or "").strip()
    payload = event.get("payload")
    if message:
        body = message
    elif isinstance(payload, dict):
        body = payload_summary(payload)
    else:
        body = str(payload or "").strip()
    return f"{label}：{body}"[:200] if body else label


def event_params_lines(event: dict[str, Any]) -> list[str]:
    """构造参数弹窗的键值行；首行为事件类型，空参数时只有首行。"""
    payload = event.get("payload")
    data = payload if isinstance(payload, dict) else {}
    label = code_label(EVENT_TYPE, event.get("event_type"))
    lines = [f"事件类型：{label}"]
    if event.get("strategy_name"):
        lines.append(f"策略：{event['strategy_name']}")
    if event.get("symbol"):
        lines.append(f"交易对：{event['symbol']}")
    if event.get("message"):
        lines.append(f"消息：{event['message']}")
    if event_category(event) == "风控" and event.get("status"):
        lines.append(f"状态：{code_label(RECORD_STATUS, event['status'])}")
    if event.get("local_order_id"):
        lines.append(f"订单：{event['local_order_id']}")
    for key, value in data.items():
        if value is None or value == "":
            continue
        field_label = PAYLOAD_FIELD_LABELS.get(str(key), str(key))
        if isinstance(value, (dict, list)):
            text = json.dumps(value, ensure_ascii=False, indent=2, default=str)
        else:
            text = payload_value_text(str(key), value)
        lines.append(f"{field_label}：{text}")
    return lines


def event_raw_json(event: dict[str, Any]) -> str:
    """事件附加参数的原始 JSON 文本；没有参数时返回空串。"""
    payload = event.get("payload")
    data = payload if isinstance(payload, dict) else {}
    return json.dumps(data, ensure_ascii=False, indent=2, default=str) if data else ""


__all__ = [
    "ENUM_PAYLOAD_LABELS",
    "NUMERIC_PAYLOAD_KEYS",
    "PAYLOAD_FIELD_LABELS",
    "agent_result_text",
    "detail_summary",
    "event_category",
    "event_params_lines",
    "event_raw_json",
    "event_summary",
    "payload_summary",
    "payload_value_text",
]
