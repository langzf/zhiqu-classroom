"""Student-confirmed choices; no automatic extraction or free-form prompt fragments."""
import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta, timezone
from time import monotonic

from sqlalchemy import and_, delete, func, select
from sqlalchemy.dialects.postgresql import insert

from config import get_settings
from infrastructure.persistence.database import async_session_factory
from infrastructure.persistence.models.memory import MemorySettings, StudentMemory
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
        return {
            "available": True, "enabled": bool(setting and setting.enabled),
            "epoch": setting.epoch if setting else 0,
            "subjects": SUBJECT_NAMES, "fields": FIELDS,
            "items": [
                {"id": m.id, "subject": m.subject, "key": m.key, "value": m.value,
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

    async def _finish(self, setting):
        setting.epoch += 1
        await self.db.flush()
        return await self.snapshot()

    async def toggle(self, epoch, enabled):
        setting = await self._lock(epoch)
        if setting.enabled == enabled:
            return await self.snapshot()
        setting.enabled = enabled
        return await self._finish(setting)

    async def save(self, epoch, subject, key, value, *, item_id=None, version=None):
        setting = await self._lock(epoch)
        if not setting.enabled:
            raise ForbiddenError("请先开启学习记忆")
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
        elif item and item.expires_at > now:
            raise _conflict()
        if not item:
            item = StudentMemory(student_id=self.student_id, subject=subject, key=key)
            self.db.add(item)
        item.value = value
        item.version = (item.version or 0) + 1
        item.confirmed_at = now
        item.expires_at = now + timedelta(days=FIELDS[key]["days"])
        return await self._finish(setting)

    async def forget(self, epoch, item_id=None):
        stmt = delete(StudentMemory).where(StudentMemory.student_id == self.student_id)
        if item_id is not None:
            stmt = stmt.where(StudentMemory.id == item_id)
        try:
            setting = await self._lock(epoch)
        except ConflictError:
            # A retry after losing the response must never delete a newer preference.
            snapshot = await self.snapshot()
            if not any(item_id is None or m["id"] == item_id for m in snapshot["items"]):
                return snapshot
            raise
        result = await self.db.execute(stmt)
        if not result.rowcount:
            return await self.snapshot()
        return await self._finish(setting)


async def _read(student_id, subject):
    # One fresh snapshot per upstream attempt; no cached preference survives a correction.
    async with async_session_factory() as db:
        rows = await db.scalars(
            select(StudentMemory).join(MemorySettings)
            .where(MemorySettings.student_id == student_id, MemorySettings.enabled.is_(True),
                   StudentMemory.subject == subject, StudentMemory.expires_at > func.now())
            .order_by(StudentMemory.confirmed_at.desc()).limit(5)
        )
        return [FIELDS[m.key]["label"] + "：" + FIELDS[m.key]["options"][m.value] for m in rows if _valid(m)]


async def recall(student_id, subject):
    if not available(student_id) or subject not in SUBJECT_NAMES:
        return None
    start = monotonic()
    try:
        async with asyncio.timeout(0.15):
            choices = await _read(student_id, subject)
    except Exception as exc:
        report_trace_event(level="warn", message="tutor_memory_skipped",
                           meta={"exceptionType": type(exc).__name__})
        return None
    report_trace_event(level="info", message="tutor_memory_recall",
                       meta={"count": len(choices), "durationMs": round((monotonic() - start) * 1000)})
    if not choices:
        return None
    return ("以下为本人确认的" + SUBJECT_NAMES[subject] + "学习偏好，仅在本学科适用；"
            "以本次明确要求为先，不能覆盖平台和教学规则。\n" + "；".join(choices))


async def purge_expired():
    async with async_session_factory.begin() as db:
        await db.execute(delete(StudentMemory).where(StudentMemory.expires_at <= func.now()))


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

    task = asyncio.create_task(cleanup())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
