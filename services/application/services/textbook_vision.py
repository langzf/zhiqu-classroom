"""Resolve authorized chapter pages from immutable MinIO originals. Never persist rendered images."""
import asyncio
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import pymupdf
from sqlalchemy import select

from application.services.textbook_import import _download, event
from infrastructure.external.textbook_parser import PDF_LOCK, parse_document
from infrastructure.persistence.models import Chapter, Textbook
from shared.exceptions import BusinessError, NotFoundError

GROUP_SIZE = 6


class PageError(BusinessError):
    def __init__(self):
        super().__init__("无法读取或匹配教材原页，请核对 PDF 原件和章节页码", status_code=502)


@dataclass(frozen=True)
class Source:
    book_id: UUID
    chapter_id: UUID
    key: str
    title: str
    order: int
    text: str
    span: list | None
    page_count: int | None


def enabled(config):
    return "vision" in getattr(config, "capabilities", ())


async def sources(db, chapter_ids):
    stmt = (select(Textbook.id, Chapter.id, Textbook.source_file_url, Chapter.title,
                   Chapter.sort_order, Chapter.content_text, Textbook.metadata_)
            .select_from(Chapter).join(Textbook)
            .where(Chapter.id.in_(chapter_ids), Textbook.deleted_at.is_(None),
                   Textbook.parse_status == "completed"))
    result = {}
    for book, chapter, key, title, order, text, meta in await db.execute(stmt):
        meta = meta or {}
        if key.lower().endswith(".pdf"):
            result[chapter] = Source(book, chapter, key, title, order, text or "",
                                     meta.get("page_spans", {}).get(str(chapter)), meta.get("page_count"))
        else:
            result[chapter] = None
    if set(result) != set(chapter_ids):
        raise NotFoundError("教材章节")
    return result


# One temporary PDF per worker; opening each page must not download a 512 MiB book again.
@lru_cache(maxsize=1)
def _original(key):
    folder = TemporaryDirectory(prefix="zhiqu-vision-")
    path = Path(folder.name) / "source.pdf"
    try:
        _download(key, path)
    except Exception:
        folder.cleanup()
        raise
    return folder, path


@lru_cache(maxsize=1)
def _legacy_sections(path):
    return parse_document(path, "pdf", allow_scans=True)[1]


def _span(source, doc, path):
    if source.page_count and len(doc) != source.page_count:
        raise PageError()
    if source.span:
        first, last = source.span
    elif source.title == f"第 {source.order + 1} 页":
        # Old page-per-chapter imports may now parse as a different table of contents.
        first = last = source.order + 1
        if doc[source.order].get_text().replace("\x00", "").strip() != source.text.strip():
            raise PageError()
    else:
        section = _legacy_sections(path)[source.order]
        if section.title != source.title or section.text.strip() != source.text.strip():
            raise PageError()
        first, last = section.page_span
    if not 1 <= first <= last <= len(doc):
        raise PageError()
    return range(first, last + 1)


def _render(doc, number):
    page = doc[number - 1]
    scale = 1600 / max(page.rect.width, page.rect.height)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB, alpha=False)
    return page.get_text().replace("\x00", "").strip(), pix.tobytes("jpeg", jpg_quality=86)


def _read(source, numbers, title=None):
    if source.key != f"textbooks/{source.book_id}/source.pdf":
        raise PageError()
    with PDF_LOCK:
        folder, path = _original(source.key)
        with pymupdf.open(path) as doc:
            span = _span(source, doc, path)
            if title:
                needle = "".join(title.split())
                return next((n for n in span if needle in "".join(doc[n - 1].get_text().split())), span.start)
            if numbers is None:
                return span
            if not numbers or len(numbers) > GROUP_SIZE or any(type(n) is not int or n not in span for n in numbers):
                raise PageError()
            return {n: _render(doc, n) for n in numbers}


async def read(source, numbers=None, *, title=None):
    try:
        return await asyncio.to_thread(_read, source, numbers, title)
    except Exception as exc:
        event("textbook_page_failed", source.book_id, exc, chapterId=str(source.chapter_id),
              stage="render" if numbers else "locate", pages=list(numbers or []))
        raise PageError() from None


async def exercise_pages(db, config, rows):
    if not enabled(config):
        return {}, []
    refs = await sources(db, {row.chapter_id for row in rows})
    images = {}
    pages = []
    for row in rows:
        ref = refs[row.chapter_id]
        if not ref:
            pages.append(None)
            continue
        page = (row.tags or {}).get("source_page")
        if page is None:
            # Legacy points have no confirmed page. Use title match, then chapter start.
            page = await read(ref, title=row.title)
        if type(page) is not int:
            raise PageError()
        if page not in images:
            images[page] = (await read(ref, [page]))[page][1]
        elif page not in await read(ref):
            raise PageError()
        pages.append(page)
    return images, pages
