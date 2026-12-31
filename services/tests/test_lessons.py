from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from application.services import lesson_batch as batch, lessons
from application.services.tutor_service import TutorService
from infrastructure.persistence.models import Chapter, Conversation, KnowledgePoint, StudentProfile, Textbook, User
from interfaces.schemas.lesson import Lesson


STEP = {"title": "数一数", "text": "从左数第三个", "speech": "请从左边开始数。",
        "board": {"scene": "counters", "cards": [
            {"label": "二", "count": 2, "caption": "两个点", "clue": "比一多一个"},
            {"label": "三", "count": 3, "caption": "三个点", "clue": "比二多一个"}]}}
LESSON = {"goal": "学习序数", "steps": [STEP, dict(STEP, title="试一试")], "summary": "先找方向",
          "quiz": {"question": "从右数星标是第几个？", "options": ["第2个", "第4个"], "correct": 1,
                   "row": {"count": 5, "marked": 2, "direction": "right"}, "feedback": ["换方向", "对了"]}}


async def setup(api, monkeypatch):
    client, db, actor, other, admin = api
    student = actor.sub
    book = Textbook(id=uuid4(), title="第一册", grade_range="grade_1", subject="math",
                    source_file_url="test.docx", parse_status="completed")
    chapter = Chapter(id=uuid4(), textbook_id=book.id, title="数一数", content_text="看看从左数第三个")
    kp = KnowledgePoint(id=uuid4(), title="几和第几", chapter_id=chapter.id, description="区分数量和序数")
    db.add_all([book, chapter, kp, StudentProfile(user_id=student, grade="grade_1"),
                StudentProfile(user_id=other, grade="grade_2")])
    await db.flush()

    @asynccontextmanager
    async def begin():
        async with db.begin_nested():
            yield db

    monkeypatch.setattr(batch, "async_session_factory", SimpleNamespace(begin=begin))
    cfg = SimpleNamespace(config_revision="fixed", model_name="mock")
    monkeypatch.setattr(batch, "configs", AsyncMock(return_value=[cfg, cfg]))
    monkeypatch.setattr(batch, "ask", AsyncMock(side_effect=[
        LESSON, {"approved": True, "lesson": LESSON, "evidence": "从左数"}]))
    return f"app/content/knowledge-points/{kp.id}", f"admin/content/textbooks/{book.id}/lessons", kp


@pytest.mark.asyncio
async def test_admin_preview_is_read_only_and_published_only(api, monkeypatch):
    client, db, actor, _, admin = api
    root, _, kp = await setup(api, monkeypatch)
    chapter = f"app/content/chapters/{kp.chapter_id}/knowledge-points"
    assert (await client.get(chapter)).json()["data"][0]["preview"] is False
    actor.sub, actor.role = admin, "admin"
    row = await lessons.point(db, kp.id)
    draft = await lessons.save(db, row, Lesson.model_validate(LESSON), "从左数", manual=True, publish=False)
    detail = (await client.get(root + "/lesson")).json()["data"]
    assert detail["preview"] and detail["description"] == kp.description
    assert detail["choices"] == 0 and detail["lesson"] is None
    assert not (await client.get(chapter)).json()["data"][0]["has_lesson"]
    await lessons.activate(db, row, draft)
    entry = (await client.get(chapter)).json()["data"][0]
    assert entry["preview"] and entry["has_lesson"]
    lesson = (await client.get(root + "/lesson")).json()["data"]["lesson"]
    assert lesson["goal"] == LESSON["goal"] and "correct" not in lesson["quiz"]
    assert (await client.get(root + "/conversation")).status_code == 403
    assert (await client.post(root + "/conversation", json={"request_id": str(uuid4())})).status_code == 403
    assert (await client.get(root + f"/lesson/{draft.id}/audio/0")).status_code == 403
    assert (await client.post(root + f"/lesson/{draft.id}/check", json={"selected": 0})).status_code == 403
    actor.role = "guardian"
    assert (await client.get(root + "/lesson")).status_code == 403
    assert not (await client.get(chapter)).json()["data"][0]["has_lesson"]
    actor.role = "admin"
    account = await db.get(User, admin)
    account.is_active = False
    await db.flush()
    assert (await client.get(root + "/lesson")).status_code == 403
    assert (await client.get(chapter)).status_code == 403


@pytest.mark.asyncio
async def test_ordinary_and_lesson_threads_are_independent(api, monkeypatch):
    client, db, actor, other, admin = api
    root, _, kp = await setup(api, monkeypatch)
    url = "app/tutor/conversations"
    student = actor.sub
    hint = {"subject": "math", "knowledge_point_ids": [str(kp.id)]}
    normal = (await client.post(url, json={"title": kp.title, "scene": "concept_explain",
                                          "context": hint})).json()["data"]["id"]
    plain = (await client.post(url, json={})).json()["data"]["id"]
    assert (await client.post(url, json={"context": {"lesson_point": str(kp.id)}})).status_code == 422
    assert not (await client.get(root + "/conversation")).json()["data"]["id"]
    first, second = [(await client.post(root + "/conversation", json={
        "request_id": str(uuid4()), "restart": True})).json()["data"]["id"] for _ in range(2)]
    assert first != second
    general = (await client.get(url)).json()["data"]
    assert general["total"] == 2 and {x["id"] for x in general["items"]} == {normal, plain}
    assert (await client.get(url + "?scope=general&scene=exploration")).json()["data"]["total"] == 1
    pages = [(await client.get(url, params={"scope": "lesson", "page_size": 1, "page": i})).json()["data"]
             for i in (1, 2)]
    assert all(p["total"] == 2 and p["items"][0]["lesson_point_id"] == str(kp.id) for p in pages)
    assert {p["items"][0]["id"] for p in pages} == {first, second}
    assert (await client.get(url + "?scope=invalid")).status_code == 422
    svc = TutorService(db, student_id=student, is_student=True)
    topic = await svc.require_active(first)
    assert svc.lesson_context and svc._subject(topic) is None and svc._memory_reader(topic, None) is None
    ordinary = await svc.require_active(normal)
    assert not svc.lesson_context and svc._subject(ordinary) == "math"
    assert (await client.get(root + "/conversation")).json()["data"]["id"] == second
    actor.sub = other
    assert not (await client.get(url + "?scope=lesson")).json()["data"]["total"]
    assert (await client.get(url + "/" + first + "/messages")).status_code == 404
    actor.sub, actor.role = admin, "admin"
    management = "admin/tutor/conversations"
    assert (await client.get(management)).json()["data"]["total"] == 2
    assert (await client.get(management + "?scope=lesson")).json()["data"]["total"] == 2
    assert (await client.post(management + "/" + first + "/messages", json={"content": "hi"})).status_code == 403
    actor.sub, actor.role = student, "student"
    assert (await client.delete(url + "/" + second)).status_code == 200
    assert (await client.get(root + "/conversation")).json()["data"]["id"] == first
    profile = await db.scalar(select(StudentProfile).where(StudentProfile.user_id == student))
    profile.grade = "grade_2"
    await db.flush()
    assert not (await client.get(url + "?scope=lesson")).json()["data"]["total"]
    assert (await client.get(url + "/" + first + "/messages")).status_code == 404
    assert (await client.get(url)).json()["data"]["total"] == 2


@pytest.mark.asyncio
async def test_direct_questions_without_lesson(api, monkeypatch):
    client, db, actor, other, _ = api
    root, jobs, kp = await setup(api, monkeypatch)
    assert (await client.get(jobs)).status_code == 403
    assert (await client.get(root + "/lesson")).json()["data"]["lesson"] is None
    url = root + "/conversation"
    assert (await client.get(url)).json()["data"]["id"] is None
    assert not await db.scalar(select(func.count()).select_from(Conversation))
    body = {"request_id": str(uuid4())}
    first = (await client.post(url, json=body)).json()["data"]["id"]
    assert (await client.get(url)).json()["data"]["id"] == first
    body.update(request_id=str(uuid4()), restart=True)
    second = (await client.post(url, json=body)).json()["data"]["id"]
    assert second != first
    assert (await client.post(url, json=body)).json()["data"]["id"] == second
    svc = TutorService(db, student_id=actor.sub, is_student=True)
    conv = await svc.require_active(second)
    assert kp.title in svc.lesson_context and kp.description in svc.lesson_context
    assert conv.scene == "exploration"
    actor.sub = other
    assert (await client.get(url)).status_code == 404
    assert (await client.get(root + "/lesson")).status_code == 404
    assert (await client.get("app/tutor/conversations/" + second)).status_code == 404
    kp.title = "新标题"
    await db.flush()
    await svc.require_active(first)
    assert "新标题" in svc.lesson_context
    await db.delete(kp)
    await db.flush()
    with pytest.raises(lessons.NotFoundError):
        await svc.require_active(first)


@pytest.mark.asyncio
async def test_batch_lifecycle_version_visibility_and_grading(api, monkeypatch):
    client, db, actor, _, admin = api
    root, jobs, kp = await setup(api, monkeypatch)
    student = actor.sub
    actor.sub, actor.role = admin, "admin"
    body = {"point_ids": [str(kp.id)], "request_id": str(uuid4())}
    control = jobs + "/" + body["request_id"]
    for _ in range(2):
        assert (await client.post(jobs, json=body)).json()["data"]["state"] == "queued"
    work = await batch.claim(db)
    await db.flush()
    assert (await client.post(control + "/pause")).status_code == 200
    with pytest.raises(batch.Superseded):
        await batch.check(db, work[0], work[2])
    assert not await batch.process_one()
    assert (await client.post(control + "/resume")).status_code == 200
    assert await batch.process_one()
    assert batch.ask.await_count == 2
    item = (await client.get(jobs)).json()["data"]["points"][0]
    assert item["state"] == "published"
    version = item["published"]
    actor.sub, actor.role = student, "student"
    directory = await client.get(f"app/content/chapters/{kp.chapter_id}/knowledge-points")
    assert directory.json()["data"][0]["has_lesson"]
    data = (await client.get(root + "/lesson")).json()["data"]["lesson"]
    assert "correct" not in data["quiz"] and "feedback" not in data["quiz"]
    check = root + "/lesson/" + version + "/check"
    assert (await client.post(check, json={"selected": 0})).json()["data"] == {"correct": False, "feedback": "换方向"}
    assert (await client.post(check, json={"selected": 1})).json()["data"]["correct"]
    actor.sub, actor.role = admin, "admin"
    edit = root.replace("app/", "admin/") + "/lessons"
    change = {"expected_latest": version, "expected_published": version, "lesson": LESSON, "evidence": "从左数"}
    new = (await client.post(edit + "/save", json=change)).json()["data"]["id"]
    assert (await client.post(edit + "/save", json=change)).status_code == 409
    assert (await client.post(jobs, json=dict(body, request_id=str(uuid4()), regenerate=True))).status_code == 422
    rollback = {"expected_latest": new, "expected_published": new, "version": version}
    assert (await client.post(edit + "/publish", json=rollback)).status_code == 200
    actor.sub, actor.role = student, "student"
    assert (await client.get(root + "/lesson")).json()["data"]["lesson"]["version"] == version
    actor.sub, actor.role = admin, "admin"
    assert (await client.post(edit + "/withdraw", json=dict(rollback, expected_published=version))).status_code == 200
    actor.sub, actor.role = student, "student"
    assert (await client.get(root + "/lesson")).json()["data"]["lesson"] is None
    assert (await client.get(root + "/lesson/" + version + "/audio/0")).status_code == 409
    assert (await client.post(check, json={"selected": 0})).status_code == 409
    actor.sub, actor.role = admin, "admin"
    assert (await client.post(edit + "/publish", json=dict(rollback, expected_published=None))).status_code == 200
    actor.sub, actor.role = student, "student"
    kp.title = "已订正"
    await db.flush()
    assert (await client.get(root + "/lesson")).json()["data"]["lesson"] is None
    assert (await client.post(check, json={"selected": 0})).status_code == 409


def test_reverse_counting():
    with pytest.raises(ValueError):
        Lesson.model_validate(dict(LESSON, quiz=dict(LESSON["quiz"], correct=0)))


@pytest.mark.asyncio
async def test_question_prompt_step_and_replay(api, monkeypatch):
    from interfaces.api.app import tutor
    from application.services.voice_service import VoiceService

    client, db, actor, _, _ = api
    root, _, kp = await setup(api, monkeypatch)
    row = await lessons.point(db, kp.id)
    lesson = Lesson.model_validate(LESSON)
    version = await lessons.save(db, row, lesson, "从左数", manual=True, publish=True)
    topic = (await client.post(root + "/conversation", json={"request_id": "tr_tutor001"})).json()["data"]
    path = "app/tutor/conversations/" + topic["id"]
    query = f"?version={version.id}&step=0"
    prompts = []

    async def stream(**kwargs):
        assert kwargs["memory_reader"] is None
        prompts.append(kwargs["system_prompt"])
        yield SimpleNamespace(delta="先从左数。", usage=None)

    async def chat(**kwargs):
        assert kwargs["memory_reader"] is None
        prompts.append(kwargs["system_prompt"])
        return SimpleNamespace(content="看看一共有多少。", total_tokens=8, model_name="mock")

    model = SimpleNamespace(chat_stream=stream, chat=chat, close=AsyncMock())
    monkeypatch.setattr(batch.LLMClient, "from_config", lambda _: model)
    resolved = SimpleNamespace(temperature=0.5, max_tokens=256, model_name="test")
    monkeypatch.setattr(batch.ModelConfigService, "resolve_model", AsyncMock(return_value=resolved))
    headers = {"Idempotency-Key": "topic-message-1"}
    for _ in range(2):
        response = await client.post(path + "/messages" + query, json={"content": "这里呢？"}, headers=headers)
        assert "先从左数" in response.text
    assert len(prompts) == 1 and kp.title in prompts[0] and "当前步骤" in prompts[0]
    assert "第4个" not in prompts[0]
    monkeypatch.setattr(tutor, "upload_file", AsyncMock())
    monkeypatch.setattr(tutor, "_cache_assistant_tts", AsyncMock())
    monkeypatch.setattr(VoiceService, "transcribe", AsyncMock(return_value="还有呢"))
    response = await client.post(path + "/voice-messages", files={"file": ("voice.mp3", b"test", "audio/mpeg")})
    assert response.status_code == 200
    assert len(prompts) == 2 and kp.title in prompts[1] and "当前步骤" not in prompts[1]
    quiz = f"?version={version.id}&step=2&selected=0"
    response = await client.post(path + "/messages" + quiz, json={"content": "这里选什么？"})
    assert "先从左数" in response.text
    assert '学生选择' in prompts[-1] and "correct" not in prompts[-1] and "换方向" not in prompts[-1]
    await lessons.activate(db, row, None)
    response = await client.post(path + "/messages" + query, json={"content": "这里呢？"})
    assert response.status_code == 409 and len(prompts) == 3


@pytest.mark.asyncio
async def test_cancel_mid_request_and_unverified_draft(api, monkeypatch):
    client, db, actor, _, admin = api
    root, jobs, kp = await setup(api, monkeypatch)
    student = actor.sub
    actor.sub, actor.role = admin, "admin"
    body = {"point_ids": [str(kp.id)], "request_id": str(uuid4())}
    await client.post(jobs, json=body)

    async def cancel(*args):
        assert (await client.post(jobs + "/" + body["request_id"] + "/cancel")).status_code == 200
        return LESSON

    batch.ask.side_effect = cancel
    assert await batch.process_one()
    assert batch.ask.await_count == 1 and not await lessons.history(db, kp.id)
    await client.post(jobs, json={**body, "request_id": str(uuid4())})
    batch.ask.side_effect = [LESSON, {"approved": True, "lesson": LESSON, "evidence": "不存在的原文"}]
    assert await batch.process_one()
    assert (await client.get(jobs)).json()["data"]["points"][0]["state"] == "review"
    actor.sub, actor.role = student, "student"
    assert (await client.get(root + "/lesson")).json()["data"]["lesson"] is None


def test_late_chapter_source_and_unsafe_output():
    row = SimpleNamespace(title="认识左右", description="观察方位")
    assert "认识左右" in batch.excerpt(row, "前言" * 6000 + "认识左右")
    assert not batch.excerpt(row, "无关" * 6000)
    with pytest.raises(ValueError):
        Lesson.model_validate(dict(LESSON, goal="<script>alert(1)</script>"))
    assert Lesson.model_validate(dict(LESSON, goal="3 < 5")).goal == "3 < 5"


def test_lesson_board_constraints_and_legacy_versions():
    from interfaces.schemas.lesson import Board
    card = dict(label="天", caption="天空", clue="云在哪里", anchor="sky")
    for second in (dict(card, label="地", clue="脚下"), dict(card, anchor="grass"),
                   dict(card, label="人", clue="谁在说话", anchor="invalid")):
        with pytest.raises(ValueError):
            Board.model_validate(dict(scene="campus", cards=[card, second]))
    old = {k: v for k, v in STEP.items() if k != "board"}
    assert Lesson.model_validate(dict(LESSON, steps=[old, old])).steps[0].board is None


@pytest.mark.asyncio
async def test_first_reading_examples_roundtrip(api, monkeypatch):
    import json
    from pathlib import Path
    client, db, actor, _, admin = api
    root, _, kp = await setup(api, monkeypatch)
    student = actor.sub
    chapter = await db.get(Chapter, kp.chapter_id)
    chapter.content_text = "天 地 人 你 我 他"
    samples = json.loads((Path(__file__).parents[1] / "examples/first_reading.json").read_text(encoding="utf8"))
    for i, example in enumerate(samples):
        point = KnowledgePoint(id=uuid4(), title=example["title"], chapter_id=kp.chapter_id)
        db.add(point)
        await db.flush()
        path = root.replace(str(kp.id), str(point.id))
        actor.sub, actor.role = admin, "admin"
        result = await client.post(path.replace("app/", "admin/") + "/lessons/save",
                                   json={"lesson": example["lesson"], "evidence": example["evidence"]})
        assert result.status_code == 200
        actor.sub, actor.role = student, "student"
        lesson = (await client.get(path + "/lesson")).json()["data"]["lesson"]
        assert lesson["steps"][0]["board"]["scene"] == "campus" and "correct" not in lesson["quiz"]
        assert all(s["speech"] for s in lesson["steps"])
        if i:
            assert lesson["steps"][0]["board"]["cards"][0]["anchor"] != lesson["steps"][1]["board"]["cards"][0]["anchor"]


@pytest.mark.asyncio
async def test_text_only_generation_kept_for_review(api, monkeypatch):
    client, db, actor, _, admin = api
    root, jobs, kp = await setup(api, monkeypatch)
    actor.sub, actor.role = admin, "admin"
    text = dict(LESSON, steps=[{k: v for k, v in STEP.items() if k != "board"}] * 2)
    batch.ask.side_effect = [text, {"approved": True, "lesson": text, "evidence": "从左数"}]
    await client.post(jobs, json={"point_ids": [str(kp.id)], "request_id": str(uuid4())})
    assert await batch.process_one()
    assert (await client.get(jobs)).json()["data"]["points"][0]["state"] == "review"


@pytest.mark.asyncio
async def test_audio_cache_per_voice_and_step(api, monkeypatch):
    from application.services import lesson_audio
    from application.services.voice_service import VoiceService
    from minio.error import S3Error

    client, db, actor, _, _ = api
    root, _, kp = await setup(api, monkeypatch)
    row = await lessons.point(db, kp.id)
    live = await lessons.save(db, row, Lesson.model_validate(LESSON), "从左数", manual=True, publish=True)
    profile = SimpleNamespace(id="default", updated_at="1")
    monkeypatch.setattr(VoiceService, "get_user_setting", AsyncMock(return_value=(None, profile)))
    synthesize = AsyncMock(return_value=(b"wave", "audio/wav"))
    monkeypatch.setattr(VoiceService, "synthesize", synthesize)
    blobs = {}

    async def download(key):
        if key not in blobs:
            raise S3Error(response=None, code="NoSuchKey", message="missing", resource="", request_id="", host_id="")
        return blobs[key]

    async def upload(key, data, mime):
        blobs[key] = data

    monkeypatch.setattr(lesson_audio, "download_file", download)
    monkeypatch.setattr(lesson_audio, "upload_file", upload)
    path = root + f"/lesson/{live.id}/audio/"
    for index in [0, 0, 1]:
        response = await client.get(path + str(index))
        assert response.content == b"wave" and response.headers["content-type"] == "audio/wav"
    assert synthesize.await_count == 2
    profile.id = "second"
    assert (await client.get(path + "0")).status_code == 200
    assert synthesize.await_count == 3
    assert (await client.get(path + "9")).status_code == 422


@pytest.mark.asyncio
async def test_visual_source_checked_twice_and_manual_lock(api, monkeypatch):
    client, db, actor, _, admin = api
    root, jobs, kp = await setup(api, monkeypatch)
    actor.sub, actor.role = admin, "admin"
    kp.tags = {"source_page": 4, "evidence_type": "visual", "evidence": "五个物体从左数第二个带星标"}
    await db.flush()
    body = {"point_ids": [str(kp.id)], "request_id": str(uuid4())}
    assert (await client.post(jobs, json=body)).status_code == 422
    for cfg in batch.configs.return_value:
        cfg.capabilities = ["vision"]
    monkeypatch.setattr(batch.vision, "sources", AsyncMock(return_value={kp.chapter_id: object()}))
    monkeypatch.setattr(batch.vision, "read", AsyncMock(return_value={4: ("", b"mock image")}))
    assert (await client.post(jobs, json=body)).status_code == 200
    batch.ask.side_effect = [LESSON, {"approved": True, "lesson": LESSON, "evidence": kp.tags["evidence"]}]
    assert await batch.process_one()
    assert [c.args[2] for c in batch.ask.await_args_list] == [(b"mock image",)] * 2
    assert (await client.get(jobs)).json()["data"]["points"][0]["visible"]
    change = dict(body, request_id=str(uuid4()), regenerate=True)
    assert (await client.post(jobs, json=change)).status_code == 200
    row = await lessons.point(db, kp.id)
    await lessons.save(db, row, Lesson.model_validate(LESSON), "从左数", manual=True, publish=True)
    batch.ask.side_effect = [LESSON, {"approved": True, "lesson": LESSON, "evidence": kp.tags["evidence"]}]
    assert await batch.process_one()
    assert len(await lessons.history(db, kp.id)) == 2
    assert (await client.get(jobs)).json()["data"]["job"]["entries"][str(kp.id)]["state"] == "skipped"


@pytest.mark.asyncio
async def test_retry_failed_points_only_and_scoped_chat_history(api, monkeypatch):
    client, db, actor, other, admin = api
    root, jobs, kp = await setup(api, monkeypatch)
    student = actor.sub
    other_kp = KnowledgePoint(id=uuid4(), title="同章另一个点", chapter_id=kp.chapter_id)
    db.add(other_kp)
    await db.flush()
    second = root.replace(str(kp.id), str(other_kp.id))
    first = (await client.post(root + "/conversation", json={"request_id": "tr_student1"})).json()["data"]
    assert (await client.get(second + "/conversation")).json()["data"]["id"] is None
    profile = await db.scalar(select(StudentProfile).where(StudentProfile.user_id == other))
    profile.grade = "grade_1"
    await db.flush()
    actor.sub = other
    assert (await client.get(root + "/conversation")).json()["data"]["id"] is None
    actor.sub = student
    assert (await client.get(root + "/conversation")).json()["data"]["id"] == first["id"]

    actor.sub, actor.role = admin, "admin"
    request_id = str(uuid4())
    body = {"point_ids": [str(kp.id), str(other_kp.id)], "request_id": request_id}
    await client.post(jobs, json=body)
    reviewed = {"approved": True, "lesson": LESSON, "evidence": "从左数"}
    batch.ask.side_effect = [LESSON, reviewed, TimeoutError(), LESSON, reviewed]
    for _ in range(2):
        assert await batch.process_one()
    result = (await client.get(jobs)).json()["data"]
    assert sorted(v["state"] for v in result["job"]["entries"].values()) == ["failed", "published"]
    assert (await client.post(jobs + "/" + request_id + "/retry")).status_code == 200
    assert await batch.process_one()
    assert not await batch.process_one()
    assert batch.ask.await_count == 5
    for key in (kp.id, other_kp.id):
        assert len(await lessons.history(db, key)) == 1
    assert (await client.post(jobs, json=dict(body, request_id=str(uuid4())))).status_code == 422
