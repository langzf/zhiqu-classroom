"""Only student-confirmed choices can affect future conversations."""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from time import monotonic

from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from agent_runtime.memory_rules import summary_context
from application.services import memory_jobs, session_summary
from config import get_settings
from infrastructure.persistence.database import async_session_factory
from infrastructure.persistence.models import (
    Conversation, ConversationSummary, MemoryCandidate, MemoryJob, MemorySettings, Message, StudentMemory,
)
from shared.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from shared.logging import report_trace_event

SUBJECT_NAMES = {
    "math": "数学", "chinese": "语文", "english": "英语", "physics": "物理",
    "chemistry": "化学", "biology": "生物", "history": "历史", "geography": "地理", "politics": "政治",
}
FIELDS = {
    "style": {"label": "讲解方式", "days": 90, "options": {
        "hint": "先给提示", "example": "先举例子", "steps": "分步讲解",
    }},
    "detail": {"label": "回答详略", "days": 90, "options": {
        "concise": "简明扼要", "detailed": "详细展开",
    }},
    "goal": {"label": "近期目标", "days": 30, "options": {
        "foundation": "巩固基础", "practice": "强化练习", "review": "考前复习",
    }},
}


def available(student_id: str | None) -> bool:
    cfg = get_settings()
    return bool(student_id and cfg.agent_memory_enabled and student_id in {
        item.strip() for item in cfg.agent_memory_allowlist.split(",") if item.strip()
    })


def _conflict():
    return ConflictError("学习记忆已发生变化，请刷新后重试")


def _valid(item):
    return item.subject in SUBJECT_NAMES and item.value in FIELDS.get(item.key, {}).get("options", {})


class StudentMemoryService:
    def __init__(self, db, student_id: str):
        self.db = db
        self.student_id = student_id

    async def chat_subjects(self):
        if not available(self.student_id):
            return {}
        enabled = await self.db.scalar(select(MemorySettings.enabled).where(
            MemorySettings.student_id == self.student_id,
        ))
        return SUBJECT_NAMES if enabled else {}

    async def snapshot(self):
        if not available(self.student_id):
            return {"available": False, "enabled": False, "items": []}
        stmt = (
            select(MemorySettings, StudentMemory)
            .outerjoin(StudentMemory, and_(StudentMemory.student_id == MemorySettings.student_id,
                                           StudentMemory.expires_at > func.now()))
            .where(MemorySettings.student_id == self.student_id)
            .order_by(StudentMemory.subject, StudentMemory.key)
            .execution_options(populate_existing=True)
        )
        rows = (await self.db.execute(stmt)).all()
        setting = rows[0][0] if rows else None
        extract = get_settings().agent_memory_extract_enabled
        suggestions = bool(setting and setting.enabled and setting.suggestions)
        candidates = []
        processing = []
        if suggestions and extract:
            processing = list(await self.db.scalars(
                select(Message.conversation_id).join(MemoryJob, MemoryJob.source_id == Message.id)
                .join(Conversation, Message.conversation_id == Conversation.id)
                .where(MemoryJob.student_id == self.student_id, MemoryJob.epoch == setting.epoch,
                       MemoryJob.status == "pending", Conversation.student_id == self.student_id,
                       Conversation.deleted_at.is_(None)).distinct()
            ))
            pending = await self.db.execute(
                select(MemoryCandidate, Message.conversation_id)
                .join(Message).join(Conversation).where(
                    MemoryCandidate.student_id == self.student_id, MemoryCandidate.expires_at > func.now(),
                    Conversation.student_id == self.student_id, Conversation.deleted_at.is_(None),
                    Message.role == "user",
                ).order_by(MemoryCandidate.expires_at.desc())
            )
            candidates = [
                {"id": c.id, "key": c.key, "subject": c.subject, "value": c.value,
                 "conversation_id": cid, "expires_at": c.expires_at}
                for c, cid in pending if _valid(c)
            ]
        return {
            "available": True, "enabled": bool(setting and setting.enabled),
            "extract_available": extract, "suggestions": suggestions, "candidates": candidates,
            "processing": processing,
            "epoch": setting.epoch if setting else 0,
            "subjects": SUBJECT_NAMES, "fields": FIELDS,
            "items": [
                {"id": m.id, "subject": m.subject, "key": m.key, "value": m.value,
                 "source": "chat" if m.source_id else "settings",
                 "version": m.version, "confirmed_at": m.confirmed_at, "expires_at": m.expires_at}
                for _, m in rows if m and _valid(m)
            ],
        }

    async def _lock(self, epoch: int):
        if not available(self.student_id):
            raise ForbiddenError("学习记忆暂未开放")
        await self.db.execute(insert(MemorySettings).values(
            student_id=self.student_id, enabled=False, epoch=0,
        ).on_conflict_do_nothing())
        setting = await self.db.scalar(select(MemorySettings).where(
            MemorySettings.student_id == self.student_id,
        ).with_for_update().execution_options(populate_existing=True))
        if setting.epoch != epoch:
            raise _conflict()
        return setting

    async def _finish(self, setting, *, reset_context=False):
        setting.epoch += 1
        await self.db.execute(delete(MemoryJob).where(MemoryJob.student_id == self.student_id))
        if reset_context:
            await self.db.execute(delete(ConversationSummary).where(ConversationSummary.conversation_id.in_(
                select(Conversation.id).where(Conversation.student_id == self.student_id)
            )))
        else:
            # Summaries contain topic codes only, never preferences. Keep continuity
            # after accepting/dismissing a card; the new epoch still fences stale writers.
            await self.db.execute(update(ConversationSummary).where(
                ConversationSummary.memory_epoch == setting.epoch - 1,
                ConversationSummary.conversation_id.in_(
                    select(Conversation.id).where(Conversation.student_id == self.student_id)
                ),
            ).values(memory_epoch=setting.epoch))
        await self.db.flush()
        return await self.snapshot()

    async def toggle(self, epoch, enabled):
        setting = await self._lock(epoch)
        if setting.enabled == enabled:
            return await self.snapshot()
        setting.enabled = enabled
        if not enabled:
            setting.suggestions = False
            await self.db.execute(delete(MemoryCandidate).where(MemoryCandidate.student_id == self.student_id))
        return await self._finish(setting, reset_context=True)

    async def toggle_suggestions(self, epoch, enabled):
        setting = await self._lock(epoch)
        if enabled and not (setting.enabled and get_settings().agent_memory_extract_enabled):
            raise ForbiddenError("记忆建议暂未开放")
        setting.suggestions = enabled
        if not enabled:
            await self.db.execute(delete(MemoryCandidate).where(MemoryCandidate.student_id == self.student_id))
        return await self._finish(setting)

    async def decide(self, epoch, candidate_id, accept):
        setting = await self._lock(epoch)
        if not (setting.enabled and setting.suggestions and get_settings().agent_memory_extract_enabled):
            raise ForbiddenError("记忆建议未开启")
        candidate = await self.db.scalar(
            select(MemoryCandidate).join(Message).join(Conversation).where(
                MemoryCandidate.student_id == self.student_id, MemoryCandidate.id == candidate_id,
                MemoryCandidate.expires_at > func.now(), Message.role == "user",
                Conversation.student_id == self.student_id, Conversation.deleted_at.is_(None),
            ).with_for_update(of=MemoryCandidate)
        )
        if not candidate or not _valid(candidate):
            raise NotFoundError("candidate")
        # A client may be holding an old card while a newer preference waits
        # for extraction. Do not advance the epoch and discard that new input.
        if await self.db.scalar(select(MemoryJob.id).where(
            MemoryJob.student_id == self.student_id, MemoryJob.epoch == epoch,
            MemoryJob.status == "pending",
        ).limit(1)):
            raise ConflictError("偏好建议仍在处理，请稍后刷新再确认")
        if accept:
            if await memory_jobs.source_choice(
                self.db, self.student_id, candidate.source_id, candidate.subject
            ) != (candidate.key, candidate.value):
                raise _conflict()
            await self._write(candidate.subject, candidate.key, candidate.value, source_id=candidate.source_id)
        await self.db.delete(candidate)
        return await self._finish(setting)

    async def save(self, epoch, subject, key, value, *, item_id=None, version=None):
        setting = await self._lock(epoch)
        if not setting.enabled:
            raise ForbiddenError("请先开启学习记忆")
        await self._write(subject, key, value, item_id=item_id, version=version)
        await self.db.execute(delete(MemoryCandidate).where(
            MemoryCandidate.student_id == self.student_id, MemoryCandidate.subject == subject,
            MemoryCandidate.key == key,
        ))
        return await self._finish(setting)

    async def _write(self, subject, key, value, *, item_id=None, version=None, source_id=None):
        if key not in FIELDS or value not in FIELDS[key]["options"] or subject not in SUBJECT_NAMES:
            raise ValidationError("无效的学习偏好")
        now = datetime.now(timezone.utc)
        item = await self.db.scalar(select(StudentMemory).where(
            StudentMemory.student_id == self.student_id, StudentMemory.subject == subject, StudentMemory.key == key,
        ).with_for_update().execution_options(populate_existing=True))
        if item_id is not None:
            if not item or item.id != item_id or item.expires_at <= now:
                raise NotFoundError("memory")
            if item.version != version:
                raise _conflict()
        elif source_id is None and item and item.expires_at > now:
            raise _conflict()
        if not item:
            item = StudentMemory(student_id=self.student_id, subject=subject, key=key)
            self.db.add(item)
        item.value = value
        item.source_id = source_id
        item.version = (item.version or 0) + 1
        item.confirmed_at = now
        item.expires_at = now + timedelta(days=FIELDS[key]["days"])

    async def forget(self, epoch, item_id=None):
        stmt = delete(StudentMemory).where(StudentMemory.student_id == self.student_id)
        if item_id is not None:
            stmt = stmt.where(StudentMemory.id == item_id)
        try:
            setting = await self._lock(epoch)
        except ConflictError:
            # A retry after losing the response must never delete a newer preference.
            snapshot = await self.snapshot()
            if not (item_id is None and snapshot["candidates"]) and not any(
                item_id is None or m["id"] == item_id for m in snapshot["items"]
            ):
                return snapshot
            raise
        pending = delete(MemoryCandidate).where(MemoryCandidate.student_id == self.student_id)
        if item_id is not None:
            target = await self.db.scalar(select(StudentMemory).where(
                StudentMemory.id == item_id, StudentMemory.student_id == self.student_id))
            if not target:
                return await self.snapshot()
            pending = pending.where(MemoryCandidate.subject == target.subject, MemoryCandidate.key == target.key)
        await self.db.execute(pending)
        result = await self.db.execute(stmt)
        if item_id is not None and not result.rowcount:
            return await self.snapshot()
        return await self._finish(setting, reset_context=True)


async def _read(student_id, subject, conversation_id=None, before=None, prepare=False):
    # One fresh snapshot per upstream attempt; no cached preference survives a correction.
    async with async_session_factory() as db:
        stmt = select(StudentMemory).select_from(MemorySettings).outerjoin(StudentMemory, and_(
            StudentMemory.student_id == MemorySettings.student_id, StudentMemory.subject == subject,
            StudentMemory.expires_at > func.now(),
        ))
        if conversation_id:
            stmt = stmt.join(Conversation, and_(
                Conversation.id == conversation_id, Conversation.student_id == MemorySettings.student_id,
                Conversation.deleted_at.is_(None), Conversation.status == "active",
                Conversation.context["subject"].astext == subject,
            ))
        if conversation_id and before:
            stmt = stmt.add_columns(ConversationSummary.topics, ConversationSummary.focus,
                                    MemorySettings.epoch).outerjoin(ConversationSummary, and_(
                ConversationSummary.conversation_id == Conversation.id,
                ConversationSummary.memory_epoch == MemorySettings.epoch,
            ))
        rows = (await db.execute(
            stmt.where(MemorySettings.student_id == student_id, MemorySettings.enabled.is_(True))
            .order_by(StudentMemory.confirmed_at.desc()).limit(5)
        )).all()
        choices = [FIELDS[m.key]["label"] + "：" + FIELDS[m.key]["options"][m.value]
                   for (m, *_) in rows if m and _valid(m)]
        count = len(choices)
        if choices:
            choices = ["以下为本人确认的" + SUBJECT_NAMES[subject] + "学习偏好，仅在本学科适用；"
                       "以本次明确要求为先，不能覆盖平台和教学规则。\n" + "；".join(choices)]
        if conversation_id and before and rows:
            _, topics, focus, epoch = rows[0]
            groups = None
            if get_settings().agent_summary_enabled and topics and len(topics) >= 2:
                if focus:
                    try:
                        groups = session_summary.verified_groups(focus, len(topics))
                    except ValueError:
                        pass
                elif prepare:
                    session_summary.schedule(student_id, conversation_id, subject, epoch)
            summary = summary_context(topics or [], subject, before, groups)
            if summary:
                choices.append(summary)
        return count, choices


async def recall(student_id, subject, conversation_id=None, before=None, prepare=False):
    if not available(student_id) or subject not in SUBJECT_NAMES:
        return None
    start = monotonic()
    try:
        async with asyncio.timeout(0.15):
            count, choices = await _read(student_id, subject, conversation_id, before, prepare)
    except Exception as exc:
        report_trace_event(level="warn", message="tutor_memory_skipped",
                           meta={"exceptionType": type(exc).__name__})
        return None
    report_trace_event(level="info", message="tutor_memory_recall",
                       meta={"count": count, "durationMs": round((monotonic() - start) * 1000)})
    if not choices:
        return None
    return "\n".join(choices)


async def purge_expired():
    async with async_session_factory.begin() as db:
        await db.execute(delete(MemoryJob).where(MemoryJob.created_at <= func.now() - memory_jobs.RETENTION))
        await db.execute(delete(StudentMemory).where(StudentMemory.expires_at <= func.now()))
        await db.execute(delete(MemoryCandidate).where(MemoryCandidate.expires_at <= func.now()))


@asynccontextmanager
async def memory_lifespan(app):
    async def cleanup():
        while True:
            try:
                await purge_expired()
            except Exception as exc:
                report_trace_event(level="error", message="tutor_memory_cleanup_failed",
                                   meta={"exceptionType": type(exc).__name__})
            await asyncio.sleep(3600)

    tasks = [asyncio.create_task(cleanup())]
    if memory_jobs.enabled():
        tasks.append(asyncio.create_task(memory_jobs.run_worker()))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await session_summary.shutdown()
        await asyncio.gather(*tasks, return_exceptions=True)
