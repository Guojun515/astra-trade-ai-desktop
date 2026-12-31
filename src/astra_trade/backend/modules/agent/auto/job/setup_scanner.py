"""全币种波段/多周期机会扫描器（SetupScanner）。

职责：
1. 按 ``ScanProfile``（支持单币种覆盖）拉取已收盘多周期 K 线并做周期内缓存；
2. 运行 ``FeatureRegistry`` + ``classify_regime`` + S1/S2/S3 检测器 + ``RuleScorer`` + 12 项 ``EntryGate``；
3. 将全部信号（含被闸门拦截、冲突被替代、影子记录与通过候选）落库 ``market_signal``；
4. 零 LLM 调用，仅在 ``mode == "live"`` 且通过闸门时返回待复核候选。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import structlog

from astra_trade.backend.modules.agent.repository import SignalRepository
from astra_trade.backend.modules.market.service import (
    BarFrame,
    DataBundle,
    Direction,
    FeatureRegistry,
    GateConfig,
    GateContext,
    GateResult,
    MarketRegime,
    RuleScorer,
    ScanProfile,
    Scorer,
    SetupCandidate,
    SetupContext,
    build_default_detectors,
    build_default_feature_registry,
    classify_regime,
    evaluate_gate,
    resolve_candidate_conflicts,
    resolve_scan_profile,
    timeframe_ms,
)
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

_ACTIVE_STATUSES = frozenset({"running", "starting", "pending_entry", "paused"})


@dataclass(frozen=True, slots=True)
class _RecentLossState:
    """从近期成交明细汇总出的 G9 防报复冷却与连亏熔断状态。"""

    consecutive_losses: int = 0
    last_loss_ms: int | None = None
    last_same_side_stop_ms: dict[tuple[str, str], int] = field(default_factory=dict)


def _infer_closed_direction(fill: Mapping[str, Any]) -> str:
    pos_side = str(fill.get("position_side") or "").strip().lower()
    if pos_side in {"long", "short"}:
        return pos_side
    side = str(fill.get("side") or "").strip().lower()
    if side == "sell":
        return "long"
    if side == "buy":
        return "short"
    return ""


@dataclass(frozen=True, slots=True)
class ScanSymbolResult:
    """单个币种一轮扫描的结构化结果。"""

    symbol: str
    profile: ScanProfile
    regime: MarketRegime
    mode: str
    winner: SetupCandidate | None = None
    winner_gate: GateResult | None = None
    persisted_signal_ids: list[str] = field(default_factory=list)


def resolve_symbol_profile(symbol: str, setup_cfg: Mapping[str, Any]) -> ScanProfile:
    """按全局配置及 ``symbol_overrides`` 解析单币种的 ``ScanProfile``。"""
    sym = symbol.strip().upper()
    overrides = setup_cfg.get("symbol_overrides")
    raw_sym_ov = overrides.get(sym) if isinstance(overrides, Mapping) else None
    sym_ov: Mapping[str, Any] = raw_sym_ov if isinstance(raw_sym_ov, Mapping) else {}
    merged = {**setup_cfg, **sym_ov}
    return resolve_scan_profile(
        str(merged.get("scan_profile") or "swing"),
        trend_tf=str(merged["trend_timeframe"]) if merged.get("trend_timeframe") else None,
        structure_tf=(
            str(merged["structure_timeframe"]) if merged.get("structure_timeframe") else None
        ),
        trigger_tf=str(merged["trigger_timeframe"]) if merged.get("trigger_timeframe") else None,
        valid_bars=int(merged["signal_valid_bars"]) if merged.get("signal_valid_bars") else None,
        bar_close_delay_seconds=(
            int(merged["bar_close_delay_seconds"])
            if merged.get("bar_close_delay_seconds") is not None
            else None
        ),
    )


class SetupScanner:
    """确定性机会扫描引擎，带多周期内存缓存与全生命周期落库。"""

    def __init__(
        self,
        backend: Any,
        signal_repository: SignalRepository,
        *,
        feature_registry: FeatureRegistry | None = None,
        scorer: Scorer | None = None,
        kline_limit: int = 220,
    ) -> None:
        """绑定行情后端、信号仓储、因子注册中心与打分器。"""
        self._backend = backend
        self._repo = signal_repository
        self._registry = feature_registry or build_default_feature_registry(load_optional=True)
        self._scorer = scorer or RuleScorer()
        self._kline_limit = max(120, int(kline_limit))
        # 按 (symbol, timeframe, expected_closed_open_ms) 缓存 BarFrame，避免上级周期重复回源。
        self._frame_cache: dict[tuple[str, str], tuple[int, BarFrame]] = {}
        # 突发高重要度新闻时间戳缓存（symbol -> last_news_ms；"*" 表示全市场宏观）。
        self._recent_news_ms: dict[str, int] = {}

    def record_high_impact_news(self, symbols: Sequence[str], *, ts_ms: int | None = None) -> None:
        """记录高重要度新闻发生时间，供 ``G8_NEWS_COOL`` 执行静默冷却。"""
        now = ts_ms if ts_ms is not None else utc_now_ms()
        if not symbols:
            self._recent_news_ms["*"] = now
            return
        for sym in symbols:
            code = str(sym).strip().upper()
            if code:
                self._recent_news_ms[code] = now

    def _latest_news_ms(self, symbol: str) -> int | None:
        sym_ts = self._recent_news_ms.get(symbol)
        global_ts = self._recent_news_ms.get("*")
        if sym_ts is not None and global_ts is not None:
            return max(sym_ts, global_ts)
        return sym_ts if sym_ts is not None else global_ts

    async def _load_gate_config(
        self,
        setup_cfg: Mapping[str, Any],
        *,
        exchange_id: int,
        account_id: int,
    ) -> GateConfig:
        """优先从独立 ``gate_config`` 表读取 13 项闸门配置，缺失时回退 ``setup_config``。"""
        gate_repo = getattr(self, "_gate_repo", None)
        if gate_repo is None:
            session_factory = getattr(self._repo, "_session_factory", None)
            if session_factory is not None:
                from astra_trade.backend.modules.agent.repository import GateRepository

                gate_repo = GateRepository(session_factory)
                self._gate_repo = gate_repo
        if gate_repo is not None:
            try:
                rows = await gate_repo.list_for_account(
                    exchange_id=exchange_id, account_id=account_id
                )
            except Exception as exc:
                logger.debug("scanner.gate_config_unavailable", error=str(exc))
                rows = []
            if rows:
                fee_rate = Decimal(str(setup_cfg.get("fee_rate") or "0.0004"))
                ov = setup_cfg.get("gate_overrides")
                risk_pct = (
                    Decimal(str(ov.get("risk_per_trade_pct", "0.01")))
                    if isinstance(ov, Mapping)
                    else Decimal("0.01")
                )
                return GateConfig.from_gate_rows(
                    rows, fee_rate=fee_rate, risk_per_trade_pct=risk_pct
                )
        return GateConfig.from_setup_config(setup_cfg)

    async def _fetch_frame(self, symbol: str, timeframe: str, *, now_ms: int) -> BarFrame:
        step = timeframe_ms(timeframe) or 3_600_000
        expected_last_open = ((now_ms // step) - 1) * step
        cache_key = (symbol, timeframe)
        cached = self._frame_cache.get(cache_key)
        if cached is not None and cached[0] == expected_last_open and not cached[1].is_empty:
            return cached[1]
        raw = await self._backend.get_kline(symbol, timeframe, self._kline_limit)
        frame = BarFrame.from_klines(raw, symbol=symbol, timeframe=timeframe, now_ms=now_ms)
        if not frame.is_empty:
            self._frame_cache[cache_key] = (expected_last_open, frame)
        return frame

    async def _safe_derivatives(self, symbol: str) -> dict[str, Any]:
        loader = getattr(self._backend, "get_derivatives_sentiment", None)
        if loader is None:
            return {}
        try:
            data = await loader(symbol)
            return dict(data) if isinstance(data, Mapping) else {}
        except Exception as exc:
            logger.debug("scanner.derivatives_unavailable", symbol=symbol, error=str(exc))
            return {}

    async def _active_same_direction_counts(self) -> dict[str, int]:
        counts = {"long": 0, "short": 0}
        loader = getattr(self._backend, "get_strategies", None)
        if loader is None:
            return counts
        try:
            items = await loader()
        except Exception:
            return counts
        for item in items or []:
            if not isinstance(item, Mapping):
                continue
            status = str(item.get("status") or "").strip().lower()
            if status not in _ACTIVE_STATUSES:
                continue
            direction = str(item.get("direction") or "").strip().lower()
            if direction in counts:
                counts[direction] += 1
        return counts

    async def _recent_loss_state(self, *, now_ms: int) -> _RecentLossState:
        """从近期成交汇总同币同向最近止损时间与全局连亏计数，供 ``G9_ANTI_REVENGE`` 使用。"""
        loader = getattr(self._backend, "list_fills_summary", None)
        if loader is None:
            return _RecentLossState()
        try:
            payload = await loader(since_hours=0, limit=200)
        except Exception:
            return _RecentLossState()
        items = payload.get("items") if isinstance(payload, Mapping) else None
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
            return _RecentLossState()

        # 按 strategy_id 聚合分批平仓盈亏，避免同一笔分批止盈/止损重复计入连亏次数。
        grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
        for raw in items:
            if not isinstance(raw, Mapping):
                continue
            ts = int(raw.get("created_at_ms") or 0)
            if ts <= 0 or ts > now_ms:
                continue
            try:
                pnl = Decimal(str(raw.get("realized_pnl") or "0"))
            except Exception:
                continue
            if pnl == 0:
                continue
            sym = str(raw.get("symbol") or "").strip().upper()
            direction = _infer_closed_direction(raw)
            if not sym or not direction:
                continue
            strat_id = str(raw.get("strategy_id") or "").strip()
            key = (sym, direction, strat_id or f"fill:{ts}")
            bucket = grouped.get(key)
            if bucket is None:
                grouped[key] = {"symbol": sym, "direction": direction, "pnl": pnl, "ts": ts}
            else:
                bucket["pnl"] += pnl
                if ts > bucket["ts"]:
                    bucket["ts"] = ts

        if not grouped:
            return _RecentLossState()

        closed_trades = sorted(grouped.values(), key=lambda x: int(x["ts"]), reverse=True)
        last_same_side_stop_ms: dict[tuple[str, str], int] = {}
        for trade in closed_trades:
            if trade["pnl"] < 0:
                pair = (str(trade["symbol"]), str(trade["direction"]))
                if pair not in last_same_side_stop_ms:
                    last_same_side_stop_ms[pair] = int(trade["ts"])

        consecutive_losses = 0
        last_loss_ms: int | None = None
        for trade in closed_trades:
            if trade["pnl"] < 0:
                consecutive_losses += 1
                if last_loss_ms is None:
                    last_loss_ms = int(trade["ts"])
            elif trade["pnl"] > 0:
                break

        return _RecentLossState(
            consecutive_losses=consecutive_losses,
            last_loss_ms=last_loss_ms,
            last_same_side_stop_ms=last_same_side_stop_ms,
        )

    async def scan_symbol(
        self,
        symbol: str,
        *,
        required_direction: Direction | None = None,
        now_ms: int | None = None,
        exchange_id: int = 0,
        account_id: int = 0,
        persist: bool = True,
    ) -> ScanSymbolResult:
        """扫描单个币种：计算特征、检测形态、打分、过 12 项闸门并落库。"""
        sym = symbol.strip().upper()
        ts = now_ms if now_ms is not None else utc_now_ms()
        setup_cfg = await self._repo.get_setup_config(
            exchange_id=exchange_id, account_id=account_id
        )
        mode = str(setup_cfg.get("mode") or "shadow").strip().lower()
        profile = resolve_symbol_profile(sym, setup_cfg)
        if mode == "off":
            return ScanSymbolResult(
                symbol=sym, profile=profile, regime=MarketRegime.TRANSITION, mode=mode
            )

        bars: dict[str, BarFrame] = {}
        for tf in profile.timeframes:
            bars[tf] = await self._fetch_frame(sym, tf, now_ms=ts)

        # 非 BTC 币种复用缓存拉取 BTC 基准 K 线，支撑相对强弱（RS）正交因子计算。
        benchmark_bars: dict[str, BarFrame] = {}
        if not sym.startswith("BTC-"):
            for tf in profile.timeframes:
                try:
                    bench_frame = await self._fetch_frame("BTC-USDT", tf, now_ms=ts)
                    if not bench_frame.is_empty:
                        benchmark_bars[tf] = bench_frame
                except Exception as exc:
                    logger.debug(
                        "scanner.benchmark_kline_unavailable", timeframe=tf, error=str(exc)
                    )

        derivs = await self._safe_derivatives(sym)
        bundle = DataBundle(
            symbol=sym,
            as_of_ms=ts,
            bars=bars,
            derivatives=derivs,
            benchmark_bars=benchmark_bars,
        )
        features = self._registry.compute(bundle)
        regime = classify_regime(features, profile=profile)

        enabled_names = list(setup_cfg.get("enabled_setups") or [])
        detectors = build_default_detectors(enabled_names or None)
        fee_rate = Decimal(str(setup_cfg.get("fee_rate") or "0.0004"))
        digest_keys = tuple(self._registry.default_digest_keys(profile.timeframes))

        setup_ctx = SetupContext(
            symbol=sym,
            bundle=bundle,
            features=features,
            regime=regime,
            profile=profile,
            fee_rate=fee_rate,
            now_ms=ts,
            digest_whitelist=digest_keys,
        )

        gate_cfg = await self._load_gate_config(
            setup_cfg, exchange_id=exchange_id, account_id=account_id
        )
        dir_counts = await self._active_same_direction_counts()
        news_ms = self._latest_news_ms(sym)
        loss_state: _RecentLossState | None = None

        evaluated: list[tuple[SetupCandidate, GateResult]] = []
        for detector in detectors:
            missing = self._registry.validate_requirements(
                detector.required_features(profile), profile.timeframes
            )
            if missing:
                logger.warning(
                    "scanner.detector_missing_features",
                    setup_type=detector.setup_type,
                    missing=missing,
                )
                continue
            cand = detector.detect(setup_ctx)
            if cand is None:
                continue
            if required_direction is not None and cand.direction != required_direction:
                continue
            if loss_state is None:
                loss_state = await self._recent_loss_state(now_ms=ts)
            score_res = self._scorer.score(cand, features, profile=profile)
            scored = cand.with_score(score_res.score, score_res.breakdown)
            gate_ctx = GateContext(
                live_price=None,
                now_ms=ts,
                recent_high_impact_news_ms=news_ms,
                last_same_side_stop_ms=loss_state.last_same_side_stop_ms.get(
                    (sym, scored.direction)
                ),
                consecutive_losses=loss_state.consecutive_losses,
                last_loss_ms=loss_state.last_loss_ms,
                active_same_direction_count=dir_counts.get(scored.direction, 0),
            )
            gate_res = evaluate_gate(
                scored, features, config=gate_cfg, ctx=gate_ctx, profile=profile
            )
            evaluated.append((scored, gate_res))

        if not evaluated:
            return ScanSymbolResult(symbol=sym, profile=profile, regime=regime, mode=mode)

        winner_pair, others = resolve_candidate_conflicts(evaluated)
        persisted_ids: list[str] = []

        async def _save(cand: SetupCandidate, gate: GateResult, status: str) -> bool:
            if not persist:
                return True
            if await self._repo.exists_dedup_key(
                cand.dedup_key, exchange_id=exchange_id, account_id=account_id
            ):
                return False
            await self._repo.create_signal(
                {
                    **cand.to_dict(),
                    "exchange_id": exchange_id,
                    "account_id": account_id,
                    "status": status,
                    "reject_code": gate.reject_code if not gate.passed else "",
                    "gate": gate.to_list(),
                    "features": cand.features_digest,
                    "feature_set": dict(features.provider_versions),
                }
            )
            persisted_ids.append(cand.signal_id)
            return True

        emitted_winner: SetupCandidate | None = None
        emitted_gate: GateResult | None = None
        if winner_pair is not None:
            w_cand, w_gate = winner_pair
            win_status = "candidate" if mode == "live" else "shadow_logged"
            if await _save(w_cand, w_gate, win_status):
                emitted_winner = w_cand
                emitted_gate = w_gate

        for o_cand, o_gate in others:
            o_status = "superseded" if o_gate.passed else "gate_rejected"
            await _save(o_cand, o_gate, o_status)

        return ScanSymbolResult(
            symbol=sym,
            profile=profile,
            regime=regime,
            mode=mode,
            winner=emitted_winner,
            winner_gate=emitted_gate,
            persisted_signal_ids=persisted_ids,
        )

    async def scan_all(
        self,
        symbols: Sequence[str],
        *,
        now_ms: int | None = None,
        exchange_id: int = 0,
        account_id: int = 0,
    ) -> list[ScanSymbolResult]:
        """扫描配置列表中的全部币种。"""
        ts = now_ms if now_ms is not None else utc_now_ms()
        results: list[ScanSymbolResult] = []
        for sym in symbols:
            try:
                results.append(
                    await self.scan_symbol(
                        sym, now_ms=ts, exchange_id=exchange_id, account_id=account_id
                    )
                )
            except Exception as exc:
                logger.warning("scanner.scan_symbol_failed", symbol=sym, error=str(exc))
        return results


__all__ = ["ScanSymbolResult", "SetupScanner", "resolve_symbol_profile"]
