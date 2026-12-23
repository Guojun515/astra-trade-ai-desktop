"""Agent 对话子域仓储：管理会话、消息、附件（含 FTS5 分块）、数据集与导出记录。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.modules.agent.models.dto import (
    ChatAttachmentRecord,
    ChatChunkHit,
    ChatDatasetRecord,
    ChatExportRecord,
    ChatMessageRecord,
    ChatSessionRecord,
)
from astra_trade.backend.modules.agent.models.entity import (
    ChatAttachment,
    ChatDataset,
    ChatExport,
    ChatMessage,
    ChatSession,
)
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.time import utc_now_ms


def _loads_list(raw: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    return [dict(item) for item in data if isinstance(item, dict)]


def _loads_str_tuple(raw: str) -> tuple[str, ...]:
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return ()
    if not isinstance(data, list):
        return ()
    return tuple(str(item) for item in data)


def _fts_query(query: str) -> str:
    """将用户输入安全转为 FTS5 匹配表达式，避免语法错误。"""
    tokens = [tok.strip().replace('"', "") for tok in query.replace("-", " ").split()]
    tokens = [tok for tok in tokens if tok]
    if not tokens:
        return ""
    return " OR ".join(f'"{tok}"' for tok in tokens[:16])


class ChatRepository(BaseRepository[ChatSession]):
    """对话模式主仓储（继承 ``BaseRepository`` 以对齐全仓规范）。"""

    model = ChatSession

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """绑定会话工厂。"""
        super().__init__(session_factory)
        self._session_factory = session_factory

    @staticmethod
    def _to_session(row: ChatSession) -> ChatSessionRecord:
        return ChatSessionRecord(
            session_id=row.session_id,
            title=row.title,
            pinned=bool(row.pinned),
            archived=bool(row.archived),
            exchange_id=int(row.exchange_id or 0),
            account_id=int(row.account_id or 0),
            account_label=row.account_label or "",
            trade_env=row.trade_env or "demo",
            model_id=row.model_id or "",
            permission_mode=row.permission_mode or "read_only",
            active_skills=_loads_str_tuple(row.active_skills_json),
            summary=row.summary or "",
            token_used=int(row.token_used or 0),
            created_at_ms=int(row.created_at_ms or 0),
            updated_at_ms=int(row.updated_at_ms or 0),
        )

    @staticmethod
    def _to_message(row: ChatMessage) -> ChatMessageRecord:
        return ChatMessageRecord(
            message_id=row.message_id,
            session_id=row.session_id,
            role=row.role,
            content=row.content or "",
            reasoning=row.reasoning or "",
            tool_calls=_loads_list(row.tool_calls_json),
            tool_call_id=row.tool_call_id or "",
            attachments=_loads_list(row.attachments_json),
            cards=_loads_list(row.cards_json),
            model_id=row.model_id or "",
            model=row.model or "",
            prompt_tokens=int(row.prompt_tokens or 0),
            completion_tokens=int(row.completion_tokens or 0),
            latency_ms=int(row.latency_ms or 0),
            status=row.status or "done",
            error=row.error or "",
            created_at_ms=int(row.created_at_ms or 0),
        )

    @staticmethod
    def _to_attachment(row: ChatAttachment) -> ChatAttachmentRecord:
        return ChatAttachmentRecord(
            attachment_id=row.attachment_id,
            session_id=row.session_id,
            filename=row.filename,
            mime_type=row.mime_type or "",
            file_ext=row.file_ext or "",
            size_bytes=int(row.size_bytes or 0),
            sha256=row.sha256 or "",
            storage_path=row.storage_path,
            parse_status=row.parse_status or "pending",
            parse_error=row.parse_error or "",
            chunk_count=int(row.chunk_count or 0),
            char_count=int(row.char_count or 0),
            expires_at_ms=row.expires_at_ms,
            created_at_ms=int(row.created_at_ms or 0),
        )

    @staticmethod
    def _to_dataset(row: ChatDataset) -> ChatDatasetRecord:
        return ChatDatasetRecord(
            dataset_id=row.dataset_id,
            session_id=row.session_id,
            name=row.name or "",
            source_tool=row.source_tool or "",
            file_path=row.file_path,
            schema=_loads_list(row.schema_json),
            row_count=int(row.row_count or 0),
            expires_at_ms=row.expires_at_ms,
            created_at_ms=int(row.created_at_ms or 0),
        )

    @staticmethod
    def _to_export(row: ChatExport) -> ChatExportRecord:
        return ChatExportRecord(
            export_id=row.export_id,
            session_id=row.session_id,
            format=row.format,
            title=row.title or "",
            file_path=row.file_path,
            size_bytes=int(row.size_bytes or 0),
            row_count=int(row.row_count or 0),
            redacted=bool(row.redacted),
            expires_at_ms=row.expires_at_ms,
            created_at_ms=int(row.created_at_ms or 0),
        )

    # ---------- 会话 ----------

    async def create_session(
        self,
        *,
        session_id: str | None = None,
        title: str = "新对话",
        exchange_id: int = 0,
        account_id: int = 0,
        account_label: str = "",
        trade_env: str = "demo",
        model_id: str = "",
        permission_mode: str = "read_only",
    ) -> ChatSessionRecord:
        """创建新会话。"""
        now_ms = utc_now_ms()
        row = ChatSession(
            session_id=session_id or new_id("cs"),
            title=title.strip() or "新对话",
            exchange_id=exchange_id,
            account_id=account_id,
            account_label=account_label,
            trade_env=trade_env,
            model_id=model_id,
            permission_mode=permission_mode,
            created_at_ms=now_ms,
            updated_at_ms=now_ms,
        )
        async with self._session_factory() as session:
            session.add(row)
            await session.commit()
            return self._to_session(row)

    async def get_session(self, session_id: str) -> ChatSessionRecord | None:
        """按 ``session_id`` 获取会话。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(ChatSession).where(ChatSession.session_id == session_id)
            )
            return self._to_session(row) if row is not None else None

    async def list_sessions(
        self,
        *,
        include_archived: bool = False,
        search: str = "",
        limit: int = 100,
    ) -> list[ChatSessionRecord]:
        """按置顶优先、更新时间倒序列出会话。"""
        stmt = select(ChatSession)
        if not include_archived:
            stmt = stmt.where(ChatSession.archived.is_(False))
        if search.strip():
            pattern = f"%{search.strip()}%"
            stmt = stmt.where(ChatSession.title.ilike(pattern))
        stmt = stmt.order_by(ChatSession.pinned.desc(), ChatSession.updated_at_ms.desc()).limit(
            max(1, min(limit, 500))
        )
        async with self._session_factory() as session:
            rows = await session.scalars(stmt)
            return [self._to_session(row) for row in rows]

    async def update_session(
        self,
        session_id: str,
        *,
        title: str | None = None,
        pinned: bool | None = None,
        archived: bool | None = None,
        model_id: str | None = None,
        permission_mode: str | None = None,
        active_skills: Sequence[str] | None = None,
        summary: str | None = None,
        add_tokens: int = 0,
    ) -> ChatSessionRecord | None:
        """局部更新会话元数据。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(ChatSession).where(ChatSession.session_id == session_id)
            )
            if row is None:
                return None
            if title is not None:
                row.title = title.strip() or row.title
            if pinned is not None:
                row.pinned = bool(pinned)
            if archived is not None:
                row.archived = bool(archived)
            if model_id is not None:
                row.model_id = model_id
            if permission_mode is not None:
                row.permission_mode = permission_mode
            if active_skills is not None:
                deduped = list(
                    dict.fromkeys(str(s).strip() for s in active_skills if str(s).strip())
                )
                row.active_skills_json = json.dumps(deduped, ensure_ascii=False)
            if summary is not None:
                row.summary = summary
            if add_tokens:
                row.token_used = int(row.token_used or 0) + int(add_tokens)
            row.updated_at_ms = utc_now_ms()
            await session.commit()
            return self._to_session(row)

    async def delete_session(self, session_id: str) -> bool:
        """删除会话及其消息、附件分块、数据集、导出记录。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(ChatSession).where(ChatSession.session_id == session_id)
            )
            if row is None:
                return False
            await session.execute(
                text("DELETE FROM chat_attachment_chunk WHERE session_id = :sid"),
                {"sid": session_id},
            )
            await session.execute(
                delete(ChatAttachment).where(ChatAttachment.session_id == session_id)
            )
            await session.execute(delete(ChatDataset).where(ChatDataset.session_id == session_id))
            await session.execute(delete(ChatExport).where(ChatExport.session_id == session_id))
            await session.execute(delete(ChatMessage).where(ChatMessage.session_id == session_id))
            await session.delete(row)
            await session.commit()
            return True

    # ---------- 消息 ----------

    async def append_message(
        self,
        *,
        session_id: str,
        role: str,
        content: str = "",
        reasoning: str = "",
        tool_calls: Sequence[dict[str, Any]] = (),
        tool_call_id: str = "",
        attachments: Sequence[dict[str, Any]] = (),
        cards: Sequence[dict[str, Any]] = (),
        model_id: str = "",
        model: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: int = 0,
        status: str = "done",
        error: str = "",
        message_id: str | None = None,
    ) -> ChatMessageRecord:
        """追加消息并刷新会话更新时间与 Token 累计。"""
        now_ms = utc_now_ms()
        row = ChatMessage(
            message_id=message_id or new_id("cm"),
            session_id=session_id,
            role=role,
            content=content,
            reasoning=reasoning,
            tool_calls_json=json.dumps(list(tool_calls), ensure_ascii=False, default=str),
            tool_call_id=tool_call_id,
            attachments_json=json.dumps(list(attachments), ensure_ascii=False, default=str),
            cards_json=json.dumps(list(cards), ensure_ascii=False, default=str),
            model_id=model_id,
            model=model,
            prompt_tokens=int(prompt_tokens or 0),
            completion_tokens=int(completion_tokens or 0),
            latency_ms=int(latency_ms or 0),
            status=status,
            error=error,
            created_at_ms=now_ms,
        )
        async with self._session_factory() as session:
            session.add(row)
            sess_row = await session.scalar(
                select(ChatSession).where(ChatSession.session_id == session_id)
            )
            if sess_row is not None:
                sess_row.updated_at_ms = now_ms
                total = int(prompt_tokens or 0) + int(completion_tokens or 0)
                if total:
                    sess_row.token_used = int(sess_row.token_used or 0) + total
            await session.commit()
            return self._to_message(row)

    async def list_messages(
        self,
        session_id: str,
        *,
        limit: int = 200,
    ) -> list[ChatMessageRecord]:
        """按时间正序返回会话消息。"""
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id)
                .order_by(ChatMessage.created_at_ms.asc(), ChatMessage.id.asc())
                .limit(max(1, min(limit, 1000)))
            )
            return [self._to_message(row) for row in rows]

    # ---------- 附件与 FTS5 ----------

    async def save_attachment(
        self,
        *,
        attachment_id: str | None = None,
        session_id: str,
        filename: str,
        mime_type: str = "",
        file_ext: str = "",
        size_bytes: int = 0,
        sha256: str = "",
        storage_path: str,
        parse_status: str = "pending",
        parse_error: str = "",
        chunk_count: int = 0,
        char_count: int = 0,
        expires_at_ms: int | None = None,
    ) -> ChatAttachmentRecord:
        """创建或更新附件元数据。"""
        now_ms = utc_now_ms()
        async with self._session_factory() as session:
            row = None
            if attachment_id:
                row = await session.scalar(
                    select(ChatAttachment).where(ChatAttachment.attachment_id == attachment_id)
                )
            if row is None:
                row = ChatAttachment(
                    attachment_id=attachment_id or new_id("ca"),
                    session_id=session_id,
                    filename=filename,
                    storage_path=storage_path,
                    created_at_ms=now_ms,
                )
                session.add(row)
            row.filename = filename
            row.mime_type = mime_type
            row.file_ext = file_ext
            row.size_bytes = int(size_bytes)
            row.sha256 = sha256
            row.storage_path = storage_path
            row.parse_status = parse_status
            row.parse_error = parse_error
            row.chunk_count = int(chunk_count)
            row.char_count = int(char_count)
            row.expires_at_ms = expires_at_ms
            await session.commit()
            return self._to_attachment(row)

    async def get_attachment(self, attachment_id: str) -> ChatAttachmentRecord | None:
        """按 ``attachment_id`` 获取附件。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(ChatAttachment).where(ChatAttachment.attachment_id == attachment_id)
            )
            return self._to_attachment(row) if row is not None else None

    async def list_attachments(self, session_id: str) -> list[ChatAttachmentRecord]:
        """列出会话下全部附件。"""
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(ChatAttachment)
                .where(ChatAttachment.session_id == session_id)
                .order_by(ChatAttachment.created_at_ms.desc())
            )
            return [self._to_attachment(row) for row in rows]

    async def replace_attachment_chunks(
        self,
        *,
        attachment_id: str,
        session_id: str,
        chunks: Sequence[tuple[str, str]],
    ) -> int:
        """重建某附件在 ``chat_attachment_chunk`` FTS5 中的分块索引。"""
        async with self._session_factory() as session:
            await session.execute(
                text("DELETE FROM chat_attachment_chunk WHERE attachment_id = :aid"),
                {"aid": attachment_id},
            )
            for idx, (title, content) in enumerate(chunks):
                await session.execute(
                    text(
                        "INSERT INTO chat_attachment_chunk "
                        "(attachment_id, session_id, chunk_index, title, content) "
                        "VALUES (:aid, :sid, :idx, :title, :content)"
                    ),
                    {
                        "aid": attachment_id,
                        "sid": session_id,
                        "idx": idx,
                        "title": title,
                        "content": content,
                    },
                )
            await session.commit()
        return len(chunks)

    async def list_attachment_chunks(
        self,
        attachment_id: str,
        *,
        offset: int = 0,
        limit: int = 10,
    ) -> list[ChatChunkHit]:
        """顺序读取附件分块。"""
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT attachment_id, session_id, chunk_index, title, content "
                        "FROM chat_attachment_chunk "
                        "WHERE attachment_id = :aid "
                        "ORDER BY CAST(chunk_index AS INTEGER) ASC "
                        "LIMIT :limit OFFSET :offset"
                    ),
                    {
                        "aid": attachment_id,
                        "limit": max(1, min(limit, 50)),
                        "offset": max(0, offset),
                    },
                )
            ).fetchall()
        return [
            ChatChunkHit(
                attachment_id=str(row[0]),
                session_id=str(row[1]),
                chunk_index=int(row[2]),
                title=str(row[3] or ""),
                content=str(row[4] or ""),
            )
            for row in rows
        ]

    async def search_attachment_chunks(
        self,
        *,
        session_id: str,
        query: str,
        attachment_id: str | None = None,
        limit: int = 8,
    ) -> list[ChatChunkHit]:
        """使用 FTS5 检索附件分块。"""
        match_expr = _fts_query(query)
        if not match_expr:
            return []
        where_extra = "AND attachment_id = :aid" if attachment_id else ""
        params: dict[str, Any] = {
            "expr": match_expr,
            "sid": session_id,
            "limit": max(1, min(limit, 30)),
        }
        if attachment_id:
            params["aid"] = attachment_id
        sql = (
            "SELECT attachment_id, session_id, chunk_index, title, content, bm25(chat_attachment_chunk) "
            "FROM chat_attachment_chunk "
            f"WHERE chat_attachment_chunk MATCH :expr AND session_id = :sid {where_extra} "
            "ORDER BY bm25(chat_attachment_chunk) ASC "
            "LIMIT :limit"
        )
        async with self._session_factory() as session:
            rows = (await session.execute(text(sql), params)).fetchall()
        return [
            ChatChunkHit(
                attachment_id=str(row[0]),
                session_id=str(row[1]),
                chunk_index=int(row[2]),
                title=str(row[3] or ""),
                content=str(row[4] or ""),
                score=float(row[5] or 0.0),
            )
            for row in rows
        ]

    # ---------- 数据集与导出 ----------

    async def save_dataset(
        self,
        *,
        dataset_id: str | None = None,
        session_id: str,
        name: str,
        source_tool: str,
        file_path: str,
        schema: Sequence[dict[str, Any]] = (),
        row_count: int = 0,
        expires_at_ms: int | None = None,
    ) -> ChatDatasetRecord:
        """保存数据集句柄记录。"""
        row = ChatDataset(
            dataset_id=dataset_id or new_id("ds"),
            session_id=session_id,
            name=name,
            source_tool=source_tool,
            file_path=file_path,
            schema_json=json.dumps(list(schema), ensure_ascii=False, default=str),
            row_count=int(row_count),
            expires_at_ms=expires_at_ms,
            created_at_ms=utc_now_ms(),
        )
        async with self._session_factory() as session:
            session.add(row)
            await session.commit()
            return self._to_dataset(row)

    async def get_dataset(self, dataset_id: str) -> ChatDatasetRecord | None:
        """按 ``dataset_id`` 查询数据集句柄。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(ChatDataset).where(ChatDataset.dataset_id == dataset_id)
            )
            return self._to_dataset(row) if row is not None else None

    async def save_export(
        self,
        *,
        export_id: str | None = None,
        session_id: str,
        fmt: str,
        title: str,
        file_path: str,
        size_bytes: int = 0,
        row_count: int = 0,
        redacted: bool = True,
        expires_at_ms: int | None = None,
    ) -> ChatExportRecord:
        """保存导出文件记录。"""
        row = ChatExport(
            export_id=export_id or new_id("exp"),
            session_id=session_id,
            format=fmt,
            title=title,
            file_path=file_path,
            size_bytes=int(size_bytes),
            row_count=int(row_count),
            redacted=bool(redacted),
            expires_at_ms=expires_at_ms,
            created_at_ms=utc_now_ms(),
        )
        async with self._session_factory() as session:
            session.add(row)
            await session.commit()
            return self._to_export(row)

    async def get_export(self, export_id: str) -> ChatExportRecord | None:
        """按 ``export_id`` 查询导出记录。"""
        async with self._session_factory() as session:
            row = await session.scalar(select(ChatExport).where(ChatExport.export_id == export_id))
            return self._to_export(row) if row is not None else None

    async def list_exports(self, session_id: str) -> list[ChatExportRecord]:
        """列出会话下导出记录。"""
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(ChatExport)
                .where(ChatExport.session_id == session_id)
                .order_by(ChatExport.created_at_ms.desc())
            )
            return [self._to_export(row) for row in rows]


__all__ = ["ChatRepository"]
