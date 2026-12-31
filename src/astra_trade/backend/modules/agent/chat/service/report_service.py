"""定时报告 Cron 计算、事实快照构建、报告生成与可选 Webhook 推送服务。

硬原则：计算归代码，解读归 LLM；定时任务硬约束 ``max_level <= L1``（只读与提案生成，
绝不自动修改线上配置或交易）。
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import structlog
from croniter import croniter

from astra_trade.backend.modules.agent.repository import GateRepository, ReportRepository
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

VALID_TEMPLATE_TYPES = frozenset(
    {"daily_review", "factor_health", "param_audit", "risk_anomaly", "custom"}
)


class ReportNotFoundError(LookupError):
    """报告任务或执行记录不存在。"""


class ReportValidationError(ValueError):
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
    return snapshot


def _render_fallback_markdown(template_type: str, snapshot: Mapping[str, Any]) -> str:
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
    lines.append("> 注：当前未注入 LLM 解释器，以上内容为确定性事实快照汇总。")
    return "\n".join(lines)


class ReportService:
    """管理 ``report_task`` 与 ``report_run`` 的业务服务。"""

    def __init__(
        self,
        repository: ReportRepository,
        *,
        runtime: Any = None,
        llm_summarizer: Callable[
            [str, Mapping[str, Any], str], Awaitable[tuple[str, list[dict[str, Any]], str, int]]
        ]
        | None = None,
        webhook_notifier: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        """绑定报告仓储、运行时、可选 LLM 解读器与可选通知回调。"""
        self._repo = repository
        self._runtime = runtime
        self._llm_summarizer = llm_summarizer
        self._webhook_notifier = webhook_notifier

    async def list_tasks(self) -> list[dict[str, Any]]:
        """列出全部报告任务。"""
        return await self._repo.list_tasks()

    async def create_task(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """创建报告任务并计算首次 ``next_run_at_ms``。"""
        tpl = str(payload.get("template_type") or "daily_review").strip()
        if tpl not in VALID_TEMPLATE_TYPES:
            raise ReportValidationError(f"不支持的报告模板: {tpl}")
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
    "VALID_TEMPLATE_TYPES",
    "ReportNotFoundError",
    "ReportService",
    "ReportValidationError",
    "build_fact_snapshot",
    "build_report_repository",
    "compute_next_run_ms",
]
