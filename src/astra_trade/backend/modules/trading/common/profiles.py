"""统一交易方案（Trading Profile）的默认预设、白名单字段与合并校验。

核心约束：
1. 每种周期（日内 / 波段 / 中长线）均提供开箱即用的默认方案；
2. 内置方案允许用户直接修改，修改后以持久化内容为准，且提供恢复默认能力；
3. 账户安全底线（enable_trading / global_stop / stop_loss_enabled / max_leverage /
   max_total_position_amount）严禁进入方案或被方案应用覆盖。
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from astra_trade.backend.modules.market.service import GATE_RULE_SPECS

# 允许存入方案的 setup_config（信号配置）风格字段（闸门参数统一收敛至 ``gates`` 按 gate_code 映射）。
ALLOWED_SETUP_PROFILE_KEYS: tuple[str, ...] = (
    "scan_profile",
    "trend_timeframe",
    "structure_timeframe",
    "trigger_timeframe",
    "signal_valid_bars",
    "enabled_setups",
    "gates",
)

# 允许存入方案的 risk_config（风控配置）风格字段。
ALLOWED_RISK_PROFILE_KEYS: tuple[str, ...] = (
    "atr_timeframe",
    "atr_period",
    "atr_multiplier",
    "take_profit_mode",
    "take_profit",
    "take_profit_atr_multiplier",
    "trailing_stop_enabled",
    "breakeven_trigger_atr",
    "breakeven_fee_buffer",
    "trailing_stop_atr",
)

# 严禁随交易方案切换的账户安全底线字段。
FORBIDDEN_SAFETY_KEYS: tuple[str, ...] = (
    "enable_trading",
    "global_stop",
    "stop_loss_enabled",
    "max_leverage",
    "max_total_position_amount",
)

# 唯一真相源：从 market.service.GATE_RULE_SPECS 派生默认启用闸门列表。
DEFAULT_ENABLED_GATES: tuple[str, ...] = tuple(
    spec.code for spec in GATE_RULE_SPECS if spec.default_enabled
)


def _build_gates_preset(**overrides: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """构造按 ``gate_code`` 索引的闸门参数字典。"""
    result: dict[str, dict[str, Any]] = {
        spec.code: {
            "enabled": spec.default_enabled,
            "params": {p.key: p.default for p in spec.params},
        }
        for spec in GATE_RULE_SPECS
    }
    for code, patch in overrides.items():
        if code not in result:
            continue
        if "enabled" in patch:
            result[code]["enabled"] = bool(patch["enabled"])
        if isinstance(patch.get("params"), Mapping):
            result[code]["params"].update(dict(patch["params"]))
    return result


# 按周期的默认内置方案：缺失项自动由此填充，用户修改后以修改值为准。
DEFAULT_TRADING_PROFILES: tuple[dict[str, Any], ...] = (
    {
        "profile_id": "builtin_intraday",
        "name": "日内-稳健",
        "description": "4h/1h/15m 日内周期预设，默认可修改，修改后以用户保存为准。",
        "is_builtin": True,
        "sort_order": 10,
        "setup_params": {
            "scan_profile": "intraday",
            "trend_timeframe": "4h",
            "structure_timeframe": "1h",
            "trigger_timeframe": "15m",
            "signal_valid_bars": 4,
            "enabled_setups": ["trend_pullback", "range_reversion"],
            "gates": _build_gates_preset(
                G0_SCORE={"params": {"min_score": 55}},
                G3_NET_RR={"params": {"min_rr": "1.5"}},
                G6_HEADROOM={"params": {"min_headroom_r": 0.7}},
                G11_CORR_EXP={"params": {"max_same_direction": 2}},
            ),
        },
        "risk_params": {
            "atr_timeframe": "1h",
            "atr_period": 14,
            "atr_multiplier": "2.0",
            "take_profit_mode": "AGENT",
            "take_profit": None,
            "take_profit_atr_multiplier": "4.0",
            "trailing_stop_enabled": True,
            "breakeven_trigger_atr": "1.0",
            "breakeven_fee_buffer": "0.0015",
            "trailing_stop_atr": "1.0",
        },
    },
    {
        "profile_id": "builtin_swing",
        "name": "波段-标准",
        "description": "1d/4h/1h 波段周期预设，默认可修改，修改后以用户保存为准。",
        "is_builtin": True,
        "sort_order": 20,
        "setup_params": {
            "scan_profile": "swing",
            "trend_timeframe": "1d",
            "structure_timeframe": "4h",
            "trigger_timeframe": "1h",
            "signal_valid_bars": 3,
            "enabled_setups": ["trend_pullback", "range_reversion"],
            "gates": _build_gates_preset(
                G0_SCORE={"params": {"min_score": 60}},
                G3_NET_RR={"params": {"min_rr": "2.0"}},
                G6_HEADROOM={"params": {"min_headroom_r": 1.5}},
                G11_CORR_EXP={"params": {"max_same_direction": 2}},
            ),
        },
        "risk_params": {
            "atr_timeframe": "4h",
            "atr_period": 14,
            "atr_multiplier": "2.0",
            "take_profit_mode": "AGENT",
            "take_profit": None,
            "take_profit_atr_multiplier": "4.0",
            "trailing_stop_enabled": True,
            "breakeven_trigger_atr": "1.0",
            "breakeven_fee_buffer": "0.0015",
            "trailing_stop_atr": "1.2",
        },
    },
    {
        "profile_id": "builtin_position",
        "name": "中长线-趋势",
        "description": "1w/1d/4h 中长线周期预设，默认可修改，修改后以用户保存为准。",
        "is_builtin": True,
        "sort_order": 30,
        "setup_params": {
            "scan_profile": "position",
            "trend_timeframe": "1w",
            "structure_timeframe": "1d",
            "trigger_timeframe": "4h",
            "signal_valid_bars": 3,
            "enabled_setups": ["trend_pullback", "range_reversion"],
            "gates": _build_gates_preset(
                G0_SCORE={"params": {"min_score": 65}},
                G3_NET_RR={"params": {"min_rr": "2.2"}},
                G6_HEADROOM={"params": {"min_headroom_r": 1.5}},
                G11_CORR_EXP={"params": {"max_same_direction": 1}},
            ),
        },
        "risk_params": {
            "atr_timeframe": "4h",
            "atr_period": 14,
            "atr_multiplier": "2.5",
            "take_profit_mode": "AGENT",
            "take_profit": None,
            "take_profit_atr_multiplier": "5.0",
            "trailing_stop_enabled": True,
            "breakeven_trigger_atr": "1.2",
            "breakeven_fee_buffer": "0.0015",
            "trailing_stop_atr": "1.5",
        },
    },
)

_DEFAULT_BY_ID: dict[str, dict[str, Any]] = {
    str(item["profile_id"]): item for item in DEFAULT_TRADING_PROFILES
}
_DEFAULT_BY_SCAN_PROFILE: dict[str, dict[str, Any]] = {
    str(item["setup_params"]["scan_profile"]): item for item in DEFAULT_TRADING_PROFILES
}


def default_profile_for_id(profile_id: str) -> dict[str, Any] | None:
    """按 ID 返回内置默认方案深拷贝。"""
    item = _DEFAULT_BY_ID.get(profile_id)
    return copy.deepcopy(item) if item is not None else None


def default_profile_for_cycle(scan_profile: str | None) -> dict[str, Any]:
    """按周期标识返回默认兜底方案，未知周期回退波段预设。"""
    key = str(scan_profile or "swing").strip().lower()
    item = _DEFAULT_BY_SCAN_PROFILE.get(key) or _DEFAULT_BY_ID["builtin_swing"]
    return copy.deepcopy(item)


def sanitize_setup_params(
    raw: Mapping[str, Any] | None,
    *,
    fallback: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """清洗信号风格参数并用对应周期默认值补齐缺失键。"""
    src = raw if isinstance(raw, Mapping) else {}
    cycle = src.get("scan_profile") or (fallback.get("scan_profile") if fallback else None)
    base = (
        copy.deepcopy(dict(fallback))
        if isinstance(fallback, Mapping)
        else copy.deepcopy(default_profile_for_cycle(str(cycle or "swing"))["setup_params"])
    )
    result: dict[str, Any] = {}
    for key in ALLOWED_SETUP_PROFILE_KEYS:
        if key == "gates":
            base_gates = base.get("gates")
            gates: dict[str, dict[str, Any]] = (
                copy.deepcopy(dict(base_gates)) if isinstance(base_gates, Mapping) else {}
            )
            raw_gates = src.get("gates")
            if isinstance(raw_gates, Mapping):
                for code, entry in raw_gates.items():
                    if not isinstance(entry, Mapping):
                        continue
                    cur = gates.setdefault(str(code), {"enabled": True, "params": {}})
                    if "enabled" in entry:
                        cur["enabled"] = bool(entry["enabled"])
                    if isinstance(entry.get("params"), Mapping):
                        cur_params = dict(cur.get("params") or {})
                        cur_params.update(dict(entry["params"]))
                        cur["params"] = cur_params
            result["gates"] = gates
        elif key in src and src[key] is not None:
            result[key] = copy.deepcopy(src[key])
        elif key in base:
            result[key] = copy.deepcopy(base[key])
    return result


def sanitize_risk_params(
    raw: Mapping[str, Any] | None,
    *,
    fallback: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """清洗风控风格参数（强制剔除账户安全底线）并用默认值补齐缺失键。"""
    src = raw if isinstance(raw, Mapping) else {}
    base = (
        copy.deepcopy(dict(fallback))
        if isinstance(fallback, Mapping)
        else copy.deepcopy(default_profile_for_cycle("swing")["risk_params"])
    )
    result: dict[str, Any] = {}
    for key in ALLOWED_RISK_PROFILE_KEYS:
        if key in FORBIDDEN_SAFETY_KEYS:
            continue
        if key in src:
            result[key] = copy.deepcopy(src[key])
        elif key in base:
            result[key] = copy.deepcopy(base[key])
    return result


def _norm_num(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    try:
        return round(float(value), 6)
    except (TypeError, ValueError):
        return str(value).strip()


def matches_profile(
    profile: Mapping[str, Any],
    setup_cfg: Mapping[str, Any] | None,
    risk_cfg: Mapping[str, Any] | None,
) -> bool:
    """判断当前账户生效的信号/风控配置是否与某交易方案一致（用于识别「已微调」状态）。"""
    sp = profile.get("setup_params")
    rp = profile.get("risk_params")
    if isinstance(setup_cfg, Mapping) and isinstance(sp, Mapping):
        if "scan_profile" in sp and _norm_num(setup_cfg.get("scan_profile")) != _norm_num(
            sp.get("scan_profile")
        ):
            return False
        cur_setups = sorted(str(x) for x in (setup_cfg.get("enabled_setups") or []))
        prof_setups = sorted(str(x) for x in (sp.get("enabled_setups") or []))
        if "enabled_setups" in sp and cur_setups != prof_setups:
            return False
        prof_gates = sp.get("gates")
        cur_gates = setup_cfg.get("gates")
        if isinstance(prof_gates, Mapping) and isinstance(cur_gates, Mapping):
            for code, entry in prof_gates.items():
                if not isinstance(entry, Mapping):
                    continue
                cur_entry = cur_gates.get(code)
                if not isinstance(cur_entry, Mapping):
                    return False
                if "enabled" in entry and bool(cur_entry.get("enabled")) != bool(
                    entry.get("enabled")
                ):
                    return False
                prof_params = entry.get("params")
                cur_params = cur_entry.get("params")
                if isinstance(prof_params, Mapping):
                    cur_pm = cur_params if isinstance(cur_params, Mapping) else {}
                    for pk, pv in prof_params.items():
                        if _norm_num(cur_pm.get(pk)) != _norm_num(pv):
                            return False
    if isinstance(risk_cfg, Mapping) and isinstance(rp, Mapping):
        for key in (
            "atr_timeframe",
            "atr_period",
            "atr_multiplier",
            "take_profit_mode",
            "take_profit_atr_multiplier",
            "trailing_stop_enabled",
            "breakeven_trigger_atr",
            "breakeven_fee_buffer",
            "trailing_stop_atr",
        ):
            if key in rp and _norm_num(risk_cfg.get(key)) != _norm_num(rp.get(key)):
                return False
    return True


__all__ = [
    "ALLOWED_RISK_PROFILE_KEYS",
    "ALLOWED_SETUP_PROFILE_KEYS",
    "DEFAULT_ENABLED_GATES",
    "DEFAULT_TRADING_PROFILES",
    "FORBIDDEN_SAFETY_KEYS",
    "default_profile_for_cycle",
    "default_profile_for_id",
    "matches_profile",
    "sanitize_risk_params",
    "sanitize_setup_params",
]
