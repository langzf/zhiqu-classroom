"""
内容引擎 业务逻辑
──────────────────
教材 / 章节 / 知识点 CRUD 与向量搜索
"""

from __future__ import annotations

import re
from typing import Optional

import structlog
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from infrastructure.persistence.models import (
    Chapter,
    GeneratedResource,
    KnowledgePoint,
    KpEmbedding,
    StudentProfile,
    Textbook,
)
from infrastructure.persistence.models.base import generate_uuid7
from shared.exceptions import NotFoundError, ConflictError, BusinessError, ValidationError
from shared.logging import report_trace_event

logger = structlog.get_logger()


class ContentService:
    """内容引擎核心服务"""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ── 教材 ──────────────────────────────────────────

    async def create_textbook(self, data: dict) -> Textbook:
        tb = Textbook(**data)
        self.db.add(tb)
        await self.db.flush()
        await self.db.refresh(tb)
        logger.info("textbook_created", textbook_id=str(tb.id))
        return tb

    async def get_textbook(self, textbook_id: str, *, completed_only=False) -> Textbook:
        stmt = select(Textbook).options(noload(Textbook.chapters)).where(
            Textbook.id == textbook_id,
            Textbook.deleted_at.is_(None),
        )
        if completed_only:
            stmt = stmt.where(Textbook.parse_status == "completed")
        result = await self.db.execute(stmt)
        tb = result.scalar_one_or_none()
        if not tb:
            raise NotFoundError("textbook", textbook_id)
        return tb

    async def get_textbook_detail(self, textbook_id: str, *, completed_only=False) -> dict:
        """获取教材详情（含章节树）"""
        textbook = await self.get_textbook(textbook_id, completed_only=completed_only)
        chapters = await self._chapters(textbook_id)
        result = {
            "id": str(textbook.id),
            "title": textbook.title,
            "subject": textbook.subject,
            "grade_range": textbook.grade_range,
            "cover_url": textbook.cover_url,
            "source_file_url": textbook.source_file_url,
            "parse_status": textbook.parse_status,
            "created_at": textbook.created_at,
            "updated_at": textbook.updated_at,
            "chapters": chapters,
            "import_info": {key: (textbook.metadata_ or {}).get(key)
                            for key in ("parse_error", "chapter_count", "page_count")},
        }
        return result

    async def list_textbooks(
        self,
        subject: Optional[str] = None,
        grade_range: Optional[str] = None,
        parse_status: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Textbook], int]:
        base = select(Textbook).options(noload(Textbook.chapters)).where(Textbook.deleted_at.is_(None))
        if subject:
            base = base.where(Textbook.subject == subject)
        if grade_range:
            base = base.where(Textbook.grade_range == grade_range)
        if parse_status:
            base = base.where(Textbook.parse_status == parse_status)

        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.db.execute(count_stmt)).scalar() or 0

        items_stmt = (
            base.order_by(Textbook.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        result = await self.db.execute(items_stmt)
        return list(result.scalars().all()), total

    async def update_textbook(self, textbook_id: str, **kwargs) -> Textbook:
        tb = await self.get_textbook(textbook_id)
        for k, v in kwargs.items():
            if v is not None and hasattr(tb, k):
                setattr(tb, k, v)
        await self.db.flush()
        await self.db.refresh(tb)
        logger.info(
            "textbook_updated",
            textbook_id=textbook_id,
            fields=list(kwargs.keys()),
        )
        return tb

    async def delete_textbook(self, textbook_id: str) -> Textbook:
        from datetime import datetime, timezone

        tb = await self.get_textbook(textbook_id)
        tb.deleted_at = datetime.now(timezone.utc)
        await self.db.flush()
        await self.db.refresh(tb)
        logger.info("textbook_soft_deleted", textbook_id=textbook_id)
        return tb

    async def generate_resource(self, data) -> dict:
        """生成教学资源（MVP 阶段为 stub）"""
        logger.info("generate_resource_stub", data=str(data))
        return {"status": "queued", "message": "Resource generation is not yet implemented"}

    # ── 章节 ──────────────────────────────────────────

    async def get_chapter_tree(self, textbook_id: str, *, completed_only=False) -> list[Chapter]:
        """获取教材的章节树（一次性加载全部，前端构建树）"""
        await self.get_textbook(textbook_id, completed_only=completed_only)
        return await self._chapters(textbook_id)

    async def _chapters(self, textbook_id):
        stmt = (
            select(Chapter).options(noload(Chapter.knowledge_points))
            .where(
                Chapter.textbook_id == textbook_id,
            )
            .order_by(Chapter.sort_order)
        )
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def get_chapter(self, chapter_id: str) -> Chapter:
        stmt = select(Chapter).where(
            Chapter.id == chapter_id,
            Chapter.textbook.has(Textbook.deleted_at.is_(None)),
        )
        result = await self.db.execute(stmt)
        ch = result.scalar_one_or_none()
        if not ch:
            raise NotFoundError("chapter", chapter_id)
        return ch

    # ── 知识点 ────────────────────────────────────────

    async def list_knowledge_points(
        self,
        chapter_id: str,
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[list[KnowledgePoint], int]:
        base = select(KnowledgePoint).where(
            KnowledgePoint.chapter_id == chapter_id,
            KnowledgePoint.chapter.has(Chapter.textbook.has(
                Textbook.deleted_at.is_(None) & (Textbook.parse_status == 'completed'))),
        )
        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.db.execute(count_stmt)).scalar() or 0

        items_stmt = (
            base.order_by(KnowledgePoint.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        result = await self.db.execute(items_stmt)
        return list(result.scalars().all()), total

    async def get_knowledge_point(self, kp_id: str) -> KnowledgePoint:
        stmt = select(KnowledgePoint).where(
            KnowledgePoint.id == kp_id,
            KnowledgePoint.chapter.has(Chapter.textbook.has(Textbook.deleted_at.is_(None))),
        )
        result = await self.db.execute(stmt)
        kp = result.scalar_one_or_none()
        if not kp:
            raise NotFoundError("knowledge_point", kp_id)
        return kp

    async def suggest_points(self, chapter_id):
        """Generate an editable preview only, never publish model output directly."""
        from application.services import textbook_vision as vision
        from application.services.knowledge_review import chapter_points, failure_reason, resolve
        from infrastructure.external.llm_client import LLMClient

        chapter = await self.get_chapter(chapter_id)
        config = await resolve(self.db)
        ref = (await vision.sources(self.db, [chapter.id]))[chapter.id] if vision.enabled(config) else None
        if not ref and not (chapter.content_text or "").strip():
            raise BusinessError("本章没有可提取的正文，请选择子章节或手动添加")
        client = LLMClient.from_config(config)
        details = {"stage": "read"}
        try:
            source = {"chapter": chapter.title, "text": (chapter.content_text or "")[:10000]}
            points, _ = await chapter_points(client, source, ref, details, review=False)
            return points
        except Exception as exc:
            report_trace_event(level="error", message="textbook_suggestions_failed",
                               meta={"chapterId": str(chapter_id), "exceptionType": type(exc).__name__, **details})
            raise BusinessError(failure_reason(exc, details["stage"]), status_code=502) from None
        finally:
            await client.close()

    async def create_knowledge_point(self, data: dict) -> KnowledgePoint:
        chapter = await self.db.scalar(select(Chapter).where(
            Chapter.id == data["chapter_id"],
            Chapter.textbook.has(Textbook.deleted_at.is_(None) & (Textbook.parse_status == "completed")),
        ).with_for_update())
        if chapter is None:
            raise NotFoundError("章节")
        if await self.db.scalar(select(KnowledgePoint.id).where(
            KnowledgePoint.chapter_id == chapter.id, KnowledgePoint.title == data["title"],
        ).limit(1)):
            raise ConflictError("本章已有同名知识点")
        if "source_page" in (data.get("tags") or {}):
            from application.services import textbook_vision as vision
            ref = (await vision.sources(self.db, [chapter.id]))[chapter.id]
            page = data["tags"]["source_page"]
            if not ref or type(page) is not int or page not in await vision.read(ref):
                raise ValidationError("来源页不属于当前章节")
        kp = KnowledgePoint(**data)
        self.db.add(kp)
        await self.db.flush()
        await self.db.refresh(kp)
        logger.info(
            "knowledge_point_created",
            kp_id=str(kp.id),
            chapter_id=kp.chapter_id,
        )
        return kp

    async def correct_point(self, point_id, body):
        point = await self.get_knowledge_point(point_id)
        await self.db.scalar(select(Chapter.id).where(Chapter.id == point.chapter_id).with_for_update())
        await self.db.refresh(point)
        if await self.db.scalar(select(KnowledgePoint.id).where(
            KnowledgePoint.chapter_id == point.chapter_id, KnowledgePoint.title == body.title,
            KnowledgePoint.id != point.id,
        ).limit(1)):
            raise ConflictError("本章已有同名知识点")
        if point.title != body.title or point.description != body.description:
            await self.db.execute(delete(KpEmbedding).where(KpEmbedding.knowledge_point_id == point.id))
        point.title, point.description, point.difficulty = body.title, body.description, body.difficulty
        point.tags = {**(point.tags or {}), "审核": "人工订正"}
        await self.db.flush()
        report_trace_event(level="info", message="knowledge_point_corrected", meta={"pointId": str(point.id)})
        return point

    # ── 向量搜索 ──────────────────────────────────────

    async def search_knowledge_points(
        self,
        query_embedding: list[float],
        subject: Optional[str] = None,
        limit: int = 10,
        threshold: float = 0.7,
    ) -> list[dict]:
        """向量相似度搜索知识点"""
        # cosine distance
        distance = KpEmbedding.embedding.cosine_distance(query_embedding)

        stmt = (
            select(
                KpEmbedding.knowledge_point_id,
                KpEmbedding.chunk_text,
                distance.label("distance"),
            )
            .where(distance < (1 - threshold))
            .order_by(distance)
            .limit(limit)
        )

        # 可选按 subject 过滤（需要 join knowledge_points → chapters → textbooks）
        if subject:
            stmt = (
                stmt.join(
                    KnowledgePoint,
                    KpEmbedding.knowledge_point_id == KnowledgePoint.id,
                )
                .join(Chapter, KnowledgePoint.chapter_id == Chapter.id)
                .join(Textbook, Chapter.textbook_id == Textbook.id)
                .where(Textbook.subject == subject)
            )

        result = await self.db.execute(stmt)
        rows = result.all()
        return [
            {
                "knowledge_point_id": str(row.knowledge_point_id),
                "chunk_text": row.chunk_text,
                "similarity": round(1 - row.distance, 4),
            }
            for row in rows
        ]

    @staticmethod
    def visible_grade_ranges(grade):
        if not re.fullmatch(r"grade_([1-9]|1[0-2])", grade or ""):
            return []
        level = int(grade.split("_")[1])
        ranges = [f"grade_{a}-grade_{b}" for a in range(1, level+1) for b in range(level, 13)]
        return [grade, *ranges]

    async def exercise_topics(self, query):
        stmt = (
            select(KnowledgePoint.id, KnowledgePoint.title, Textbook.title.label("book"), Textbook.grade_range)
            .select_from(KnowledgePoint).join(Chapter, Chapter.id == KnowledgePoint.chapter_id)
            .join(Textbook, Textbook.id == Chapter.textbook_id)
            .where(Textbook.deleted_at.is_(None), Textbook.parse_status == "completed",
                   KnowledgePoint.title.icontains(query, autoescape=True))
            .order_by(KnowledgePoint.title, KnowledgePoint.id).limit(100)
        )
        return (await self.db.execute(stmt)).mappings().all()

    async def student_directory(self, student_id: str, query: str) -> list[dict] | None:
        """Restrict the pilot to an explicit grade and completed catalog entries."""
        grade = await self.db.scalar(select(StudentProfile.grade).where(StudentProfile.user_id == student_id))
        ranges = self.visible_grade_ranges(grade)
        if not ranges:
            return None
        stmt = (
            select(KnowledgePoint.id, KnowledgePoint.title, Chapter.title, Textbook.title)
            .select_from(KnowledgePoint)
            .join(Chapter, Chapter.id == KnowledgePoint.chapter_id)
            .join(Textbook, Textbook.id == Chapter.textbook_id)
            .where(
                Textbook.deleted_at.is_(None), Textbook.parse_status == "completed",
                Textbook.grade_range.in_(ranges),
                KnowledgePoint.title.icontains(query, autoescape=True),
            )
            .order_by(Textbook.id, Chapter.sort_order, KnowledgePoint.id)
            .limit(5)
        )
        return [{"id": str(k), "title": title, "chapter": chapter, "book": book}
                for k, title, chapter, book in await self.db.execute(stmt)]

    async def search_knowledge_points_by_query(self, body) -> list[dict]:
        """文本模糊搜索知识点（MVP fallback，后续升级为向量搜索）"""
        query = getattr(body, "query", "") or ""
        subject = getattr(body, "subject", None)
        limit = getattr(body, "limit", 10) or 10

        stmt = (select(KnowledgePoint).join(Chapter).join(Textbook)
                .where(Textbook.deleted_at.is_(None), Textbook.parse_status == "completed",
                       KnowledgePoint.title.icontains(query, autoescape=True)))
        if subject:
            stmt = stmt.where(Textbook.subject == subject)
        stmt = stmt.limit(limit)
        result = await self.db.execute(stmt)
        rows = result.scalars().all()
        return [
            {
                "id": str(kp.id),
                "title": kp.title,
                "chapter_id": str(kp.chapter_id),
                "difficulty": kp.difficulty,
            }
            for kp in rows
        ]

    # ── 生成资源查询 ──────────────────────────────────

    async def exercise_library(self, *, page, page_size, exercise_type, textbook_id, chapter_id,
                               knowledge_point_id, difficulty, query, since, until, batch_id, order):
        resource = GeneratedResource
        content = resource.content_json
        kind = content["exercise_type"].astext
        base = (select(resource, Textbook.id.label("textbook_id"), Textbook.title.label("book"),
                       Textbook.grade_range, Textbook.subject, Chapter.id.label("chapter_id"),
                       Chapter.title.label("chapter"), KnowledgePoint.title.label("knowledge_point"))
                .select_from(resource)
                .join(KnowledgePoint, KnowledgePoint.id == resource.knowledge_point_id)
                .join(Chapter, Chapter.id == KnowledgePoint.chapter_id)
                .join(Textbook, Textbook.id == Chapter.textbook_id)
                .where(Textbook.deleted_at.is_(None), resource.resource_type == "exercise"))
        for column, value in ((Textbook.id, textbook_id), (Chapter.id, chapter_id),
                              (KnowledgePoint.id, knowledge_point_id)):
            if value is not None:
                base = base.where(column == value)
        if batch_id:
            base = base.where(content["batch_id"].astext == str(batch_id))
        if difficulty:
            base = base.where(content["difficulty"].astext == str(difficulty))
        if since:
            base = base.where(resource.created_at >= since)
        if until:
            base = base.where(resource.created_at < until)
        if query.strip():
            base = base.where(
                func.coalesce(content["question"].astext, resource.title).icontains(query.strip(), autoescape=True)
                | KnowledgePoint.title.icontains(query.strip(), autoescape=True)
            )

        # Facet counts use every matching page and exclude only the active type tab.
        grouped = base.with_only_columns(kind, func.count(), maintain_column_froms=True).group_by(kind)
        counts = {key or "unknown": count for key, count in await self.db.execute(grouped)}
        if exercise_type:
            base = base.where(kind == exercise_type)
        total = counts.get(exercise_type, 0) if exercise_type else sum(counts.values())
        sort = (resource.created_at.asc(), resource.id.asc()) if order == "oldest" else (
            resource.created_at.desc(), resource.id.desc())
        rows = await self.db.execute(base.order_by(*sort).offset((page - 1) * page_size).limit(page_size))
        return rows.all(), total, counts

    # ── 上传目录 ──────────────────────────────────────

    async def upload_toc(self, textbook_id: str, chapters: list[dict]) -> list:
        """批量创建/替换教材章节目录

        chapters: [{title, sort_order, parent_id?, children?}]
        """
        textbook = await self.get_textbook(textbook_id)
        if not textbook:
            raise NotFoundError("textbook", textbook_id)

        created = []

        async def _create_chapter(data: dict, parent_id=None):
            children_data = data.pop("children", [])
            chapter = Chapter(
                id=str(generate_uuid7()),
                textbook_id=textbook_id,
                parent_id=parent_id,
                title=data.get("title", ""),
                sort_order=data.get("sort_order", 0),
            )
            self.db.add(chapter)
            await self.db.flush()
            created.append(chapter)
            for child in children_data:
                await _create_chapter(child, parent_id=str(chapter.id))

        for ch in chapters:
            await _create_chapter(ch)

        await self.db.flush()
        logger.info(
            "toc_uploaded",
            textbook_id=textbook_id,
            chapter_count=len(created),
        )
        return created
