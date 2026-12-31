"""Admin publication and student-safe lesson projections."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Body, Response

from application.services import lesson_audio, lesson_batch, lessons
from application.services.textbook_import import event
from interfaces.api.deps import AdminUser, ContentSvc, DbSession, LearningCoreSvc, LessonReader, StudentUser, TutorSvc, VoiceSvc
from interfaces.schemas.lesson import Ask, Batch, Edit
from shared.exceptions import BusinessError, ValidationError
from shared.response import ok

router = APIRouter(tags=["knowledge-lessons"])
BOOK = "/api/v1/admin/content/textbooks/{book_id}/lessons"
EDIT = "/api/v1/admin/content/knowledge-points/{key}/lessons"
POINT = "/api/v1/app/content/knowledge-points/{key}"


@router.get(BOOK)
async def catalog(book_id: UUID, svc: ContentSvc, admin: AdminUser):
    book = await svc.get_textbook(book_id, completed_only=True)
    return ok({"points": await lesson_batch.directory(svc.db, book_id),
               "job": lesson_batch.public(lesson_batch.job(book))})


@router.post(BOOK)
async def queue(book_id: UUID, body: Batch, db: DbSession, admin: AdminUser):
    return ok(await lesson_batch.start(db, book_id, body))


@router.post(BOOK + "/{job_id}/{action}")
async def control(book_id: UUID, job_id: UUID, action: Literal["pause", "resume", "cancel", "retry"],
                  db: DbSession, admin: AdminUser):
    return ok(await lesson_batch.control(db, book_id, job_id, action))


@router.get(EDIT)
async def history(key: UUID, db: DbSession, admin: AdminUser):
    row = await lessons.point(db, key)
    items = await lessons.history(db, key)
    return ok({"title": row.title, "source": row.content_text, "tags": row.tags,
               "versions": [dict(id=v.id, created_at=v.created_at, model=v.llm_model,
                                 stale=v.content_json["source"] != lessons.fingerprint(row),
                                 **v.content_json) for v in items]})


@router.post(EDIT + "/{action}")
async def update(key: UUID, action: Literal["save", "publish", "withdraw"], body: Edit,
                 db: DbSession, admin: AdminUser):
    item = await lessons.edit(db, key, action, body)
    return ok({"id": item.id if item else None})


@router.get(POINT + "/lesson")
async def read_lesson(key: UUID, user: LessonReader, db: DbSession, learning: LearningCoreSvc, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    preview = await lessons.admin_preview(db, user)
    row = await lessons.point(db, key, None if preview else user.sub)
    total = 0
    if not preview:
        _, total = await learning.list_choices(user.sub, 1, 1, key)
    return ok({"id": key, "title": row.title, "description": row.description, "choices": total, "preview": preview,
               "lesson": lessons.public(await lessons.read(db, row))})


@router.post(POINT + "/lesson/{version}/check")
async def check(key: UUID, version: UUID, user: StudentUser, db: DbSession,
                selected: int = Body(..., embed=True, ge=0, strict=True)):
    row = await lessons.point(db, key, user.sub)
    live = await lessons.read(db, row, version)
    quiz = live.content_json["lesson"]["quiz"]
    if selected >= len(quiz["options"]):
        raise ValidationError("无效选项")
    return ok({"correct": selected == quiz["correct"], "feedback": quiz["feedback"][selected]})


@router.get(POINT + "/lesson/{version}/audio/{step}")
async def listen(key: UUID, version: UUID, step: int, user: StudentUser, db: DbSession, voice: VoiceSvc):
    row = await lessons.point(db, key, user.sub)
    live = await lessons.read(db, row, version)
    try:
        _, profile = await voice.get_user_setting(user.sub)
        data, mime = await lesson_audio.audio(voice, live, step, profile)
    except ValidationError:
        raise
    except Exception as exc:
        event("lesson_audio_unavailable", row.book_id, exc, pointId=str(key), version=str(version), step=step)
        raise BusinessError("朗读暂不可用，请稍后重试", status_code=503) from None
    return Response(data, media_type=mime, headers={"Cache-Control": "private, no-store"})


@router.get(POINT + "/conversation")
async def lookup(key: UUID, user: StudentUser, svc: TutorSvc, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    return ok(await lessons.conversation(svc, key, user.sub))


@router.post(POINT + "/conversation")
async def open_chat(key: UUID, body: Ask, user: StudentUser, svc: TutorSvc):
    return ok(await lessons.conversation(svc, key, user.sub, body))
