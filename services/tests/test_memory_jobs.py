"""Use only a disposable, migrated PostgreSQL. These tests commit across connections."""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from application.services import memory_jobs as jobs
from application.services.student_memory import StudentMemoryService
from application.services.tutor_service import TutorService
from config import get_settings
from infrastructure.persistence.models import MemoryCandidate, MemoryJob, MemorySettings, Message, User
from shared.exceptions import ConflictError


@pytest_asyncio.fixture
async def queue(monkeypatch):
    url = os.environ.get("ZQ_TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires ZQ_TEST_DATABASE_URL")
    engine = create_async_engine(url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    owner = str(uuid4())
    cfg = get_settings()
    monkeypatch.setattr(cfg, "agent_memory_enabled", True)
    monkeypatch.setattr(cfg, "agent_memory_extract_enabled", True)
    monkeypatch.setattr(cfg, "agent_memory_allowlist", owner)
    monkeypatch.setattr(TutorService, "_call_llm", AsyncMock(return_value={"content": "收到"}))
    monkeypatch.setattr(jobs, "async_session_factory", sessions)
    try:
        async with sessions.begin() as db:
            db.add(User(id=owner, role="student"))
            await db.flush()
            settings = StudentMemoryService(db, owner)
            await settings.toggle(0, True)
            await settings.toggle_suggestions(1, True)
        yield owner, sessions
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(User).where(User.id == owner))
        await engine.dispose()


async def send(db, owner, content="以后先给提示"):
    service = TutorService(db, student_id=owner, student_memory=True)
    conv = await service.create_conversation(student_id=owner, scene="free_chat", context={"subject": "math"})
    question, _ = await service.send_message(conv.id, content)
    return question


@pytest.mark.asyncio
async def test_worker_restart_uncommitted_loss_and_two_consumers(queue):
    owner, sessions = queue
    async with sessions() as db:
        await send(db, owner)
        async with sessions.begin() as reader:
            assert not await jobs.consume_one(reader)
        await db.rollback()
    async with sessions.begin() as db:
        assert not await jobs.consume_one(db)
        question = await send(db, owner)
    async with sessions() as interrupted:
        assert await jobs.consume_one(interrupted)
        async with sessions.begin() as other:
            assert not await asyncio.wait_for(jobs.consume_one(other), 2)
        await interrupted.rollback()
    async with sessions.begin() as db:
        job = await db.scalar(select(MemoryJob).where(MemoryJob.source_id == question.id))
        assert job.attempts == 0 and job.status == "pending"
        assert not (await StudentMemoryService(db, owner).snapshot())["candidates"]
    worker = asyncio.create_task(jobs.run_worker())
    try:
        async with asyncio.timeout(5):
            while True:
                async with sessions.begin() as db:
                    result = await StudentMemoryService(db, owner).snapshot()
                if result["candidates"]:
                    break
                await asyncio.sleep(0.05)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
    assert len(result["candidates"]) == 1 and not result["processing"]
    async with sessions.begin() as db:
        assert not await jobs.consume_one(db)
        assert (await db.get(MemoryJob, job.id)).attempts == 1


@pytest.mark.asyncio
async def test_retry_order_terminal_failure_and_trace_redaction(queue, monkeypatch):
    owner, sessions = queue
    events = []
    monkeypatch.setattr(jobs, "report_trace_event", lambda **kw: events.append(kw))
    async with sessions.begin() as db:
        first = await send(db, owner)
        await send(db, owner, "以后先举例子")
    original = jobs._extract

    async def fail_after_projection(*args):
        await original(*args)
        await args[0].flush()
        raise RuntimeError("private data")

    monkeypatch.setattr(jobs, "_extract", fail_after_projection)
    for attempt in range(1, jobs.MAX_ATTEMPTS + 1):
        async with sessions.begin() as db:
            await db.execute(update(MemoryJob).where(MemoryJob.source_id == first.id)
                             .values(next_attempt=datetime.now(timezone.utc) - timedelta(seconds=1)))
            assert await jobs.consume_one(db)
            job = await db.scalar(select(MemoryJob).where(MemoryJob.source_id == first.id))
            assert job.attempts == attempt
            assert not (await StudentMemoryService(db, owner).snapshot())["candidates"]
            if attempt < jobs.MAX_ATTEMPTS:
                assert job.next_attempt > datetime.now(timezone.utc)
                assert not await jobs.consume_one(db)
    assert job.status == "failed" and events[-1]["message"] == "memory_job_failed"
    assert all(value not in str(events) for value in ("private data", owner, first.content))
    monkeypatch.setattr(jobs, "_extract", original)
    async with sessions.begin() as db:
        assert await jobs.consume_one(db)
        result = await StudentMemoryService(db, owner).snapshot()
        assert [c["value"] for c in result["candidates"]] == ["example"]


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["clear", "disable", "suggestions", "delete", "manual", "stale", "expired", "voice"])
async def test_late_job_cannot_recreate_suggestion(queue, action):
    owner, sessions = queue
    async with sessions.begin() as db:
        question = await send(db, owner)
    async with sessions.begin() as db:
        memory = StudentMemoryService(db, owner)
        if action == "clear":
            await memory.forget(2)
        elif action == "disable":
            await memory.toggle(2, False)
        elif action == "suggestions":
            await memory.toggle_suggestions(2, False)
        elif action == "delete":
            await TutorService(db, student_id=owner).soft_delete_conversation(question.conversation_id)
        elif action == "manual":
            await memory.save(2, "math", "style", "steps")
        elif action == "stale":
            await db.execute(update(MemoryJob).where(MemoryJob.source_id == question.id).values(epoch=0))
        elif action == "expired":
            await db.execute(update(MemoryJob).where(MemoryJob.source_id == question.id)
                             .values(created_at=datetime.now(timezone.utc) - timedelta(days=8)))
        else:
            await db.execute(update(Message).where(Message.id == question.id)
                             .values(metadata_={"message_type": "voice"}))
    async with sessions.begin() as db:
        assert await jobs.consume_one(db) == (action in {"stale", "expired", "voice"})
        snapshot = await StudentMemoryService(db, owner).snapshot()
        assert not snapshot["candidates"] and not snapshot["processing"]
        if action == "manual":
            assert snapshot["items"][0]["value"] == "steps"


@pytest.mark.asyncio
async def test_organizer_threshold_source_correction_and_concurrency(queue):
    owner, sessions = queue
    async with sessions.begin() as db:
        service = StudentMemoryService(db, owner)
        await service.save(2, "math", "goal", "practice")
        source = await send(db, owner)
        assert await jobs.consume_one(db)
        for _ in range(3):
            await send(db, owner, "讲解分数")
        assert not await jobs.organize_one(db)
        await send(db, owner, "你好")
        candidate = (await service.snapshot())["candidates"][0]
        await db.execute(update(Message).where(Message.id == source.id).values(content="不是偏好"))
    async with sessions.begin() as db:
        with pytest.raises(ConflictError):
            await StudentMemoryService(db, owner).decide(3, candidate["id"], True)
    async with sessions.begin() as db:
        assert await jobs.organize_one(db)
        async with sessions.begin() as other:
            assert not await asyncio.wait_for(jobs.organize_one(other), 2)
        state = await StudentMemoryService(db, owner).snapshot()
        assert not state["candidates"] and state["items"][0]["value"] == "practice"
        assert state["epoch"] == 3
    async with sessions.begin() as db:
        await send(db, owner)
        assert await jobs.consume_one(db)
        for _ in range(4):
            await send(db, owner, "复习")
        assert not await jobs.organize_one(db)
        await db.execute(update(MemorySettings).where(MemorySettings.student_id == owner)
                         .values(last_organized_at=datetime.now(timezone.utc) - timedelta(days=2)))
        assert await jobs.organize_one(db)
        assert await db.scalar(select(MemoryCandidate).where(MemoryCandidate.student_id == owner))
        assert not await jobs.organize_one(db)
