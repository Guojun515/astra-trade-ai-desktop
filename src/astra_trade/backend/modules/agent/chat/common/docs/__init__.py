"""对话文档解析包导出门面。"""

from __future__ import annotations

from astra_trade.backend.modules.agent.chat.common.docs.parser import (
    MAX_FILE_BYTES,
    SUPPORTED_EXTENSIONS,
    DocumentParseError,
    ParsedDocument,
    chunk_text,
    parse_document,
)

__all__ = [
    "MAX_FILE_BYTES",
    "SUPPORTED_EXTENSIONS",
    "DocumentParseError",
    "ParsedDocument",
    "chunk_text",
    "parse_document",
]
