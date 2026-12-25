"""信号事后走势反事实追踪器（OutcomeTracker）。

对所有落库信号（含 ``gate_rejected``、``vetoed``、``shadow_logged`` 与 ``filled``）
按悲观同根仲裁规则回填 ``4h / 24h / 72h`` 的 MFE/MAE 与模拟净 R，
用于量化验证闸门是否过严以及 LLM 否决是否真正创造正增益。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

import structlog

from astra_trade.backend.modules.agent.repository import SignalRepository
from astra_trade.backend.modules.market.service import BarFrame, timeframe_ms
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

HORIZON_MS: dict[str, int] = {
    "1h": 3_600_000,
    "4h": 14_400_000,
    "24h": 86_400_000,
    "72h": 259_200_000,
    "168h": 604_800_000,
}


def evaluate_signal_outcome(
    signal: Mapping[str, Any],
    frame: BarFrame,
    *,
    horizon: str,
    fee_rate: Decimal = Decimal("0.0006"),
) -> dict[str, Any]:
    """基于已收盘 1h K 线序列按悲观口径计算单条信号在指定窗口内的 MFE/MAE 与模拟净 R。"""
    created_ms = int(signal.get("created_at_ms") or 0)
    valid_until_ms = int(signal.get("valid_until_ms") or (created_ms + 3 * 3_600_000))
    horizon_ms = HORIZON_MS.get(horizon, 86_400_000)
    end_ms = created_ms + horizon_ms

    direction = str(signal.get("direction") or "long")
    is_long = direction == "long"
    entry = float(Decimal(str(signal["suggested_entry"])))
    stop = float(Decimal(str(signal["stop_price"])))
    t1 = float(Decimal(str(signal["target1"])))
    t2 = float(Decimal(str(signal["target2"]))) if signal.get("target2") is not None else None
    fee = float(fee_rate)
    risk = abs(entry - stop)
    if risk <= 1e-12 or frame.is_empty:
        return {
            "signal_id": str(signal["signal_id"]),
            "horizon": horizon,
            "entry_touched": False,
            "mfe_r": "0",
            "mae_r": "0",
            "hit_t1_first": False,
            "hit_stop_first": False,
            "simulated_r": "0",
            "computed_at_ms": utc_now_ms(),
        }

    # 筛选与 [created_ms, end_ms) 有交集的已收盘 K 线（修复非整点信号漏算当根 K 线剩余行情）。
    step_ms = timeframe_ms(frame.timeframe) or 3_600_000
    mask = ((frame.open_time_ms + step_ms) > created_ms) & (frame.open_time_ms < end_ms)
    idxs = [int(i) for i in range(len(frame)) if bool(mask[i])]

    # 1. 寻找有效期内首次限价触达入场。
    fill_pos: int | None = None
    for pos, i in enumerate(idxs):
        ts = int(frame.open_time_ms[i])
        if ts >= valid_until_ms:
            break
        o = float(frame.open[i])
        h = float(frame.high[i])
        lo = float(frame.low[i])
        # 未成交前先打穿止损，则结构失效不再入场。
        if is_long:
            if o <= stop:
                break
            if lo <= entry <= h or o <= entry:
                fill_pos = pos
                break
        else:
            if o >= stop:
                break
            if lo <= entry <= h or o >= entry:
                fill_pos = pos
                break

    if fill_pos is None:
        return {
            "signal_id": str(signal["signal_id"]),
            "horizon": horizon,
            "entry_touched": False,
            "mfe_r": "0",
            "mae_r": "0",
            "hit_t1_first": False,
            "hit_stop_first": False,
            "simulated_r": "0",
            "computed_at_ms": utc_now_ms(),
        }

    # 2. 成交后逐根扫描，严格执行悲观同根仲裁（同根同时触及止损与目标 -> 判止损优先）。
    mfe = 0.0
    mae = 0.0
    hit_t1_first = False
    hit_stop_first = False
    t1_done = False
    active_stop = stop
    be_stop = entry * (1.0 + 2.0 * fee) if is_long else entry * (1.0 - 2.0 * fee)
    net_risk = risk + fee * (entry + stop)
    realized_part_r = 0.0
    final_r: float | None = None

    for i in idxs[fill_pos:]:
        h = float(frame.high[i])
        lo = float(frame.low[i])
        if is_long:
            fav = max(0.0, (h - entry) / risk)
            adv = max(0.0, (entry - lo) / risk)
            touched_stop = lo <= active_stop
            touched_t1 = (not t1_done) and (h >= t1)
            touched_t2 = t1_done and (t2 is not None) and (h >= t2)
        else:
            fav = max(0.0, (entry - lo) / risk)
            adv = max(0.0, (h - entry) / risk)
            touched_stop = h >= active_stop
            touched_t1 = (not t1_done) and (lo <= t1)
            touched_t2 = t1_done and (t2 is not None) and (lo <= t2)

        mfe = max(mfe, fav)
        mae = max(mae, adv)

        # 悲观仲裁：止损与目标同根触及时一律先算止损。
        if touched_stop:
            if not t1_done:
                hit_stop_first = True
                final_r = -1.0
            else:
                # T1 已平半仓，剩余半仓打到保本止损，净结果约等于 T1 已锁定部分。
                final_r = realized_part_r
            break

        if touched_t1:
            hit_t1_first = True
            t1_done = True
            t1_pnl = (t1 - entry) if is_long else (entry - t1)
            t1_net_r = (t1_pnl - fee * (entry + t1)) / net_risk
            realized_part_r = 0.5 * t1_net_r
            active_stop = max(active_stop, be_stop) if is_long else min(active_stop, be_stop)
            if t2 is None:
                final_r = t1_net_r
                break

        if touched_t2 and t2 is not None:
            t2_pnl = (t2 - entry) if is_long else (entry - t2)
            t2_net_r = (t2_pnl - fee * (entry + t2)) / net_risk
            final_r = realized_part_r + 0.5 * t2_net_r
            break

    if final_r is None:
        last_close = float(frame.close[idxs[-1]])
        rem_pnl = (last_close - entry) if is_long else (entry - last_close)
        rem_net_r = (rem_pnl - fee * (entry + last_close)) / net_risk
        final_r = realized_part_r + (0.5 * rem_net_r if t1_done else rem_net_r)

    return {
        "signal_id": str(signal["signal_id"]),
        "horizon": horizon,
        "entry_touched": True,
        "mfe_r": f"{mfe:.4f}",
        "mae_r": f"{mae:.4f}",
        "hit_t1_first": hit_t1_first,
        "hit_stop_first": hit_stop_first,
        "simulated_r": f"{final_r:.4f}",
        "computed_at_ms": utc_now_ms(),
    }


def compute_signal_realized_r(
    signal: Mapping[str, Any],
    metrics: Mapping[str, Any],
) -> Decimal | None:
    """按真实成交净盈亏 / 初始风险额计算信号的扣费净 ``realized_r``（未平仓返回 ``None``）。"""
    status = str(metrics.get("status") or "").strip().lower()
    if status in {"running", "pending_entry", "starting"}:
        return None
    raw_entry = metrics.get("entry_price") or signal.get("suggested_entry")
    raw_stop = metrics.get("stop_loss_price") or signal.get("stop_price")
    raw_close_vol = metrics.get("close_volume")
    raw_net_pnl = metrics.get("net_pnl")
    raw_cs = metrics.get("contract_size") or "1"
    if not (raw_entry and raw_stop and raw_close_vol and raw_net_pnl is not None):
        return None
    entry = Decimal(str(raw_entry))
    stop = Decimal(str(raw_stop))
    close_vol = Decimal(str(raw_close_vol))
    net_pnl = Decimal(str(raw_net_pnl))
    contract_size = Decimal(str(raw_cs))
    total_risk = abs(entry - stop) * contract_size * close_vol
    if total_risk <= 0 or close_vol <= 0:
        return None
    return (net_pnl / total_risk).quantize(Decimal("0.0001"))


class OutcomeTracker:
    """定期回填到期信号的 ``signal_outcome`` 统计记录与真实成交 ``realized_r``。"""

    def __init__(
        self,
        repository: SignalRepository,
        kline_fetcher: Any,
        *,
        horizons: Sequence[str] = ("4h", "24h", "72h"),
        fee_rate: Decimal = Decimal("0.0006"),
    ) -> None:
        """绑定信号仓储与 K 线/成交读取器。"""
        self._repo = repository
        self._fetcher = kline_fetcher
        self._horizons = tuple(horizons)
        self._fee_rate = fee_rate

    async def backfill_realized_r(self) -> int:
        """将已平仓策略的真实成交净 ``realized_r`` 回填到 ``signal_outcome``。"""
        loader = getattr(self._fetcher, "list_strategy_realized_metrics", None)
        if not callable(loader):
            return 0
        pending = await self._repo.list_signals_needing_realized_r(limit=200)
        if not pending:
            return 0
        strat_ids = list(
            dict.fromkeys(
                str(sig.get("strategy_id") or "").strip()
                for sig in pending
                if str(sig.get("strategy_id") or "").strip()
            )
        )
        metrics_map = await loader(strat_ids)
        if not isinstance(metrics_map, Mapping):
            return 0
        updated = 0
        for sig in pending:
            sid = str(sig.get("strategy_id") or "").strip()
            metrics = metrics_map.get(sid)
            if not isinstance(metrics, Mapping):
                continue
            r_val = compute_signal_realized_r(sig, metrics)
            if r_val is None:
                continue
            updated += await self._repo.set_realized_r(str(sig["signal_id"]), r_val)
        return updated

    async def run_once(self, *, now_ms: int | None = None) -> int:
        """检查所有到期且未回填的信号，拉取 1h 闭合 K 线并回填 ``simulated_r`` / ``realized_r``。"""
        ts = now_ms if now_ms is not None else utc_now_ms()
        updated = 0
        frame_cache: dict[tuple[str, str], BarFrame] = {}

        for horizon in self._horizons:
            h_ms = HORIZON_MS.get(horizon)
            if h_ms is None:
                continue
            # 4h/24h 优先使用 15m 细粒度 K 线以减少同根悲观误判，72h+ 用 1h 覆盖更长窗口。
            preferred_tf = "15m" if h_ms <= 86_400_000 else "1h"
            bar_limit = 320 if preferred_tf == "15m" else 220
            pending = await self._repo.list_signals_needing_outcome(
                horizon=horizon, created_before_ms=ts - h_ms, limit=200
            )
            for sig in pending:
                sym = str(sig["symbol"]).upper()
                cache_key = (sym, preferred_tf)
                frame = frame_cache.get(cache_key)
                if frame is None:
                    try:
                        raw = await self._fetcher.get_kline(sym, preferred_tf, bar_limit)
                        frame = BarFrame.from_klines(
                            raw, symbol=sym, timeframe=preferred_tf, now_ms=ts
                        )
                        if frame.is_empty and preferred_tf != "1h":
                            raw_fb = await self._fetcher.get_kline(sym, "1h", 220)
                            frame = BarFrame.from_klines(
                                raw_fb, symbol=sym, timeframe="1h", now_ms=ts
                            )
                    except Exception as exc:
                        logger.warning(
                            "scanner.outcome_kline_failed",
                            symbol=sym,
                            timeframe=preferred_tf,
                            error=str(exc),
                        )
                        continue
                    frame_cache[cache_key] = frame
                outcome = evaluate_signal_outcome(
                    sig, frame, horizon=horizon, fee_rate=self._fee_rate
                )
                await self._repo.upsert_outcome(outcome)
                updated += 1
        try:
            updated += await self.backfill_realized_r()
        except Exception as exc:
            logger.warning("scanner.outcome_realized_r_failed", error=str(exc))
        return updated


__all__ = [
    "HORIZON_MS",
    "OutcomeTracker",
    "compute_signal_realized_r",
    "evaluate_signal_outcome",
]
