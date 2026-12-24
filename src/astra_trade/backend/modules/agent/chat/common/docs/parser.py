"""外部文档解析与分块器：支持 md / txt / csv / json / xlsx / docx / pdf。"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
IMAGE_MIME_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
DOC_EXTENSIONS = frozenset({".md", ".txt", ".csv", ".json", ".xlsx", ".docx", ".pdf"})
SUPPORTED_EXTENSIONS = DOC_EXTENSIONS | IMAGE_EXTENSIONS
MAX_FILE_BYTES = 20 * 1024 * 1024


def is_image_ext(ext: str) -> bool:
    """判断扩展名（带或不带点）是否为受支持的图片格式。"""
    norm = ext.strip().lower()
    if norm and not norm.startswith("."):
        norm = f".{norm}"
    return norm in IMAGE_EXTENSIONS


class DocumentParseError(ValueError):
    """文档格式不受支持或解析失败。"""


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    """文档解析与分块结果。"""

    filename: str
    file_ext: str
    text: str
    chunks: tuple[tuple[str, str], ...]
    char_count: int


def chunk_text(
    text: str,
    *,
    title: str = "",
    chunk_size: int = 800,
    overlap: int = 120,
) -> list[tuple[str, str]]:
    """按固定字符窗口切分文本，保留轻量重叠以提升 FTS5 召回。"""
    cleaned = text.strip()
    if not cleaned:
        return []
    step = max(100, chunk_size - max(0, overlap))
    chunks: list[tuple[str, str]] = []
    start = 0
    idx = 0
    while start < len(cleaned):
        piece = cleaned[start : start + chunk_size].strip()
        if piece:
            chunk_title = f"{title} #{idx + 1}".strip() if title else f"片段 #{idx + 1}"
            chunks.append((chunk_title, piece))
            idx += 1
        if start + chunk_size >= len(cleaned):
            break
        start += step
    return chunks


def _parse_csv(path: Path) -> str:
    lines: list[str] = []
    with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.reader(fh)
        for i, row in enumerate(reader):
            if i >= 5000:
                lines.append("...（已截断，超出 5000 行）")
                break
            lines.append(" | ".join(cell.strip() for cell in row))
    return "\n".join(lines)


def _parse_json(path: Path) -> str:
    raw = path.read_text(encoding="utf-8", errors="replace")
    try:
        parsed = json.loads(raw)
        return json.dumps(parsed, ensure_ascii=False, indent=2)
    except ValueError:
        return raw


def _parse_xlsx(path: Path) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sections: list[str] = []
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows_out: list[str] = [f"## 工作表: {sheet_name}"]
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= 2000:
                    rows_out.append("...（已截断，超出 2000 行）")
                    break
                values = ["" if v is None else str(v) for v in row]
                if any(v.strip() for v in values):
                    rows_out.append(" | ".join(values))
            sections.append("\n".join(rows_out))
    finally:
        wb.close()
    return "\n\n".join(sections)


def _parse_docx(path: Path) -> str:
    import docx

    doc = docx.Document(str(path))
    parts: list[str] = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip().replace("\n", " ") for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _parse_pdf(path: Path) -> str:
    import pypdf

    reader = pypdf.PdfReader(str(path))
    pages: list[str] = []
    for idx, page in enumerate(reader.pages):
        content = (page.extract_text() or "").strip()
        if content:
            pages.append(f"## 第 {idx + 1} 页\n{content}")
    return "\n\n".join(pages)


def parse_document(
    path: str | Path,
    *,
    chunk_size: int = 800,
    overlap: int = 120,
) -> ParsedDocument:
    """解析本地文档并生成分块（同步函数，供受限线程池调用）。"""
    file_path = Path(path)
    if not file_path.exists() or not file_path.is_file():
        raise DocumentParseError(f"文件不存在: {file_path}")
    size = file_path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise DocumentParseError(f"文件超过大小上限 ({MAX_FILE_BYTES // (1024 * 1024)} MB)")
    ext = file_path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise DocumentParseError(f"不支持的文件类型: {ext or '(无后缀)'}")

    try:
        if ext in {".md", ".txt"}:
            text = file_path.read_text(encoding="utf-8", errors="replace")
        elif ext == ".csv":
            text = _parse_csv(file_path)
        elif ext == ".json":
            text = _parse_json(file_path)
        elif ext == ".xlsx":
            text = _parse_xlsx(file_path)
        elif ext == ".docx":
            text = _parse_docx(file_path)
        else:
            text = _parse_pdf(file_path)
    except DocumentParseError:
        raise
    except Exception as exc:
        raise DocumentParseError(f"解析失败 ({file_path.name}): {exc}") from exc

    chunks = tuple(chunk_text(text, title=file_path.name, chunk_size=chunk_size, overlap=overlap))
    return ParsedDocument(
        filename=file_path.name,
        file_ext=ext.lstrip("."),
        text=text,
        chunks=chunks,
        char_count=len(text),
    )


__all__ = [
    "MAX_FILE_BYTES",
    "SUPPORTED_EXTENSIONS",
    "DocumentParseError",
    "ParsedDocument",
    "chunk_text",
    "parse_document",
]
