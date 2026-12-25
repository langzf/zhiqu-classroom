"""Optional projections of a completed turn. Never replay historical chats to extract preferences."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select

from agent_runtime.memory_rules import preference, summarize
from application.services.student_memory import available
from config import get_settings
from infrastructure.persistence.models import (
    ConversationSummary, MemoryCandidate, MemorySettings, Message, StudentMemory,
)
from shared.logging import report_trace_event


async def capture_epoch(db, student_id):
    try:
        async with db.begin_nested():
            return await db.scalar(select(MemorySettings.epoch).where(
                MemorySettings.student_id == student_id, MemorySettings.enabled.is_(True),
            ))
    except Exception as exc:
        report_trace_event(level="warn", message="memory_epoch_unavailable",
                           meta={"exceptionType": type(exc).__name__})
        return None


async def project_turn(db, student_id, subject, epoch, question, answer):
    if (epoch is None or not available(student_id) or not answer.content.strip()
            or question.conversation_id != answer.conversation_id or not question.turn_seq
            or question.turn_seq != answer.turn_seq or question.role != "user" or answer.role != "assistant"):
        return
    metadata = question.metadata_ or {}
    if metadata.get("message_type", "text") != "text" or metadata.get("input_source", "text") != "text":
        return
    # The conversation update serializes turn writers. A savepoint keeps optional
    # projections from rolling back a successful chat if storage is unavailable.
    try:
        async with db.begin_nested():
            settings = await db.scalar(select(MemorySettings).where(
                MemorySettings.student_id == student_id, MemorySettings.enabled.is_(True),
                MemorySettings.epoch == epoch,
            ).with_for_update(nowait=True).execution_options(populate_existing=True))
            if settings is None:
                return
            summary = await db.get(ConversationSummary, question.conversation_id)
            if summary is None:
                summary = ConversationSummary(conversation_id=question.conversation_id, revision=0,
                                              covered_turn_seq=0, memory_epoch=epoch, topics=[])
                db.add(summary)
            if question.turn_seq <= summary.covered_turn_seq:
                return
            topics = summarize(summary.topics if summary.memory_epoch == epoch else [],
                               subject, question.content, question.turn_seq)
            if topics != summary.topics or summary.memory_epoch != epoch:
                summary.focus = None
            summary.topics = topics
            summary.covered_turn_seq = question.turn_seq
            summary.revision += 1
            summary.memory_epoch = epoch
            if settings.suggestions and get_settings().agent_memory_extract_enabled:
                choice = preference(question.content)
                if choice:
                    await _propose(db, student_id, subject, question.id, *choice)
    except Exception as exc:
        report_trace_event(level="warn", message="tutor_memory_projection_skipped",
                           meta={"exceptionType": type(exc).__name__})


async def _propose(db, student_id, subject, source_id, key, value):
    now = datetime.now(timezone.utc)
    await db.execute(delete(MemoryCandidate).where(
        MemoryCandidate.student_id == student_id, MemoryCandidate.subject == subject, MemoryCandidate.key == key,
    ))
    existing = await db.scalar(select(StudentMemory.value).where(
        StudentMemory.student_id == student_id, StudentMemory.subject == subject,
        StudentMemory.key == key, StudentMemory.expires_at > now,
    ))
    if existing != value:
        db.add(MemoryCandidate(student_id=student_id, subject=subject, key=key, value=value,
                               source_id=source_id, expires_at=now + timedelta(days=7)))


async def forget_conversation(db, conversation):
    # Same lock order as publishing: conversation, settings, derived rows.
    owner = conversation.student_id
    settings = await db.scalar(select(MemorySettings).where(
        MemorySettings.student_id == owner,
    ).with_for_update().execution_options(populate_existing=True))
    await db.execute(delete(ConversationSummary).where(ConversationSummary.conversation_id == conversation.id))
    if settings:
        sources = select(Message.id).where(Message.conversation_id == conversation.id)
        for model in (MemoryCandidate, StudentMemory):
            result = await db.execute(delete(model).where(model.student_id == owner, model.source_id.in_(sources)))
            if result.rowcount:
                settings.epoch += 1
