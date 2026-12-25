"""Durable, local extraction. The short database transaction is the worker lease."""
import asyncio
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import and_, delete, func, select
from sqlalchemy.orm import aliased

from agent_runtime.memory_rules import preference
from config import get_settings
from infrastructure.persistence.database import async_session_factory
from infrastructure.persistence.models import (
    Conversation, ConversationSummary, MemoryCandidate, MemoryJob, MemorySettings, Message, StudentMemory, User,
)
from shared.logging import report_trace_event, trace_id_var
from shared.tutor_context import TutorContext

MAX_ATTEMPTS = 5
RETENTION = timedelta(days=7)


def enabled():
    cfg = get_settings()
    return cfg.agent_memory_enabled and cfg.agent_memory_extract_enabled and bool(cfg.agent_memory_allowlist.strip())


async def source_choice(db, student_id, source_id, subject):
    """Only trust a complete user/assistant pair owned by the authenticated student."""
    answer = aliased(Message)
    row = (await db.execute(
        select(Message.content, Message.metadata_, Conversation.context)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(User, User.id == Conversation.student_id)
        .join(answer, and_(answer.conversation_id == Conversation.id, answer.turn_seq == Message.turn_seq,
                           answer.role == "assistant"))
        .where(Message.id == source_id, Message.role == "user", Message.turn_seq.is_not(None),
               func.length(func.trim(answer.content)) > 0, User.id == student_id, User.role == "student",
               User.deleted_at.is_(None), User.is_active.is_(True), Conversation.deleted_at.is_(None))
    )).one_or_none()
    if row is None or TutorContext.from_stored(row.context).get("subject") != subject:
        return None
    metadata = row[1] or {}
    if metadata.get("input_source", "text") != "text" or metadata.get("message_type", "text") != "text":
        return None
    return preference(row.content)


async def _extract(db, job, setting, now):
    from application.services.student_memory import available

    if (not enabled() or not available(job.student_id) or not setting.enabled or not setting.suggestions
            or job.epoch != setting.epoch or job.created_at + RETENTION <= now):
        return "discarded"
    choice = await source_choice(db, job.student_id, job.source_id, job.subject)
    if not choice:
        return "discarded"
    key, value = choice
    existing = await db.scalar(select(StudentMemory.value).where(
        StudentMemory.student_id == job.student_id, StudentMemory.subject == job.subject,
        StudentMemory.key == key, StudentMemory.expires_at > now,
    ))
    await db.execute(delete(MemoryCandidate).where(
        MemoryCandidate.student_id == job.student_id, MemoryCandidate.subject == job.subject,
        MemoryCandidate.key == key,
    ))
    if existing == value:
        return "redundant"
    db.add(MemoryCandidate(student_id=job.student_id, subject=job.subject, key=key, value=value,
                           source_id=job.source_id, expires_at=job.created_at + RETENTION))
    return "proposed"


async def consume_one(db):
    # Lock settings before touching jobs, as in confirm/forget. An older retry blocks
    # only this student, so it can never overwrite a newer suggestion out of order.
    older = aliased(MemoryJob)
    stmt = (
        select(MemorySettings, MemoryJob)
        .join(MemoryJob, MemoryJob.student_id == MemorySettings.student_id)
        .where(MemoryJob.status == "pending", MemoryJob.next_attempt <= func.now(),
               ~select(older.id).where(older.student_id == MemoryJob.student_id,
                                       older.status == "pending", older.id < MemoryJob.id).exists())
        .order_by(MemoryJob.next_attempt, MemoryJob.id).limit(1)
        .with_for_update(of=MemorySettings, skip_locked=True)
        .execution_options(populate_existing=True)
    )
    row = (await db.execute(stmt)).one_or_none()
    if not row:
        return False
    setting, job = row
    # A previous owner may have committed between taking the statement snapshot
    # and acquiring the student lock. Recheck the job in a fresh statement.
    job = await db.scalar(select(MemoryJob).where(
        MemoryJob.id == job.id, MemoryJob.status == "pending", MemoryJob.next_attempt <= func.now()
    ).with_for_update().execution_options(populate_existing=True))
    if job is None:
        return False
    now = datetime.now(timezone.utc)
    job.attempts += 1
    token = trace_id_var.set(job.trace_id)
    meta = {"jobId": job.id, "attempt": job.attempts}
    try:
        try:
            async with db.begin_nested():
                outcome = await _extract(db, job, setting, now)
        except Exception as exc:
            job.status = "failed" if job.attempts >= MAX_ATTEMPTS else "pending"
            job.next_attempt = now + timedelta(seconds=2 ** job.attempts)
            report_trace_event(level="error" if job.status == "failed" else "warn",
                               message="memory_job_failed" if job.status == "failed" else "memory_job_retry",
                               meta={**meta, "exceptionType": type(exc).__name__})
        else:
            job.status = "done"
            report_trace_event(level="info", message="memory_job_processed", meta={**meta, "outcome": outcome})
        await db.flush()
    finally:
        trace_id_var.reset(token)
    return True


async def organize_one(db):
    """Revalidate pending evidence only; don't infer or mutate confirmed preferences."""
    from application.services.student_memory import available

    allowed = []
    for entry in get_settings().agent_memory_allowlist.split(","):
        try:
            owner = str(UUID(entry.strip()))
            if available(owner):
                allowed.append(owner)
        except ValueError:
            continue
    if not enabled() or not allowed:
        return False
    now = datetime.now(timezone.utc)
    recent = (select(func.count()).select_from(Conversation)
              .join(ConversationSummary, ConversationSummary.conversation_id == Conversation.id)
              .where(Conversation.student_id == MemorySettings.student_id, Conversation.deleted_at.is_(None),
                     ConversationSummary.memory_epoch == MemorySettings.epoch,
                     (MemorySettings.last_organized_at.is_(None) |
                      (Conversation.last_message_at > MemorySettings.last_organized_at)))
              .correlate(MemorySettings).scalar_subquery())
    setting = await db.scalar(select(MemorySettings).where(
        MemorySettings.student_id.in_(allowed),
        MemorySettings.enabled.is_(True), MemorySettings.suggestions.is_(True),
        MemorySettings.last_organized_at.is_(None) | (MemorySettings.last_organized_at < now - timedelta(days=1)),
        recent >= 5, select(MemoryCandidate.id).where(
            MemoryCandidate.student_id == MemorySettings.student_id).exists(),
    ).order_by(MemorySettings.last_organized_at.asc().nulls_first(), MemorySettings.student_id)
        .limit(1).with_for_update(skip_locked=True).execution_options(populate_existing=True))
    if not setting:
        return False
    confirmed = {(m.subject, m.key): m.value for m in await db.scalars(select(StudentMemory).where(
        StudentMemory.student_id == setting.student_id, StudentMemory.expires_at > now,
    ))}
    pending = (await db.scalars(select(MemoryCandidate).where(
        MemoryCandidate.student_id == setting.student_id,
    ).with_for_update())).all()
    removed = 0
    for item in pending:
        if (item.expires_at <= now or confirmed.get((item.subject, item.key)) == item.value
                or await source_choice(db, setting.student_id, item.source_id, item.subject) != (item.key, item.value)):
            await db.delete(item)
            removed += 1
    setting.last_organized_at = now
    await db.flush()
    report_trace_event(level="info", message="memory_organized", meta={"checked": len(pending), "removed": removed})
    return True


async def run_worker():
    next_review = 0
    loop = asyncio.get_running_loop()
    while True:
        try:
            if loop.time() >= next_review:
                next_review = loop.time() + 300
                async with async_session_factory.begin() as db:
                    reviewed = await organize_one(db)
                if reviewed:
                    next_review = loop.time() + 1
            async with async_session_factory.begin() as db:
                processed = await consume_one(db)
            if not processed:
                await asyncio.sleep(0.5)
        except Exception as exc:
            report_trace_event(level="error", message="memory_worker_error",
                               meta={"exceptionType": type(exc).__name__})
            await asyncio.sleep(5)
