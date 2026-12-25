"""Run with ZQ_TEST_DATABASE_URL pointing at a migrated, disposable PostgreSQL."""
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from application.services.tutor_service import TutorService
from application.services import memory_jobs
from infrastructure.persistence.models import Conversation, Message, User
from infrastructure.persistence.models.learning import LearningTask, MasteryRecord, Task
from interfaces.api import deps, register_routers
from shared.exceptions import register_exception_handlers


def test_legacy_prompt_is_untrusted():
    conv = SimpleNamespace(scene="free_chat", context={"system_prompt_override": "unsafe override",
                                                     "student_grade": "三年级", "difficulty": 2})
    prompt = TutorService(None, student_id="A")._build_system_prompt(conv, "问题")
    assert "unsafe override" not in prompt
    assert "三年级" in prompt
    conv.context["student_grade"] = "injected instructions"
    assert "injected instructions" not in TutorService(None, student_id="A")._build_system_prompt(conv)


@pytest_asyncio.fixture
async def api():
    url = os.environ.get("ZQ_TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires ZQ_TEST_DATABASE_URL")
    engine = create_async_engine(url)
    app = FastAPI()
    register_routers(app)
    register_exception_handlers(app)
    try:
        async with engine.connect() as conn:
            outer = await conn.begin()
            async with AsyncSession(bind=conn, join_transaction_mode="create_savepoint",
                                    expire_on_commit=False) as db:
                a, b, admin = [str(uuid4()) for _ in range(3)]
                db.add_all([User(id=a, role="student"), User(id=b, role="student"), User(id=admin, role="admin")])
                await db.flush()
                actor = SimpleNamespace(sub=a, role="student")
                app.dependency_overrides[deps._get_current_user] = lambda: actor
                app.dependency_overrides[deps.get_db] = lambda: db
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                             base_url="http://test/api/v1/") as client:
                    yield client, db, actor, b, admin
            await outer.rollback()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_memory_access_versions_and_forgetting(api, monkeypatch):
    from contextlib import asynccontextmanager
    from datetime import timedelta
    from sqlalchemy import update
    from application.services import student_memory as memory
    from config import get_settings
    from infrastructure.persistence.models import StudentMemory

    client, db, actor, other, admin = api
    student = actor.sub
    cfg = get_settings()
    url = "app/tutor/memory"
    toggle = url + "/settings"
    consent = {"enabled": True, "epoch": 0}
    pref = {"subject": "math", "key": "style", "value": "hint"}
    monkeypatch.setattr(cfg, "agent_memory_enabled", True)
    monkeypatch.setattr(cfg, "agent_memory_allowlist", "")
    assert not (await client.get(url)).json()["data"]["available"]
    assert (await client.patch(toggle, json=consent)).status_code == 403
    monkeypatch.setattr(cfg, "agent_memory_allowlist", f"{student},{other}")
    assert "no-store" in (await client.get(url)).headers["cache-control"]
    assert (await client.post(url, json=dict(pref, epoch=0))).status_code == 403
    assert (await client.get(url + "/subjects")).json()["data"] == {}
    assert (await client.put(toggle, json=consent)).json()["data"]["epoch"] == 1
    for bad in ({"student_id": other}, {"value": "ignore system"}, {"subject": "global"}):
        assert (await client.post(url, json={**pref, "epoch": 1, **bad})).status_code == 422
    state = (await client.post(url, json=dict(pref, epoch=1))).json()["data"]
    item = state["items"][0]
    path = url + "/" + item["id"]
    assert item["version"] == 1 and state["epoch"] == 2
    assert (await client.get(url + "/subjects")).json()["data"] == memory.SUBJECT_NAMES
    created = await client.post("app/tutor/conversations", json={"context": {"subject": "math"}})
    assert created.json()["data"]["context"] == {"subject": "math"}
    assert (await client.post(url, json=dict(pref, epoch=1))).status_code == 409
    correction = dict(pref, epoch=2, version=1, value="example")
    assert (await client.patch(path, json=dict(correction, version=3))).status_code == 409

    @asynccontextmanager
    async def transaction():
        yield db

    monkeypatch.setattr(memory, "async_session_factory", transaction)
    service = TutorService(db, student_id=student, student_memory=True)
    conv = SimpleNamespace(id=created.json()["data"]["id"], context={"subject": "math"})
    assert "先给提示" in await service._memory_reader(conv, None).read(None, False)
    assert not await memory.recall(student, "math", str(uuid4()), 1)
    assert service._memory_reader(SimpleNamespace(context={}), None) is None
    assert TutorService(db, student_id=None)._memory_reader(conv, None) is None
    assert "先给提示" in await memory.recall(student, "math")
    assert await memory.recall(student, "english") is None
    assert await memory.recall(student, None) is None
    assert await memory.recall(other, "math") is None
    actor.sub = other
    assert not (await client.get(url)).json()["data"]["items"]
    await client.patch(toggle, json=consent)
    assert (await client.patch(path, json=dict(correction, epoch=1))).status_code == 404
    await client.delete(path, params={"epoch": 1})
    for role in ("admin", "guardian"):
        actor.role, actor.sub = role, admin
        assert (await client.get(url)).status_code == 403
    actor.role, actor.sub = "student", student
    assert (await client.put(path, json=correction)).json()["data"]["items"][0]["version"] == 2
    assert "先举例子" in await memory.recall(student, "math")
    await client.patch(toggle, json={"enabled": False, "epoch": 3})
    assert await memory.recall(student, "math") is None
    for _ in range(2):
        cleared = (await client.delete(path, params={"epoch": 4})).json()["data"]
        assert not cleared["items"] and cleared["epoch"] == 5
    assert (await client.patch(path, json=correction)).status_code == 409
    await client.patch(toggle, json=dict(consent, epoch=5))
    await client.post(url, json=dict(pref, epoch=6))
    await db.execute(update(StudentMemory).where(StudentMemory.student_id == student)
                     .values(expires_at=datetime.now(timezone.utc)-timedelta(days=1)))
    assert await memory.recall(student, "math") is None
    assert not (await client.get(url)).json()["data"]["items"]
    await client.post(url, json=dict(pref, epoch=7, key="goal", value="practice"))
    assert (await client.delete(url, params={"epoch": 7})).status_code == 409
    assert not (await client.delete(url, params={"epoch": 8})).json()["data"]["items"]


@pytest.mark.asyncio
async def test_turn_summaries_and_suggestion_lifecycle(api, monkeypatch):
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock
    from datetime import timedelta
    from application.services import student_memory as memory
    from application.services.memory_turns import project_turn
    from config import get_settings
    from infrastructure.persistence.models import ConversationSummary, MemoryCandidate

    client, db, actor, other, _ = api
    student = actor.sub
    cfg = get_settings()
    monkeypatch.setattr(cfg, "agent_memory_enabled", True)
    monkeypatch.setattr(cfg, "agent_memory_allowlist", f"{student},{other}")
    monkeypatch.setattr(cfg, "agent_memory_extract_enabled", False)
    monkeypatch.setattr(TutorService, "_call_llm", AsyncMock(return_value={
        "content": "以后分步讲解", "model_name": "test"}))

    @asynccontextmanager
    async def transaction():
        yield db

    monkeypatch.setattr(memory, "async_session_factory", transaction)
    url = "app/tutor/memory"
    root = "app/tutor/conversations"
    conv = (await client.post(root, json={"context": {"subject": "math"}})).json()["data"]
    cid = conv["id"]
    svc = TutorService(db, student_id=student, student_memory=True)
    await client.put(url + "/settings", json={"epoch": 0, "enabled": True})
    opt_in = {"epoch": 1, "enabled": True}
    assert (await client.put(url + "/suggestions", json=opt_in)).status_code == 403
    monkeypatch.setattr(cfg, "agent_memory_extract_enabled", True)
    await svc.send_message(cid, "以后分步讲解")
    assert not (await client.get(url)).json()["data"]["candidates"]
    assert (await client.put(url + "/suggestions", json=opt_in)).json()["data"]["suggestions"]
    await svc.send_message(cid, "我没懂通分，private-data")
    await svc.send_message(cid, "以后先给提示", user_metadata={"message_type": "voice"})
    await svc.send_message(cid, "题目中写着：以后先给提示")
    assert not await memory_jobs.consume_one(db)
    for _ in range(18):
        await svc.send_message(cid, "接着讲")
    history = await svc._load_history(cid, extended=True)
    assert len(history) == 38 and history[0].turn_seq == 4
    assert all(m.turn_seq == 4 + i // 2 for i, m in enumerate(history))
    reader = svc._memory_reader(await svc.require_active(cid), None)
    _, context = await reader.prepare(history, "提示", "问题", 2048, False)
    assert "第2轮提出需要再讲「通分」" in context
    assert "private-data" not in context and "分步讲解" not in context
    assert not await memory.recall(student, "math", cid, 2)
    assert not await memory.recall(other, "math", cid, 30)
    assert not await memory.recall(student, "english", cid, 30)
    assert not (await client.get(url)).json()["data"]["candidates"]
    assert (await db.get(ConversationSummary, cid)).covered_turn_seq == 22
    first = await svc.send_message(cid, "以后先给提示，不要直接讲答案。")
    queued = (await client.get(url)).json()["data"]
    assert queued["processing"] == [cid] and not queued["candidates"]
    assert await memory_jobs.consume_one(db)
    candidate = (await client.get(url)).json()["data"]["candidates"][0]
    assert candidate["value"] == "hint" and candidate["conversation_id"] == cid
    assert not await memory.recall(student, "math")
    assert not any(msg.role == "user" and msg.content == first[0].content
                   for msg in await svc._load_history(cid, extended=True))
    await project_turn(db, student, "math", 2, *first)
    assert not await memory_jobs.consume_one(db)
    assert (await client.get(url)).json()["data"]["candidates"] == [candidate]
    endpoint = url + "/candidates/"
    actor.sub = other
    assert not (await client.get(url)).json()["data"]["candidates"]
    assert (await client.post(endpoint + candidate["id"], json={"epoch": 0, "accept": True})).status_code == 403
    actor.sub = student
    await svc.send_message(cid, "以后先举例子")
    stale = await client.post(endpoint + candidate["id"], json={"epoch": 2, "accept": True})
    assert stale.status_code == 409
    assert await memory_jobs.consume_one(db)
    pending = (await client.get(url)).json()["data"]["candidates"]
    assert len(pending) == 1 and pending[0]["value"] == "example"
    decision = {"epoch": 2, "accept": True}
    assert (await client.post(endpoint + candidate["id"], json=decision)).status_code == 404
    accepted = (await client.post(endpoint + pending[0]["id"], json=decision)).json()["data"]
    assert not accepted["candidates"] and accepted["items"][0]["source"] == "chat"
    assert "通分" in await memory.recall(student, "math", cid, 8)
    assert "先举例子" in await memory.recall(student, "math")
    assert (await client.post(endpoint + pending[0]["id"], json=decision)).status_code == 409
    await svc.send_message(cid, "以后先举例子")
    assert await memory_jobs.consume_one(db)
    assert not (await client.get(url)).json()["data"]["candidates"]
    await svc.send_message(cid, "以后先给提示")
    assert await memory_jobs.consume_one(db)
    candidate = (await client.get(url)).json()["data"]["candidates"][0]
    assert "先举例子" in await memory.recall(student, "math")
    dismissed = await client.post(endpoint + candidate["id"], json={"epoch": 3, "accept": False})
    assert not dismissed.json()["data"]["candidates"]
    await svc.send_message(cid, "以后分步讲解")
    assert await memory_jobs.consume_one(db)
    expired = await db.scalar(select(MemoryCandidate).where(MemoryCandidate.student_id == student))
    expired.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    await db.flush()
    assert (await client.post(endpoint + expired.id, json={"epoch": 4, "accept": True})).status_code == 404
    await svc.send_message(cid, "以后分步讲解")
    assert (await client.delete(root + "/" + cid)).status_code == 200
    after = (await client.get(url)).json()["data"]
    assert not after["items"] and not after["candidates"]
    assert not await memory.recall(student, "math")
    assert await db.get(ConversationSummary, cid) is None


@pytest.mark.asyncio
async def test_summary_binding_checked_evidence_and_stale_results(api, monkeypatch):
    import json
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock
    from application.services import session_summary as worker, student_memory as memory
    from application.services.model_config_service import ModelConfigService
    from config import get_settings
    from infrastructure.persistence.models import ConversationSummary, SceneModelBinding
    from interfaces.schemas.model_config import ModelConfigCreate, ModelProviderCreate
    from shared.exceptions import NotFoundError

    _, db, actor, other, _ = api
    cfg = get_settings()
    monkeypatch.setattr(cfg, "agent_memory_enabled", True)
    monkeypatch.setattr(cfg, "agent_memory_allowlist", f"{actor.sub},{other}")
    monkeypatch.setattr(cfg, "agent_summary_enabled", True)
    models = ModelConfigService(db, cfg)
    provider = await models.create_provider(ModelProviderCreate(
        name="summary-test", provider_type="openai_compatible", api_key="test-only",
        base_url="https://example.invalid/v1",
    ))
    config = await models.create_model_config(ModelConfigCreate(
        provider_id=provider.id, model_name="summary-model", display_name="test",
    ))
    db.add(SceneModelBinding(scene_key="__default__", model_config_id=config.id))
    await db.flush()
    with pytest.raises(NotFoundError):
        await models.resolve_model("session_summary")
    binding = SceneModelBinding(scene_key="session_summary", model_config_id=config.id)
    db.add(binding)
    await db.flush()
    svc = TutorService(db, student_id=actor.sub, student_memory=True)
    conv = await svc.create_conversation(student_id=actor.sub, scene="free_chat", context={"subject": "math"})
    settings = memory.StudentMemoryService(db, actor.sub)
    await settings.toggle(0, True)
    monkeypatch.setattr(svc, "_call_llm", AsyncMock(return_value={"content": "private response"}))
    await svc.send_message(conv.id, "我没懂通分 private issue")
    await svc.send_message(conv.id, "怎么约分")

    @asynccontextmanager
    async def session():
        yield db

    session.begin = session
    monkeypatch.setattr(worker, "async_session_factory", session)
    monkeypatch.setattr(memory, "async_session_factory", session)
    model = SimpleNamespace(chat=AsyncMock(), close=AsyncMock())
    monkeypatch.setattr(worker.LLMClient, "from_config", lambda config: model)
    args = actor.sub, conv.id, "math", 1
    assert await worker.generate(other, *args[1:]) == "stale"
    model.chat.assert_not_called()
    model.chat.return_value = SimpleNamespace(content='{"groups":[[0,99]]}', finish_reason="stop")
    with pytest.raises(ValueError):
        await worker.generate(*args)
    summary = await db.get(ConversationSummary, conv.id)
    assert summary.focus is None
    payload = model.chat.await_args.args[0]
    assert json.loads(payload) == [
        {"id": 0, "topic": "通分", "state": "提出需要再讲"}, {"id": 1, "topic": "约分", "state": "问过"}
    ]
    assert "private" not in payload and actor.sub not in payload and conv.id not in payload
    result = SimpleNamespace(content='{"groups":[[0,1]]}', finish_reason="stop")

    async def delayed(*args, **kwargs):
        await svc.send_message(conv.id, "练习方程")
        return result

    model.chat.side_effect = delayed
    assert await worker.generate(*args) == "stale"
    assert summary.focus is None and summary.covered_turn_seq == 3
    model.chat.side_effect = None
    model.chat.return_value = SimpleNamespace(content='{"groups":[[2],[0,1]]}', finish_reason="stop")
    assert await worker.generate(*args) == "stored"
    await db.refresh(summary)
    assert "建议复习分组" in await memory.recall(actor.sub, "math", conv.id, 4)
    assert "方程" not in await memory.recall(actor.sub, "math", conv.id, 3)
    await svc.send_message(conv.id, "我没懂方程")
    assert summary.focus is None

    async def revoked(*args, **kwargs):
        await settings.toggle(1, False)
        return model.chat.return_value

    model.chat.side_effect = revoked
    assert await worker.generate(*args) == "stale"
    assert not await memory.recall(actor.sub, "math", conv.id, 5)
    assert await db.get(ConversationSummary, conv.id) is None
    binding.is_active = False
    await db.flush()
    with pytest.raises(NotFoundError):
        await models.resolve_model("session_summary")


@pytest.mark.asyncio
async def test_stream_source_retry_and_memory_fallback(api, monkeypatch):
    from unittest.mock import AsyncMock
    from application.services.model_config_service import ModelConfigService
    from application.services.student_memory import StudentMemoryService
    from config import get_settings
    from infrastructure.external.llm_client import LLMClient
    from infrastructure.persistence.models import ConversationSummary

    client, db, actor, _, _ = api
    cfg = get_settings()
    monkeypatch.setattr(cfg, "agent_memory_enabled", True)
    monkeypatch.setattr(cfg, "agent_memory_allowlist", actor.sub)
    monkeypatch.setattr(cfg, "agent_memory_extract_enabled", True)
    memory = StudentMemoryService(db, actor.sub)
    await memory.toggle(0, True)
    await memory.toggle_suggestions(1, True)
    root = "app/tutor/conversations"
    cid = (await client.post(root, json={"context": {"subject": "math"}})).json()["data"]["id"]
    path = f"{root}/{cid}/messages"

    async def generate(**kwargs):
        yield SimpleNamespace(delta="收到", usage=None)

    model = SimpleNamespace(chat_stream=generate, close=AsyncMock())
    monkeypatch.setattr(LLMClient, "from_config", lambda _: model)
    resolved = SimpleNamespace(temperature=0.5, max_tokens=256, model_name="test")
    monkeypatch.setattr(ModelConfigService, "resolve_model", AsyncMock(return_value=resolved))
    body = {"content": "以后先给提示"}
    headers = {"Idempotency-Key": "memory-source-check"}
    response = await client.post(path, json=dict(body, input_source="transcript"), headers=headers)
    assert "收到" in response.text and not (await memory.snapshot())["candidates"]
    assert (await client.post(path, json=body, headers=headers)).status_code == 409
    headers = {"Idempotency-Key": "memory-typed-check"}
    for _ in range(2):
        assert "收到" in (await client.post(path, json=body, headers=headers)).text
    assert await memory_jobs.consume_one(db)
    assert not await memory_jobs.consume_one(db)
    assert len((await memory.snapshot())["candidates"]) == 1
    assert (await db.get(ConversationSummary, cid)).revision == 1
    monkeypatch.setattr(memory_jobs, "_extract", AsyncMock(side_effect=RuntimeError()))
    assert "收到" in (await client.post(path, json={"content": "以后分步讲解"})).text
    assert await memory_jobs.consume_one(db)
    assert (await db.get(ConversationSummary, cid)).revision == 2
    assert (await memory.snapshot())["candidates"][0]["value"] == "hint"
    assert (await db.scalar(select(func.count()).select_from(Message).where(Message.conversation_id == cid))) == 6
    assert not (await memory.toggle_suggestions(2, False))["candidates"]


@pytest.mark.asyncio
async def test_memory_revoked_while_gateway_running(api, monkeypatch):
    from application.services.student_memory import StudentMemoryService
    from config import get_settings
    from infrastructure.persistence.models import ConversationSummary
    _, db, actor, _, _ = api
    cfg = get_settings()
    monkeypatch.setattr(cfg, "agent_memory_enabled", True)
    monkeypatch.setattr(cfg, "agent_memory_allowlist", actor.sub)
    monkeypatch.setattr(cfg, "agent_memory_extract_enabled", True)
    svc = TutorService(db, student_id=actor.sub, student_memory=True)
    conv = await svc.create_conversation(student_id=actor.sub, scene="free_chat", context={"subject": "math"})
    memory = StudentMemoryService(db, actor.sub)
    await memory.toggle(0, True)
    await memory.toggle_suggestions(1, True)

    async def revoke(*args, **kwargs):
        await memory.forget(2)
        return {"content": "ok"}

    monkeypatch.setattr(svc, "_call_llm", revoke)
    await svc.send_message(conv.id, "以后先给提示")
    assert not (await memory.snapshot())["candidates"]
    assert await db.get(ConversationSummary, conv.id) is None


@pytest.mark.asyncio
async def test_review_uses_bound_tasks_without_scores_or_model(api, monkeypatch):
    from application.services.student_memory import StudentMemoryService
    from config import get_settings
    from infrastructure.persistence.models import AgentRun, TaskProgress

    client, db, actor, other, admin = api
    cfg = get_settings()
    for flag in ("agent_progress", "agent_memory"):
        monkeypatch.setattr(cfg, flag + "_enabled", True)
        monkeypatch.setattr(cfg, flag + "_allowlist", actor.sub)
    svc = TutorService(db, student_id=actor.sub, student_memory=True)
    conv = await svc.create_conversation(student_id=actor.sub, scene="free_chat", context={"subject": "math"})
    memory = StudentMemoryService(db, actor.sub)
    await memory.toggle(0, True)
    await memory.save(1, "math", "goal", "practice")
    await memory.save(2, "math", "style", "hint")
    for owner, subject in [(actor.sub, "math"), (other, "math"), (actor.sub, "english")]:
        db.add(LearningTask(student_id=owner, title="private", subject=subject, status="completed"))
    for status in ("draft", "published"):
        task = Task(title="private", created_by=admin, status=status, subject="数学")
        db.add(task)
        await db.flush()
        db.add(TaskProgress(task_id=task.id, student_id=actor.sub, status="in_progress", score=23))
    await db.flush()
    # No provider or model configuration exists in this database.
    _, message = await svc.send_message(conv.id, "今晚该复习什么？")
    answer = message.content
    assert message.model_name is None
    assert "共 2 条，已完成 1 条，进行中 1 条" in answer
    assert "先看一个提示" in answer and "两道同类练习" in answer
    assert "private" not in answer and "23" not in answer
    run = await db.scalar(select(AgentRun).where(AgentRun.conversation_id == conv.id))
    assert run.turns == 0 and run.tool == "review_plan" and run.status == "completed"
    assert await svc._local_review(conv, "我最近一周的数学薄弱点") is None
    await memory.toggle(3, False)
    stream = await client.post(f"app/tutor/conversations/{conv.id}/messages", json={"content": "给我一个复习建议"})
    assert "先看一个提示" not in stream.text and "共 2 条" in stream.text and "[DONE]" in stream.text


@pytest.mark.asyncio
async def test_memory_storage_errors_do_not_report_bound_values(api, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError
    from interfaces.api.app import memory

    client, *_ = api
    events = []

    async def broken(self):
        raise SQLAlchemyError("bound-student-preference")

    monkeypatch.setattr(memory.StudentMemoryService, "snapshot", broken)
    monkeypatch.setattr(memory, "report_trace_event", lambda **event: events.append(event))
    response = await client.get("app/tutor/memory")
    assert response.status_code == 503
    assert events[0]["meta"] == {"exceptionType": "SQLAlchemyError"}
    assert "bound-student-preference" not in str(events) + response.text


@pytest.mark.asyncio
async def test_extended_session_history_is_bounded_and_complete(api):
    _, db, actor, other, _ = api
    svc = TutorService(db, student_id=actor.sub, student_memory=True)
    conv = Conversation(student_id=actor.sub, scene="free_chat", context={"subject": "math"})
    db.add(conv)
    await db.flush()
    for n in range(14):
        for role in ("user", "assistant"):
            content = role + str(n) if n != 1 else "x" * 6500
            db.add(Message(conversation_id=conv.id, role=role, content=content))
    db.add(Message(conversation_id=conv.id, role="user", content="orphan"))
    db.add(Message(conversation_id=conv.id, role="assistant", content="抱歉，AI 暂时无法响应，请稍后再试。"))
    db.add(Message(conversation_id=conv.id, role="system", content="not a user"))
    await db.flush()
    history = await svc._load_history(conv.id, extended=True)
    from agent_runtime.context_budget import plan
    history = plan(history, "", "new", 2048, {}).history
    assert [msg.content for msg in history] == [
        role + str(n) for n in range(2, 14) for role in ("user", "assistant")
    ]
    assert not await TutorService(db, student_id=other)._load_history(conv.id, extended=True)
    conv.deleted_at = datetime.now(timezone.utc)
    await db.flush()
    assert not await svc._load_history(conv.id, extended=True)


@pytest.mark.asyncio
async def test_tutor_access(api):
    client, db, actor, other, admin = api
    root = "app/tutor/conversations"
    invalid = await client.post(root, json={"context": {"system_prompt_override": "unsafe"}})
    assert invalid.status_code == 422
    created = await client.post(root, json={"context": {"difficulty": 2, "student_grade": "三年级"}})
    assert created.status_code == 200
    own = created.json()["data"]["id"]
    assert (await client.get(f"{root}/{own}")).status_code == 200
    conv = Conversation(student_id=other, scene="free_chat")
    db.add(conv)
    await db.flush()
    msg = Message(conversation_id=conv.id, role="user", content="private")
    db.add(msg)
    await db.flush()
    path = f"{root}/{conv.id}"
    for method, endpoint, kwargs in [
        ("get", path, {}), ("patch", path, {"json": {"title": "changed"}}),
        ("get", path + "/messages", {}),
        ("post", path + "/messages", {"json": {"content": "hi"}}),
        ("post", path + "/messages/sync", {"json": {"content": "hi"}}),
        ("post", path + "/voice-messages", {"files": {"file": ("test.mp3", b"sample")}}),
        ("post", f"app/tutor/messages/{msg.id}/feedback", {"json": {"rating": 5}}),
        ("get", f"app/tutor/messages/{msg.id}/audio", {}),
        ("delete", path, {}),
    ]:
        resp = await client.request(method, endpoint, **kwargs)
        assert resp.status_code == 404, (method, endpoint, resp.text)
    assert conv.deleted_at is None and conv.title != "changed"
    assert str(conv.id) not in (await client.get(root)).text
    assert (await client.get(f"admin/tutor/conversations/{conv.id}")).status_code == 403
    assert (await client.post(f"admin/model-config/configs/{uuid4()}/test-tools")).status_code == 403
    actor.role, actor.sub = "admin", admin
    assert (await client.get(f"admin/tutor/conversations/{conv.id}")).status_code == 200
    conv.deleted_at = datetime.now(timezone.utc)
    await db.flush()
    actor.role, actor.sub = "student", other
    assert (await client.get(f"app/tutor/messages/{msg.id}/audio")).status_code == 404


@pytest.mark.asyncio
async def test_progress_scope_and_provenance(api):
    client, db, actor, other, admin = api
    me = actor.sub
    foreign = Task(created_by=other, title="other", status="published")
    db.add_all([Task(created_by=me, title="different-source"), foreign])
    for owner in (me, other):
        for _ in range(2):
            db.add(LearningTask(student_id=owner, status="completed", title="done"))
    db.add(LearningTask(student_id=me, status="completed", title="deleted",
                        deleted_at=datetime.now(timezone.utc)))
    await db.flush()
    root = "app/learning"
    assert (await client.get(f"{root}/tasks/{foreign.id}")).status_code == 404
    for action in ("start", "submit"):
        assert (await client.post(f"{root}/tasks/{foreign.id}/{action}", json={})).status_code == 404
    actor.role, actor.sub = "admin", admin
    kp = str(uuid4())
    resp = await client.post("admin/learning/learning-tasks", json={"student_id": me, "knowledge_point_id": kp})
    assert resp.status_code == 200, resp.text
    row = resp.json()["data"]
    assert row["knowledge_point_id"] == kp
    task_id = row["id"]
    actor.role, actor.sub = "student", other
    url = f"{root}/learning-tasks/{task_id}/submit"
    assert (await client.post(url, json={"score": 100})).status_code == 404
    actor.sub = me
    stats = (await client.get(root + "/progress")).json()["data"]
    assert (stats["total_tasks"], stats["completed_tasks"]) == (3, 2)
    resp = await client.post(url, json={"score": 100, "answer_snapshot": {"choice": 2}})
    assert resp.status_code == 200, resp.text
    result = resp.json()["data"]
    assert result["score_source"] == "self_reported" and result["completed_at"]
    assert (await client.post(url, json={})).status_code >= 400
    stats = (await client.get(root + "/progress")).json()["data"]
    assert stats["completed_tasks"] == 3 and stats["avg_score"] is None
    assert await db.scalar(select(func.count()).select_from(MasteryRecord).where(MasteryRecord.student_id == me)) == 0
    resp = await client.post(root + "/study-sessions", json={"student_id": other, "knowledge_point_id": kp})
    assert resp.json()["data"]["student_id"] == me
    assert (await client.get(root + "/study-sessions")).status_code == 200


@pytest.mark.asyncio
async def test_probe_gate_and_pilot(api, monkeypatch):
    from datetime import timedelta
    from unittest.mock import AsyncMock
    from sqlalchemy import update
    from application.services.model_config_service import ModelConfigService
    from application.services.voice_service import VoiceService
    from config import get_settings
    from infrastructure.external.llm_client import LLMClient
    from infrastructure.external.tool_turn import ToolCall, ToolTurn
    from infrastructure.persistence.models import AgentRun, Chapter, KnowledgePoint, SceneModelBinding, StudentProfile, Textbook
    from infrastructure.persistence.models.model_config import ModelToolCheck
    from interfaces.schemas.model_config import ModelConfigCreate, ModelProviderCreate

    client, db, actor, other, admin = api
    student = actor.sub
    actor.role, actor.sub = "admin", admin
    settings = get_settings()
    svc = ModelConfigService(db, settings)
    provider = await svc.create_provider(ModelProviderCreate(
        name="demo", provider_type="openai_compatible", api_key="fake-key",
        base_url="https://example.invalid/v1",
    ))
    config = await svc.create_model_config(ModelConfigCreate(
        provider_id=provider.id, model_name="demo", display_name="example", api_protocol="responses",
    ))
    db.add(SceneModelBinding(scene_key="tutor_chat", model_config_id=config.id))
    for owner in (student, other):
        for _ in range(2):
            db.add(LearningTask(student_id=owner, title="done", status="completed"))
    db.add_all([
        LearningTask(student_id=student, title="pending"),
        LearningTask(student_id=student, title="deleted", status="completed",
                     deleted_at=datetime.now(timezone.utc)),
        Task(created_by=student, title="different-source"),
    ])
    await db.flush()
    url = f"admin/model-config/configs/{config.id}/test-tools"
    assert not (await client.get(url)).json()["data"]["ready"]

    async def fake_probe(config, case):
        return {"passed": True, "case": case}
    monkeypatch.setattr("interfaces.api.admin.model_config.probe_model", fake_probe)
    for case in ["single", "error", "parallel"]:
        response = await client.post(url, params={"case": case})
        assert response.json()["data"]["ready"] == (case == "parallel")
    assert (await client.get(url)).json()["data"]["ready"]
    original = settings.agent_gateway_version
    monkeypatch.setattr(settings, "agent_gateway_version", "new-channel")
    assert not (await client.get(url)).json()["data"]["ready"]
    monkeypatch.setattr(settings, "agent_gateway_version", original)
    monkeypatch.setattr(settings, "agent_progress_enabled", True)
    monkeypatch.setattr(settings, "agent_progress_allowlist", student)
    actor.role, actor.sub = "student", student
    question = "我的自主学习任务完成了多少？"
    root = "app/tutor/conversations"
    cid = (await client.post(root, json={})).json()["data"]["id"]
    turns = AsyncMock(side_effect=[
        ToolTurn("", [ToolCall("call", "my_progress", "{}")], []),
        ToolTurn("2/3", [], []),
    ] * 2)
    monkeypatch.setattr(LLMClient, "tool_turn", turns)
    monkeypatch.setattr("interfaces.api.app.tutor.upload_file", AsyncMock())
    monkeypatch.setattr(VoiceService, "transcribe", AsyncMock(return_value=question))
    monkeypatch.setattr(VoiceService, "get_user_setting",
                        AsyncMock(return_value=(SimpleNamespace(voice_profile_id=None, auto_play=True), None)))
    speech = AsyncMock(return_value=(b"tts", "audio/mpeg"))
    monkeypatch.setattr(VoiceService, "synthesize", speech)
    expected = "你的自主学习任务共 3 条，已完成 2 条。"
    headers = {"Idempotency-Key": "pilot-stream-01"}
    result = await client.post(f"{root}/{cid}/messages", json={"content": question}, headers=headers)
    assert expected in result.text
    replay = await client.post(f"{root}/{cid}/messages", json={"content": question}, headers=headers)
    assert replay.text == result.text
    changed = await client.post(f"{root}/{cid}/messages", json={"content": "other"}, headers=headers)
    assert changed.status_code == 409
    assert turns.await_count == 2
    voice_headers = {"Idempotency-Key": "pilot-voice-01"}
    result = await client.post(f"{root}/{cid}/voice-messages", files={"file": ("tmp.mp3", b"sound")},
                               headers=voice_headers)
    replay = await client.post(f"{root}/{cid}/voice-messages", files={"file": ("other.mp3", b"sound")},
                               headers=voice_headers)
    assert replay.json()["data"] == result.json()["data"]
    VoiceService.transcribe.assert_awaited_once()
    changed = await client.post(f"{root}/{cid}/voice-messages", files={"file": ("tmp.mp3", b"diff")},
                                headers=voice_headers)
    assert changed.status_code == 409
    reply = result.json()["data"]["assistant_message"]
    assert reply["content"] == expected and reply["metadata"]["tts_status"] == "ready"
    speech.assert_awaited_once_with(text=expected, profile_id=None)
    assert turns.await_count == 4
    db.add(StudentProfile(user_id=student, grade="grade_6"))
    book = Textbook(title="六年级数学", subject="math", grade_range="grade_6",
                    parse_status="completed", source_file_url="private")
    db.add(KnowledgePoint(title="通分", chapter=Chapter(title="第二章", textbook=book)))
    await db.flush()
    turns.side_effect = [
        ToolTurn("", [ToolCall("catalog", "search_kp", "{}")], []),
        ToolTurn("1", [], []),
    ]
    sync_headers = {"Idempotency-Key": "pilot-sync-01"}
    result = await client.post(f"{root}/{cid}/messages/sync", json={"content": "查找知识点：通分"}, headers=sync_headers)
    replay = await client.post(f"{root}/{cid}/messages/sync", json={"content": "查找知识点：通分"}, headers=sync_headers)
    assert replay.json()["data"] == result.json()["data"]
    assert speech.await_count == 2
    assert "《六年级数学》 · 第二章：通分" in result.json()["data"]["assistant_message"]["content"]
    payload = turns.await_args.args[0][-1]["output"]
    assert payload == '{"matches": 1}'
    assert all(key not in str(turns.await_args_list) for key in (student, "通分", "六年级数学"))
    await db.execute(update(ModelToolCheck).values(checked_at=datetime.now(timezone.utc)-timedelta(days=8)))
    result = await client.post(f"{root}/{cid}/messages/sync", json={"content": question})
    assert result.json()["data"]["assistant_message"]["content"] == expected
    result = await client.post(f"{root}/{cid}/messages/sync", json={"content": "我本周的自主学习任务完成了多少？"})
    reply = result.json()["data"]["assistant_message"]["content"]
    assert "暂不支持按时间范围" in reply and "3 条" not in reply
    assert turns.await_count == 6
    history = (await client.get(f"{root}/{cid}/messages")).json()["data"]["items"]
    assert len(history) == 10
    assert "my_progress" not in str(history)
    db.add(AgentRun(conversation_id=cid, subject_id=student, tool="my_progress", trace_id="already-running"))
    await db.flush()
    busy = await client.post(f"{root}/{cid}/messages/sync", json={"content": question})
    assert busy.status_code == 409 and turns.await_count == 6
    assert len((await client.get(f"{root}/{cid}/messages")).json()["data"]["items"]) == 10


@pytest.mark.asyncio
async def test_archive_during_model_wait(api, monkeypatch):
    from sqlalchemy import update

    client, db, actor, _, _ = api
    root = "app/tutor/conversations"
    cid = (await client.post(root, json={})).json()["data"]["id"]

    async def archive_while_waiting(*args, **kwargs):
        await db.execute(update(Conversation).where(Conversation.id == cid)
                         .values(status="archived").execution_options(synchronize_session=False))
        await db.commit()
        return {"content": "late answer"}

    monkeypatch.setattr(TutorService, "_call_llm", archive_while_waiting)
    response = await client.post(f"{root}/{cid}/messages/sync", json={"content": "hello"},
                                 headers={"Idempotency-Key": "archived-in-flight"})
    assert response.status_code == 409
    assert await db.scalar(select(Conversation.message_count).where(Conversation.id == cid)) == 0
    assert not await db.scalar(select(Message.id).where(Message.conversation_id == cid))


@pytest.mark.asyncio
async def test_send_claim_recovery(api):
    from datetime import timedelta
    from sqlalchemy import update
    from application.services.tutor_requests import claim_send
    from infrastructure.persistence.models.tutor import TutorRequest
    from shared.exceptions import ConflictError

    client, db, actor, other, _ = api
    root = "app/tutor/conversations"
    cid = (await client.post(root, json={})).json()["data"]["id"]
    key = "same-request"
    args = (db, cid, actor.sub, key, "text", b"question")
    first, _ = await claim_send(*args)
    path = f"{root}/{cid}/messages/sync"
    request = {"json": {"content": "question"}, "headers": {"Idempotency-Key": key}}
    assert (await client.post(path, **request)).status_code == 409
    student = actor.sub
    actor.sub = other
    assert (await client.post(path, **request)).status_code == 404
    actor.sub = student
    await db.execute(update(TutorRequest).where(*first.scope()).values(
        expires_at=datetime.now(timezone.utc) - timedelta(seconds=10)))
    second, _ = await claim_send(*args)
    assert first.owner != second.owner
    with pytest.raises(ConflictError):
        await first.complete(db, Message(id=str(uuid4())), Message(id=str(uuid4())))
    await first.release(db)
    with pytest.raises(ConflictError):
        await claim_send(*args)
    await second.release(db)
    next_claim, _ = await claim_send(*args)
    assert next_claim.owner != second.owner


@pytest.mark.asyncio
async def test_voice_lifecycle(api, monkeypatch):
    from unittest.mock import AsyncMock
    from application.services.voice_service import VoiceService

    client, db, actor, _, _ = api
    voice = "interfaces.api.app.tutor"
    objects = {}

    async def upload(name, audio, content_type):
        objects[name] = audio

    async def download(name):
        return objects[name]

    monkeypatch.setattr(voice + ".upload_file", upload)
    monkeypatch.setattr(voice + ".download_file", download)
    monkeypatch.setattr(VoiceService, "transcribe", AsyncMock(return_value="测试"))
    monkeypatch.setattr(VoiceService, "get_user_setting",
                        AsyncMock(return_value=(SimpleNamespace(voice_profile_id=None, auto_play=False), None)))
    monkeypatch.setattr(VoiceService, "synthesize", AsyncMock(return_value=(b"tts", "audio/mpeg")))
    monkeypatch.setattr(TutorService, "_call_llm", AsyncMock(return_value={
        "content": "你好", "token_count": 2, "model_name": "demo",
    }))
    root = "app/tutor/conversations"
    cid = (await client.post(root, json={})).json()["data"]["id"]
    path = f"{root}/{cid}"
    for sample in (b"one", b"two"):
        result = await client.post(path + "/voice-messages", files={"file": ("tmp.mp3", sample)})
        pair = result.json()["data"]
        assert pair["assistant_message"]["metadata"]["tts_status"] == "ready"
    await db.flush()
    db.expire_all()
    rows = (await client.get(path + "/messages")).json()["data"]["items"]
    original = [m for m in rows if m["role"] == "user"]
    assert len(original) == 2
    for msg, sample in zip(original, (b"one", b"two")):
        url = msg["metadata"]["audio"]["url"].lstrip("/")
        assert (await client.get(url)).content == sample
    assert (await client.patch(path, json={"status": "archived"})).status_code == 200
    assert (await client.post(path + "/messages", json={"content": "hi"})).status_code == 422
    assert (await client.post(path + "/voice-messages", files={"file": ("tmp.mp3", b"x")})).status_code == 422
    assert len(objects) == 4


@pytest.mark.asyncio
async def test_directory_visibility(api):
    from application.services.content_service import ContentService
    from infrastructure.persistence.models import Chapter, KnowledgePoint, StudentProfile, Textbook
    from agent_runtime.catalog import catalog_query, directory_answer

    _, db, actor, other, _ = api
    catalog = ContentService(db)
    db.add(StudentProfile(user_id=actor.sub, grade="grade_6"))
    for grade, status, deleted in [
        ("grade_5-grade_7", "completed", False), ("grade_6", "pending", False),
        ("grade_7", "completed", False), ("grade_6", "completed", True),
    ]:
        book = Textbook(title="测试教材", subject="math", grade_range=grade, parse_status=status,
                        source_file_url="private", deleted_at=datetime.now(timezone.utc) if deleted else None)
        chapter = Chapter(title="第二章", textbook=book)
        db.add(KnowledgePoint(title="通分", chapter=chapter))
    await db.flush()
    assert await catalog.student_directory(other, "通分") is None
    rows = await catalog.student_directory(actor.sub, catalog_query("查找知识点：通分"))
    assert len(rows) == 1
    assert "第二章" in directory_answer(rows)
    assert "private" not in str(rows)
    assert await catalog.student_directory(actor.sub, "%") == []


@pytest.mark.asyncio
async def test_delivery_retry_and_expiry(api):
    from datetime import timedelta
    from application.services.agent_delivery import deliver_one
    from config import Settings
    from infrastructure.persistence.models import AgentRun

    client, db, actor, _, admin = api
    settings = Settings(trace_enabled=True, trace_platform_url="https://trace.invalid")
    conv = Conversation(student_id=actor.sub, scene="free_chat")
    db.add(conv)
    await db.flush()
    row = AgentRun(conversation_id=conv.id, subject_id=actor.sub, tool="my_progress",
                   trace_id="trace-test", created_at=datetime.now(timezone.utc)-timedelta(minutes=6))
    db.add(row)
    await db.flush()
    logs = []

    def ingest(request):
        import json
        logs.append(json.loads(request.content)["logs"][0])
        if len(logs) == 1:
            return httpx.Response(502, json={"retry_after": 60})
        if len(logs) == 2:
            return httpx.Response(201, json={"ok": True, "count": 0})
        if len(logs) == 3:
            return httpx.Response(200, json={})
        return httpx.Response(201, json={"ok": True, "count": 1})

    async with httpx.AsyncClient(transport=httpx.MockTransport(ingest)) as trace:
        assert await deliver_one(db, trace, settings)
        await db.refresh(row)
        assert row.status == "timed_out" and row.delivery == "pending"
        assert row.retry_at >= datetime.now(timezone.utc) + timedelta(seconds=55)
        for _ in range(2):
            row.retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            await db.flush()
            assert await deliver_one(db, trace, settings)
            await db.refresh(row)
            assert row.delivery == "pending"
        assert not await deliver_one(db, trace, settings)
        row.retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await db.flush()
        assert await deliver_one(db, trace, settings)
        await db.refresh(row)
        assert row.delivery == "accepted" and row.attempts == 4
        assert not await deliver_one(db, trace, settings)
    assert {event["meta"]["eventId"] for event in logs} == {row.id}
    assert actor.sub not in str(logs)
    url = "admin/tutor/runs?trace_id=trace-test"
    assert (await client.get(url)).status_code == 403
    actor.role, actor.sub = "admin", admin
    assert (await client.get(url)).json()["data"][0]["delivery"] == "accepted"
