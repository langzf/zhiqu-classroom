"""File-backed textbook imports. Parsing never runs inside a request transaction."""
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import PurePath, Path
from tempfile import TemporaryDirectory
from time import time
from uuid import UUID, uuid5, NAMESPACE_URL

import structlog
from sqlalchemy import select
from sqlalchemy.orm import noload

from infrastructure.external import minio_client as storage
from infrastructure.external.textbook_parser import DocumentError, MAX_BYTES, parse_document
from infrastructure.persistence.database import async_session_factory
from infrastructure.persistence.models import Textbook, Chapter
from infrastructure.persistence.models.base import generate_uuid7
from shared.exceptions import BusinessError, ConflictError, NotFoundError, ValidationError
from shared.logging import report_trace_event, trace_id_var

logger = structlog.get_logger()
PARSER_SLOT = asyncio.Semaphore(1)
MIME = {"pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def event(name, book_id, error=None, **meta):
    fields = {"textbookId": str(book_id), **meta}
    if error:
        fields["exceptionType"] = type(error).__name__
    level = "error" if error else "info"
    getattr(logger, level)(name, **fields)
    report_trace_event(level=level, message=name, meta=fields)


async def upload(db, file, title, subject, grade_range):
    ext = PurePath(file.filename or "").suffix.lower().lstrip(".")
    if not title.strip():
        raise ValidationError("请输入教材名称")
    if ext not in MIME:
        raise ValidationError("仅支持 PDF 或 DOCX 文件")
    data = await file.read(MAX_BYTES + 1)
    return await save_upload(db, UUID(generate_uuid7()), data, ext, title, subject, grade_range)


async def save_upload(db, book_id, data, ext, title, subject, grade_range):
    if not data or len(data) > MAX_BYTES:
        raise ValidationError("文件为空或超过 50 MB")
    if (ext == "pdf" and b"%PDF-" not in data[:1024]) or (ext == "docx" and not data.startswith(b"PK")):
        raise ValidationError("请检查文件格式，内容与扩展名不符")
    key = f"textbooks/{book_id}/source.{ext}"
    book = Textbook(id=book_id, title=title.strip(), subject=subject, grade_range=grade_range,
                    source_file_url=key, parse_status="pending",
                    metadata_={"bytes": len(data), "import_trace": trace_id_var.get()})
    try:
        await storage.upload_file(key, data, MIME[ext])
    except Exception as exc:
        event("textbook_upload_failed", book_id, exc, stage="storage")
        raise BusinessError("文件存储服务暂不可用，请稍后重试", status_code=502) from None
    try:
        db.add(book)
        await db.commit()
    except Exception as exc:
        await db.rollback()
        event("textbook_upload_failed", book_id, exc, stage="database")
        try:
            await asyncio.to_thread(storage.get_minio().remove_object, storage.get_bucket(), key)
        except Exception as cleanup:
            event("textbook_cleanup_failed", book_id, cleanup)
        raise BusinessError("教材记录保存失败，请稍后重试", status_code=500) from None
    event("textbook_uploaded", book_id, size=len(data), extension=ext)
    return book


# One API process per NAS container. Only incomplete transfers live in its private temp directory.
CHUNK_BYTES = 512 * 1024
_staging = TemporaryDirectory(prefix="zhiqu-books-")
_transfer_lock = asyncio.Lock()


def _stage(path: Path, offset: int, data: bytes, size: int):
    current = path.stat().st_size if path.exists() else 0
    if offset > current:
        return current, None
    with path.open("r+b" if current else "w+b") as stream:
        stream.seek(offset)
        if offset < current:
            if stream.read(len(data)) != data:
                raise ConflictError("文件已更改，请重新选择教材")
        else:
            stream.write(data)
            current += len(data)
        if current != size:
            return current, None
        stream.seek(0)
        return current, stream.read()


def _expire_transfers():
    cutoff = time() - 3600
    for path in Path(_staging.name).glob("*.part"):
        if path.stat().st_mtime < cutoff:
            path.unlink(missing_ok=True)


async def receive_chunk(db, owner, transfer_id, index, size, data, ext, title, subject, grade_range):
    book_id = uuid5(NAMESPACE_URL, f"zhiqu:textbook:{owner}:{transfer_id}")
    offset = index * CHUNK_BYTES
    if not title.strip() or not 0 < size <= MAX_BYTES or ext not in MIME:
        raise ValidationError("请检查教材名称、文件格式和大小")
    if offset < 0 or offset >= size or len(data) != min(CHUNK_BYTES, size - offset):
        raise ValidationError("分片大小不正确，请重新上传")
    path = Path(_staging.name) / f"{book_id}.part"
    async with _transfer_lock:
        # A lost final response must not enqueue a second book or overwrite the original.
        existing = await db.scalar(select(Textbook).options(noload(Textbook.chapters)).where(Textbook.id == book_id))
        if existing:
            if existing.deleted_at is not None:
                raise ConflictError("教材已移除，请重新选择文件")
            return size, existing
        try:
            received, blob = await asyncio.to_thread(_stage, path, offset, data, size)
        except OSError as exc:
            event("textbook_upload_failed", book_id, exc, stage="stage", index=index)
            raise BusinessError("暂存教材失败，请稍后继续上传", status_code=503) from None
        if blob is None:
            return received, None
        book = await save_upload(db, book_id, blob, ext, title, subject, grade_range)
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            event("textbook_cleanup_failed", book_id, exc)
        return size, book


def lock_book(book_id):
    return select(Textbook).options(noload(Textbook.chapters)).where(
        Textbook.id == book_id, Textbook.deleted_at.is_(None)
    ).with_for_update().execution_options(populate_existing=True)


async def retry(db, book_id):
    book = await db.scalar(lock_book(book_id))
    if not book:
        raise NotFoundError("教材")
    if book.parse_status == "completed":
        raise ConflictError("教材已解析，无需重复提交")
    if book.parse_status == "parsing" and book.updated_at > datetime.now(timezone.utc) - timedelta(minutes=5):
        raise ConflictError("教材正在解析，请稍后刷新")
    book.metadata_ = {**(book.metadata_ or {}), "parse_error": None, "import_trace": trace_id_var.get()}
    book.parse_status = "pending"
    await db.commit()
    return book


async def _claim(db):
    # Only automatically process uploads created by this pipeline, not arbitrary legacy storage keys.
    stale = datetime.now(timezone.utc) - timedelta(minutes=5)
    book = await db.scalar(select(Textbook).options(noload(Textbook.chapters)).where(
        Textbook.deleted_at.is_(None), Textbook.metadata_["import_trace"].astext.is_not(None),
        (Textbook.parse_status == "pending") |
        ((Textbook.parse_status == "parsing") & (Textbook.updated_at < stale)),
    ).order_by(Textbook.updated_at, Textbook.id).limit(1).with_for_update(skip_locked=True))
    if book is None:
        return None
    attempt = generate_uuid7()
    book.parse_status = "parsing"
    book.metadata_ = {**book.metadata_, "attempt": attempt}
    return book.id, book.source_file_url, attempt, book.metadata_["import_trace"]


async def process_one():
    async with async_session_factory.begin() as db:
        job = await _claim(db)
    if not job:
        return False
    book_id, key, attempt, trace = job
    token = trace_id_var.set(trace)
    stage = "download"
    try:
        event("textbook_parse_started", book_id)
        ext = key.rsplit(".", 1)[-1].lower()
        if not key.startswith("textbooks/") or ".." in key.split("/") or ext not in MIME:
            raise DocumentError("教材文件地址无效，请重新上传")
        data = await storage.download_file(key)
        stage = "extract"
        async with PARSER_SLOT:
            pages, sections = await asyncio.to_thread(parse_document, data, ext)
        stage = "save"
        async with async_session_factory.begin() as db:
            book = await db.scalar(lock_book(book_id))
            if not book or book.metadata_.get("attempt") != attempt or book.parse_status != "parsing":
                return True
            if await db.scalar(select(Chapter.id).where(Chapter.textbook_id == book_id).limit(1)):
                raise DocumentError("教材已有章节，已停止导入以保护原有内容")
            parents = []
            for order, section in enumerate(sections):
                parents = parents[:section.depth - 1]
                chapter = Chapter(id=UUID(generate_uuid7()), textbook_id=book_id,
                                  parent_id=parents[-1] if parents else None, depth=len(parents) + 1,
                                  sort_order=order, title=section.title, content_text=section.text)
                db.add(chapter)
                parents.append(chapter.id)
            book.parse_status = "completed"
            book.metadata_ = {**book.metadata_, "page_count": pages, "chapter_count": len(sections)}
        event("textbook_parse_completed", book_id, pages=pages, chapters=len(sections))
    except Exception as exc:
        event("textbook_parse_failed", book_id, exc, stage=stage)
        reason = str(exc) if isinstance(exc, DocumentError) else {
            "download": "读取教材文件失败，请重试", "extract": "无法解析文件，请检查文档格式",
            "save": "保存章节失败，请重试",
        }[stage]
        async with async_session_factory.begin() as db:
            book = await db.scalar(lock_book(book_id))
            if book and book.parse_status == "parsing" and book.metadata_.get("attempt") == attempt:
                book.parse_status = "failed"
                book.metadata_ = {**book.metadata_, "parse_error": reason}
    finally:
        trace_id_var.reset(token)
    return True


async def run_worker():
    next_cleanup = 0
    while True:
        try:
            if time() >= next_cleanup:
                next_cleanup = time() + 300
                async with _transfer_lock:
                    await asyncio.to_thread(_expire_transfers)
            if not await process_one():
                await asyncio.sleep(2)
        except Exception as exc:
            event("textbook_worker_error", None, exc)
            await asyncio.sleep(10)
