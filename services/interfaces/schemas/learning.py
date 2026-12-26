"""
Learning schemas（合并 learning_orchestrator + learning_core）
──────────────────────────────────────────────────────────────
任务编排：Task / TaskItem / Progress
学习核心：LearningTask / StudySession / MasteryRecord
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID
from typing import Annotated, Optional

from pydantic import AliasPath, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from interfaces.schemas.base import OrmBase


# ══════════════════════════════════════════════════════
#  Learning Orchestrator — 任务编排
# ══════════════════════════════════════════════════════


# ── Task ──────────────────────────────────────────────


class TaskItemCreate(BaseModel):
    """创建任务子项"""

    item_type: str = Field(
        ..., description="类型: game|video_script|quiz|reading|ai_chat"
    )
    resource_id: Optional[str] = None
    knowledge_point_id: Optional[str] = None
    title: str = Field(..., max_length=200)
    config: Optional[dict] = None
    sort_order: int = 0


class TaskItemUpdate(BaseModel):
    """更新任务子项（部分更新）"""

    item_type: Optional[str] = None
    resource_id: Optional[str] = None
    knowledge_point_id: Optional[str] = None
    title: Optional[str] = Field(None, max_length=200)
    config: Optional[dict] = None
    sort_order: Optional[int] = None


class TaskCreate(BaseModel):
    """创建学习任务（🛡️ admin）"""

    title: str = Field(..., max_length=200)
    description: Optional[str] = None
    task_type: str = Field(
        default="homework",
        description="类型: homework|review|practice|exploration",
    )
    subject: Optional[str] = None
    grade_range: Optional[str] = None
    publish_at: Optional[datetime] = None
    deadline: Optional[datetime] = None
    config: Optional[dict] = None
    items: list[TaskItemCreate] = Field(default_factory=list)


class TaskUpdate(BaseModel):
    """更新学习任务（部分更新，🛡️ admin）"""

    title: Optional[str] = Field(None, max_length=200)
    description: Optional[str] = None
    task_type: Optional[str] = None
    subject: Optional[str] = None
    grade_range: Optional[str] = None
    publish_at: Optional[datetime] = None
    deadline: Optional[datetime] = None
    config: Optional[dict] = None
    status: Optional[str] = Field(None, description="draft|published|archived")


class TaskItemOut(OrmBase):
    """任务子项响应"""

    id: UUID
    task_id: str
    item_type: str
    resource_id: Optional[str]
    knowledge_point_id: Optional[str]
    title: str
    config: Optional[dict]
    sort_order: int


class TaskOut(OrmBase):
    """任务响应（列表用，不含子项）"""

    id: UUID
    title: str
    description: Optional[str]
    task_type: str
    status: str
    created_by: str
    subject: Optional[str]
    grade_range: Optional[str]
    publish_at: Optional[datetime]
    deadline: Optional[datetime]
    config: Optional[dict]
    created_at: datetime
    updated_at: datetime


class TaskDetail(TaskOut):
    """任务详情（含子项列表）"""

    items: list[TaskItemOut] = []


# ── Progress ──────────────────────────────────────────


class ProgressStart(BaseModel):
    """学生开始任务"""

    pass  # task_id 从路径获取，student_id 从 JWT 获取


class ProgressItemSubmit(BaseModel):
    """提交单个子项完成结果"""

    item_id: str
    score: Optional[int] = Field(None, ge=0, le=100)
    answer_data: Optional[dict] = None


class ProgressSubmit(BaseModel):
    """提交任务完成"""

    item_results: list[ProgressItemSubmit] = Field(default_factory=list)


class ProgressOut(OrmBase):
    """任务进度响应"""

    id: UUID
    task_id: str
    student_id: str
    status: str
    score: Optional[int]
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    item_progress: Optional[dict]
    created_at: datetime
    updated_at: datetime


# ══════════════════════════════════════════════════════
#  Learning Core — 学习核心
# ══════════════════════════════════════════════════════


# ── LearningTask ──────────────────────────────────────


class ChoiceReview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    student_id: UUID
    knowledge_point_id: UUID
    question: str = Field(min_length=1, max_length=500)
    options: list[Annotated[str, StringConstraints(min_length=1, max_length=200)]] = Field(min_length=2, max_length=6)
    correct_index: int = Field(strict=True, ge=0, le=5)
    explanation: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def valid_options(self):
        if len(set(self.options)) != len(self.options) or self.correct_index >= len(self.options):
            raise ValueError("选项不得重复，且必须指定一个有效答案")
        return self


class ChoiceSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selected_index: int = Field(strict=True, ge=0, le=5)


class LearningTaskCreate(OrmBase):
    """创建学习任务"""

    student_id: UUID
    knowledge_point_id: UUID
    task_type: str = Field(default="exercise", description="exercise|reading|review")
    source_resource_id: Optional[UUID] = None
    due_date: Optional[datetime] = None


class LearningTaskUpdate(OrmBase):
    """更新学习任务"""

    status: Optional[str] = None
    score: Optional[int] = Field(None, ge=0, le=100)
    answer_snapshot: Optional[dict] = None


class LearningTaskOut(OrmBase):
    """学习任务响应"""

    id: UUID
    student_id: UUID
    title: str
    knowledge_point_id: Optional[UUID] = Field(None, validation_alias=AliasPath("knowledge_point_ids", 0))
    task_type: str
    status: str
    source_resource_id: Optional[UUID] = Field(None, validation_alias=AliasPath("config", "source_resource_id"))
    score: Optional[int] = Field(None, validation_alias=AliasPath("config", "score"))
    score_source: Optional[str] = Field(None, validation_alias=AliasPath("config", "score_source"))
    submitted_at: Optional[datetime] = None
    answer_snapshot: Optional[dict] = Field(None, validation_alias=AliasPath("config", "answer_snapshot"))
    due_date: Optional[datetime] = Field(validation_alias="deadline")
    completed_at: Optional[datetime] = Field(None, validation_alias=AliasPath("config", "completed_at"))
    created_at: datetime
    updated_at: datetime


# ── MasteryRecord ─────────────────────────────────────


class MasteryRecordOut(OrmBase):
    """掌握度记录"""

    id: UUID
    student_id: UUID
    knowledge_point_id: UUID
    mastery_level: float
    attempt_count: int
    last_attempt_at: Optional[datetime] = Field(validation_alias="last_practiced_at")
    created_at: datetime
    updated_at: datetime


# ── StudySession ──────────────────────────────────────


class StudySessionCreate(OrmBase):
    """创建学习会话"""

    student_id: Optional[UUID] = None
    knowledge_point_id: Optional[UUID] = None
    session_type: str = Field("exercise", max_length=30)


class StudySessionOut(OrmBase):
    """学习会话响应"""

    id: UUID
    student_id: UUID
    knowledge_point_id: Optional[UUID] = Field(None, validation_alias=AliasPath("summary", "knowledge_point_id"))
    session_type: str = Field(validation_alias="activity_type")
    duration_seconds: Optional[int]
    events: Optional[list] = Field(None, validation_alias=AliasPath("summary", "events"))
    created_at: datetime
    updated_at: datetime
