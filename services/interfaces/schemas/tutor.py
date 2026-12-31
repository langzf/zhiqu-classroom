"""
AI Tutor Pydantic schemas
──────────────────────────
会话 & 消息的请求 / 响应数据结构
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID
from typing import Literal, Optional

from pydantic import AliasPath, BaseModel, Field, field_validator, model_validator

from interfaces.schemas.base import OrmBase
from shared.tutor_context import TutorContext


# ── Conversation ──────────────────────────────────────


class ConversationCreate(BaseModel):
    """创建会话请求"""

    scene: str = Field(
        default="free_chat",
        description="场景: free_chat|homework_help|concept_explain|review_guide|error_analysis",
    )
    title: Optional[str] = Field(None, max_length=200)
    context: Optional[dict] = None

    @field_validator("context")
    @classmethod
    def validate_context(cls, value):
        if value is None:
            return None
        return TutorContext.model_validate(value).model_dump(mode="json", exclude_none=True)


class ConversationUpdate(BaseModel):
    """更新会话请求（部分更新）"""

    title: Optional[str] = Field(None, max_length=200)
    status: Optional[str] = Field(None, description="active|archived")


class ConversationOut(OrmBase):
    """会话响应"""

    id: UUID
    student_id: UUID
    title: Optional[str]
    scene: str
    status: str
    message_count: int
    last_message_at: Optional[datetime]
    context: Optional[dict]
    lesson_point_id: UUID | None = Field(None, validation_alias=AliasPath("context", "lesson_point"))
    created_at: datetime
    updated_at: datetime

    @field_validator("context")
    @classmethod
    def filter_context(cls, value):
        return TutorContext.from_stored(value) if value is not None else None


# ── Message ───────────────────────────────────────────


class MessageSend(BaseModel):
    """发送消息请求"""

    content: str = Field(..., min_length=1, max_length=5000, description="用户消息")
    input_source: Literal["text", "transcript"] = "text"


class MessageOut(OrmBase):
    """消息响应"""

    id: UUID
    conversation_id: UUID
    role: str
    content: str
    token_count: Optional[int] = None
    model_name: Optional[str] = None
    metadata: Optional[dict] = None
    created_at: datetime

    @model_validator(mode="before")
    @classmethod
    def map_metadata(cls, data):
        if hasattr(data, "__dict__"):
            d = dict(data.__dict__)
            d["metadata"] = getattr(data, "metadata_", None)
            return d
        return data


# ── Feedback ──────────────────────────────────────────


class FeedbackCreate(BaseModel):
    """消息反馈请求"""

    rating: int = Field(..., ge=1, le=5, description="评分 1-5")
    comment: Optional[str] = Field(None, max_length=500)
