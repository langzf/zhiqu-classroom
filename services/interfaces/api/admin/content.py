"""Admin 内容管理路由 — 教材 / 章节 / 知识点 / 资源生成 / Prompt 模板"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID
from typing import Literal, Optional

from fastapi import Response, APIRouter, Body, File, Form, Query, UploadFile

from application.services import textbook_vision, textbook_import, knowledge_review, exercise_batch, lesson_batch, lesson_audio
from shared.tutor_context import Subject

from shared.response import ok, paged
from shared.exceptions import ValidationError
from interfaces.schemas.content import (
    TextbookCreate, TextbookUpdate, TextbookOut, TextbookDetail, AdminTextbookOut,
    ChapterTree,
    KnowledgePointCreate, KnowledgePointOut, PointDraft,
    GeneratedResourceOut, GenerateResourceRequest,
    ExerciseBatchRequest, ExerciseGenerateRequest, ExerciseCreate, ExerciseOut,
    PromptTemplateCreate, PromptTemplateUpdate, PromptTemplateOut,
)
from interfaces.api.deps import AdminUser, ContentSvc, ExerciseSvc, PromptSvc, DbSession


@asynccontextmanager
async def import_lifespan(app):
    services = (textbook_import, knowledge_review, exercise_batch, lesson_batch, lesson_audio)
    workers = [asyncio.create_task(service.run_worker()) for service in services]
    try:
        yield
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)


router = APIRouter(prefix="/api/v1/admin/content", tags=["admin-content"], lifespan=import_lifespan)


def book_info(book):
    meta = book.metadata_ or {}
    return AdminTextbookOut.model_validate(book).model_dump() | {
        key: meta.get(key) for key in ("parse_error", "chapter_count", "page_count")
    }


@router.post("/textbooks/upload", summary="上传教材并排队解析")
async def upload_textbook(
    db: DbSession, _admin: AdminUser, file: UploadFile = File(...),
    title: str = Form(..., min_length=1, max_length=200),
    subject: Subject = Form(...),
    grade_range: str = Form(..., pattern=r"^grade_([1-9]|1[0-2])$"),
):
    return ok(book_info(await textbook_import.upload(db, file, title, subject, grade_range)))


@router.post("/textbooks/upload/{transfer_id}/{index}", summary="分片上传教材，返回已确认字节数")
async def upload_part(
    transfer_id: UUID, index: int, db: DbSession, admin: AdminUser, file: UploadFile = File(...),
    size: int = Form(..., gt=0, le=textbook_import.MAX_BYTES),
    extension: Literal["pdf", "docx"] = Form(...),
    chunk_bytes: int = Form(textbook_import.CHUNK_BYTES),
    title: str = Form(..., min_length=1, max_length=200),
    subject: Subject = Form(...),
    grade_range: str = Form(..., pattern=r"^grade_([1-9]|1[0-2])$"),
):
    data = await file.read(textbook_import.LARGE_CHUNK_BYTES + 1)
    if not data:
        raise ValidationError("未收到教材分片")
    received, book = await textbook_import.receive_chunk(
        db, admin.sub, transfer_id, index, size, data, extension, title, subject, grade_range, chunk_bytes,
    )
    return ok({"received": received, "book": book_info(book) if book else None})


# ── 教材 CRUD ─────────────────────────────────────────

@router.post("/textbooks", summary="创建教材")
async def create_textbook(body: TextbookCreate, svc: ContentSvc, _admin: AdminUser):
    tb = await svc.create_textbook(body.model_dump())
    return ok(TextbookOut.model_validate(tb).model_dump())


@router.get("/textbooks", summary="教材列表")
async def list_textbooks(
    svc: ContentSvc,
    _admin: AdminUser,
    subject: Optional[str] = Query(None),
    grade_range: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    items, total = await svc.list_textbooks(
        subject=subject, grade_range=grade_range,
        page=page, page_size=page_size,
    )
    data = [book_info(t) for t in items]
    return paged(data, total=total, page=page, page_size=page_size)


@router.get("/textbooks/{textbook_id}", summary="教材详情（含章节树）")
async def get_textbook(textbook_id: UUID, svc: ContentSvc, _admin: AdminUser):
    detail = await svc.get_textbook_detail(textbook_id)
    return ok(TextbookDetail.model_validate(detail).model_dump() | detail["import_info"])


@router.patch("/textbooks/{textbook_id}", summary="更新教材")
async def update_textbook(
    textbook_id: UUID, body: TextbookUpdate, svc: ContentSvc, _admin: AdminUser,
):
    tb = await svc.update_textbook(textbook_id, **body.model_dump(exclude_unset=True))
    return ok(TextbookOut.model_validate(tb).model_dump())


@router.delete("/textbooks/{textbook_id}", summary="删除教材（软删除）")
async def delete_textbook(textbook_id: UUID, svc: ContentSvc, _admin: AdminUser):
    await svc.delete_textbook(textbook_id)
    return ok()


@router.post("/textbooks/{textbook_id}/parse", summary="触发教材解析")
async def parse_textbook(textbook_id: UUID, db: DbSession, _admin: AdminUser):
    return ok(book_info(await textbook_import.retry(db, textbook_id)))


@router.post("/textbooks/{textbook_id}/reparse", summary="基于原文件重建无知识点教材的章节目录")
async def reparse_textbook(textbook_id: UUID, db: DbSession, _admin: AdminUser):
    return ok(book_info(await textbook_import.reparse(db, textbook_id)))


# ── 章节 ──────────────────────────────────────────────

@router.get("/textbooks/{textbook_id}/chapters", summary="章节树")
async def get_chapter_tree(textbook_id: UUID, svc: ContentSvc, _admin: AdminUser):
    tree = await svc.get_chapter_tree(textbook_id)
    data = [ChapterTree.model_validate(c).model_dump() for c in tree]
    return ok(data)


# ── 知识点 ────────────────────────────────────────────

@router.post("/textbooks/{textbook_id}/knowledge-review", summary="整书提取并自动复核")
async def start_review(textbook_id: UUID, db: DbSession, _admin: AdminUser,
                       chapter_ids: list[UUID] = Body(..., min_length=1, max_length=1500), retry: bool = False):
    return ok(await knowledge_review.start(db, textbook_id, chapter_ids, retry))


@router.post("/textbooks/{textbook_id}/knowledge-review/{action}", summary="暂停、继续或取消整书知识点任务")
async def control_review(textbook_id: UUID, action: Literal["pause", "resume", "cancel"],
                         db: DbSession, _admin: AdminUser,
                         job_id: str = Body(..., embed=True, min_length=1, max_length=128)):
    return ok(await knowledge_review.control(db, textbook_id, action, job_id))


@router.get("/textbooks/{textbook_id}/knowledge-review", summary="整书知识点处理进度")
async def review_status(textbook_id: UUID, svc: ContentSvc, _admin: AdminUser):
    return ok(await knowledge_review.overview(svc.db, await svc.get_textbook(textbook_id)))


@router.patch("/knowledge-points/{point_id}", summary="订正已入库的知识点")
async def correct_point(point_id: UUID, body: PointDraft, svc: ContentSvc, _admin: AdminUser):
    point = await svc.correct_point(point_id, body)
    return ok(KnowledgePointOut.model_validate(point).model_dump())


@router.get("/chapters/{chapter_id}/pages/{page}", summary="查看章节对应的 PDF 原页")
async def chapter_page(chapter_id: UUID, page: int, db: DbSession, _admin: AdminUser):
    ref = (await textbook_vision.sources(db, [chapter_id]))[chapter_id]
    if not ref or page not in await textbook_vision.read(ref):
        raise ValidationError("来源页不属于当前章节")
    rendered = await textbook_vision.read(ref, [page])
    return Response(rendered[page][1], media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


@router.post("/chapters/{chapter_id}/suggestions", summary="预览知识点候选，不自动入库")
async def suggest_points(chapter_id: UUID, svc: ContentSvc, _admin: AdminUser):
    return ok(await svc.suggest_points(chapter_id))


@router.post("/knowledge-points", summary="创建知识点")
async def create_knowledge_point(
    body: KnowledgePointCreate, svc: ContentSvc, _admin: AdminUser,
):
    kp = await svc.create_knowledge_point(body.model_dump())
    return ok(KnowledgePointOut.model_validate(kp).model_dump())


@router.get("/chapters/{chapter_id}/knowledge-points", summary="章节下知识点列表")
async def list_knowledge_points(
    chapter_id: UUID, svc: ContentSvc, _admin: AdminUser,
):
    items, _ = await svc.list_knowledge_points(chapter_id)
    data = [KnowledgePointOut.model_validate(kp).model_dump() for kp in items]
    return ok(data)


# ── 资源生成 ──────────────────────────────────────────

@router.post("/resources/generate", summary="生成教学资源")
async def generate_resource(
    body: GenerateResourceRequest, svc: ContentSvc, _admin: AdminUser,
):
    resource = await svc.generate_resource(body)
    return ok(GeneratedResourceOut.model_validate(resource).model_dump())


# ── 习题 ──────────────────────────────────────────────

@router.get("/exercise-books", summary="已解析的教材")
async def exercise_books(db: DbSession, _admin: AdminUser):
    return ok([dict(row) for row in await exercise_batch.catalog(db)])


@router.get("/textbooks/{book_id}/exercise-topics", summary="本教材的全部出题范围")
async def book_topics(book_id: UUID, db: DbSession, _admin: AdminUser):
    return ok(await exercise_batch.directory(db, book_id))


@router.get("/textbooks/{book_id}/exercise-batch", summary="最近的出题任务")
async def batch_status(book_id: UUID, svc: ContentSvc, _admin: AdminUser):
    return ok(exercise_batch.summary(await svc.get_textbook(book_id, completed_only=True)))


@router.post("/textbooks/{book_id}/exercise-batch", summary="按教材、章节或知识点批量出题")
async def start_batch(book_id: UUID, body: ExerciseBatchRequest, db: DbSession, _admin: AdminUser):
    return ok(await exercise_batch.start(db, book_id, body))


@router.post("/textbooks/{book_id}/exercise-batch/{job_id}/retry", summary="从上次失败的批次继续")
async def retry_batch(book_id: UUID, job_id: UUID, db: DbSession, _admin: AdminUser):
    return ok(await exercise_batch.retry(db, book_id, job_id))


@router.get("/exercise-topics", summary="可选练习知识点")
async def exercise_topics(svc: ContentSvc, _admin: AdminUser, query: str = Query("", max_length=100)):
    return ok([dict(row) for row in await svc.exercise_topics(query)])


@router.get("/exercises", summary="练习题库")
async def exercises(
    svc: ContentSvc, _admin: AdminUser, exercise_type: str | None = None,
    textbook_id: UUID | None = None, chapter_id: UUID | None = None, knowledge_point_id: UUID | None = None,
    difficulty: int | None = Query(None, ge=1, le=5), query: str = Query("", max_length=100),
    since: datetime | None = None, until: datetime | None = None, batch_id: UUID | None = None,
    order: Literal["newest", "oldest"] = "newest",
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
):
    if (since and not since.tzinfo) or (until and not until.tzinfo) or (since and until and since >= until):
        raise ValidationError("请提供有效的带时区日期范围")
    rows, total, counts = await svc.exercise_library(
        page=page, page_size=page_size, exercise_type=exercise_type, textbook_id=textbook_id,
        chapter_id=chapter_id, knowledge_point_id=knowledge_point_id, difficulty=difficulty,
        query=query, since=since, until=until, batch_id=batch_id, order=order,
    )
    items = [ExerciseOut.model_validate(row[0]).model_dump() | {
        "textbook_id": row.textbook_id, "book": row.book, "subject": row.subject,
        "grade_range": row.grade_range, "chapter_id": row.chapter_id, "chapter": row.chapter,
        "knowledge_point": row.knowledge_point,
    } for row in rows]
    result = paged(items, total, page, page_size)
    result["data"]["type_counts"] = counts
    return result


@router.post("/exercises/generate", summary="AI 生成习题")
async def generate_exercises(
    body: ExerciseGenerateRequest, svc: ExerciseSvc, _admin: AdminUser,
):
    exercises = await svc.generate_exercises([str(body.knowledge_point_id)], count=body.count,
                                             exercise_type=body.exercise_type, difficulty=body.difficulty)
    data = [ExerciseOut.model_validate(e).model_dump() for e in exercises]
    return ok(data)


@router.post("/exercises", summary="手动创建习题")
async def create_exercise(body: ExerciseCreate, svc: ExerciseSvc, _admin: AdminUser):
    ex = await svc.create_exercise(body)
    return ok(ExerciseOut.model_validate(ex).model_dump())


# ── Prompt 模板 ──────────────────────────────────────

@router.post("/prompt-templates", summary="创建 Prompt 模板")
async def create_prompt_template(
    body: PromptTemplateCreate, svc: PromptSvc, _admin: AdminUser,
):
    tpl = await svc.create_template(body)
    return ok(PromptTemplateOut.model_validate(tpl).model_dump())


@router.get("/prompt-templates", summary="Prompt 模板列表")
async def list_prompt_templates(
    svc: PromptSvc,
    _admin: AdminUser,
    scene: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    items, total = await svc.list_templates(
        scene=scene, page=page, page_size=page_size,
    )
    data = [PromptTemplateOut.model_validate(t).model_dump() for t in items]
    return paged(data, total=total, page=page, page_size=page_size)


@router.patch("/prompt-templates/{template_id}", summary="更新 Prompt 模板")
async def update_prompt_template(
    template_id: UUID,
    body: PromptTemplateUpdate,
    svc: PromptSvc,
    _admin: AdminUser,
):
    tpl = await svc.update_template(template_id, body)
    return ok(PromptTemplateOut.model_validate(tpl).model_dump())


@router.delete("/prompt-templates/{template_id}", summary="删除 Prompt 模板（软删除）")
async def delete_prompt_template(
    template_id: UUID, svc: PromptSvc, _admin: AdminUser,
):
    await svc.delete_template(template_id)
    return ok()
