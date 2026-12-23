"""T17 机会参数 What-if 历史回放工具（纯内存秒级重算，无 DB/网络依赖）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def _passes_gates(
    signal: Mapping[str, Any],
    *,
    min_score: int,
    min_net_rr: float,
    enabled_gates: set[str] | None,
) -> bool:
    score = int(signal.get("score") or 0)
    net_rr = float(signal.get("net_rr") or 0.0)
    if score < min_score or net_rr < min_net_rr:
        return False
    if enabled_gates is None:
        return True
    failed_gates = {str(g) for g in (signal.get("failed_gates") or ())}
    return not failed_gates.intersection(enabled_gates)


def _stats(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"count": 0, "win_rate": 0.0, "avg_net_r": 0.0, "total_net_r": 0.0}
    rs = [float(r.get("net_r") or 0.0) for r in rows]
    wins = sum(1 for val in rs if val > 0)
    total = sum(rs)
    return {
        "count": len(rows),
        "win_rate": round(wins / len(rows), 4),
        "avg_net_r": round(total / len(rows), 4),
        "total_net_r": round(total, 4),
    }


def simulate_setup_change(
    signals: Sequence[Mapping[str, Any]],
    *,
    current_min_score: int = 60,
    current_min_net_rr: float = 2.0,
    new_min_score: int = 60,
    new_min_net_rr: float = 2.0,
    current_enabled_gates: Sequence[str] | None = None,
    new_enabled_gates: Sequence[str] | None = None,
) -> dict[str, Any]:
    """对比旧/新机会闸门参数在历史 ``market_signal + signal_outcome`` 上的放行集与期望 R 变化。"""
    cur_gates = set(current_enabled_gates) if current_enabled_gates is not None else None
    new_gates = set(new_enabled_gates) if new_enabled_gates is not None else None

    baseline = [
        s
        for s in signals
        if _passes_gates(
            s,
            min_score=current_min_score,
            min_net_rr=current_min_net_rr,
            enabled_gates=cur_gates,
        )
    ]
    candidate = [
        s
        for s in signals
        if _passes_gates(
            s,
            min_score=new_min_score,
            min_net_rr=new_min_net_rr,
            enabled_gates=new_gates,
        )
    ]
    base_stats = _stats(baseline)
    cand_stats = _stats(candidate)
    return {
        "total_signals": len(signals),
        "baseline": base_stats,
        "candidate": cand_stats,
        "delta": {
            "count": cand_stats["count"] - base_stats["count"],
            "win_rate": round(cand_stats["win_rate"] - base_stats["win_rate"], 4),
            "avg_net_r": round(cand_stats["avg_net_r"] - base_stats["avg_net_r"], 4),
            "total_net_r": round(cand_stats["total_net_r"] - base_stats["total_net_r"], 4),
        },
    }


__all__ = ["simulate_setup_change"]
