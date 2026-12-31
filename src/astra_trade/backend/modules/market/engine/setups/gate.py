"""13 项硬性入场闸门（EntryGate）与多候选冲突消解。

纯函数实现，同时用于：
1. 扫描期（SetupScanner）对候选信号的初筛；
2. 执行前（DecisionExecutor）结合最新实时价与账户净值的二次复检。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from astra_trade.backend.modules.market.engine.features import (
    DEFAULT_SCAN_PROFILE,
    FeatureVector,
    PriceZone,
    ScanProfile,
)
from astra_trade.backend.modules.market.engine.setups.base import (
    SETUP_PRIORITY,
    SetupCandidate,
    compute_net_rr,
)
from astra_trade.backend.modules.market.engine.setups.gate_specs import (
    GATE_ORDER_BY_CODE,
    ORDERED_GATE_CODES,
)
from astra_trade.common.domain.atr import MAX_STOP_ATR_MULTIPLE

ALL_GATE_CODES: frozenset[str] = frozenset(
    {
        "G0_SCORE",
        "G1_POSITION",
        "G2_EXTENSION",
        "G3_NET_RR",
        "G4_FEE_RATIO",
        "G5_STOP_WIDTH",
        "G6_HEADROOM",
        "G7_CROWDING",
        "G8_NEWS_COOL",
        "G9_ANTI_REVENGE",
        "G10_PRICE_DRIFT",
        "G11_CORR_EXP",
        "G12_MIN_LOT_RISK",
    }
)

# 默认启用核心防追与风控闸门（G0/G1/G2/G3/G4/G5/G6/G9/G11），降低高位接盘与连亏报复风险。
DEFAULT_ENABLED_GATES: frozenset[str] = frozenset(
    {
        "G0_SCORE",
        "G1_POSITION",
        "G2_EXTENSION",
        "G3_NET_RR",
        "G4_FEE_RATIO",
        "G5_STOP_WIDTH",
        "G6_HEADROOM",
        "G9_ANTI_REVENGE",
        "G11_CORR_EXP",
    }
)


@dataclass(frozen=True, slots=True)
class GateConfig:
    """硬性入场闸门的可调阈值配置。"""

    min_score: int = 60
    max_position_pct: float = 80.0
    max_range_edge_pct: float = 18.0
    max_ema20_dev_atr: float = 1.20
    max_trigger_rsi_long: float = 68.0
    min_trigger_rsi_short: float = 32.0
    min_rr: Decimal = Decimal("2.0")
    fee_rate: Decimal = Decimal("0.0004")
    min_fee_coverage_multiple: Decimal = Decimal("10.0")
    min_stop_atr: float = 0.70
    max_stop_atr: float = float(MAX_STOP_ATR_MULTIPLE)
    min_headroom_r: float = 1.50
    max_funding_pctl_long: float = 0.90
    min_funding_pctl_short: float = 0.10
    news_cooldown_minutes: int = 60
    same_side_stop_cooldown_hours: int = 6
    loss_streak_cooldown_hours: int = 24
    max_consecutive_losses: int = 3
    max_drift_atr: float = 0.25
    max_same_direction: int = 2
    risk_per_trade_pct: Decimal = Decimal("0.01")
    min_lot_risk_cap_multiple: Decimal = Decimal("1.5")
    enabled_gates: frozenset[str] = DEFAULT_ENABLED_GATES
    priority_order: dict[str, int] | None = None

    @classmethod
    def from_setup_config(
        cls,
        cfg: Mapping[str, Any],
        *,
        risk_per_trade_pct: Decimal | None = None,
    ) -> GateConfig:
        """从 ``setup_config`` 字典及 ``gate_overrides`` 构造闸门配置。"""
        overrides = cfg.get("gate_overrides")
        ov = overrides if isinstance(overrides, Mapping) else {}
        raw_enabled = ov.get("enabled_gates")
        enabled_gates = (
            frozenset(str(code) for code in raw_enabled)
            if isinstance(raw_enabled, (list, tuple, set, frozenset))
            else DEFAULT_ENABLED_GATES
        )
        return cls(
            min_score=int(cfg.get("min_score") or 60),
            max_position_pct=float(ov.get("max_position_pct", 80.0)),
            max_range_edge_pct=float(ov.get("max_range_edge_pct", 18.0)),
            max_ema20_dev_atr=float(ov.get("max_ema20_dev_atr", 1.20)),
            max_trigger_rsi_long=float(ov.get("max_trigger_rsi_long", 68.0)),
            min_trigger_rsi_short=float(ov.get("min_trigger_rsi_short", 32.0)),
            min_rr=Decimal(str(cfg.get("min_rr") or "2.0")),
            fee_rate=Decimal(str(cfg.get("fee_rate") or "0.0004")),
            min_fee_coverage_multiple=Decimal(str(ov.get("min_fee_coverage_multiple", "10.0"))),
            min_stop_atr=float(ov.get("min_stop_atr", 0.70)),
            max_stop_atr=float(ov.get("max_stop_atr", float(MAX_STOP_ATR_MULTIPLE))),
            min_headroom_r=float(ov.get("min_headroom_r", 1.50)),
            max_funding_pctl_long=float(ov.get("max_funding_pctl_long", 0.90)),
            min_funding_pctl_short=float(ov.get("min_funding_pctl_short", 0.10)),
            news_cooldown_minutes=int(ov.get("news_cooldown_minutes", 60)),
            same_side_stop_cooldown_hours=int(ov.get("same_side_stop_cooldown_hours", 6)),
            loss_streak_cooldown_hours=int(
                ov.get("loss_streak_cooldown_hours", ov.get("same_side_stop_cooldown_hours", 24))
            ),
            max_consecutive_losses=int(ov.get("max_consecutive_losses", 3)),
            max_drift_atr=float(ov.get("max_drift_atr", 0.25)),
            max_same_direction=int(cfg.get("max_same_direction") or 2),
            risk_per_trade_pct=(
                risk_per_trade_pct
                if risk_per_trade_pct is not None
                else Decimal(str(ov.get("risk_per_trade_pct", "0.01")))
            ),
            min_lot_risk_cap_multiple=Decimal(str(ov.get("min_lot_risk_cap_multiple", "1.5"))),
            enabled_gates=enabled_gates,
        )

    @classmethod
    def from_gate_rows(
        cls,
        rows: Sequence[Mapping[str, Any]],
        *,
        fee_rate: Decimal = Decimal("0.0004"),
        risk_per_trade_pct: Decimal = Decimal("0.01"),
    ) -> GateConfig:
        """从独立 ``gate_config`` 表记录列表构造强类型 ``GateConfig``。"""
        enabled: set[str] = set()
        order: dict[str, int] = dict(GATE_ORDER_BY_CODE)
        merged: dict[str, Any] = {}
        for row in rows:
            code = str(row.get("gate_code") or "").strip().upper()
            if code not in ALL_GATE_CODES:
                continue
            if bool(row.get("enabled", True)):
                enabled.add(code)
            raw_order = row.get("priority_order")
            if raw_order is not None:
                order[code] = int(raw_order)
            params = row.get("params")
            if isinstance(params, Mapping):
                merged.update(params)
        return cls(
            min_score=int(merged.get("min_score", 60)),
            max_position_pct=float(merged.get("max_position_pct", 80.0)),
            max_range_edge_pct=float(merged.get("max_range_edge_pct", 18.0)),
            max_ema20_dev_atr=float(merged.get("max_ema20_dev_atr", 1.20)),
            max_trigger_rsi_long=float(merged.get("max_trigger_rsi_long", 68.0)),
            min_trigger_rsi_short=float(merged.get("min_trigger_rsi_short", 32.0)),
            min_rr=Decimal(str(merged.get("min_rr", "2.0"))),
            fee_rate=fee_rate,
            min_fee_coverage_multiple=Decimal(str(merged.get("min_fee_coverage_multiple", "10.0"))),
            min_stop_atr=float(merged.get("min_stop_atr", 0.70)),
            max_stop_atr=float(merged.get("max_stop_atr", float(MAX_STOP_ATR_MULTIPLE))),
            min_headroom_r=float(merged.get("min_headroom_r", 1.50)),
            max_funding_pctl_long=float(merged.get("max_funding_pctl_long", 0.90)),
            min_funding_pctl_short=float(merged.get("min_funding_pctl_short", 0.10)),
            news_cooldown_minutes=int(merged.get("news_cooldown_minutes", 60)),
            same_side_stop_cooldown_hours=int(merged.get("same_side_stop_cooldown_hours", 6)),
            loss_streak_cooldown_hours=int(merged.get("loss_streak_cooldown_hours", 24)),
            max_consecutive_losses=int(merged.get("max_consecutive_losses", 3)),
            max_drift_atr=float(merged.get("max_drift_atr", 0.25)),
            max_same_direction=int(merged.get("max_same_direction", 2)),
            risk_per_trade_pct=risk_per_trade_pct,
            min_lot_risk_cap_multiple=Decimal(str(merged.get("min_lot_risk_cap_multiple", "1.5"))),
            enabled_gates=frozenset(enabled),
            priority_order=order,
        )


@dataclass(frozen=True, slots=True)
class GateContext:
    """闸门评估所需的动态上下文（实时价、新闻冷却、连亏状态、同向持仓与账户净值）。"""

    live_price: Decimal | None = None
    now_ms: int = 0
    recent_high_impact_news_ms: int | None = None
    last_same_side_stop_ms: int | None = None
    consecutive_losses: int = 0
    last_loss_ms: int | None = None
    active_same_direction_count: int = 0
    account_equity: Decimal | None = None
    contract_size: Decimal | None = None
    min_volume: Decimal | None = None


@dataclass(frozen=True, slots=True)
class GateCheckItem:
    """单项闸门检查记录。"""

    code: str
    passed: bool
    actual: str
    threshold: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        """转为可序列化字典，写入 ``market_signal.gate_json``。"""
        return {
            "code": self.code,
            "passed": self.passed,
            "actual": self.actual,
            "threshold": self.threshold,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class GateResult:
    """13 项硬闸门汇总结果。"""

    passed: bool
    reject_code: str
    checks: tuple[GateCheckItem, ...]

    def to_list(self) -> list[dict[str, Any]]:
        """导出逐项明细列表。"""
        return [item.to_dict() for item in self.checks]


def evaluate_gate(
    candidate: SetupCandidate,
    features: FeatureVector,
    *,
    config: GateConfig = GateConfig(),
    ctx: GateContext = GateContext(),
    profile: ScanProfile = DEFAULT_SCAN_PROFILE,
) -> GateResult:
    """执行全部 13 项硬性入场闸门检查，按重要程度排序输出逐项明细与首个拒绝码。"""
    s_tf = profile.structure_tf
    g_tf = profile.trigger_tf
    is_long = candidate.direction == "long"
    ref_price = ctx.live_price if ctx.live_price is not None else candidate.suggested_entry
    entry = candidate.suggested_entry
    stop = candidate.stop_price
    t1 = candidate.target1
    stop_dist = abs(entry - stop)
    s_atr = features.get_float(f"{s_tf}.talib.atr14")
    checks: list[GateCheckItem] = []

    # G0_SCORE：最低共振评分。
    g0_ok = candidate.score >= config.min_score
    checks.append(
        GateCheckItem(
            code="G0_SCORE",
            passed=g0_ok,
            actual=str(candidate.score),
            threshold=f">={config.min_score}",
            message="共振评分达标"
            if g0_ok
            else f"评分 {candidate.score} 低于准入门槛 {config.min_score}",
        )
    )

    # G1_POSITION：区间位置防追高杀跌（S3 震荡回归按边缘阈值校验）。
    s_pos = features.get_float(f"{s_tf}.talib.range_position_pct")
    if s_pos is None:
        g1_ok, g1_act, g1_thr, g1_msg = True, "N/A", "N/A", "区间位置数据缺失，跳过"
    elif candidate.setup_type == "range_reversion":
        if is_long:
            g1_ok = s_pos <= config.max_range_edge_pct
            g1_thr = f"<={config.max_range_edge_pct:.1f}%"
        else:
            g1_ok = s_pos >= (100.0 - config.max_range_edge_pct)
            g1_thr = f">={100.0 - config.max_range_edge_pct:.1f}%"
        g1_act = f"{s_pos:.1f}%"
        g1_msg = "震荡边缘位置合规" if g1_ok else f"S3 区间位置 {g1_act} 未达边缘阈值 {g1_thr}"
    else:
        if is_long:
            g1_ok = s_pos <= config.max_position_pct
            g1_thr = f"<={config.max_position_pct:.1f}%"
        else:
            g1_ok = s_pos >= (100.0 - config.max_position_pct)
            g1_thr = f">={100.0 - config.max_position_pct:.1f}%"
        g1_act = f"{s_pos:.1f}%"
        g1_msg = "区间位置健康" if g1_ok else f"区间位置 {g1_act} 触及追单禁区 ({g1_thr})"
    checks.append(GateCheckItem("G1_POSITION", g1_ok, g1_act, g1_thr, g1_msg))

    # G2_EXTENSION：结构周期均线乖离与触发周期 RSI 防追。
    s_ema20 = features.get_float(f"{s_tf}.talib.ema20")
    g_rsi = features.get_float(f"{g_tf}.talib.rsi14")
    dev_atr = (
        (float(ref_price) - s_ema20) / s_atr
        if (s_ema20 is not None and s_atr is not None and s_atr > 0)
        else None
    )
    if is_long:
        dev_ok = dev_atr is None or dev_atr <= config.max_ema20_dev_atr
        rsi_ok = g_rsi is None or g_rsi <= config.max_trigger_rsi_long
        g2_thr = f"dev<={config.max_ema20_dev_atr}, rsi<={config.max_trigger_rsi_long}"
    else:
        dev_ok = dev_atr is None or dev_atr >= -config.max_ema20_dev_atr
        rsi_ok = g_rsi is None or g_rsi >= config.min_trigger_rsi_short
        g2_thr = f"dev>=-{config.max_ema20_dev_atr}, rsi>={config.min_trigger_rsi_short}"
    g2_ok = dev_ok and rsi_ok
    g2_act = f"dev={dev_atr:.2f}" if dev_atr is not None else "dev=N/A"
    g2_act += f", rsi={g_rsi:.1f}" if g_rsi is not None else ", rsi=N/A"
    checks.append(
        GateCheckItem(
            "G2_EXTENSION",
            g2_ok,
            g2_act,
            g2_thr,
            "均线乖离与 RSI 正常" if g2_ok else f"行情过度延伸禁止追单 ({g2_act})",
        )
    )

    # G3_NET_RR：扣费净盈亏比 >= min_rr。
    net_rr = compute_net_rr(
        entry=entry, stop=stop, target=t1, direction=candidate.direction, fee_rate=config.fee_rate
    )
    g3_ok = net_rr >= config.min_rr
    rr_display = (
        f"{net_rr:.3f}R"
        if (not g3_ok and f"{net_rr:.2f}" == f"{config.min_rr:.2f}")
        else f"{net_rr:.2f}R"
    )
    checks.append(
        GateCheckItem(
            "G3_NET_RR",
            g3_ok,
            rr_display,
            f">={config.min_rr}R",
            "扣费净盈亏比达标" if g3_ok else f"扣费净盈亏比 {rr_display} 低于 {config.min_rr}R",
        )
    )

    # G4_FEE_RATIO：T1 预期空间 >= 10× 往返成本。
    round_trip_cost = config.fee_rate * Decimal("2")
    min_move_pct = round_trip_cost * config.min_fee_coverage_multiple
    move_pct = abs(t1 - entry) / entry if entry > 0 else Decimal("0")
    g4_ok = move_pct >= min_move_pct
    checks.append(
        GateCheckItem(
            "G4_FEE_RATIO",
            g4_ok,
            f"{move_pct * 100:.2f}%",
            f">={min_move_pct * 100:.2f}%",
            "预期空间足够覆盖手续费" if g4_ok else "目标空间过窄，手续费磨损过高",
        )
    )

    # G5_STOP_WIDTH：止损宽度落在 [min_stop_atr, max_stop_atr] × ATR(structure_tf)。
    if s_atr is not None and s_atr > 0:
        stop_atr = float(stop_dist) / s_atr
        g5_ok = config.min_stop_atr <= stop_atr <= config.max_stop_atr
        g5_act = f"{stop_atr:.2f}ATR"
    else:
        g5_ok, g5_act = False, "ATR=N/A"
    checks.append(
        GateCheckItem(
            "G5_STOP_WIDTH",
            g5_ok,
            g5_act,
            f"[{config.min_stop_atr}, {config.max_stop_atr}]ATR",
            "结构止损宽度合理" if g5_ok else f"止损宽度 {g5_act} 超出合理区间",
        )
    )

    # G6_HEADROOM：T1 之前若存在 touches >= 2 的强对侧水平区，需至少留出 1.5R 空间。
    opposing: list[PriceZone] = list(
        features.get(f"{s_tf}.structure.{'resistances' if is_long else 'supports'}") or []
    )
    blocking_r: float | None = None
    stop_dist_f = float(stop_dist)
    entry_f = float(entry)
    t1_f = float(t1)
    if stop_dist_f > 0:
        for zone in opposing:
            if zone.touches < 2:
                continue
            if is_long and entry_f < zone.band_low < t1_f * 0.998:
                room_r = (zone.band_low - entry_f) / stop_dist_f
                if blocking_r is None or room_r < blocking_r:
                    blocking_r = room_r
            elif not is_long and t1_f * 1.002 < zone.band_high < entry_f:
                room_r = (entry_f - zone.band_high) / stop_dist_f
                if blocking_r is None or room_r < blocking_r:
                    blocking_r = room_r
    g6_ok = blocking_r is None or blocking_r >= config.min_headroom_r
    checks.append(
        GateCheckItem(
            "G6_HEADROOM",
            g6_ok,
            "clear" if blocking_r is None else f"{blocking_r:.2f}R",
            f">={config.min_headroom_r}R",
            "前方强阻力/支撑空间充足" if g6_ok else f"距前方强结构位仅 {blocking_r:.2f}R",
        )
    )

    # G7_CROWDING：衍生品资金费率 30 天历史分位防极端同向拥挤。
    fr_pctl = features.get_float("sym.crypto.funding_pctl_30d")
    if fr_pctl is None:
        g7_ok, g7_act, g7_thr = True, "N/A", "N/A"
    elif is_long:
        g7_ok = fr_pctl <= config.max_funding_pctl_long
        g7_act, g7_thr = f"{fr_pctl:.2f}", f"<={config.max_funding_pctl_long}"
    else:
        g7_ok = fr_pctl >= config.min_funding_pctl_short
        g7_act, g7_thr = f"{fr_pctl:.2f}", f">={config.min_funding_pctl_short}"
    checks.append(
        GateCheckItem(
            "G7_CROWDING",
            g7_ok,
            g7_act,
            g7_thr,
            "资金费率未极端拥挤" if g7_ok else f"资金费率分位 {g7_act} 极端拥挤，禁止同向追单",
        )
    )

    # G8_NEWS_COOL：近 60 分钟高重要度突发事件静默冷却。
    now_ms = ctx.now_ms or candidate.created_at_ms
    cool_ms = config.news_cooldown_minutes * 60_000
    if ctx.recent_high_impact_news_ms is not None and now_ms > 0:
        elapsed_ms = now_ms - ctx.recent_high_impact_news_ms
        g8_ok = elapsed_ms >= cool_ms
        g8_act = f"{elapsed_ms // 60_000}m"
    else:
        g8_ok, g8_act = True, "none"
    checks.append(
        GateCheckItem(
            "G8_NEWS_COOL",
            g8_ok,
            g8_act,
            f">={config.news_cooldown_minutes}m",
            "无高危新闻冷却冲突" if g8_ok else f"重大新闻仅过 {g8_act}，处于静默冷却期",
        )
    )

    # G9_ANTI_REVENGE：同币同向止损冷却 + 全局连亏熔断冷却（独立参数）。
    same_stop_cool_ms = config.same_side_stop_cooldown_hours * 3_600_000
    streak_cool_ms = config.loss_streak_cooldown_hours * 3_600_000
    same_side_blocked = (
        ctx.last_same_side_stop_ms is not None
        and now_ms > 0
        and (now_ms - ctx.last_same_side_stop_ms) < same_stop_cool_ms
    )
    streak_blocked = ctx.consecutive_losses >= config.max_consecutive_losses and (
        ctx.last_loss_ms is None or now_ms <= 0 or (now_ms - ctx.last_loss_ms) < streak_cool_ms
    )
    g9_ok = not (same_side_blocked or streak_blocked)
    g9_act = f"losses={ctx.consecutive_losses}, same_stop={same_side_blocked}"
    checks.append(
        GateCheckItem(
            "G9_ANTI_REVENGE",
            g9_ok,
            g9_act,
            f"losses<{config.max_consecutive_losses}",
            "无防报复/连亏熔断" if g9_ok else "触发同向止损冷却或连亏熔断，暂停新开仓",
        )
    )

    # G10_PRICE_DRIFT：最新实时价相对入场区间的漂移校验（防止拉飞追单或已跌穿止损）。
    if ctx.live_price is not None and s_atr is not None and s_atr > 0:
        drift_buf = Decimal(str(s_atr * config.max_drift_atr))
        if is_long:
            g10_ok = stop < ctx.live_price <= candidate.entry_high + drift_buf
        else:
            g10_ok = candidate.entry_low - drift_buf <= ctx.live_price < stop
        g10_act = str(ctx.live_price)
    else:
        g10_ok, g10_act = True, "scan_only"
    checks.append(
        GateCheckItem(
            "G10_PRICE_DRIFT",
            g10_ok,
            g10_act,
            f"drift<={config.max_drift_atr}ATR",
            "现价未偏离入场区" if g10_ok else f"现价 {g10_act} 已漂移出有效入场区或跌破止损",
        )
    )

    # G11_CORR_EXP：同向并发波段币种数上限。
    g11_ok = ctx.active_same_direction_count < config.max_same_direction
    checks.append(
        GateCheckItem(
            "G11_CORR_EXP",
            g11_ok,
            str(ctx.active_same_direction_count),
            f"<{config.max_same_direction}",
            "同向相关性敞口合规"
            if g11_ok
            else f"同向已有 {ctx.active_same_direction_count} 个活跃策略，达到上限",
        )
    )

    # G12_MIN_LOT_RISK：最小下单张数（1 张）对应止损额不得超过 1.5× 单笔风险预算。
    if (
        ctx.account_equity is not None
        and ctx.account_equity > 0
        and ctx.contract_size is not None
        and ctx.min_volume is not None
    ):
        loss_per_contract = (stop_dist + entry * round_trip_cost) * ctx.contract_size
        min_lot_loss = ctx.min_volume * loss_per_contract
        cap = ctx.account_equity * config.risk_per_trade_pct * config.min_lot_risk_cap_multiple
        g12_ok = min_lot_loss <= cap
        g12_act = f"{min_lot_loss:.4f} USDT"
        g12_thr = f"<={cap:.4f} USDT"
    else:
        g12_ok, g12_act, g12_thr = True, "scan_only", "N/A"
    checks.append(
        GateCheckItem(
            "G12_MIN_LOT_RISK",
            g12_ok,
            g12_act,
            g12_thr,
            "最小张数风险可控" if g12_ok else f"最小张数止损额 {g12_act} 超出风险上限 {g12_thr}",
        )
    )

    order_map = config.priority_order or GATE_ORDER_BY_CODE
    active_checks = sorted(
        (item for item in checks if item.code in config.enabled_gates),
        key=lambda item: (
            order_map.get(item.code, 999),
            ORDERED_GATE_CODES.index(item.code) if item.code in ORDERED_GATE_CODES else 999,
        ),
    )
    first_failed = next((item.code for item in active_checks if not item.passed), "")
    return GateResult(
        passed=not first_failed, reject_code=first_failed, checks=tuple(active_checks)
    )


def resolve_candidate_conflicts(
    evaluated: Sequence[tuple[SetupCandidate, GateResult]],
) -> tuple[tuple[SetupCandidate, GateResult] | None, list[tuple[SetupCandidate, GateResult]]]:
    """同币种同一根收盘若命中多个候选，选出 1 条最优通过者，其余标为被替代（superseded）。"""
    passed = [pair for pair in evaluated if pair[1].passed]
    if not passed:
        return None, list(evaluated)

    passed.sort(
        key=lambda pair: (
            pair[0].score,
            SETUP_PRIORITY.get(pair[0].setup_type, 0),
            pair[0].rr_t1,
        ),
        reverse=True,
    )
    winner = passed[0]
    others = [pair for pair in evaluated if pair[0].signal_id != winner[0].signal_id]
    return winner, others


__all__ = [
    "ALL_GATE_CODES",
    "DEFAULT_ENABLED_GATES",
    "GateCheckItem",
    "GateConfig",
    "GateContext",
    "GateResult",
    "evaluate_gate",
    "resolve_candidate_conflicts",
]
