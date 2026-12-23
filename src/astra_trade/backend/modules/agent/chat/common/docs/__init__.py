"""对话文档解析包导出门面。"""

from __future__ import annotations

from astra_trade.backend.modules.agent.chat.common.docs.parser import (
    DOC_EXTENSIONS,
    IMAGE_EXTENSIONS,
    IMAGE_MIME_TYPES,
    MAX_FILE_BYTES,
    SUPPORTED_EXTENSIONS,
    DocumentParseError,
    ParsedDocument,
    chunk_text,
    is_image_ext,
    parse_document,
)

__all__ = [
    "DOC_EXTENSIONS",
    "IMAGE_EXTENSIONS",
    "IMAGE_MIME_TYPES",
    "MAX_FILE_BYTES",
    "SUPPORTED_EXTENSIONS",
    "DocumentParseError",
    "ParsedDocument",
    "chunk_text",
    "is_image_ext",
    "parse_document",
]
