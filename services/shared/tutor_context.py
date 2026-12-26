"""Only validated hints can enter the tutor prompt, including from legacy rows."""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError


Subject = Literal["math", "chinese", "english", "physics", "chemistry", "biology", "history", "geography", "politics"]


class TutorContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: UUID | None = None
    subject: Subject | None = None
    teaching_skill: Literal["guided_math", "homework_hint", "error_review", "review_plan"] | None = None
    chapter_id: UUID | None = None
    knowledge_point_ids: list[UUID] | None = Field(None, max_length=20)
    difficulty: int | None = Field(None, ge=1, le=5, strict=True)
    student_grade: Annotated[int, Field(strict=True, ge=1, le=12)] | Annotated[
        str, Field(pattern=r"^((grade_)?([1-9]|1[0-2])|[一二三四五六七八九十初高]{1,2})(年级)?$")
    ] | None = None

    @classmethod
    def from_stored(cls, raw) -> dict:
        if not isinstance(raw, dict):
            return {}
        try:
            hints = cls.model_validate({k: v for k, v in raw.items() if k in cls.model_fields})
        except ValidationError:
            return {}
        return hints.model_dump(mode="json", exclude_none=True)
