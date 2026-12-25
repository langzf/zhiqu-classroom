"""Private student preferences. The authenticated identity is the only owner selector."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.exc import SQLAlchemyError

from application.services.student_memory import StudentMemoryService, memory_lifespan
from interfaces.api.deps import DbSession, StudentUser
from shared.exceptions import BusinessError
from shared.logging import report_trace_event
from shared.response import ok
from shared.tutor_context import Subject


async def private_response(response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        yield
    except SQLAlchemyError as exc:
        # SQLAlchemy errors may include bound values. Don't pass those to common tracing.
        report_trace_event(level="error", message="tutor_memory_storage_failed",
                           meta={"exceptionType": type(exc).__name__})
        raise BusinessError("学习记忆暂不可用", status_code=503) from None


router = APIRouter(prefix="/api/v1/app/tutor/memory", tags=["student-memory"],
                   dependencies=[Depends(private_response)], lifespan=memory_lifespan)


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    epoch: int = Field(ge=0, strict=True)


class SettingsUpdate(Revision):
    enabled: StrictBool


class Decision(Revision):
    accept: StrictBool


class Preference(Revision):
    subject: Subject
    key: Literal["style", "detail", "goal"]
    value: str = Field(min_length=1, max_length=32)


class Correction(Preference):
    version: int = Field(ge=1, strict=True)


@router.get("")
async def get_memory(user: StudentUser, db: DbSession):
    return ok(await StudentMemoryService(db, user.sub).snapshot())


@router.get("/subjects")
async def get_chat_subjects(user: StudentUser, db: DbSession):
    return ok(await StudentMemoryService(db, user.sub).chat_subjects())


@router.put("/settings")
@router.patch("/settings")
async def update_settings(body: SettingsUpdate, user: StudentUser, db: DbSession):
    return ok(await StudentMemoryService(db, user.sub).toggle(body.epoch, body.enabled))


@router.post("")
async def confirm_preference(body: Preference, user: StudentUser, db: DbSession):
    return ok(await StudentMemoryService(db, user.sub).save(**body.model_dump()))


@router.put("/suggestions")
async def toggle_suggestions(body: SettingsUpdate, user: StudentUser, db: DbSession):
    return ok(await StudentMemoryService(db, user.sub).toggle_suggestions(body.epoch, body.enabled))


@router.post("/candidates/{candidate_id}")
async def decide(candidate_id: UUID, body: Decision, user: StudentUser, db: DbSession):
    return ok(await StudentMemoryService(db, user.sub).decide(body.epoch, str(candidate_id), body.accept))


@router.put("/{item_id}")
@router.patch("/{item_id}")
async def correct_preference(item_id: UUID, body: Correction, user: StudentUser, db: DbSession):
    return ok(await StudentMemoryService(db, user.sub).save(item_id=str(item_id), **body.model_dump()))


@router.delete("/{item_id}")
async def forget_one(item_id: UUID, epoch: Annotated[int, Query(ge=0)], user: StudentUser, db: DbSession):
    return ok(await StudentMemoryService(db, user.sub).forget(epoch, str(item_id)))


@router.delete("")
async def forget_all(epoch: Annotated[int, Query(ge=0)], user: StudentUser, db: DbSession):
    return ok(await StudentMemoryService(db, user.sub).forget(epoch))
