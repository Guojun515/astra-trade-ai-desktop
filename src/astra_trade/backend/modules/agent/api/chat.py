"""Agent 对话模式 REST 与 WebSocket 流式直推路由。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

import asyncio
import contextlib
import secrets
from typing import Any

from fastapi import (
    APIRouter,
    Body,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)

from astra_trade.backend.infra.context import GatewayContext


def _require_chat_runtime(ctx: GatewayContext) -> Any:
    runtime = ctx.chat_runtime
    if runtime is None:
        raise HTTPException(status_code=503, detail="对话运行时尚未初始化")
    return runtime


def build_chat_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建对话模式 REST 与 ``WS /ws/chat`` 路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    @router.get("/api/chat/sessions", dependencies=[Depends(require_token)])
    async def list_chat_sessions(
        include_archived: bool = Query(default=False),
        search: str = Query(default=""),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        runtime = _require_chat_runtime(ctx)
        return await runtime.list_sessions(
            include_archived=include_archived,
            search=search,
            limit=limit,
        )

    @router.post("/api/chat/sessions", dependencies=[Depends(require_token)])
    async def create_chat_session(
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        return await runtime.create_session(body)

    @router.get("/api/chat/sessions/{session_id}", dependencies=[Depends(require_token)])
    async def get_chat_session(session_id: str) -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        detail = await runtime.get_session_detail(session_id)
        if detail is None:
            raise HTTPException(status_code=404, detail=f"会话不存在: {session_id}")
        return detail

    @router.put("/api/chat/sessions/{session_id}", dependencies=[Depends(require_token)])
    async def update_chat_session(
        session_id: str,
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        updated = await runtime.update_session(session_id, body)
        if updated is None:
            raise HTTPException(status_code=404, detail=f"会话不存在: {session_id}")
        return updated

    @router.delete("/api/chat/sessions/{session_id}", dependencies=[Depends(require_token)])
    async def delete_chat_session(session_id: str) -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        ok = await runtime.delete_session(session_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"会话不存在: {session_id}")
        return {"ok": True}

    @router.post(
        "/api/chat/sessions/{session_id}/messages",
        dependencies=[Depends(require_token)],
    )
    async def send_chat_message(
        session_id: str,
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        content = str(body.get("content") or "")
        raw_atts = body.get("attachment_ids")
        att_ids = [str(a) for a in raw_atts] if isinstance(raw_atts, list) else None
        model_id = str(body["model_id"]) if body.get("model_id") else None
        reasoning_effort = str(body.get("reasoning_effort") or "").strip().lower() or None
        try:
            return await runtime.start_message_run(
                session_id,
                content,
                attachment_ids=att_ids,
                model_id=model_id,
                reasoning_effort=reasoning_effort,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post(
        "/api/chat/runs/{run_id}/cancel",
        dependencies=[Depends(require_token)],
    )
    async def cancel_chat_run(run_id: str) -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        return {"ok": runtime.cancel_run(run_id)}

    @router.post("/api/chat/attachments", dependencies=[Depends(require_token)])
    async def upload_chat_attachment(
        session_id: str = Form(...),
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        data = await file.read()
        try:
            return await runtime.save_and_parse_attachment(
                session_id=session_id,
                filename=file.filename or "upload.txt",
                content=data,
                mime_type=file.content_type or "",
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/chat/exports/{export_id}", dependencies=[Depends(require_token)])
    async def get_chat_export(export_id: str) -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        record = await runtime.get_export(export_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"导出记录不存在: {export_id}")
        return record

    @router.get("/api/chat/settings", dependencies=[Depends(require_token)])
    async def get_chat_settings() -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        return runtime.get_chat_settings()

    @router.put("/api/chat/settings", dependencies=[Depends(require_token)])
    async def update_chat_settings(
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        return await runtime.save_chat_settings(body)

    @router.get("/api/chat/memories", dependencies=[Depends(require_token)])
    async def list_chat_memories() -> list[dict[str, Any]]:
        runtime = _require_chat_runtime(ctx)
        return runtime.list_memories()

    @router.post("/api/chat/memories", dependencies=[Depends(require_token)])
    async def create_chat_memory(
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        try:
            return await runtime.create_memory(body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/api/chat/memories/{memory_id}", dependencies=[Depends(require_token)])
    async def update_chat_memory(
        memory_id: str,
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        try:
            return await runtime.update_memory(memory_id, body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/api/chat/memories/{memory_id}", dependencies=[Depends(require_token)])
    async def delete_chat_memory(memory_id: str) -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        ok = await runtime.delete_memory(memory_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"记忆不存在: {memory_id}")
        return {"deleted": True, "memory_id": memory_id}

    @router.get("/api/chat/commands", dependencies=[Depends(require_token)])
    async def list_chat_commands() -> list[dict[str, str]]:
        runtime = _require_chat_runtime(ctx)
        return runtime.list_commands()

    @router.post("/api/chat/actions/{action_id}/confirm", dependencies=[Depends(require_token)])
    async def confirm_chat_action(
        action_id: str,
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        try:
            return await runtime.confirm_action(action_id, body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/chat/actions/{action_id}/reject", dependencies=[Depends(require_token)])
    async def reject_chat_action(
        action_id: str,
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        runtime = _require_chat_runtime(ctx)
        try:
            return runtime.reject_action(action_id, body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/skills", dependencies=[Depends(require_token)])
    async def list_skills() -> list[dict[str, Any]]:
        from astra_trade.backend.modules.agent.chat.service import SkillService

        return await SkillService().list_skills()

    @router.get("/api/skills/index", dependencies=[Depends(require_token)])
    async def preview_skill_index(
        index_url: str = Query(default=""),
    ) -> list[dict[str, Any]]:
        from astra_trade.backend.modules.agent.chat.service import (
            SkillIndexError,
            SkillService,
        )

        if not index_url.strip():
            return []
        try:
            return await SkillService().preview_index(index_url)
        except SkillIndexError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/skills/index/install", dependencies=[Depends(require_token)])
    async def install_skill_from_index(
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        from astra_trade.backend.modules.agent.chat.service import (
            SkillIndexError,
            SkillManifestError,
            SkillService,
        )

        download_url = str(body.get("download_url") or "").strip()
        expected_sha256 = str(body.get("sha256") or "").strip()
        if not download_url or not expected_sha256:
            raise HTTPException(status_code=400, detail="缺少 download_url 或 sha256 参数")
        try:
            return await SkillService().import_from_index(download_url, expected_sha256)
        except (SkillIndexError, SkillManifestError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/skills/github", dependencies=[Depends(require_token)])
    async def browse_github_skill_repo(
        repo: str = Query(default="anthropics/skills"),
        path: str = Query(default="skills"),
    ) -> list[dict[str, Any]]:
        from astra_trade.backend.modules.agent.chat.service import (
            SkillIndexError,
            SkillService,
        )

        try:
            return await SkillService().browse_github(repo=repo, path=path)
        except SkillIndexError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/skills/github/install", dependencies=[Depends(require_token)])
    async def install_skill_from_github(
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        from astra_trade.backend.modules.agent.chat.service import (
            SkillIndexError,
            SkillManifestError,
            SkillService,
        )

        raw_skill_md = str(body.get("raw_skill_md") or "").strip()
        if not raw_skill_md:
            raise HTTPException(status_code=400, detail="缺少 raw_skill_md 参数")
        try:
            return await SkillService().import_from_github(raw_skill_md)
        except (SkillIndexError, SkillManifestError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/skills/market", dependencies=[Depends(require_token)])
    async def search_skills_market(
        q: str = Query(default="trading"),
        limit: int = Query(default=30, ge=1, le=100),
    ) -> list[dict[str, Any]]:
        from astra_trade.backend.modules.agent.chat.service import (
            SkillIndexError,
            SkillService,
        )

        try:
            return await SkillService().search_market(q, limit=limit)
        except SkillIndexError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/skills/market/install", dependencies=[Depends(require_token)])
    async def install_skill_from_market(
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        from astra_trade.backend.modules.agent.chat.service import (
            SkillIndexError,
            SkillManifestError,
            SkillService,
        )

        repo = str(body.get("repo") or "").strip()
        skill_id = str(body.get("skill_id") or "").strip()
        if not repo or not skill_id:
            raise HTTPException(status_code=400, detail="缺少 repo 或 skill_id 参数")
        try:
            return await SkillService().import_from_market(repo, skill_id)
        except (SkillIndexError, SkillManifestError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/skills/import", dependencies=[Depends(require_token)])
    async def import_skill(
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        from astra_trade.backend.modules.agent.chat.service import (
            SkillManifestError,
            SkillService,
        )

        source_path = str(body.get("source_path") or "").strip()
        if not source_path:
            raise HTTPException(status_code=400, detail="缺少 source_path 参数")
        try:
            return await SkillService().import_local(source_path)
        except SkillManifestError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/api/skills/{skill_id}", dependencies=[Depends(require_token)])
    async def update_skill(
        skill_id: str,
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        from astra_trade.backend.modules.agent.chat.service import SkillService

        updated = await SkillService().set_enabled(skill_id, bool(body.get("enabled", False)))
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Skill 不存在: {skill_id}")
        return updated

    @router.delete("/api/skills/{skill_id}", dependencies=[Depends(require_token)])
    async def delete_skill(skill_id: str) -> dict[str, Any]:
        from astra_trade.backend.modules.agent.chat.service import SkillService

        ok = await SkillService().delete_skill(skill_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"Skill 不存在: {skill_id}")
        return {"ok": True}

    @router.websocket("/ws/chat")
    async def ws_chat(
        websocket: WebSocket,
        session_id: str = Query(default=""),
        token: str = Query(default=""),
    ) -> None:
        if not token or not secrets.compare_digest(token, ctx.expected_token):
            await websocket.close(code=4401)
            return
        runtime = ctx.chat_runtime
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
                    # 触发断开检测或心跳忽略
                    _ = receiver.result()
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            runtime.unsubscribe(session_id, _on_event)

    return router
