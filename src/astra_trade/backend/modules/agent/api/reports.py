"""定时报告任务、报告历史与结构化提案审批标准 FastAPI 路由（``/api/reports``）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import PlainTextResponse

from astra_trade.backend.infra.http import (
    BadRequestError,
    NotFoundError,
    OkResponse,
    require_auth,
)
from astra_trade.backend.modules.agent.api.dependencies import (
    get_report_repo,
    get_report_service,
)
from astra_trade.backend.modules.agent.chat.service import (
    REPORT_PLACEHOLDER_SPECS,
    ProposalError,
    ReportNotFoundError,
    ReportService,
    ReportValidationError,
    decide_proposal,
    rollback_proposal,
)
from astra_trade.backend.modules.agent.models.dto import (
    ProposalDecisionRequest,
    ReportRunDTO,
    ReportTaskCreateRequest,
    ReportTaskDTO,
    ReportTaskUpdateRequest,
    ReportVariableDTO,
)

router = APIRouter(prefix="/api/reports", tags=["reports"], dependencies=[Depends(require_auth)])


@router.get("/variables", response_model=list[ReportVariableDTO])
async def list_report_variables() -> list[ReportVariableDTO]:
    """列出报告提示词支持的全部可插入参数（单一事实源）。"""
    return [ReportVariableDTO.model_validate(spec) for spec in REPORT_PLACEHOLDER_SPECS]


@router.get("/tasks", response_model=list[ReportTaskDTO])
async def list_report_tasks(
    svc: ReportService = Depends(get_report_service),
) -> list[ReportTaskDTO]:
    """列出全部定时报告任务。"""
    rows = await svc.list_tasks()
    return [ReportTaskDTO.model_validate(row) for row in rows]


@router.post("/tasks", response_model=ReportTaskDTO)
async def create_report_task(
    body: ReportTaskCreateRequest,
    svc: ReportService = Depends(get_report_service),
) -> ReportTaskDTO:
    """创建 Cron 定时报告任务。"""
    try:
        row = await svc.create_task(body.model_dump())
    except ReportValidationError as exc:
        raise BadRequestError(str(exc)) from exc
    return ReportTaskDTO.model_validate(row)


@router.put("/tasks/{task_id}", response_model=ReportTaskDTO)
async def update_report_task(
    task_id: str,
    body: ReportTaskUpdateRequest,
    svc: ReportService = Depends(get_report_service),
) -> ReportTaskDTO:
    """更新定时报告任务。"""
    try:
        row = await svc.update_task(task_id, body.model_dump(exclude_unset=True))
    except ReportNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc
    except ReportValidationError as exc:
        raise BadRequestError(str(exc)) from exc
    return ReportTaskDTO.model_validate(row)


@router.delete("/tasks/{task_id}", response_model=OkResponse)
async def delete_report_task(
    task_id: str,
    svc: ReportService = Depends(get_report_service),
) -> OkResponse:
    """删除定时报告任务。"""
    ok = await svc.delete_task(task_id)
    if not ok:
        raise NotFoundError(f"报告任务不存在: {task_id}")
    return OkResponse(ok=True, message="报告任务已删除")


@router.post("/tasks/{task_id}/run", response_model=ReportRunDTO)
async def run_report_task_now(
    task_id: str,
    svc: ReportService = Depends(get_report_service),
) -> ReportRunDTO:
    """手动立即执行一次报告任务（严格 L0/L1 只读与提案生成）。"""
    try:
        row = await svc.execute_task(task_id, trigger_source="manual")
    except ReportNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc
    return ReportRunDTO.model_validate(row)


@router.get("/runs", response_model=list[ReportRunDTO])
async def list_report_runs(
    task_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    svc: ReportService = Depends(get_report_service),
) -> list[ReportRunDTO]:
    """查询报告执行历史。"""
    rows = await svc.list_runs(task_id=task_id, limit=limit)
    return [ReportRunDTO.model_validate(row) for row in rows]


@router.get("/runs/{run_id}", response_model=ReportRunDTO)
async def get_report_run(
    run_id: str,
    svc: ReportService = Depends(get_report_service),
) -> ReportRunDTO:
    """读取单条报告执行详情。"""
    try:
        row = await svc.get_run(run_id)
    except ReportNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc
    return ReportRunDTO.model_validate(row)


@router.get("/runs/{run_id}/export", response_model=None, response_class=PlainTextResponse)
async def export_report_run(
    run_id: str,
    format: str = Query(default="md", pattern="^(md|json)$"),
    svc: ReportService = Depends(get_report_service),
) -> PlainTextResponse:
    """导出报告执行结果（Markdown 或 JSON）。"""
    import json

    try:
        row = await svc.get_run(run_id)
    except ReportNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc
    if format == "json":
        payload = json.dumps(row, ensure_ascii=False, indent=2, default=str)
        return PlainTextResponse(
            content=payload,
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{run_id}.json"'},
        )
    summary = str(row.get("summary_md") or "")
    return PlainTextResponse(
        content=summary,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{run_id}.md"'},
    )


@router.post("/runs/{run_id}/proposals/{proposal_id}/decision", response_model=ReportRunDTO)
async def decide_report_proposal(
    run_id: str,
    proposal_id: str,
    body: ProposalDecisionRequest,
    request: Request,
    repo: Any = Depends(get_report_repo),
) -> ReportRunDTO:
    """人工确认应用或拒绝单条报告提案。"""
    agent_rt = getattr(request.app.state, "agent_runtime", None)
    try:
        row = await decide_proposal(
            repo,
            agent_rt,
            run_id=run_id,
            proposal_id=proposal_id,
            action=body.action,
            target_account_id=body.target_account_id,
            exchange_id=body.exchange_id,
            reason=body.reason,
        )
    except ReportNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc
    except ProposalError as exc:
        raise BadRequestError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return ReportRunDTO.model_validate(row)


@router.post("/runs/{run_id}/proposals/{proposal_id}/rollback", response_model=ReportRunDTO)
async def rollback_report_proposal(
    run_id: str,
    proposal_id: str,
    repo: Any = Depends(get_report_repo),
) -> ReportRunDTO:
    """一键回滚已应用的报告提案。"""
    try:
        row = await rollback_proposal(repo, run_id=run_id, proposal_id=proposal_id)
    except ReportNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc
    except (ProposalError, KeyError, ValueError) as exc:
        raise BadRequestError(str(exc)) from exc
    return ReportRunDTO.model_validate(row)


__all__ = ["get_report_repo", "get_report_service", "router"]
