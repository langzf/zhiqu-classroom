from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from shared.tutor_context import TutorContext


class TeachingPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skills: list[str] = Field(min_length=1, max_length=5)
    scene: Literal["free_chat", "homework_help", "exploration", "review", "quiz"]
    context: TutorContext
    question: str = Field(min_length=1, max_length=500)


class TeachingRelease(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["publish", "rollback", "disable"]
    expected_version: int = Field(ge=0, strict=True)
    review_token: str = Field(pattern="^[0-9a-f]{64}$")
    skills: list[str] = Field(default_factory=list, max_length=5)
    source_version: int | None = Field(default=None, ge=1, strict=True)
