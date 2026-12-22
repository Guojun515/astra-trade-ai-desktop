"""扫盘时机与交易风格预设（ScanProfile）。

通过抽象 ``trend_tf / structure_tf / trigger_tf`` 三个逻辑周期角色，
使同一套特征引擎、形态检测器、硬闸门与调度器可无缝切换日内、波段、中长线或自定义周期组合。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from astra_trade.backend.modules.market.engine.features.bundle import (
    normalize_timeframe,
    timeframe_ms,
)


class ScanProfileName(StrEnum):
    """内置交易风格预设名称。"""

    INTRADAY = "intraday"
    SWING = "swing"
    POSITION = "position"
    CUSTOM = "custom"


@dataclass(frozen=True, slots=True)
class ScanProfile:
    """多周期扫盘配置。

    Attributes:
        name: 预设标识（intraday / swing / position / custom）。
        trend_tf: 大势过滤周期（如 1d）。
        structure_tf: 主结构与止损 ATR 周期（如 4h）。
        trigger_tf: 扫盘收盘与入场触发周期（如 1h）。
        valid_bars: 信号默认有效根数（按 trigger_tf 计）。
        monitor_interval_seconds: 常规持仓巡检间隔（秒）。
        bar_close_delay_seconds: 周期收盘后延迟扫描秒数，等待 K 线闭合落定。
        horizons: 结果追踪器（OutcomeTracker）回填窗口标签。
    """

    name: ScanProfileName
    trend_tf: str
    structure_tf: str
    trigger_tf: str
    valid_bars: int = 3
    monitor_interval_seconds: int = 900
    bar_close_delay_seconds: int = 20
    horizons: tuple[str, ...] = ("4h", "24h", "72h")

    def __post_init__(self) -> None:
        """归一化周期名并校验三层周期的严格层级关系。"""
        trend = normalize_timeframe(self.trend_tf)
        structure = normalize_timeframe(self.structure_tf)
        trigger = normalize_timeframe(self.trigger_tf)
        object.__setattr__(self, "trend_tf", trend)
        object.__setattr__(self, "structure_tf", structure)
        object.__setattr__(self, "trigger_tf", trigger)

        t_ms = timeframe_ms(trigger)
        s_ms = timeframe_ms(structure)
        d_ms = timeframe_ms(trend)
        if t_ms is None or s_ms is None or d_ms is None:
            raise ValueError(
                f"存在不支持的 K 线周期: trend={trend}, structure={structure}, trigger={trigger}"
            )
        if not (t_ms < s_ms <= d_ms):
            raise ValueError(
                f"周期层级必须满足 trigger < structure <= trend: "
                f"{trigger}({t_ms}) / {structure}({s_ms}) / {trend}({d_ms})"
            )
        if self.valid_bars < 1 or self.valid_bars > 48:
            raise ValueError("valid_bars 必须在 1..48 之间")
        if self.monitor_interval_seconds < 30:
            raise ValueError("monitor_interval_seconds 不能小于 30 秒")
        if self.bar_close_delay_seconds < 0 or self.bar_close_delay_seconds > 300:
            raise ValueError("bar_close_delay_seconds 必须在 0..300 秒之间")

    @property
    def timeframes(self) -> tuple[str, ...]:
        """去重后的所需周期列表（按大周期到小周期排序）。"""
        seen: list[str] = []
        for tf in (self.trend_tf, self.structure_tf, self.trigger_tf):
            if tf not in seen:
                seen.append(tf)
        return tuple(seen)

    @property
    def trigger_step_ms(self) -> int:
        """扫盘触发周期的毫秒宽度。"""
        step = timeframe_ms(self.trigger_tf)
        assert step is not None
        return step

    @property
    def valid_duration_ms(self) -> int:
        """信号默认有效时长（毫秒）。"""
        return self.trigger_step_ms * self.valid_bars


SCAN_PROFILES: dict[ScanProfileName, ScanProfile] = {
    ScanProfileName.INTRADAY: ScanProfile(
        name=ScanProfileName.INTRADAY,
        trend_tf="4h",
        structure_tf="1h",
        trigger_tf="15m",
        valid_bars=4,
        monitor_interval_seconds=300,
        bar_close_delay_seconds=20,
        horizons=("1h", "4h", "24h"),
    ),
    ScanProfileName.SWING: ScanProfile(
        name=ScanProfileName.SWING,
        trend_tf="1d",
        structure_tf="4h",
        trigger_tf="1h",
        valid_bars=3,
        monitor_interval_seconds=900,
        bar_close_delay_seconds=20,
        horizons=("4h", "24h", "72h"),
    ),
    ScanProfileName.POSITION: ScanProfile(
        name=ScanProfileName.POSITION,
        trend_tf="1w",
        structure_tf="1d",
        trigger_tf="4h",
        valid_bars=3,
        monitor_interval_seconds=1800,
        bar_close_delay_seconds=20,
        horizons=("24h", "72h", "168h"),
    ),
}

DEFAULT_SCAN_PROFILE = SCAN_PROFILES[ScanProfileName.SWING]


def resolve_scan_profile(
    name: str | ScanProfileName = ScanProfileName.SWING,
    *,
    trend_tf: str | None = None,
    structure_tf: str | None = None,
    trigger_tf: str | None = None,
    valid_bars: int | None = None,
    monitor_interval_seconds: int | None = None,
    bar_close_delay_seconds: int | None = None,
) -> ScanProfile:
    """根据预设名与可选覆盖参数解析最终 ScanProfile。"""
    raw = str(name or ScanProfileName.SWING.value).strip().lower()
    try:
        profile_name = ScanProfileName(raw)
    except ValueError:
        profile_name = ScanProfileName.SWING

    base = SCAN_PROFILES.get(profile_name, DEFAULT_SCAN_PROFILE)
    if profile_name is not ScanProfileName.CUSTOM and all(
        v is None
        for v in (
            trend_tf,
            structure_tf,
            trigger_tf,
            valid_bars,
            monitor_interval_seconds,
            bar_close_delay_seconds,
        )
    ):
        return base

    return ScanProfile(
        name=profile_name,
        trend_tf=trend_tf or base.trend_tf,
        structure_tf=structure_tf or base.structure_tf,
        trigger_tf=trigger_tf or base.trigger_tf,
        valid_bars=valid_bars if valid_bars is not None else base.valid_bars,
        monitor_interval_seconds=(
            monitor_interval_seconds
            if monitor_interval_seconds is not None
            else base.monitor_interval_seconds
        ),
        bar_close_delay_seconds=(
            bar_close_delay_seconds
            if bar_close_delay_seconds is not None
            else base.bar_close_delay_seconds
        ),
        horizons=base.horizons,
    )


__all__ = [
    "DEFAULT_SCAN_PROFILE",
    "SCAN_PROFILES",
    "ScanProfile",
    "ScanProfileName",
    "resolve_scan_profile",
]
