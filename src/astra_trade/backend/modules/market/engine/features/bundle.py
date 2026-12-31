"""已收盘 K 线容器（BarFrame）与多周期输入包（DataBundle）。

所有特征插件与形态检测器只允许读取 ``BarFrame`` 中的已收盘数组，
从数据结构层面隔离形成中（``closed=False``）的未收盘 K 线，避免指标污染。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

import numpy as np
from numpy.typing import NDArray

from astra_trade.backend.modules.market.common import PERIOD_MS

# 短周期别名与 HTX 官方周期双向映射，统一归一为短格式（15m / 1h / 4h / 1d / 1w）。
_TO_SHORT_TF: dict[str, str] = {
    "1m": "1m",
    "1min": "1m",
    "5m": "5m",
    "5min": "5m",
    "15m": "15m",
    "15min": "15m",
    "30m": "30m",
    "30min": "30m",
    "1h": "1h",
    "60min": "1h",
    "4h": "4h",
    "4hour": "4h",
    "1d": "1d",
    "1day": "1d",
    "1w": "1w",
    "1week": "1w",
}

_SHORT_TO_CANONICAL: dict[str, str] = {
    "1m": "1min",
    "5m": "5min",
    "15m": "15min",
    "30m": "30min",
    "1h": "60min",
    "4h": "4hour",
    "1d": "1day",
    "1w": "1week",
}


def normalize_timeframe(timeframe: str) -> str:
    """将 HTX 官方周期或短周期名称归一化为统一短格式（如 ``60min -> 1h``）。"""
    key = str(timeframe or "").strip().lower()
    return _TO_SHORT_TF.get(key, key)


def timeframe_ms(timeframe: str) -> int | None:
    """返回指定周期的毫秒宽度，兼容短格式与 HTX 官方格式。"""
    short = normalize_timeframe(timeframe)
    canonical = _SHORT_TO_CANONICAL.get(short, short)
    return PERIOD_MS.get(canonical)


def _to_float(value: Any) -> float | None:
    """将数值安全转为 float，非法或缺失返回 None。"""
    if value is None:
        return None
    try:
        num = float(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not np.isfinite(num):
        return None
    return num


def _is_bar_closed(row: Mapping[str, Any], *, step_ms: int | None, now_ms: int | None) -> bool:
    """判断单根 K 线是否已收盘。

    优先使用显式 ``closed`` 字段；缺省时若同时提供 ``now_ms`` 与周期宽度，
    则按 ``open_time_ms + step_ms <= now_ms`` 推导；两者均缺省时默认视为已收盘。
    """
    raw_closed = row.get("closed")
    if raw_closed is not None:
        if isinstance(raw_closed, str):
            return raw_closed.strip().lower() in {"1", "true", "yes"}
        return bool(raw_closed)
    if now_ms is not None and step_ms is not None and step_ms > 0:
        open_ms = int(row.get("open_time_ms") or 0)
        return open_ms + step_ms <= now_ms
    return True


@dataclass(frozen=True, slots=True)
class BarFrame:
    """单周期已收盘 K 线序列（基于 NumPy 数组，零 pandas 硬依赖）。"""

    symbol: str
    timeframe: str
    open_time_ms: NDArray[np.int64]
    open: NDArray[np.float64]
    high: NDArray[np.float64]
    low: NDArray[np.float64]
    close: NDArray[np.float64]
    volume: NDArray[np.float64]
    unclosed_bar: dict[str, Any] | None = None

    def __len__(self) -> int:
        """返回已收盘 K 线根数。"""
        return int(self.close.shape[0])

    @property
    def is_empty(self) -> bool:
        """是否为空序列。"""
        return int(self.close.shape[0]) == 0

    @property
    def last_open_time_ms(self) -> int:
        """最新一根已收盘 K 线的开盘时间戳；空序列返回 0。"""
        return int(self.open_time_ms[-1]) if not self.is_empty else 0

    @classmethod
    def empty(cls, symbol: str = "", timeframe: str = "1h") -> BarFrame:
        """构造空的已收盘 K 线序列。"""
        return cls(
            symbol=symbol.strip().upper(),
            timeframe=normalize_timeframe(timeframe),
            open_time_ms=np.empty(0, dtype=np.int64),
            open=np.empty(0, dtype=np.float64),
            high=np.empty(0, dtype=np.float64),
            low=np.empty(0, dtype=np.float64),
            close=np.empty(0, dtype=np.float64),
            volume=np.empty(0, dtype=np.float64),
            unclosed_bar=None,
        )

    @classmethod
    def from_klines(
        cls,
        items: Sequence[Mapping[str, Any]],
        *,
        symbol: str = "",
        timeframe: str = "1h",
        now_ms: int | None = None,
    ) -> BarFrame:
        """从原始 K 线字典列表构造严格升序、去重且已剔除未收盘末根的 BarFrame。"""
        norm_tf = normalize_timeframe(timeframe)
        norm_sym = symbol.strip().upper()
        if not items:
            return cls.empty(symbol=norm_sym, timeframe=norm_tf)

        step_ms = timeframe_ms(norm_tf)
        # 同时间戳保留最后一条记录，确保最新修正值覆盖旧快照。
        dedup: dict[int, Mapping[str, Any]] = {}
        for row in items:
            raw_ts = row.get("open_time_ms")
            if raw_ts is None:
                continue
            try:
                ts = int(raw_ts)
            except (TypeError, ValueError):
                continue
            dedup[ts] = row

        ordered_ts = sorted(dedup)
        ts_list: list[int] = []
        opens: list[float] = []
        highs: list[float] = []
        lows: list[float] = []
        closes: list[float] = []
        volumes: list[float] = []
        unclosed_bar: dict[str, Any] | None = None

        for ts in ordered_ts:
            row = dedup[ts]
            o = _to_float(row.get("open"))
            h = _to_float(row.get("high"))
            lo = _to_float(row.get("low"))
            c = _to_float(row.get("close"))
            v = _to_float(row.get("volume"))
            if h is None or lo is None or c is None:
                continue
            if o is None:
                o = c
            vol = v if v is not None else 0.0
            if not _is_bar_closed(row, step_ms=step_ms, now_ms=now_ms):
                unclosed_bar = dict(row)
                continue
            ts_list.append(ts)
            opens.append(o)
            highs.append(h)
            lows.append(lo)
            closes.append(c)
            volumes.append(vol)

        if not ts_list:
            return cls(
                symbol=norm_sym,
                timeframe=norm_tf,
                open_time_ms=np.empty(0, dtype=np.int64),
                open=np.empty(0, dtype=np.float64),
                high=np.empty(0, dtype=np.float64),
                low=np.empty(0, dtype=np.float64),
                close=np.empty(0, dtype=np.float64),
                volume=np.empty(0, dtype=np.float64),
                unclosed_bar=unclosed_bar,
            )

        return cls(
            symbol=norm_sym,
            timeframe=norm_tf,
            open_time_ms=np.asarray(ts_list, dtype=np.int64),
            open=np.asarray(opens, dtype=np.float64),
            high=np.asarray(highs, dtype=np.float64),
            low=np.asarray(lows, dtype=np.float64),
            close=np.asarray(closes, dtype=np.float64),
            volume=np.asarray(volumes, dtype=np.float64),
            unclosed_bar=unclosed_bar,
        )

    def slice_closed_at(self, as_of_ms: int) -> BarFrame:
        """用 ``np.searchsorted`` 零拷贝截断至在 ``as_of_ms`` 时刻已收盘的所有 K 线。"""
        if self.is_empty:
            return self
        step = timeframe_ms(self.timeframe) or 0
        # open_time_ms 严格升序：open_time_ms + step <= as_of_ms 等价于 open_time_ms <= as_of_ms - step。
        idx = int(np.searchsorted(self.open_time_ms, as_of_ms - step, side="right"))
        if idx == len(self):
            return self
        return BarFrame(
            symbol=self.symbol,
            timeframe=self.timeframe,
            open_time_ms=self.open_time_ms[:idx],
            open=self.open[:idx],
            high=self.high[:idx],
            low=self.low[:idx],
            close=self.close[:idx],
            volume=self.volume[:idx],
            unclosed_bar=None,
        )

    def tail_records(self, limit: int = 10) -> list[dict[str, Any]]:
        """导出最近 ``limit`` 根已收盘 K 线字典，供 LLM 上下文精简展示。"""
        if self.is_empty or limit <= 0:
            return []
        start = max(0, len(self) - limit)
        records: list[dict[str, Any]] = []
        for i in range(start, len(self)):
            records.append(
                {
                    "open_time_ms": int(self.open_time_ms[i]),
                    "open": round(float(self.open[i]), 8),
                    "high": round(float(self.high[i]), 8),
                    "low": round(float(self.low[i]), 8),
                    "close": round(float(self.close[i]), 8),
                    "volume": round(float(self.volume[i]), 8),
                    "closed": True,
                }
            )
        return records

    def to_pandas(self) -> Any:
        """懒加载转换为以 UTC 时间戳为索引的 pandas DataFrame（供第三方因子库使用）。"""
        import pandas as pd

        index = pd.to_datetime(self.open_time_ms, unit="ms", utc=True)
        return pd.DataFrame(
            {
                "open": self.open,
                "high": self.high,
                "low": self.low,
                "close": self.close,
                "volume": self.volume,
            },
            index=index,
        )


@dataclass(frozen=True, slots=True)
class DataBundle:
    """一次特征计算或回测截面的完整只读输入包。"""

    symbol: str
    as_of_ms: int
    bars: Mapping[str, BarFrame]
    derivatives: Mapping[str, Any] = field(default_factory=dict)
    live_price: Decimal | None = None
    # 可选历史衍生品序列：{metric_key: (ts_ms_array, value_array)}，供 compute_series 零泄露对齐。
    derivative_series: Mapping[str, tuple[NDArray[np.int64], NDArray[np.float64]]] = field(
        default_factory=dict
    )
    # 可选大盘基准（BTC-USDT）多周期已收盘 K 线，供 BenchmarkFeatureProvider 计算相对强弱。
    benchmark_bars: Mapping[str, BarFrame] = field(default_factory=dict)

    def frame(self, timeframe: str) -> BarFrame | None:
        """按归一化周期名读取对应 BarFrame。"""
        target = normalize_timeframe(timeframe)
        if target in self.bars:
            return self.bars[target]
        for key, bar_frame in self.bars.items():
            if normalize_timeframe(key) == target:
                return bar_frame
        return None

    def truncate_at(self, as_of_ms: int) -> DataBundle:
        """将所有周期的 K 线、衍生品序列与基准 K 线严格截断至 ``as_of_ms`` 时刻。"""
        sliced = {
            normalize_timeframe(tf): bar_frame.slice_closed_at(as_of_ms)
            for tf, bar_frame in self.bars.items()
        }
        sliced_bench = {
            normalize_timeframe(tf): bar_frame.slice_closed_at(as_of_ms)
            for tf, bar_frame in self.benchmark_bars.items()
        }
        sliced_deriv: dict[str, tuple[NDArray[np.int64], NDArray[np.float64]]] = {}
        for k, (ts_arr, val_arr) in self.derivative_series.items():
            mask = ts_arr <= as_of_ms
            sliced_deriv[k] = (ts_arr[mask], val_arr[mask])
        return DataBundle(
            symbol=self.symbol,
            as_of_ms=as_of_ms,
            bars=sliced,
            derivatives=self.derivatives,
            live_price=None,
            derivative_series=sliced_deriv,
            benchmark_bars=sliced_bench,
        )


def align_series_to_base(
    source: BarFrame,
    values: NDArray[np.float64],
    base: BarFrame,
) -> NDArray[np.float64]:
    """将任意周期序列按「严格已收盘」边界无未来泄露地对齐到基准周期时间轴。"""
    n_base = len(base)
    if n_base == 0:
        return np.empty(0, dtype=np.float64)
    if source.is_empty or values.shape[0] == 0:
        return np.full(n_base, np.nan, dtype=np.float64)
    if source.timeframe == base.timeframe and np.array_equal(
        source.open_time_ms, base.open_time_ms
    ):
        return values.astype(np.float64, copy=False)

    src_step = timeframe_ms(source.timeframe) or 0
    base_step = timeframe_ms(base.timeframe) or 0
    src_close_ms = source.open_time_ms + src_step
    base_close_ms = base.open_time_ms + base_step
    idx = np.searchsorted(src_close_ms, base_close_ms, side="right") - 1
    out = np.full(n_base, np.nan, dtype=np.float64)
    valid = idx >= 0
    out[valid] = values[idx[valid]]
    return out


__all__ = [
    "BarFrame",
    "DataBundle",
    "align_series_to_base",
    "normalize_timeframe",
    "timeframe_ms",
]
