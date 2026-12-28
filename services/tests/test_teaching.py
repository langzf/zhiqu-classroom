from types import SimpleNamespace
import asyncio
import os
from uuid import uuid4
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agent_runtime import teaching
from application.services.model_config_service import ModelConfigService
from application.services.voice_service import VoiceService
from config import get_settings
from infrastructure.external.llm_client import LLMClient
from infrastructure.persistence.models import AgentVersion, Message, SceneModelBinding
from interfaces.schemas.model_config import ModelConfigCreate, ModelProviderCreate

ROOT = "admin/tutor/skills"
REFS = ["guided_math@2", "homework_hint@1", "review_plan@1", "error_review@1"]


@pytest.mark.parametrize("skill", teaching.CATALOG)
def test_repository_examples(skill):
    eligible, chosen = teaching.match([skill], "free_chat", {"student_grade": "初一", "subject": "math"},
                                      skill.example)
    assert chosen == [skill] and not skill.tools
    assert skill.body in teaching.guidance(eligible, chosen)


def test_explicit_choice_and_limits():
    hints = {"teaching_skill": "review_plan", "subject": "math", "student_grade": "三年级"}
    skills = teaching.selection(REFS)
    eligible, chosen = teaching.match(skills, "quiz", hints, "通分，给我提示，不可信正文")
    assert [s.ref for s in chosen] == ["review_plan@1", "guided_math@2"]
    prompt = teaching.guidance(eligible, chosen)
    assert "不可信正文" not in prompt and skills[2].body in prompt and skills[3].body not in prompt
    for alternate in [{"subject": "english"}, {"student_grade": 2}, {"student_grade": None}]:
        assert skills[0] not in teaching.match(skills, "homework_help", hints | alternate, "通分")[0]


@pytest_asyncio.fixture
async def pilot(api):
    client, db, actor, other, admin = api
    student = actor.sub
    assert (await client.get(ROOT)).status_code == 403
    actor.sub, actor.role = admin, "admin"
    cfg = get_settings()
    models = ModelConfigService(db, cfg)
    provider = await models.create_provider(ModelProviderCreate(
        name="teaching-test", provider_type="openai_compatible", api_key="test-only",
        base_url="https://example.invalid/v1",
    ))
    model = await models.create_model_config(ModelConfigCreate(
        provider_id=provider.id, model_name="test", display_name="Test",
    ))
    db.add(SceneModelBinding(scene_key="__default__", model_config_id=model.id))
    await db.flush()
    state = (await client.get(ROOT)).json()["data"]
    assert not state["bound"] and not state["history"]
    actor.sub, actor.role = student, "student"
    assert (await client.get("app/tutor/skills")).json()["data"] == []
    actor.sub, actor.role = admin, "admin"
    binding = SceneModelBinding(scene_key="tutor_chat", model_config_id=model.id)
    db.add(binding)
    await db.flush()
    state = (await client.get(ROOT)).json()["data"]
    assert state["bound"] and "test-only" not in str(state)
    command = {"action": "publish", "expected_version": 0, "review_token": state["review_token"], "skills": REFS}
    return client, db, actor, student, admin, binding, command


@pytest.mark.asyncio
async def test_builtin_for_new_students_until_admin_disables(api, pilot):
    from application.services import teaching_releases

    client, db, actor, student, admin, binding, cmd = pilot
    model = await ModelConfigService(db, get_settings()).resolve_model("tutor_chat")
    conv = SimpleNamespace(scene="free_chat", context={
        "subject": "math", "student_grade": 5, "teaching_skill": "guided_math",
    })
    overview = (await client.get(ROOT)).json()["data"]
    assert not overview["history"] and set(overview["builtin_skills"]) == set(REFS)
    for owner in (student, api[3]):
        actor.sub, actor.role = owner, "student"
        choices = (await client.get("app/tutor/skills")).json()["data"]
        assert {item["id"] for item in choices} == {ref.split("@")[0] for ref in REFS}
        prompt, meta = await teaching_releases.resolve(db, owner, conv, "通分是什么？", model)
        assert teaching.BY_REF["guided_math@2"].body in prompt
        assert meta == {"teaching_version": 0, "teaching_skills": ["guided_math@2"]}
    actor.sub, actor.role = admin, "admin"
    stop = dict(cmd, action="disable", skills=[])
    assert (await client.post(ROOT + "/releases", json=stop)).status_code == 200
    actor.sub, actor.role = student, "student"
    assert (await client.get("app/tutor/skills")).json()["data"] == []


@pytest.mark.asyncio
async def test_release_review_and_rollback(pilot):
    client, db, actor, student, admin, binding, cmd = pilot
    url = ROOT + "/releases"
    sample = {"scene": "quiz", "skills": REFS, "context": {}, "question": "帮我看看"}
    result = await client.post(ROOT + "/preview", json=sample)
    assert result.json()["data"]["matched"] == ["error_review@1"]
    for bad in [{"tools": ["my_progress"]}, {"skills": ["unknown"]}, {"skills": ["guided_math@1", "guided_math@2"]}]:
        assert (await client.post(url, json=cmd | bad)).status_code == 422
    assert (await client.post(url, json=cmd)).json()["data"]["version"] == 1
    assert (await client.post(url, json=cmd)).status_code == 409
    stop = dict(cmd, action="disable", expected_version=1, skills=[])
    assert (await client.post(url, json=stop)).status_code == 200
    restore = dict(stop, action="rollback", expected_version=2, source_version=1)
    assert (await client.post(url, json=restore)).status_code == 200
    history = (await client.get(ROOT)).json()["data"]["history"]
    assert [r["action"] for r in history] == ["rollback", "disable", "publish"]
    assert history[0]["approved_by"] == admin and history[0]["skills"] == REFS
    actor.sub, actor.role = student, "student"
    assert len((await client.get("app/tutor/skills")).json()["data"]) == len(REFS)
    actor.sub, actor.role = admin, "admin"
    original = await db.get(AgentVersion, ("study_tutor", 1))
    assert original.action == "publish" and "test-only" not in str(original.manifest)
    binding.param_overrides = {"temperature": 0.12}
    await db.flush()
    assert (await client.post(url, json=dict(cmd, expected_version=3))).status_code == 409
    state = (await client.get(ROOT)).json()["data"]
    assert not state["history"][0]["compatible"]
    assert (await client.post(url, json=dict(restore, expected_version=3,
                                            review_token=state["review_token"]))).status_code == 409
    actor.sub, actor.role = student, "student"
    assert (await client.post(url, json=cmd)).status_code == 403
    assert (await client.post(ROOT + "/preview", json=sample)).status_code == 403
    assert (await client.get("app/tutor/skills")).json()["data"] == []


@pytest.mark.asyncio
async def test_sync_voice_stream_pin_and_fallback(pilot, monkeypatch):
    client, db, actor, student, admin, binding, cmd = pilot
    assert (await client.post(ROOT + "/releases", json=cmd)).status_code == 200
    actor.sub, actor.role = student, "student"
    options = (await client.get("app/tutor/skills")).json()["data"]
    assert options[0] == {"id": "guided_math", "subject": "math", "title": "数学引导", "grades": list(range(3, 10))}
    cid = (await client.post("app/tutor/conversations", json={
        "context": {"subject": "math", "student_grade": "grade_4", "teaching_skill": "guided_math"},
    })).json()["data"]["id"]
    path = f"app/tutor/conversations/{cid}"
    prompts = []
    question = "请讲讲通分"
    body = teaching.BY_REF[REFS[0]].body

    async def chat(**kwargs):
        prompts.append(kwargs["system_prompt"])
        return SimpleNamespace(content="收到", model_name="test", total_tokens=2)

    async def stream(**kwargs):
        prompts.append(kwargs["system_prompt"])
        yield SimpleNamespace(delta="收到", usage=None)

    monkeypatch.setattr(LLMClient, "from_config", lambda _: SimpleNamespace(
        chat=chat, chat_stream=stream, close=AsyncMock()))
    monkeypatch.setattr("interfaces.api.app.tutor.upload_file", AsyncMock())
    monkeypatch.setattr(VoiceService, "transcribe", AsyncMock(return_value=question))
    monkeypatch.setattr(VoiceService, "get_user_setting",
                        AsyncMock(return_value=(SimpleNamespace(voice_profile_id=None, auto_play=False), None)))
    monkeypatch.setattr(VoiceService, "synthesize", AsyncMock(return_value=(b"tts", "audio/mpeg")))
    assert (await client.post(path + "/messages/sync", json={"content": question})).status_code == 200
    assert (await client.post(path + "/voice-messages", files={"file": ("a.mp3", b"abc")})).status_code == 200
    assert "收到" in (await client.post(path + "/messages", json={"content": question})).text
    assert len(prompts) == 3 and all(body in p and "语种规则" in p for p in prompts)
    answers = list(await db.scalars(select(Message).where(Message.conversation_id == cid, Message.role == "assistant")))
    assert len(answers) == 3 and all(m.metadata_["teaching_version"] == 1 for m in answers)
    actor.sub, actor.role = admin, "admin"
    url = ROOT + "/releases"
    stop = dict(cmd, action="disable", skills=[], expected_version=1)
    assert (await client.post(url, json=stop)).status_code == 200
    actor.sub, actor.role = student, "student"
    assert (await client.get("app/tutor/skills")).json()["data"] == []
    await client.post(path + "/messages/sync", json={"content": question})
    assert len(prompts) == 4 and body not in prompts[-1]
    actor.sub, actor.role = admin, "admin"
    assert (await client.post(url, json=dict(cmd, expected_version=2))).status_code == 200
    actor.sub, actor.role = student, "student"
    binding.param_overrides = {"max_tokens": 321}
    await db.flush()
    await client.post(path + "/messages/sync", json={"content": question})
    assert len(prompts) == 5 and body not in prompts[-1]
    binding.param_overrides = {}
    await db.flush()
    row = await db.get(AgentVersion, ("study_tutor", 3))
    row.manifest = dict(row.manifest, body="injected")
    await db.flush()
    await client.post(path + "/messages/sync", json={"content": question})
    assert len(prompts) == 6 and body not in prompts[-1] and "injected" not in prompts[-1]


@pytest.mark.asyncio
async def test_two_publishers_one_version(monkeypatch):
    from application.services import teaching_releases as releases
    from interfaces.schemas.teaching import TeachingRelease
    from shared.exceptions import ConflictError

    url = os.environ.get("ZQ_TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires disposable PostgreSQL")
    key = uuid4().hex
    monkeypatch.setattr(releases, "AGENT", key)
    monkeypatch.setattr(releases, "_binding", AsyncMock(return_value=("demo", "model")))
    engine = create_async_engine(url)
    sessions = async_sessionmaker(engine)
    command = TeachingRelease(action="publish", expected_version=0, skills=REFS,
                              review_token=releases._review_token("demo"))

    async def publish():
        try:
            async with sessions.begin() as db:
                return await releases.release(db, str(uuid4()), command)
        except ConflictError:
            return None

    try:
        results = await asyncio.wait_for(asyncio.gather(publish(), publish()), 5)
        assert results.count(None) == 1 and {"version": 1} in results
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(AgentVersion).where(AgentVersion.agent_key == key))
        await engine.dispose()
