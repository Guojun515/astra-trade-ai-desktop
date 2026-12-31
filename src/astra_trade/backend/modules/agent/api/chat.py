"""Agent 对话模式、Skill 与 ``WS /ws/chat`` 标准静态路由。"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    Form,
    Query,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)

from astra_trade.backend.infra.http import (
    BadRequestError,
    NotFoundError,
    OkResponse,
    require_auth,
    verify_ws_token,
)
from astra_trade.backend.modules.agent.api.dependencies import get_chat_runtime
from astra_trade.backend.modules.agent.chat.service import (
    SkillIndexError,
    SkillManifestError,
    SkillService,
)
from astra_trade.backend.modules.agent.models.dto import (
    ChatActionDecisionRequest,
    ChatActionDTO,
    ChatAttachmentDTO,
    ChatCommandDTO,
    ChatExportDTO,
    ChatMemoryDTO,
    ChatMemoryWriteRequest,
    ChatMessageSendRequest,
    ChatMessageStartResponse,
    ChatSessionDTO,
    ChatSessionWriteRequest,
    ChatSettingsDTO,
    ChatSettingsUpdateRequest,
    MemoryDeleteResponse,
    SkillDTO,
    SkillGithubInstallRequest,
    SkillGithubItemDTO,
    SkillImportRequest,
    SkillIndexInstallRequest,
    SkillIndexItemDTO,
    SkillMarketInstallRequest,
    SkillMarketItemDTO,
    SkillUpdateRequest,
)

router = APIRouter(tags=["chat"])


@router.get(
    "/api/chat/sessions",
    response_model=list[ChatSessionDTO],
    dependencies=[Depends(require_auth)],
)
async def list_chat_sessions(
    include_archived: bool = Query(default=False),
    search: str = Query(default=""),
    limit: int = Query(default=100, ge=1, le=500),
    runtime: Any = Depends(get_chat_runtime),
) -> list[ChatSessionDTO]:
    """列出对话会话。"""
    rows = await runtime.list_sessions(
        include_archived=include_archived,
        search=search,
        limit=limit,
    )
    return [ChatSessionDTO.model_validate(row) for row in rows]


@router.post(
    "/api/chat/sessions",
    response_model=ChatSessionDTO,
    dependencies=[Depends(require_auth)],
)
async def create_chat_session(
    body: ChatSessionWriteRequest = Body(default_factory=ChatSessionWriteRequest),
    runtime: Any = Depends(get_chat_runtime),
) -> ChatSessionDTO:
    """创建新对话会话。"""
    data = await runtime.create_session(body.model_dump(exclude_unset=True))
    return ChatSessionDTO.model_validate(data)


@router.get(
    "/api/chat/sessions/{session_id}",
    response_model=ChatSessionDTO,
    dependencies=[Depends(require_auth)],
)
async def get_chat_session(
    session_id: str,
    runtime: Any = Depends(get_chat_runtime),
) -> ChatSessionDTO:
    """获取会话详情及历史消息。"""
    detail = await runtime.get_session_detail(session_id)
    if detail is None:
        raise NotFoundError(f"会话不存在: {session_id}")
    return ChatSessionDTO.model_validate(detail)


@router.put(
    "/api/chat/sessions/{session_id}",
    response_model=ChatSessionDTO,
    dependencies=[Depends(require_auth)],
)
async def update_chat_session(
    session_id: str,
    body: ChatSessionWriteRequest = Body(default_factory=ChatSessionWriteRequest),
    runtime: Any = Depends(get_chat_runtime),
) -> ChatSessionDTO:
    """更新会话标题、模型、权限或激活技能。"""
    updated = await runtime.update_session(session_id, body.model_dump(exclude_unset=True))
    if updated is None:
        raise NotFoundError(f"会话不存在: {session_id}")
    return ChatSessionDTO.model_validate(updated)


@router.delete(
    "/api/chat/sessions/{session_id}",
    response_model=OkResponse,
    dependencies=[Depends(require_auth)],
)
async def delete_chat_session(
    session_id: str,
    runtime: Any = Depends(get_chat_runtime),
) -> OkResponse:
    """删除对话会话。"""
    ok = await runtime.delete_session(session_id)
    if not ok:
        raise NotFoundError(f"会话不存在: {session_id}")
    return OkResponse(ok=True)


@router.post(
    "/api/chat/sessions/{session_id}/messages",
    response_model=ChatMessageStartResponse,
    dependencies=[Depends(require_auth)],
)
async def send_chat_message(
    session_id: str,
    body: ChatMessageSendRequest = Body(default_factory=ChatMessageSendRequest),
    runtime: Any = Depends(get_chat_runtime),
) -> ChatMessageStartResponse:
    """发送用户消息并异步启动对话轮次。"""
    effort = str(body.reasoning_effort or "").strip().lower() or None
    try:
        data = await runtime.start_message_run(
            session_id,
            body.content,
            attachment_ids=body.attachment_ids,
            model_id=body.model_id or None,
            reasoning_effort=effort,
        )
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return ChatMessageStartResponse.model_validate(data)


@router.post(
    "/api/chat/runs/{run_id}/cancel",
    response_model=OkResponse,
    dependencies=[Depends(require_auth)],
)
async def cancel_chat_run(
    run_id: str,
    runtime: Any = Depends(get_chat_runtime),
) -> OkResponse:
    """取消指定运行中的对话轮次。"""
    return OkResponse(ok=bool(runtime.cancel_run(run_id)))


@router.post(
    "/api/chat/attachments",
    response_model=ChatAttachmentDTO,
    dependencies=[Depends(require_auth)],
)
async def upload_chat_attachment(
    session_id: str = Form(...),
    file: UploadFile = File(...),
    runtime: Any = Depends(get_chat_runtime),
) -> ChatAttachmentDTO:
    """上传并解析对话附件。"""
    data = await file.read()
    try:
        saved = await runtime.save_and_parse_attachment(
            session_id=session_id,
            filename=file.filename or "upload.txt",
            content=data,
            mime_type=file.content_type or "",
        )
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return ChatAttachmentDTO.model_validate(saved)


@router.get(
    "/api/chat/exports/{export_id}",
    response_model=ChatExportDTO,
    dependencies=[Depends(require_auth)],
)
async def get_chat_export(
    export_id: str,
    runtime: Any = Depends(get_chat_runtime),
) -> ChatExportDTO:
    """获取导出记录元数据。"""
    record = await runtime.get_export(export_id)
    if record is None:
        raise NotFoundError(f"导出记录不存在: {export_id}")
    return ChatExportDTO.model_validate(record)


@router.get(
    "/api/chat/settings",
    response_model=ChatSettingsDTO,
    dependencies=[Depends(require_auth)],
)
async def get_chat_settings(runtime: Any = Depends(get_chat_runtime)) -> ChatSettingsDTO:
    """读取对话全局设置。"""
    return ChatSettingsDTO.model_validate(runtime.get_chat_settings())


@router.put(
    "/api/chat/settings",
    response_model=ChatSettingsDTO,
    dependencies=[Depends(require_auth)],
)
async def update_chat_settings(
    body: ChatSettingsUpdateRequest = Body(default_factory=ChatSettingsUpdateRequest),
    runtime: Any = Depends(get_chat_runtime),
) -> ChatSettingsDTO:
    """更新并持久化对话全局设置。"""
    data = await runtime.save_chat_settings(body.model_dump(exclude_unset=True))
    return ChatSettingsDTO.model_validate(data)


@router.get(
    "/api/chat/memories",
    response_model=list[ChatMemoryDTO],
    dependencies=[Depends(require_auth)],
)
async def list_chat_memories(
    runtime: Any = Depends(get_chat_runtime),
) -> list[ChatMemoryDTO]:
    """列出持久化对话记忆。"""
    return [ChatMemoryDTO.model_validate(row) for row in runtime.list_memories()]


@router.post(
    "/api/chat/memories",
    response_model=ChatMemoryDTO,
    dependencies=[Depends(require_auth)],
)
async def create_chat_memory(
    body: ChatMemoryWriteRequest = Body(default_factory=ChatMemoryWriteRequest),
    runtime: Any = Depends(get_chat_runtime),
) -> ChatMemoryDTO:
    """创建对话记忆。"""
    try:
        data = await runtime.create_memory(body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return ChatMemoryDTO.model_validate(data)


@router.put(
    "/api/chat/memories/{memory_id}",
    response_model=ChatMemoryDTO,
    dependencies=[Depends(require_auth)],
)
async def update_chat_memory(
    memory_id: str,
    body: ChatMemoryWriteRequest = Body(default_factory=ChatMemoryWriteRequest),
    runtime: Any = Depends(get_chat_runtime),
) -> ChatMemoryDTO:
    """更新指定对话记忆。"""
    try:
        data = await runtime.update_memory(memory_id, body.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return ChatMemoryDTO.model_validate(data)


@router.delete(
    "/api/chat/memories/{memory_id}",
    response_model=MemoryDeleteResponse,
    dependencies=[Depends(require_auth)],
)
async def delete_chat_memory(
    memory_id: str,
    runtime: Any = Depends(get_chat_runtime),
) -> MemoryDeleteResponse:
    """删除指定对话记忆。"""
    ok = await runtime.delete_memory(memory_id)
    if not ok:
        raise NotFoundError(f"记忆不存在: {memory_id}")
    return MemoryDeleteResponse(deleted=True, memory_id=memory_id)


@router.get(
    "/api/chat/commands",
    response_model=list[ChatCommandDTO],
    dependencies=[Depends(require_auth)],
)
async def list_chat_commands(
    runtime: Any = Depends(get_chat_runtime),
) -> list[ChatCommandDTO]:
    """列出斜杠命令说明。"""
    return [ChatCommandDTO.model_validate(row) for row in runtime.list_commands()]


@router.post(
    "/api/chat/actions/{action_id}/confirm",
    response_model=ChatActionDTO,
    dependencies=[Depends(require_auth)],
)
async def confirm_chat_action(
    action_id: str,
    body: ChatActionDecisionRequest = Body(default_factory=ChatActionDecisionRequest),
    runtime: Any = Depends(get_chat_runtime),
) -> ChatActionDTO:
    """人工确认并执行待审批提案卡片。"""
    try:
        data = await runtime.confirm_action(action_id, body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return ChatActionDTO.model_validate(data)


@router.post(
    "/api/chat/actions/{action_id}/reject",
    response_model=ChatActionDTO,
    dependencies=[Depends(require_auth)],
)
async def reject_chat_action(
    action_id: str,
    body: ChatActionDecisionRequest = Body(default_factory=ChatActionDecisionRequest),
    runtime: Any = Depends(get_chat_runtime),
) -> ChatActionDTO:
    """人工拒绝待审批提案卡片。"""
    try:
        data = runtime.reject_action(action_id, body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return ChatActionDTO.model_validate(data)


@router.get(
    "/api/skills",
    response_model=list[SkillDTO],
    dependencies=[Depends(require_auth)],
)
async def list_skills() -> list[SkillDTO]:
    """列出已安装 Skill。"""
    rows = await SkillService().list_skills()
    return [SkillDTO.model_validate(row) for row in rows]


@router.get(
    "/api/skills/index",
    response_model=list[SkillIndexItemDTO],
    dependencies=[Depends(require_auth)],
)
async def preview_skill_index(index_url: str = Query(default="")) -> list[SkillIndexItemDTO]:
    """预览远程 Skill 索引。"""
    if not index_url.strip():
        return []
    try:
        rows = await SkillService().preview_index(index_url)
    except SkillIndexError as exc:
        raise BadRequestError(str(exc)) from exc
    return [SkillIndexItemDTO.model_validate(row) for row in rows]


@router.post(
    "/api/skills/index/install",
    response_model=SkillDTO,
    dependencies=[Depends(require_auth)],
)
async def install_skill_from_index(
    body: SkillIndexInstallRequest = Body(default_factory=SkillIndexInstallRequest),
) -> SkillDTO:
    """从远程索引安装 Skill。"""
    download_url = body.download_url.strip()
    expected_sha256 = body.sha256.strip()
    if not download_url or not expected_sha256:
        raise BadRequestError("缺少 download_url 或 sha256 参数")
    try:
        data = await SkillService().import_from_index(download_url, expected_sha256)
    except (SkillIndexError, SkillManifestError) as exc:
        raise BadRequestError(str(exc)) from exc
    return SkillDTO.model_validate(data)


@router.get(
    "/api/skills/github",
    response_model=list[SkillGithubItemDTO],
    dependencies=[Depends(require_auth)],
)
async def browse_github_skill_repo(
    repo: str = Query(default="anthropics/skills"),
    path: str = Query(default="skills"),
) -> list[SkillGithubItemDTO]:
    """浏览 GitHub Skill 仓库目录。"""
    try:
        rows = await SkillService().browse_github(repo=repo, path=path)
    except SkillIndexError as exc:
        raise BadRequestError(str(exc)) from exc
    return [SkillGithubItemDTO.model_validate(row) for row in rows]


@router.post(
    "/api/skills/github/install",
    response_model=SkillDTO,
    dependencies=[Depends(require_auth)],
)
async def install_skill_from_github(
    body: SkillGithubInstallRequest = Body(default_factory=SkillGithubInstallRequest),
) -> SkillDTO:
    """从 GitHub 原始 SKILL.md 安装 Skill。"""
    raw_skill_md = body.raw_skill_md.strip()
    if not raw_skill_md:
        raise BadRequestError("缺少 raw_skill_md 参数")
    try:
        data = await SkillService().import_from_github(raw_skill_md)
    except (SkillIndexError, SkillManifestError) as exc:
        raise BadRequestError(str(exc)) from exc
    return SkillDTO.model_validate(data)


@router.get(
    "/api/skills/market",
    response_model=list[SkillMarketItemDTO],
    dependencies=[Depends(require_auth)],
)
async def search_skills_market(
    q: str = Query(default="trading"),
    limit: int = Query(default=30, ge=1, le=100),
) -> list[SkillMarketItemDTO]:
    """搜索远程 Skill 市场。"""
    try:
        rows = await SkillService().search_market(q, limit=limit)
    except SkillIndexError as exc:
        raise BadRequestError(str(exc)) from exc
    return [SkillMarketItemDTO.model_validate(row) for row in rows]


@router.post(
    "/api/skills/market/install",
    response_model=SkillDTO,
    dependencies=[Depends(require_auth)],
)
async def install_skill_from_market(
    body: SkillMarketInstallRequest = Body(default_factory=SkillMarketInstallRequest),
) -> SkillDTO:
    """从市场安装指定 Skill。"""
    repo = body.repo.strip()
    skill_id = body.skill_id.strip()
    if not repo or not skill_id:
        raise BadRequestError("缺少 repo 或 skill_id 参数")
    try:
        data = await SkillService().import_from_market(repo, skill_id)
    except (SkillIndexError, SkillManifestError) as exc:
        raise BadRequestError(str(exc)) from exc
    return SkillDTO.model_validate(data)


@router.post(
    "/api/skills/import",
    response_model=SkillDTO,
    dependencies=[Depends(require_auth)],
)
async def import_skill(
    body: SkillImportRequest = Body(default_factory=SkillImportRequest),
) -> SkillDTO:
    """从本地路径导入 Skill。"""
    source_path = body.source_path.strip()
    if not source_path:
        raise BadRequestError("缺少 source_path 参数")
    try:
        data = await SkillService().import_local(source_path)
    except SkillManifestError as exc:
        raise BadRequestError(str(exc)) from exc
    return SkillDTO.model_validate(data)


@router.put(
    "/api/skills/{skill_id}",
    response_model=SkillDTO,
    dependencies=[Depends(require_auth)],
)
async def update_skill(
    skill_id: str,
    body: SkillUpdateRequest = Body(default_factory=SkillUpdateRequest),
) -> SkillDTO:
    """启用或停用指定 Skill。"""
    updated = await SkillService().set_enabled(skill_id, body.enabled)
    if updated is None:
        raise NotFoundError(f"Skill 不存在: {skill_id}")
    return SkillDTO.model_validate(updated)


@router.delete(
    "/api/skills/{skill_id}",
    response_model=OkResponse,
    dependencies=[Depends(require_auth)],
)
async def delete_skill(skill_id: str) -> OkResponse:
    """删除指定 Skill。"""
    ok = await SkillService().delete_skill(skill_id)
    if not ok:
        raise NotFoundError(f"Skill 不存在: {skill_id}")
    return OkResponse(ok=True)


@router.websocket("/ws/chat")
async def ws_chat(
    websocket: WebSocket,
    session_id: str = Query(default=""),
    token: str = Query(default=""),
) -> None:
    """实时推送指定对话会话的流式事件。"""
    if not verify_ws_token(websocket.app.state, token):
        await websocket.close(code=4401)
        return
    runtime = getattr(websocket.app.state, "chat_runtime", None)
    if runtime is None:
        await websocket.close(code=1011)
        return
    if not session_id:
        await websocket.close(code=4400)
        return
    await websocket.accept()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)

    async def _on_event(payload: dict[str, Any]) -> None:
        with contextlib.suppress(asyncio.QueueFull):
            queue.put_nowait(payload)

    runtime.subscribe(session_id, _on_event)
    try:
        while True:
            sender = asyncio.create_task(queue.get())
            receiver = asyncio.create_task(websocket.receive_text())
            done, pending = await asyncio.wait(
                {sender, receiver},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            if sender in done:
                await websocket.send_json(sender.result())
            if receiver in done:
                _ = receiver.result()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        runtime.unsubscribe(session_id, _on_event)


__all__ = ["router"]
