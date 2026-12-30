"""Bounded, restartable exercise generation. One active plan per textbook."""
import asyncio
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from random import Random
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import noload

from application.services import textbook_vision as vision
from application.services.exercise_service import ExerciseService
from application.services.model_config_service import ModelConfigService
from application.services.textbook_import import event, lock_book
from config import get_settings
from infrastructure.external.llm_client import LLMClient, get_llm_client
from infrastructure.persistence.database import async_session_factory
from infrastructure.persistence.models import Chapter, KnowledgePoint, Textbook
from infrastructure.persistence.models.base import generate_uuid7
from shared.exceptions import ConflictError, NotFoundError, ValidationError
from shared.logging import trace_id_var

KEY = "exercise_batch"
BATCH_SIZE = 5


def topics(book_id):
    return (
        select(KnowledgePoint.id, KnowledgePoint.title, KnowledgePoint.description, KnowledgePoint.tags,
               Chapter.id.label("chapter_id"), Chapter.title.label("chapter"),
               Textbook.title.label("book"), Textbook.grade_range, Textbook.subject)
        .select_from(KnowledgePoint).join(Chapter).join(Textbook)
        .where(Textbook.id == book_id, Textbook.deleted_at.is_(None), Textbook.parse_status == "completed")
        .order_by(Chapter.sort_order, Chapter.id, KnowledgePoint.id)
    )


async def catalog(db):
    stmt = (select(Textbook.id, Textbook.title, Textbook.grade_range, Textbook.subject)
            .where(Textbook.deleted_at.is_(None), Textbook.parse_status == "completed")
            .order_by(Textbook.created_at.desc()))
    return (await db.execute(stmt)).mappings().all()


async def directory(db, book_id):
    rows = await db.execute(topics(book_id))
    return [dict(id=r.id, title=r.title, chapter_id=r.chapter_id, chapter=r.chapter) for r in rows]


def plan(rows, body):
    selected = set(body.ids)
    if (body.scope == "book" and selected) or (body.scope != "book" and not selected):
        raise ValidationError("请检查出题范围")
    groups = defaultdict(list)
    matched = set()
    for row in rows:
        key = row.chapter_id if body.scope == "chapter" else row.id
        if body.scope == "book" or key in selected:
            matched.add(key)
            groups[row.chapter_id].append(str(row.id))
    if not groups or selected - matched:
        raise ValidationError("所选范围不属于本教材或没有已入库知识点")
    if body.unit != "total" and body.count > 20:
        raise ValidationError("按章或知识点生成时每项最多 20 题")
    total = body.count * {"total": 1, "chapter": len(groups), "point": sum(map(len, groups.values()))}[body.unit]
    if total != body.expected_total or total > 2000:
        raise ConflictError("题量或目录发生变化，请刷新后确认，单次最多 2000 题")

    # Spread a short quiz across the book; rotate through each chapter before reusing its topics.
    rng = Random(str(body.request_id))
    chapters = list(groups.values())
    for group in chapters:
        rng.shuffle(group)
    if body.unit == "point":
        return [key for group in chapters for key in group for _ in range(body.count)]
    if total < len(chapters):
        chapters = rng.sample(chapters, total)
    ids = []
    for i in range(total):
        cycle, position = divmod(i, len(chapters))
        group = chapters[position]
        ids.append(group[cycle % len(group)])
    return ids


def summary(book):
    job = (book.metadata_ or {}).get(KEY)
    if not job:
        return None
    result = {k: job[k] for k in ("id", "state", "total", "saved", "exercise_type", "difficulty")}
    return {**result, "exercise_types": _types(job), "type_counts": _counts(job)}


def _types(job):
    if "exercise_types" in job:
        return job["exercise_types"]
    return [job["exercise_type"]]


def _counts(job):
    if "type_counts" in job:
        return dict(job["type_counts"])
    return {job["exercise_type"]: job["saved"]} if job["saved"] else {}


def _store(book, job):
    book.metadata_ = {**(book.metadata_ or {}), KEY: job}


async def _resolve(db):
    try:
        return await ModelConfigService(db, get_settings()).resolve_model("exercise_gen")
    except NotFoundError:
        return None


async def start(db, book_id, body):
    book = await db.scalar(lock_book(book_id))
    if not book or book.parse_status != "completed":
        raise NotFoundError("已解析教材")
    current = summary(book)
    if current and current["id"] == str(body.request_id):
        return current
    if current and current["state"] in ("queued", "running"):
        raise ConflictError("本教材已有出题任务，请查看进度")
    ids = plan((await db.execute(topics(book_id))).all(), body)
    config = await _resolve(db)
    kinds = [body.exercise_type] if body.exercise_type else body.exercise_types
    mode = "auto" if not kinds else kinds[0] if len(kinds) == 1 else "mixed"
    job = dict(id=str(body.request_id), state="queued", total=len(ids), saved=0, ids=ids,
               exercise_type=mode, exercise_types=kinds, type_counts={}, difficulty=body.difficulty,
               revision=config.config_revision if config else None, trace=trace_id_var.get())
    _store(book, job)
    await db.flush()
    event("exercise_batch_queued", book_id, jobId=job["id"], total=len(ids))
    return summary(book)


async def retry(db, book_id, job_id):
    book = await db.scalar(lock_book(book_id))
    job = (book.metadata_ or {}).get(KEY) if book else None
    if not job or job["id"] != str(job_id):
        raise ConflictError("任务已变更，请刷新")
    if job["state"] == "failed":
        config = await _resolve(db)
        _store(book, {**job, "state": "queued", "trace": trace_id_var.get(),
                      "revision": config.config_revision if config else None})
        await db.flush()
    return summary(book)


async def _claim(db):
    state = Textbook.metadata_[KEY]["state"].astext
    stale = datetime.now(timezone.utc) - timedelta(minutes=5)
    book = await db.scalar(select(Textbook).options(noload(Textbook.chapters)).where(
        Textbook.deleted_at.is_(None), Textbook.parse_status == "completed",
        (state == "queued") | ((state == "running") & (Textbook.updated_at < stale)),
    ).order_by(Textbook.updated_at).with_for_update(skip_locked=True).limit(1))
    if not book:
        return None
    job = {**book.metadata_[KEY], "attempt": generate_uuid7(), "state": "running"}
    _store(book, job)
    return book.id, job


async def _generate(book_id, job):
    ids = [UUID(i) for i in job["ids"][job["saved"]:job["saved"] + BATCH_SIZE]]
    async with async_session_factory.begin() as db:
        rows = await db.execute(topics(book_id).where(KnowledgePoint.id.in_(ids)))
        by_id = {row.id: row for row in rows}
        config = await _resolve(db)
        if (config.config_revision if config else None) != job["revision"]:
            raise ConflictError("模型绑定已变更")
        ordered = [by_id[key] for key in ids]
        images, pages = await vision.exercise_pages(db, config, ordered)
    llm = LLMClient.from_config(config) if config else get_llm_client()
    try:
        return await ExerciseService.generate_slots(llm, ordered, _types(job), job["difficulty"], _counts(job),
                                                    images=images, pages=pages)
    finally:
        if config:
            await llm.close()


async def _finish(book_id, job, resources):
    async with async_session_factory.begin() as db:
        book = await db.scalar(lock_book(book_id))
        current = (book.metadata_ or {}).get(KEY) if book else None
        if not current or current.get("attempt") != job["attempt"] or current["state"] != "running":
            return False
        fingerprints = set(job.get("fingerprints", []))
        counts = _counts(job)
        for resource in resources:
            content = resource.content_json
            normalized = "".join(content["question"].split()).casefold()
            fingerprint = sha256(normalized.encode()).hexdigest()
            if fingerprint in fingerprints:
                raise ValueError("duplicate question in batch")
            fingerprints.add(fingerprint)
            content["batch_id"] = job["id"]
            kind = content["exercise_type"]
            counts[kind] = counts.get(kind, 0) + 1
        saved = job["saved"] + len(resources)
        state = "failed" if not resources else "done" if saved == job["total"] else "queued"
        db.add_all(resources)
        progress = {**job, "state": state, "saved": saved, "type_counts": counts, "fingerprints": list(fingerprints)}
        if state == "done":
            progress.pop("fingerprints")
            progress.pop("ids")
        _store(book, progress)
        await db.flush()
    return True


async def process_one():
    async with async_session_factory.begin() as db:
        claimed = await _claim(db)
    if not claimed:
        return False
    book_id, job = claimed
    token = trace_id_var.set(job["trace"])
    try:
        resources = await asyncio.wait_for(_generate(book_id, job), timeout=240)
        if await _finish(book_id, job, resources):
            event("exercise_batch_saved", book_id, jobId=job["id"], count=len(resources))
    except Exception as exc:
        event("exercise_batch_failed", book_id, exc, jobId=job["id"], offset=job["saved"])
        await _finish(book_id, job, [])
    finally:
        trace_id_var.reset(token)
    return True


async def run_worker():
    while True:
        try:
            if not await process_one():
                await asyncio.sleep(3)
        except Exception as exc:
            event("exercise_batch_worker_error", None, exc)
            await asyncio.sleep(10)
