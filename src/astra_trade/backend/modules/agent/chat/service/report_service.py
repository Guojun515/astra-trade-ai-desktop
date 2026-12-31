"""定时报告 Cron 计算、事实快照构建、报告生成与可选 Webhook 推送服务。

硬原则：计算归代码，解读归 LLM；定时任务硬约束 ``max_level <= L1``（只读与提案生成，
绝不自动修改线上配置或交易）。
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import uuid
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

import structlog
from croniter import croniter

from astra_trade.backend.infra.http import BadRequestError, NotFoundError
from astra_trade.backend.modules.agent.prompts import PromptRegistry
from astra_trade.backend.modules.agent.repository import GateRepository, ReportRepository
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

VALID_TEMPLATE_TYPES = frozenset(
    {"daily_review", "factor_health", "param_audit", "risk_anomaly", "custom"}
)

REPORT_PLACEHOLDER_SPECS: tuple[dict[str, str], ...] = (
    {
        "key": "fact_snapshot",
        "placeholder": "${fact_snapshot}",
        "label": "完整事实快照",
        "group": "整包快照",
        "description": "一次插入全部已计算的事实快照 JSON（推荐默认使用）",
        "value_type": "json",
    },
    {
        "key": "template_type",
        "placeholder": "${template_type}",
        "label": "报告模板类型",
        "group": "基础上下文",
        "description": "当前定时任务的模板标识（如 daily_review / custom）",
        "value_type": "string",
    },
    {
        "key": "generated_at",
        "placeholder": "${generated_at}",
        "label": "报告生成时间",
        "group": "基础上下文",
        "description": "按任务时区（UTC+8 / UTC）格式化的可读时间",
        "value_type": "string",
    },
    {
        "key": "scope",
        "placeholder": "${scope}",
        "label": "账户作用域",
        "group": "基础上下文",
        "description": "当前任务绑定的交易所 ID 与账户 ID（JSON）",
        "value_type": "json",
    },
    {
        "key": "recent_signals_count",
        "placeholder": "${recent_signals_count}",
        "label": "近期信号样本数",
        "group": "信号与绩效",
        "description": "近期统计窗口内读取到的机会信号总条数",
        "value_type": "number",
    },
    {
        "key": "signals_performance_4h",
        "placeholder": "${signals_performance_4h}",
        "label": "4 小时绩效汇总",
        "group": "信号与绩效",
        "description": "4h 持有窗口的信号胜率、样本量与期望 R（JSON）",
        "value_type": "json",
    },
    {
        "key": "signals_performance_24h",
        "placeholder": "${signals_performance_24h}",
        "label": "24 小时绩效汇总",
        "group": "信号与绩效",
        "description": "24h 持有窗口的信号胜率、样本量与期望 R（JSON）",
        "value_type": "json",
    },
    {
        "key": "gate_reject_funnel",
        "placeholder": "${gate_reject_funnel}",
        "label": "闸门拦截漏斗",
        "group": "闸门与配置",
        "description": "近期各入场闸门的拦截原因与次数分布（JSON）",
        "value_type": "json",
    },
    {
        "key": "gate_configs",
        "placeholder": "${gate_configs}",
        "label": "闸门当前配置",
        "group": "闸门与配置",
        "description": "当前账户 13 项入场闸门的开关与私有参数快照（JSON）",
        "value_type": "json",
    },
)


class ReportNotFoundError(NotFoundError, LookupError):
    """报告任务或执行记录不存在。"""


class ReportValidationError(BadRequestError, ValueError):
    """Cron 表达式、时区或模板参数非法。"""


def compute_next_run_ms(
    cron_expr: str,
    timezone: str = "Asia/Shanghai",
    *,
    base_ms: int | None = None,
) -> int:
    """按 Cron 表达式与时区计算下一次 UTC 毫秒执行时间。"""
    expr = str(cron_expr or "").strip()
    if not croniter.is_valid(expr):
        raise ReportValidationError(f"非法 Cron 表达式: {cron_expr}")
    try:
        tz = ZoneInfo(str(timezone or "Asia/Shanghai").strip())
    except Exception as exc:
        raise ReportValidationError(f"非法时区: {timezone}") from exc
    base_dt = datetime.fromtimestamp(
        (base_ms if base_ms is not None else utc_now_ms()) / 1000.0, tz=tz
    )
    next_dt = croniter(expr, base_dt).get_next(datetime)
    return int(next_dt.astimezone(UTC).timestamp() * 1000)


def _derive_summary_status(proposals: list[dict[str, Any]]) -> str:
    """根据提案列表聚合 ``report_run.proposal_status`` 汇总状态。"""
    if not proposals:
        return "none"
    statuses = {str(p.get("status") or "pending") for p in proposals}
    if statuses == {"pending"}:
        return "pending"
    if statuses == {"applied"}:
        return "applied"
    if statuses == {"rejected"}:
        return "rejected"
    if statuses == {"rolled_back"}:
        return "rolled_back"
    return "partial"


async def build_fact_snapshot(
    runtime: Any,
    *,
    template_type: str,
    scope: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """从数据库精确汇总结构化事实快照 JSON（禁止让 LLM 直接对原始明细算数）。"""
    sc = dict(scope or {})
    ex_id = int(sc.get("exchange_id") or 0)
    acc_id = int(sc.get("account_id") or 0)
    snapshot: dict[str, Any] = {
        "template_type": template_type,
        "generated_at_ms": utc_now_ms(),
        "scope": {"exchange_id": ex_id, "account_id": acc_id},
    }
    signal_repo = getattr(runtime, "signal_repository", None)
    if signal_repo is not None:
        with contextlib.suppress(Exception):
            snapshot["signals_performance_4h"] = await signal_repo.summarize_performance(
                horizon="4h"
            )
        with contextlib.suppress(Exception):
            snapshot["signals_performance_24h"] = await signal_repo.summarize_performance(
                horizon="24h"
            )
        with contextlib.suppress(Exception):
            recent = await signal_repo.list_signals(limit=100)
            reject_counts: dict[str, int] = {}
            for sig in recent:
                code = str(sig.get("reject_code") or "").strip()
                if code:
                    reject_counts[code] = reject_counts.get(code, 0) + 1
            snapshot["recent_signals_count"] = len(recent)
            snapshot["gate_reject_funnel"] = reject_counts
        with contextlib.suppress(Exception):
            session_factory = getattr(signal_repo, "_session_factory", None)
            if session_factory is not None:
                gate_repo = GateRepository(session_factory)
                snapshot["gate_configs"] = await gate_repo.list_for_account(
                    exchange_id=ex_id, account_id=acc_id
                )
        if hasattr(signal_repo, "list_factor_reports"):
            with contextlib.suppress(Exception):
                snapshot["factor_reports"] = await signal_repo.list_factor_reports(limit=100)
    # 补充成交明细聚合指标（净盈亏、手续费占比、胜率、分币种归因），由代码精确计算。
    trading_provider = getattr(runtime, "trading_service_for", None) or getattr(
        runtime, "_trading_service_provider", None
    )
    trading_svc = trading_provider(acc_id) if callable(trading_provider) else trading_provider
    if trading_svc is not None:
        if hasattr(trading_svc, "get_pnl_analysis"):
            with contextlib.suppress(Exception):
                snapshot["pnl_summary"] = await trading_svc.get_pnl_analysis()
        if hasattr(trading_svc, "get_fills"):
            with contextlib.suppress(Exception):
                fills = await trading_svc.get_fills(limit=200)
                if isinstance(fills, list):
                    total_fee = 0.0
                    total_pnl = 0.0
                    by_symbol: dict[str, dict[str, float]] = {}
                    for f in fills:
                        if not isinstance(f, Mapping):
                            continue
                        sym = str(f.get("symbol") or "UNKNOWN")
                        fee = float(f.get("fee") or 0.0)
                        rpnl = float(f.get("realized_pnl") or 0.0)
                        total_fee += abs(fee)
                        total_pnl += rpnl
                        bucket = by_symbol.setdefault(sym, {"fills": 0.0, "fee": 0.0, "pnl": 0.0})
                        bucket["fills"] += 1.0
                        bucket["fee"] += abs(fee)
                        bucket["pnl"] += rpnl
                    snapshot["trade_stats"] = {
                        "fill_count": len(fills),
                        "total_fee": round(total_fee, 6),
                        "total_realized_pnl": round(total_pnl, 6),
                        "fee_to_abs_pnl_ratio": (
                            round(total_fee / abs(total_pnl), 4) if abs(total_pnl) > 1e-9 else None
                        ),
                        "by_symbol": by_symbol,
                    }
    return snapshot


def _extract_proposals_from_markdown(content: str) -> list[dict[str, Any]]:
    """从 LLM 报告正文中安全提取 ``json`` 代码块里的结构化提案（统一置为 ``pending``）。"""
    import re

    pattern = re.compile(r"```json\s*(\{.*?\}|\[.*?\])\s*```", re.DOTALL | re.IGNORECASE)
    extracted: list[dict[str, Any]] = []
    for match in pattern.finditer(content):
        try:
            raw = json.loads(match.group(1))
        except ValueError:
            continue
        items: list[Any] = []
        if isinstance(raw, list):
            items = raw
        elif isinstance(raw, Mapping):
            if isinstance(raw.get("proposals"), list):
                items = list(raw["proposals"])
            elif "target" in raw and "diff" in raw:
                items = [raw]
        for idx, item in enumerate(items):
            if not isinstance(item, Mapping):
                continue
            target = str(item.get("target") or "").strip()
            diff = item.get("diff")
            if not target or not isinstance(diff, list) or not diff:
                continue
            extracted.append(
                {
                    "proposal_id": str(
                        item.get("proposal_id") or f"prop_{len(extracted) + 1:02d}_{idx}"
                    ),
                    "target": target,
                    "gate_code": item.get("gate_code"),
                    "scope": dict(item.get("scope") or {})
                    if isinstance(item.get("scope"), Mapping)
                    else {},
                    "diff": list(diff),
                    "reason": str(item.get("reason") or ""),
                    "evidence": dict(item.get("evidence") or {})
                    if isinstance(item.get("evidence"), Mapping)
                    else {},
                    "status": "pending",
                    "change_log_id": None,
                }
            )
    return extracted


def _render_fallback_markdown(
    template_type: str,
    snapshot: Mapping[str, Any],
    *,
    reason: str = "",
) -> str:
    """无可用 LLM 或离线测试时生成结构化事实 Markdown 摘要（零幻觉）。"""
    lines = [
        f"## 报告摘要（模板：`{template_type}`）",
        "",
        f"- 生成时间（UTC ms）：`{snapshot.get('generated_at_ms')}`",
        f"- 近期信号样本数：`{snapshot.get('recent_signals_count', 0)}`",
    ]
    funnel = snapshot.get("gate_reject_funnel")
    if isinstance(funnel, Mapping) and funnel:
        lines.append("- 闸门拦截分布：" + "，".join(f"`{k}`: {v}" for k, v in funnel.items()))
    perf = snapshot.get("signals_performance_24h")
    if isinstance(perf, Mapping) and perf:
        lines.append(f"- 24h 绩效快照：`{perf}`")
    lines.append("")
    if reason:
        lines.append(f"> 注：LLM 解读回退为事实快照汇总（原因：{reason}）。")
    else:
        lines.append("> 注：当前未注入 LLM 解释器，以上内容为确定性事实快照汇总。")
    return "\n".join(lines)


def _format_snapshot_time(ts_ms: Any, timezone: str = "Asia/Shanghai") -> str:
    """将 UTC 毫秒时间戳按任务时区格式化为可读字符串。"""
    tz: tzinfo
    try:
        tz = ZoneInfo(str(timezone or "Asia/Shanghai").strip())
    except Exception:
        tz = UTC
    try:
        ms = int(ts_ms)
    except (TypeError, ValueError):
        return "暂无数据"
    return datetime.fromtimestamp(ms / 1000.0, tz=tz).strftime("%Y-%m-%d %H:%M:%S %Z")


def _format_placeholder_value(key: str, snapshot: Mapping[str, Any], timezone: str) -> str:
    """将单个占位符渲染为可嵌入提示词的文本值。"""
    if key == "fact_snapshot":
        return json.dumps(dict(snapshot), ensure_ascii=False, indent=2, default=str)
    if key == "generated_at":
        return _format_snapshot_time(snapshot.get("generated_at_ms"), timezone)
    if key not in snapshot or snapshot[key] is None:
        return "暂无数据"
    val = snapshot[key]
    if isinstance(val, (Mapping, list)):
        return json.dumps(val, ensure_ascii=False, indent=2, default=str)
    return str(val)


def _resolve_report_prompt(
    template_type: str,
    snapshot: Mapping[str, Any],
    prompt_override: str,
    *,
    timezone: str = "Asia/Shanghai",
) -> str:
    """渲染报告提示词；精确替换已选占位符，仅在未包含任何已知占位符时追加整包快照。"""
    body = str(prompt_override or "").strip()
    if not body:
        try:
            section = PromptRegistry().get(f"report.{template_type}")
            body = section.template
        except Exception:
            body = (
                "你是 AstraTrade 量化分析助手。请仅依据下方事实快照输出简洁专业的中文 "
                "Markdown 报告，严禁编造未出现的数值。\n\n事实快照：\n${fact_snapshot}"
            )
    replaced_any = False
    rendered = body
    for spec in REPORT_PLACEHOLDER_SPECS:
        token = spec["placeholder"]
        if token in rendered:
            val_text = _format_placeholder_value(spec["key"], snapshot, timezone)
            rendered = rendered.replace(token, val_text)
            replaced_any = True
    if replaced_any:
        return rendered
    snap_json = json.dumps(dict(snapshot), ensure_ascii=False, indent=2, default=str)
    return f"{rendered}\n\n事实快照（JSON，严禁编造数字）：\n{snap_json}"


def build_default_llm_summarizer(
    runtime: Any,
) -> Callable[..., Awaitable[tuple[str, list[dict[str, Any]], str, int]]] | None:
    """基于运行时配置的默认模型构造报告解读器；无可用模型或异常时安全回退事实摘要。"""
    if runtime is None:
        return None
    prov_repo = getattr(runtime, "provider_repository", None)
    model_repo = getattr(runtime, "model_repository", None)
    if prov_repo is None or model_repo is None:
        return None

    async def _summarize(
        template_type: str,
        snapshot: Mapping[str, Any],
        prompt_override: str,
        timezone: str = "Asia/Shanghai",
        model_id: str = "",
    ) -> tuple[str, list[dict[str, Any]], str, int]:
        rendered_prompt = _resolve_report_prompt(
            template_type, snapshot, prompt_override, timezone=timezone
        )
        try:
            from astra_trade.backend.modules.llm.adapters import create_llm_client

            providers = await prov_repo.list(include_secret=True)
            models = await model_repo.list()
            prov_map = {p.provider_id: p for p in providers if p.enabled}
            usable = [m for m in models if m.enabled and m.provider_id in prov_map]
            if not usable:
                return (
                    _render_fallback_markdown(
                        template_type, snapshot, reason="无已启用供应商及模型"
                    ),
                    [],
                    "fact_snapshot",
                    0,
                )
            wanted_id = str(model_id or "").strip()
            if wanted_id:
                chosen = next((m for m in usable if m.model_id == wanted_id), None)
                if chosen is None:
                    return (
                        _render_fallback_markdown(
                            template_type,
                            snapshot,
                            reason=f"指定模型不可用或所属供应商未启用: {wanted_id}",
                        ),
                        [],
                        "fact_snapshot",
                        0,
                    )
                selected_model = chosen
            else:
                selected_model = next((m for m in usable if m.is_default), usable[0])
            raw_provider = prov_map[selected_model.provider_id]
            report_timeout = max(
                120.0, float(getattr(raw_provider, "timeout_seconds", 30.0) or 30.0)
            )
            provider_for_report: Any = (
                dataclasses.replace(raw_provider, timeout_seconds=report_timeout)
                if dataclasses.is_dataclass(raw_provider) and not isinstance(raw_provider, type)
                else raw_provider
            )
            client = create_llm_client(provider_for_report, selected_model)
            messages = [
                {
                    "role": "system",
                    "content": (
                        "你是 AstraTrade 量化分析与报告助手（仅只读解读与建议，严禁声称已修改"
                        "线上配置或执行下单；严禁编造事实快照中不存在的数字）。"
                    ),
                },
                {"role": "user", "content": rendered_prompt},
            ]
            max_tok = min(8192, int(getattr(selected_model, "max_tokens", 4096) or 4096))
            resp = await client.complete(
                messages,
                temperature=0.2,
                max_tokens=max_tok,
                response_format=False,
            )
            tokens = int(getattr(resp, "prompt_tokens", 0) or 0) + int(
                getattr(resp, "completion_tokens", 0) or 0
            )
            content = str(getattr(resp, "content", "") or "").strip()
            if not content:
                return (
                    _render_fallback_markdown(template_type, snapshot, reason="模型返回空正文"),
                    [],
                    "fact_snapshot",
                    0,
                )
            model_name = str(getattr(resp, "model", "") or selected_model.model_name)
            parsed_proposals = _extract_proposals_from_markdown(content)
            return content, parsed_proposals, model_name, tokens
        except Exception as exc:
            logger.warning("report.llm_summarize_fallback", template=template_type, error=str(exc))
            return (
                _render_fallback_markdown(template_type, snapshot, reason=str(exc)),
                [],
                "fact_snapshot",
                0,
            )

    return _summarize


class ReportService:
    """管理 ``report_task`` 与 ``report_run`` 的业务服务。"""

    def __init__(
        self,
        repository: ReportRepository,
        *,
        runtime: Any = None,
        llm_summarizer: Callable[..., Awaitable[tuple[str, list[dict[str, Any]], str, int]]]
        | None = None,
        webhook_notifier: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        """绑定报告仓储、运行时、可选 LLM 解读器与可选通知回调。"""
        self._repo = repository
        self._runtime = runtime
        self._uses_default_summarizer = llm_summarizer is None
        self._llm_summarizer = (
            llm_summarizer if llm_summarizer is not None else build_default_llm_summarizer(runtime)
        )
        self._webhook_notifier = webhook_notifier

    async def list_tasks(self) -> list[dict[str, Any]]:
        """列出全部报告任务。"""
        return await self._repo.list_tasks()

    async def _validate_model_id(self, model_id: str) -> str:
        """校验任务指定的模型是否存在且所属供应商已启用；空串表示跟随默认模型。"""
        mid = str(model_id or "").strip()
        if not mid or self._runtime is None:
            return mid
        prov_repo = getattr(self._runtime, "provider_repository", None)
        model_repo = getattr(self._runtime, "model_repository", None)
        if prov_repo is None or model_repo is None:
            return mid
        providers = await prov_repo.list(include_secret=False)
        enabled_prov_ids = {p.provider_id for p in providers if p.enabled}
        models = await model_repo.list()
        target = next((m for m in models if m.model_id == mid), None)
        if target is None:
            raise ReportValidationError(f"指定模型不存在: {mid}")
        if not target.enabled:
            raise ReportValidationError(f"指定模型已停用，不能绑定定时任务: {target.model_name}")
        if target.provider_id not in enabled_prov_ids:
            raise ReportValidationError(
                f"指定模型所属供应商未启用，不能绑定定时任务: {target.model_name}"
            )
        return mid

    async def create_task(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """创建报告任务并计算首次 ``next_run_at_ms``。"""
        tpl = str(payload.get("template_type") or "daily_review").strip()
        if tpl not in VALID_TEMPLATE_TYPES:
            raise ReportValidationError(f"不支持的报告模板: {tpl}")
        model_id = await self._validate_model_id(str(payload.get("model_id") or ""))
        cron_expr = str(payload.get("cron_expr") or "0 9 * * *").strip()
        tz = str(payload.get("timezone") or "Asia/Shanghai").strip()
        enabled = bool(payload.get("enabled", True))
        next_ms = compute_next_run_ms(cron_expr, tz) if enabled else None
        task_id = f"rpt_{uuid.uuid4().hex[:12]}"
        return await self._repo.upsert_task(
            {
                **payload,
                "task_id": task_id,
                "template_type": tpl,
                "model_id": model_id,
                "cron_expr": cron_expr,
                "timezone": tz,
                "enabled": enabled,
                "next_run_at_ms": next_ms,
            }
        )

    async def update_task(self, task_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """更新报告任务并在 Cron / 时区 / 启停变化时重算 ``next_run_at_ms``。"""
        existing = await self._repo.get_task(task_id)
        if existing is None:
            raise ReportNotFoundError(f"报告任务不存在: {task_id}")
        merged = {**existing, **{k: v for k, v in payload.items() if v is not None}}
        tpl = str(merged.get("template_type") or "daily_review")
        if tpl not in VALID_TEMPLATE_TYPES:
            raise ReportValidationError(f"不支持的报告模板: {tpl}")
        if "model_id" in payload and payload["model_id"] is not None:
            merged["model_id"] = await self._validate_model_id(str(payload["model_id"]))
        next_ms = (
            compute_next_run_ms(str(merged["cron_expr"]), str(merged["timezone"]))
            if bool(merged.get("enabled", True))
            else None
        )
        return await self._repo.upsert_task(
            {**merged, "task_id": task_id, "next_run_at_ms": next_ms}
        )

    async def delete_task(self, task_id: str) -> bool:
        """删除报告任务。"""
        return await self._repo.delete_task(task_id)

    async def list_runs(
        self, *, task_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """列出报告执行历史。"""
        return await self._repo.list_runs(task_id=task_id, limit=limit)

    async def get_run(self, run_id: str) -> dict[str, Any]:
        """读取单条报告执行记录。"""
        run = await self._repo.get_run(run_id)
        if run is None:
            raise ReportNotFoundError(f"报告执行记录不存在: {run_id}")
        return run

    async def execute_task(
        self,
        task_id: str,
        *,
        trigger_source: str = "manual",
    ) -> dict[str, Any]:
        """执行一次报告任务（L0/L1 只读，绝不自动写入任何交易/风控配置）。"""
        task = await self._repo.get_task(task_id)
        if task is None:
            raise ReportNotFoundError(f"报告任务不存在: {task_id}")
        started_ms = utc_now_ms()
        run_id = f"run_{uuid.uuid4().hex[:12]}"
        await self._repo.create_run(
            {
                "run_id": run_id,
                "task_id": task_id,
                "trigger_source": trigger_source,
                "status": "running",
                "created_at_ms": started_ms,
            }
        )
        try:
            snapshot = await build_fact_snapshot(
                self._runtime,
                template_type=str(task["template_type"]),
                scope=task.get("scope") if isinstance(task.get("scope"), Mapping) else {},
            )
            proposals: list[dict[str, Any]] = []
            model_name = ""
            tokens_used = 0
            if self._llm_summarizer is not None:
                if self._uses_default_summarizer:
                    summary_md, proposals, model_name, tokens_used = await self._llm_summarizer(
                        str(task["template_type"]),
                        snapshot,
                        str(task.get("prompt_override") or ""),
                        str(task.get("timezone") or "Asia/Shanghai"),
                        str(task.get("model_id") or ""),
                    )
                else:
                    summary_md, proposals, model_name, tokens_used = await self._llm_summarizer(
                        str(task["template_type"]),
                        snapshot,
                        str(task.get("prompt_override") or ""),
                    )
            else:
                summary_md = _render_fallback_markdown(str(task["template_type"]), snapshot)

            finished_ms = utc_now_ms()
            run = await self._repo.update_run(
                run_id,
                {
                    "status": "succeeded",
                    "fact_snapshot": snapshot,
                    "summary_md": summary_md,
                    "proposals": proposals,
                    "proposal_status": _derive_summary_status(proposals),
                    "model": model_name,
                    "tokens_used": tokens_used,
                    "latency_ms": max(0, finished_ms - started_ms),
                    "finished_at_ms": finished_ms,
                },
            )
            next_ms = (
                compute_next_run_ms(
                    str(task["cron_expr"]), str(task["timezone"]), base_ms=finished_ms
                )
                if bool(task.get("enabled", True))
                else None
            )
            await self._repo.upsert_task(
                {**task, "last_run_at_ms": finished_ms, "next_run_at_ms": next_ms}
            )
            if self._webhook_notifier is not None and run is not None:
                with contextlib.suppress(Exception):
                    await self._webhook_notifier(
                        {
                            "type": "chat_report_ready",
                            "task_id": task_id,
                            "run_id": run_id,
                            "name": task["name"],
                            "channels": task.get("channels") or ["web"],
                            "summary_md": str(run.get("summary_md") or ""),
                        }
                    )
            return run or {}
        except Exception as exc:
            finished_ms = utc_now_ms()
            await self._repo.update_run(
                run_id,
                {
                    "status": "failed",
                    "error": str(exc),
                    "latency_ms": max(0, finished_ms - started_ms),
                    "finished_at_ms": finished_ms,
                },
            )
            raise

    async def run_due_tasks(self, *, now_ms: int | None = None) -> list[dict[str, Any]]:
        """执行所有到达 Cron 时刻的启用报告任务。"""
        ts = now_ms if now_ms is not None else utc_now_ms()
        due = await self._repo.list_due_tasks(now_ms=ts)
        results: list[dict[str, Any]] = []
        for task in due:
            with contextlib.suppress(Exception):
                results.append(await self.execute_task(str(task["task_id"]), trigger_source="cron"))
        return results


def build_report_repository(agent_runtime: Any) -> ReportRepository | None:
    """从 ``agent_runtime`` 的信号仓储会话工厂构造 ``ReportRepository``。"""
    sig_repo = getattr(agent_runtime, "signal_repository", None) if agent_runtime else None
    sf = getattr(sig_repo, "_session_factory", None) if sig_repo is not None else None
    if sf is None:
        return None
    return ReportRepository(sf)


__all__ = [
    "REPORT_PLACEHOLDER_SPECS",
    "VALID_TEMPLATE_TYPES",
    "ReportNotFoundError",
    "ReportService",
    "ReportValidationError",
    "build_fact_snapshot",
    "build_report_repository",
    "compute_next_run_ms",
]
