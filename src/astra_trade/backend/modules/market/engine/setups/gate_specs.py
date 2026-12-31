"""13 项入场闸门规范注册表（Single Source of Truth）。

设计约束：
- 规则计算逻辑、重要程度排序（``#1..#13``）、分级（``P0..P3``）、中文说明与参数边界
  一律以本模块为唯一真相源，不写入数据库；
- 全局事实参数（``fee_rate``）仅在账户顶层维护，闸门列表与 ``gate_config`` 接口严格只读，
  严禁夹带修改；``risk_per_trade_pct`` 作为私有参数仅归属 ``G12_MIN_LOT_RISK``；
- 每条闸门的私有参数 ``key`` 在全部 13 条闸门中全局唯一，且不得与全局参数键重名。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from astra_trade.common.domain.atr import MAX_STOP_ATR_MULTIPLE

GateTier = Literal["P0", "P1", "P2", "P3"]
GateParamType = Literal["int", "float", "decimal"]

# 账户级全局事实参数：被多处逻辑/闸门共用，闸门配置表与接口严格只读。
GATE_SHARED_GLOBAL_KEYS: frozenset[str] = frozenset({"fee_rate"})


@dataclass(frozen=True, slots=True)
class GateParamSpec:
    """单项闸门私有参数的元信息与校验边界。"""

    key: str
    label: str
    param_type: GateParamType
    default: int | float | str
    min_value: float
    max_value: float
    step: float = 0.1
    unit: str = ""
    help_text: str = ""


@dataclass(frozen=True, slots=True)
class GateRuleSpec:
    """单条入场闸门的完整元信息。"""

    priority_order: int
    tier: GateTier
    code: str
    name: str
    description: str
    default_enabled: bool = True
    shared_globals: tuple[str, ...] = ()
    params: tuple[GateParamSpec, ...] = ()


# 按重要程度严格排序：P0 资金红线 -> P1 成本期望 -> P2 入场质量 -> P3 环境过滤与软打分。
GATE_RULE_SPECS: tuple[GateRuleSpec, ...] = (
    GateRuleSpec(
        priority_order=1,
        tier="P0",
        code="G12_MIN_LOT_RISK",
        name="最小张数风险上限",
        description="最小下单张数（1 张）止损亏额不得超过单笔风险预算倍数，防止小资金因最小手数爆亏。",
        default_enabled=True,
        shared_globals=("fee_rate",),
        params=(
            GateParamSpec(
                key="min_lot_risk_cap_multiple",
                label="最小张数容忍倍数",
                param_type="decimal",
                default="1.5",
                min_value=1.0,
                max_value=5.0,
                step=0.1,
                unit="×",
                help_text="允许最小张数止损额相对单笔风险预算的最大倍数。",
            ),
            GateParamSpec(
                key="risk_per_trade_pct",
                label="单笔风险占比",
                param_type="decimal",
                default="0.01",
                min_value=0.001,
                max_value=0.10,
                step=0.001,
                unit="ratio",
                help_text="单笔止损风险占账户净值比例（如 0.01 = 1%），仅归属 G12_MIN_LOT_RISK",
            ),
        ),
    ),
    GateRuleSpec(
        priority_order=2,
        tier="P0",
        code="G9_ANTI_REVENGE",
        name="止损冷却与连亏熔断",
        description="同币同向止损后进入止损冷却；全局连续亏损达上限后暂停新开仓，避免连亏放大。",
        default_enabled=True,
        params=(
            GateParamSpec(
                key="same_side_stop_cooldown_hours",
                label="同向止损冷却",
                param_type="int",
                default=6,
                min_value=0,
                max_value=168,
                step=1,
                unit="h",
                help_text="同币种同方向止损平仓后的静默小时数。",
            ),
            GateParamSpec(
                key="loss_streak_cooldown_hours",
                label="连亏熔断冷却",
                param_type="int",
                default=24,
                min_value=0,
                max_value=168,
                step=1,
                unit="h",
                help_text="全局连续亏损触发熔断后的暂停小时数。",
            ),
            GateParamSpec(
                key="max_consecutive_losses",
                label="最大连亏笔数",
                param_type="int",
                default=3,
                min_value=1,
                max_value=20,
                step=1,
                unit="笔",
                help_text="连续亏损达到该笔数时触发全局开仓熔断。",
            ),
        ),
    ),
    GateRuleSpec(
        priority_order=3,
        tier="P0",
        code="G11_CORR_EXP",
        name="同向并发敞口上限",
        description="限制同时活跃的同方向策略数量，防止高相关币种同步反转时叠加爆仓。",
        default_enabled=True,
        params=(
            GateParamSpec(
                key="max_same_direction",
                label="同向最大并发",
                param_type="int",
                default=2,
                min_value=1,
                max_value=20,
                step=1,
                unit="个",
                help_text="同一账户允许同时活跃的同方向策略上限。",
            ),
        ),
    ),
    GateRuleSpec(
        priority_order=4,
        tier="P0",
        code="G5_STOP_WIDTH",
        name="结构止损宽度校验",
        description="止损距离须落在合理 ATR 倍数区间（过窄易扫噪声损，过宽盈亏结构失衡）。",
        default_enabled=True,
        params=(
            GateParamSpec(
                key="min_stop_atr",
                label="最小止损宽度",
                param_type="float",
                default=0.70,
                min_value=0.10,
                max_value=3.00,
                step=0.05,
                unit="ATR",
                help_text="结构止损距离下限（相对结构周期 ATR14）。",
            ),
            GateParamSpec(
                key="max_stop_atr",
                label="最大止损宽度",
                param_type="float",
                default=float(MAX_STOP_ATR_MULTIPLE),
                min_value=0.50,
                max_value=5.00,
                step=0.10,
                unit="ATR",
                help_text="结构止损距离上限（相对结构周期 ATR14）。",
            ),
        ),
    ),
    GateRuleSpec(
        priority_order=5,
        tier="P1",
        code="G4_FEE_RATIO",
        name="手续费覆盖倍数",
        description="T1 预期目标波动幅须覆盖足够倍数的往返手续费，防止盈利被成本侵蚀。",
        default_enabled=True,
        shared_globals=("fee_rate",),
        params=(
            GateParamSpec(
                key="min_fee_coverage_multiple",
                label="往返费覆盖倍数",
                param_type="decimal",
                default="10.0",
                min_value=2.0,
                max_value=50.0,
                step=0.5,
                unit="×",
                help_text="目标价空间至少覆盖多少倍双边手续费。",
            ),
        ),
    ),
    GateRuleSpec(
        priority_order=6,
        tier="P1",
        code="G3_NET_RR",
        name="扣费净盈亏比",
        description="扣除双边手续费后的真实净盈亏比须达标，保证数学正期望门槛。",
        default_enabled=True,
        shared_globals=("fee_rate",),
        params=(
            GateParamSpec(
                key="min_rr",
                label="最低净盈亏比",
                param_type="decimal",
                default="2.0",
                min_value=1.0,
                max_value=10.0,
                step=0.1,
                unit="R",
                help_text="扣除往返费率后的 T1 最低净盈亏比（日内可调至 1.5R）。",
            ),
        ),
    ),
    GateRuleSpec(
        priority_order=7,
        tier="P1",
        code="G6_HEADROOM",
        name="前方结构空间",
        description="T1 前若存在多次触碰（>=2）的强阻力/支撑带，入场到该结构带至少留出足够 R 空间。",
        default_enabled=True,
        params=(
            GateParamSpec(
                key="min_headroom_r",
                label="最低前方空间",
                param_type="float",
                default=1.50,
                min_value=0.30,
                max_value=5.00,
                step=0.10,
                unit="R",
                help_text="距前方强阻力/支撑带的最小安全空间（日内可调至 0.7R）。",
            ),
        ),
    ),
    GateRuleSpec(
        priority_order=8,
        tier="P2",
        code="G10_PRICE_DRIFT",
        name="实时价漂移保护",
        description="执行前复检最新现价未远离入场区、也未击穿止损，避免追飞或失效成交。",
        default_enabled=True,
        params=(
            GateParamSpec(
                key="max_drift_atr",
                label="最大价格漂移",
                param_type="float",
                default=0.25,
                min_value=0.05,
                max_value=2.00,
                step=0.05,
                unit="ATR",
                help_text="执行价允许超出入场区间边缘的最大 ATR 缓冲。",
            ),
        ),
    ),
    GateRuleSpec(
        priority_order=9,
        tier="P2",
        code="G2_EXTENSION",
        name="均线乖离与 RSI 防追",
        description="限制价格相对结构周期 EMA20 的 ATR 乖离及触发周期 RSI 极值，防止加速段追单。",
        default_enabled=True,
        params=(
            GateParamSpec(
                key="max_ema20_dev_atr",
                label="最大均线乖离",
                param_type="float",
                default=1.20,
                min_value=0.30,
                max_value=5.00,
                step=0.10,
                unit="ATR",
                help_text="现价相对结构周期 EMA20 的最大允许偏离。",
            ),
            GateParamSpec(
                key="max_trigger_rsi_long",
                label="做多 RSI 上限",
                param_type="float",
                default=68.0,
                min_value=50.0,
                max_value=95.0,
                step=1.0,
                unit="",
                help_text="触发周期 RSI14 超过该值禁止追多。",
            ),
            GateParamSpec(
                key="min_trigger_rsi_short",
                label="做空 RSI 下限",
                param_type="float",
                default=32.0,
                min_value=5.0,
                max_value=50.0,
                step=1.0,
                unit="",
                help_text="触发周期 RSI14 低于该值禁止追空。",
            ),
        ),
    ),
    GateRuleSpec(
        priority_order=10,
        tier="P2",
        code="G1_POSITION",
        name="区间位置防追/边缘",
        description="趋势单禁止在高位做多/低位做空；震荡回归（S3）要求贴近区间上下边缘。",
        default_enabled=True,
        params=(
            GateParamSpec(
                key="max_position_pct",
                label="趋势追单禁区",
                param_type="float",
                default=80.0,
                min_value=50.0,
                max_value=99.0,
                step=1.0,
                unit="%",
                help_text="做多要求区间位置 <= 该值，做空对称 >= 100 - 该值。",
            ),
            GateParamSpec(
                key="max_range_edge_pct",
                label="震荡边缘阈值",
                param_type="float",
                default=18.0,
                min_value=5.0,
                max_value=40.0,
                step=1.0,
                unit="%",
                help_text="S3 震荡回归单要求贴近区间上下边缘的百分比。",
            ),
        ),
    ),
    GateRuleSpec(
        priority_order=11,
        tier="P3",
        code="G8_NEWS_COOL",
        name="高危新闻静默冷却",
        description="突发高重要度宏观或黑天鹅事件后静默冷却，由异步事件驱动舆情提供时间戳。",
        default_enabled=False,
        params=(
            GateParamSpec(
                key="news_cooldown_minutes",
                label="新闻冷却分钟数",
                param_type="int",
                default=60,
                min_value=5,
                max_value=720,
                step=5,
                unit="min",
                help_text="重大突发事件发生后暂停新开仓的静默时长。",
            ),
        ),
    ),
    GateRuleSpec(
        priority_order=12,
        tier="P3",
        code="G7_CROWDING",
        name="资金费率拥挤度",
        description="衍生品资金费率 30 天历史分位达极端值时禁止同向追单，避免拥挤踩踏或逼空。",
        default_enabled=False,
        params=(
            GateParamSpec(
                key="max_funding_pctl_long",
                label="做多费率分位上限",
                param_type="float",
                default=0.90,
                min_value=0.50,
                max_value=1.00,
                step=0.02,
                unit="",
                help_text="资金费率 30 天分位高于该值禁止做多。",
            ),
            GateParamSpec(
                key="min_funding_pctl_short",
                label="做空费率分位下限",
                param_type="float",
                default=0.10,
                min_value=0.00,
                max_value=0.50,
                step=0.02,
                unit="",
                help_text="资金费率 30 天分位低于该值禁止做空。",
            ),
        ),
    ),
    GateRuleSpec(
        priority_order=13,
        tier="P3",
        code="G0_SCORE",
        name="最低共振评分",
        description="综合多周期趋势、结构与衍生品评分的相对准入门槛（最软过滤）。",
        default_enabled=True,
        params=(
            GateParamSpec(
                key="min_score",
                label="最低准入评分",
                param_type="int",
                default=60,
                min_value=0,
                max_value=100,
                step=1,
                unit="分",
                help_text="候选信号达到该综合评分才放行。",
            ),
        ),
    ),
)

GATE_SPEC_MAP: dict[str, GateRuleSpec] = {spec.code: spec for spec in GATE_RULE_SPECS}
GATE_ORDER_BY_CODE: dict[str, int] = {spec.code: spec.priority_order for spec in GATE_RULE_SPECS}
ORDERED_GATE_CODES: tuple[str, ...] = tuple(spec.code for spec in GATE_RULE_SPECS)


def get_gate_spec(gate_code: str) -> GateRuleSpec:
    """按规则码读取闸门规范；未知规则码抛出 ``KeyError``。"""
    code = str(gate_code or "").strip().upper()
    if code not in GATE_SPEC_MAP:
        raise KeyError(f"未知入场闸门规则码: {gate_code}")
    return GATE_SPEC_MAP[code]


def default_gate_params(gate_code: str) -> dict[str, Any]:
    """返回指定闸门私有参数的出厂默认字典（可 JSON 序列化）。"""
    spec = get_gate_spec(gate_code)
    return {p.key: p.default for p in spec.params}


def _coerce_param(spec: GateParamSpec, raw_value: Any) -> int | float | str:
    """按参数规格校验并规范化数值（decimal 以无浮点误差字符串存储）。"""
    if isinstance(raw_value, bool) or raw_value is None:
        raise ValueError(f"闸门参数 {spec.key} 必须是有效数值")
    try:
        dec = Decimal(str(raw_value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"闸门参数 {spec.key} 数值非法: {raw_value}") from exc
    if not dec.is_finite():
        raise ValueError(f"闸门参数 {spec.key} 必须是有限数值")
    num = float(dec)
    if num < spec.min_value or num > spec.max_value:
        raise ValueError(
            f"闸门参数 {spec.key} 超出允许范围 [{spec.min_value}, {spec.max_value}]: {raw_value}"
        )
    if spec.param_type == "int":
        if dec != dec.to_integral_value():
            raise ValueError(f"闸门参数 {spec.key} 必须是整数: {raw_value}")
        return int(dec)
    if spec.param_type == "decimal":
        normalized = format(dec.normalize(), "f")
        return normalized
    return num


def validate_gate_params(gate_code: str, raw_params: Mapping[str, Any]) -> dict[str, Any]:
    """校验单条闸门的私有参数字典，硬拒绝公共全局参数键与越界数值。"""
    spec = get_gate_spec(gate_code)
    forbidden = sorted(key for key in raw_params if key in GATE_SHARED_GLOBAL_KEYS)
    if forbidden:
        raise ValueError(f"闸门配置禁止修改公共全局参数（只读）: {', '.join(forbidden)}")
    allowed = {p.key: p for p in spec.params}
    unknown = sorted(key for key in raw_params if key not in allowed)
    if unknown:
        raise ValueError(f"闸门 {spec.code} 不支持的私有参数: {', '.join(unknown)}")

    validated: dict[str, Any] = {}
    for key, pspec in allowed.items():
        if key in raw_params:
            validated[key] = _coerce_param(pspec, raw_params[key])
        else:
            validated[key] = pspec.default

    # 交叉边界校验：G5 min_stop_atr 必须 <= max_stop_atr
    if spec.code == "G5_STOP_WIDTH" and (
        float(validated["min_stop_atr"]) > float(validated["max_stop_atr"])
    ):
        raise ValueError("min_stop_atr 不能大于 max_stop_atr")
    return validated


__all__ = [
    "GATE_ORDER_BY_CODE",
    "GATE_RULE_SPECS",
    "GATE_SHARED_GLOBAL_KEYS",
    "GATE_SPEC_MAP",
    "ORDERED_GATE_CODES",
    "GateParamSpec",
    "GateParamType",
    "GateRuleSpec",
    "GateTier",
    "default_gate_params",
    "get_gate_spec",
    "validate_gate_params",
]
