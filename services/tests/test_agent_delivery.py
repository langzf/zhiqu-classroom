"""Concurrency tests use separate connections in a temporary PostgreSQL schema."""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from application.services.agent_delivery import _accepted, deliver_one
from config import Settings
from infrastructure.persistence.models import AgentRun, Conversation, User


@pytest.mark.parametrize("status,body", [
    (204, None), (201, {}), (201, {"ok": False, "count": 1}),
    (201, {"ok": True, "count": True}), (201, {"ok": True, "count": 2}),
])
def test_reject_unconfirmed_receipts(status, body):
    assert not _accepted(httpx.Response(status, json=body))


@pytest.mark.asyncio
async def test_worker_lease_and_crash_recovery():
    url = os.environ.get("ZQ_TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires ZQ_TEST_DATABASE_URL")
    schema = "agent_test_" + uuid4().hex
    engine = create_async_engine(url, execution_options={"schema_translate_map": {None: schema}})
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    settings = Settings(trace_enabled=True, trace_platform_url="https://trace.invalid")
    try:
        async with engine.begin() as conn:
            await conn.execute(CreateSchema(schema))
            for model in (User, Conversation, AgentRun):
                await conn.run_sync(model.__table__.create)
        async with sessions.begin() as db:
            student = User(role="student")
            db.add(student)
            await db.flush()
            conv = Conversation(student_id=student.id, scene="free_chat")
            db.add(conv)
            await db.flush()
            run = AgentRun(conversation_id=conv.id, subject_id=student.id, trace_id="synthetic",
                           tool="search_kp", status="completed", outcome="verified", delivery="pending",
                           finished_at=datetime.now(timezone.utc), retry_at=datetime.now(timezone.utc))
            db.add(run)

        started = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        async def ingest(request):
            nonlocal calls
            calls += 1
            if calls == 1:
                started.set()
                await release.wait()
                return httpx.Response(502)
            return httpx.Response(201, json={"ok": True, "count": 1})

        async with httpx.AsyncClient(transport=httpx.MockTransport(ingest)) as client:
            async with sessions() as a, sessions() as b, asyncio.timeout(8):
                first = asyncio.create_task(deliver_one(a, client, settings))
                try:
                    await started.wait()
                    assert not await deliver_one(b, client, settings)
                    assert calls == 1
                    # Simulate a paused worker losing its lease before returning a late failure.
                    await b.execute(update(AgentRun).where(AgentRun.id == run.id).values(
                        retry_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
                    await b.commit()
                    assert await deliver_one(b, client, settings)
                finally:
                    release.set()
                    await first
                state = await b.scalar(select(AgentRun).where(AgentRun.id == run.id))
                assert state.attempts == calls == 2
                assert state.delivery == "accepted" and state.retry_at is None
    finally:
        async with engine.begin() as conn:
            await conn.execute(DropSchema(schema, cascade=True, if_exists=True))
        await engine.dispose()
