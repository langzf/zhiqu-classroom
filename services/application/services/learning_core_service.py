"""
学习核心服务
─────────────────────
学习任务 CRUD、掌握度更新、学习会话记录。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.exceptions import NotFoundError, ValidationError
from infrastructure.persistence.models import Chapter, KnowledgePoint, StudentProfile, Textbook, User
from application.services.content_service import ContentService

from infrastructure.persistence.models.learning import (
    LearningTask,
    MasteryRecord,
    StudySession,
)

logger = structlog.get_logger(__name__)

TASK_STATUSES = ("pending", "in_progress", "completed", "expired")
TASK_TYPES = ("exercise", "reading", "review")


class LearningCoreService:
    """学习核心服务（学生侧学习任务、掌握度、会话）"""

    def __init__(self, db: AsyncSession):
        self.db = db

    # ── LearningTask ──────────────────────────────────

    async def create_task(
        self,
        student_id: str,
        knowledge_point_id: str,
        task_type: str = "exercise",
        source_resource_id: Optional[str] = None,
        due_date: Optional[datetime] = None,
    ) -> LearningTask:
        if task_type not in TASK_TYPES:
            raise ValidationError(f"Invalid task_type: {task_type}")

        task = LearningTask(
            student_id=str(student_id),
            title={"exercise": "知识点练习", "reading": "阅读", "review": "复习"}[task_type],
            knowledge_point_ids=[str(knowledge_point_id)],
            task_type=task_type,
            config={"source_resource_id": str(source_resource_id)} if source_resource_id else {},
            deadline=due_date,
        )
        self.db.add(task)
        await self.db.flush()
        await self.db.refresh(task)
        return task

    async def get_task(self, task_id: str, *, student_id: str | None = None) -> LearningTask:
        stmt = select(LearningTask).where(
            LearningTask.id == task_id,
            LearningTask.deleted_at.is_(None),
        )
        if student_id is not None:
            stmt = stmt.where(LearningTask.student_id == student_id)
        result = await self.db.execute(stmt.with_for_update())
        task = result.scalar_one_or_none()
        if not task:
            raise NotFoundError("学习任务不存在")
        return task

    async def list_tasks(
        self,
        student_id: str | None,
        status: Optional[str] = None,
        task_type: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[LearningTask], int]:
        base = select(LearningTask).where(LearningTask.deleted_at.is_(None))
        if student_id is not None:
            base = base.where(LearningTask.student_id == student_id)
        if status:
            base = base.where(LearningTask.status == status)
        if task_type:
            base = base.where(LearningTask.task_type == task_type)

        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.db.execute(count_stmt)).scalar() or 0

        items_stmt = (
            base.order_by(LearningTask.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        items = list((await self.db.execute(items_stmt)).scalars().all())
        return items, total

    async def update_task(self, task_id: str, **kwargs) -> LearningTask:
        task = await self.get_task(task_id)

        # 状态流转校验
        new_status = kwargs.get("status")
        if new_status:
            if new_status not in TASK_STATUSES:
                raise ValidationError(f"Invalid status: {new_status}")
            if task.status == "completed":
                raise ValidationError("已完成任务不可修改状态")

            task.status = new_status
        if new_status == "completed":
            kwargs["completed_at"] = datetime.now(timezone.utc).isoformat()
        if "score" in kwargs:
            kwargs["score_source"] = "admin"
        task.config = {**(task.config or {}), **{
            k: v for k, v in kwargs.items()
            if k in {"completed_at", "score", "score_source", "answer_snapshot"}
        }}
        await self.db.flush()
        await self.db.refresh(task)
        return task

    async def submit_task(
        self, task_id: str, *, student_id: str, score: int | None,
        answer_snapshot: Optional[dict] = None,
    ) -> LearningTask:
        task = await self.get_task(task_id, student_id=student_id)
        if task.status not in ("pending", "in_progress"):
            raise ValidationError("当前任务不可提交")
        task.status = "completed"
        task.submitted_at = datetime.now(timezone.utc)
        task.config = {
            **(task.config or {}),
            "score": score,
            "score_source": "self_reported",
            "answer_snapshot": answer_snapshot,
            "completed_at": task.submitted_at.isoformat(),
        }
        await self.db.flush()
        await self.db.refresh(task)

        return task

    # ── MasteryRecord ─────────────────────────────────

    async def get_mastery(
        self, student_id: str, knowledge_point_id: str
    ) -> Optional[MasteryRecord]:
        stmt = select(MasteryRecord).where(
            MasteryRecord.student_id == student_id,
            MasteryRecord.knowledge_point_id == knowledge_point_id,
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def list_mastery(
        self,
        student_id: str,
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[list[MasteryRecord], int]:
        base = select(MasteryRecord).where(
            MasteryRecord.student_id == student_id,
        )
        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.db.execute(count_stmt)).scalar() or 0

        items_stmt = (
            base.order_by(MasteryRecord.mastery_level.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        items = list((await self.db.execute(items_stmt)).scalars().all())
        return items, total

    async def _update_mastery(
        self,
        student_id: str,
        knowledge_point_id: str,
        score: int,
    ):
        """根据任务得分更新掌握度（简单加权平均）"""
        record = await self.get_mastery(student_id, knowledge_point_id)
        new_level = score / 100.0

        if record:
            # 加权平均：历史占 0.7，新得分占 0.3
            record.mastery_level = round(
                record.mastery_level * 0.7 + new_level * 0.3, 4
            )
            record.attempt_count += 1
            record.last_practiced_at = datetime.now(timezone.utc)
        else:
            record = MasteryRecord(
                student_id=student_id,
                knowledge_point_id=knowledge_point_id,
                mastery_level=round(new_level, 4),
                attempt_count=1,
                last_practiced_at=datetime.now(timezone.utc),
            )
            self.db.add(record)

        await self.db.flush()
        await self.db.refresh(record)
        return record

    # ── StudySession ──────────────────────────────────

    async def create_study_session(
        self,
        student_id: str,
        knowledge_point_id: Optional[str] = None,
        session_type: str = "exercise",
    ) -> StudySession:
        session = StudySession(
            student_id=student_id,
            summary={"knowledge_point_id": str(knowledge_point_id) if knowledge_point_id else None},
            activity_type=session_type,
            duration_seconds=0,
        )
        self.db.add(session)
        await self.db.flush()
        await self.db.refresh(session)
        return session

    async def update_study_session(
        self,
        session_id: str,
        duration_seconds: Optional[int] = None,
        events: Optional[list] = None,
    ) -> StudySession:
        stmt = select(StudySession).where(StudySession.id == session_id)
        result = await self.db.execute(stmt)
        session = result.scalar_one_or_none()
        if not session:
            raise NotFoundError("学习会话不存在")

        if duration_seconds is not None:
            session.duration_seconds = duration_seconds
        if events is not None:
            session.summary = {**(session.summary or {}), "events": events}

        await self.db.flush()
        await self.db.refresh(session)
        return session

    async def list_study_sessions(
        self,
        student_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[StudySession], int]:
        base = select(StudySession).where(
            StudySession.student_id == student_id,
        )
        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.db.execute(count_stmt)).scalar() or 0

        items_stmt = (
            base.order_by(StudySession.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        items = list((await self.db.execute(items_stmt)).scalars().all())
        return items, total

    # ── 统计 ──────────────────────────────────────────

    async def personal_task_counts(self, student_id: str) -> tuple[int, int]:
        stmt = select(
            func.count(),
            func.count().filter(LearningTask.status == "completed"),
        ).select_from(LearningTask).where(
            LearningTask.student_id == student_id, LearningTask.deleted_at.is_(None),
        )
        total, completed = (await self.db.execute(stmt)).one()
        return total, completed

    async def practice_profile(self, student_id):
        return (await self.db.execute(
            select(StudentProfile.grade, StudentProfile.time_zone)
            .join(User, User.id == StudentProfile.user_id)
            .where(User.id == student_id, User.role == "student", User.is_active.is_(True),
                   User.deleted_at.is_(None))
        )).one_or_none()

    async def practice_records(self, student_id, grade, subjects, start, end):
        ranges = ContentService.visible_grade_ranges(grade)
        if not ranges:
            return None
        # Match one exact knowledge point. Malformed legacy JSON must neither
        # break the query nor duplicate a submission across multiple topics.
        task = LearningTask
        stmt = (
            select(task.id, task.submitted_at, KnowledgePoint.title, func.count().over().label("total"))
            .select_from(task)
            .join(KnowledgePoint, task.knowledge_point_ids == func.jsonb_build_array(KnowledgePoint.id))
            .join(Chapter, Chapter.id == KnowledgePoint.chapter_id)
            .join(Textbook, Textbook.id == Chapter.textbook_id)
            .where(task.student_id == student_id, task.deleted_at.is_(None), task.task_type == "exercise",
                   task.status == "completed", task.submitted_at >= start, task.submitted_at < end,
                   task.subject.is_(None) | task.subject.in_(subjects),
                   Textbook.subject.in_(subjects), Textbook.deleted_at.is_(None),
                   Textbook.parse_status == "completed", Textbook.grade_range.in_(ranges))
            .order_by(task.submitted_at.desc(), task.id.desc()).limit(5)
        )
        return (await self.db.execute(stmt)).all()

    async def get_student_progress(self, student_id: str) -> dict:
        total_tasks, completed_tasks = await self.personal_task_counts(student_id)
        # 掌握度统计
        mastery_count = (
            await self.db.execute(
                select(func.count()).where(
                    MasteryRecord.student_id == student_id,
                )
            )
        ).scalar() or 0

        avg_mastery = (
            await self.db.execute(
                select(func.avg(MasteryRecord.mastery_level)).where(
                    MasteryRecord.student_id == student_id,
                )
            )
        ).scalar()

        return {
            "total_tasks": total_tasks,
            "completed_tasks": completed_tasks,
            "completion_rate": round(completed_tasks / total_tasks, 4) if total_tasks else 0,
            "avg_score": None,  # No validated scoring source yet.
            "knowledge_points_touched": mastery_count,
            "avg_mastery": round(float(avg_mastery), 4) if avg_mastery is not None else None,
        }
