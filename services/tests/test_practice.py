from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from agent_runtime.practice import week_window
from application.services.learning_core_service import LearningCoreService
from application.services.practice_review import scope_for
from application.services.tutor_service import TutorService
from config import get_settings
from infrastructure.persistence.models import (
    AgentRun, Chapter, KnowledgePoint, LearningTask, MasteryRecord, StudentProfile, Textbook,
)


def test_scope_and_half_open_week():
    from application.services.practice_review import _plain

    assert _plain("1 < 2 * 3", 80) == "1 ＜ 2 ∗ 3"
    now = datetime(2026, 5, 10, 16, 30, tzinfo=timezone.utc)
    start, end, zone = week_window("本周", now, None)
    assert end == now and start == now - timedelta(minutes=30) and zone == "北京时间"
    previous, cutoff, _ = week_window("上周", now, "invalid/timezone")
    assert previous == start - timedelta(days=7) and cutoff == start
    # Sunday daylight-saving transition: a calendar week need not have 168 hours.
    first, last, name = week_window("上周", datetime(2026, 3, 10, tzinfo=timezone.utc), "America/New_York")
    assert name == "America/New_York" and last.timestamp() - first.timestamp() == 167 * 3600
    assert scope_for("根据我本周的数学练习，今天只给我一个复习建议", "english").subject == "math"
    assert scope_for("我这周练习情况", "english").subject == "english"
    assert not scope_for("帮我查一下其他同学本周数学练习", None)
    assert not scope_for("我本月的数学练习", None)
    assert not scope_for("给我生成本周数学练习", "math")


def setup_pilot(monkeypatch, student):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "agent_progress_enabled", True)
    monkeypatch.setattr(cfg, "agent_progress_allowlist", student)
    monkeypatch.setattr(cfg, "agent_practice_enabled", True)


def point(name="通分", subject="math", grade="grade_4-grade_6"):
    book = Textbook(title="教材", subject=subject, grade_range=grade,
                    parse_status="completed", source_file_url="private")
    return KnowledgePoint(title=name, chapter=Chapter(title="分数", textbook=book))


@pytest.mark.asyncio
async def test_submission_window_ownership_and_visibility(api):
    _, db, actor, other, _ = api
    me = actor.sub
    kp = point()
    foreign = point("other subject", "english")
    hidden = point("wrong grade", grade="grade_2")
    deleted = point("deleted")
    deleted.chapter.textbook.deleted_at = datetime.now(timezone.utc)
    db.add_all([kp, foreign, hidden, deleted])
    await db.flush()
    start = datetime(2026, 3, 2, tzinfo=timezone.utc)
    end = start + timedelta(days=7)
    good = dict(title="private", student_id=me, status="completed", submitted_at=start,
                task_type="exercise", knowledge_point_ids=[str(kp.id)])
    for overrides in [
        {}, {"submitted_at": end - timedelta(seconds=1)}, {"submitted_at": end},
        {"submitted_at": start - timedelta(seconds=1)}, {"student_id": other},
        {"status": "pending"}, {"deleted_at": start}, {"task_type": "reading"},
        {"subject": "英语"}, {"submitted_at": None, "config": {"completed_at": start.isoformat()}},
        {"knowledge_point_ids": ["invalid"]}, {"knowledge_point_ids": [str(kp.id), str(hidden.id)]},
        *[{"knowledge_point_ids": [str(p.id)]} for p in (foreign, hidden, deleted)],
    ]:
        db.add(LearningTask(**(good | overrides)))
    await db.flush()
    service = LearningCoreService(db)
    rows = await service.practice_records(me, "grade_5", ["数学", "math"], start, end)
    assert len(rows) == 2 and rows[0].total == 2 and rows[1].submitted_at == start
    assert await service.practice_records(me, None, ["math"], start, end) is None
    db.add_all(LearningTask(**good) for _ in range(6))
    await db.flush()
    limited = await service.practice_records(me, "grade_5", ["math"], start, end)
    assert len(limited) == 5 and limited[0].total == 8


@pytest.mark.asyncio
async def test_real_submission_and_local_query(api, monkeypatch):
    client, db, actor, other, admin = api
    student = actor.sub
    setup_pilot(monkeypatch, student)
    kp = point()
    db.add_all([kp, StudentProfile(user_id=student, grade="grade_5", time_zone="Asia/Shanghai")])
    await db.flush()
    actor.role, actor.sub = "admin", admin
    response = await client.post("admin/learning/learning-tasks",
                                 json={"knowledge_point_id": str(kp.id), "student_id": student})
    task = response.json()["data"]["id"]
    actor.role, actor.sub = "student", student
    submitted = await client.post(f"app/learning/learning-tasks/{task}/submit", json={
        "score": 97, "answer_snapshot": {"score_source": "verified", "text": "do not expose"},
    })
    assert submitted.json()["data"]["submitted_at"]
    assert submitted.json()["data"]["score_source"] == "self_reported"
    service = TutorService(db, student_id=student, is_student=True)
    free = await service.create_conversation(student_id=student)
    _, clarification = await service.send_message(free.id, "我本周的练习记录")
    assert "指定练习学科" in clarification.content
    assert not await db.scalar(select(AgentRun).where(AgentRun.conversation_id == free.id))
    conv = await service.create_conversation(student_id=student, context={"subject": "math"})
    question = "根据我本周的数学练习，今天只给我一个复习建议"
    _, answer = await service.send_message(conv.id, question)
    assert "通分" in answer.content and "只看到一次" in answer.content
    assert "do not expose" not in answer.content and "97分" not in answer.content
    assert answer.metadata_["source_task_ids"] == [task]
    assert not await db.scalar(select(MasteryRecord).where(MasteryRecord.student_id == student))
    path = f"app/tutor/conversations/{conv.id}/messages"
    for _ in range(2):
        stream = await client.post(path, json={"content": "我本周的练习情况"},
                                   headers={"Idempotency-Key": "practice-replay-01"})
        assert "通分" in stream.text and "[DONE]" in stream.text
    runs = list(await db.scalars(select(AgentRun).where(AgentRun.conversation_id == conv.id)))
    assert len(runs) == 2 and all(r.tool == "practice_submissions" and r.turns == 0 for r in runs)
    for extended in (True, False):
        assert await service._load_history(conv.id, extended=extended) == []
    _, none = await service.send_message(conv.id, "我本周的英语练习情况")
    assert "没有查到" in none.content and "通分" not in none.content
    not_student = TutorService(db, student_id=student, is_student=False)
    assert await not_student._local_review(conv, question) is None
    assert await not_student._pilot_reply(conv, "我的自主学习任务完成了多少？", None, None) is None
    monkeypatch.setattr(get_settings(), "agent_practice_enabled", False)
    assert await service._local_review(conv, question) is None
    monkeypatch.setattr(get_settings(), "agent_practice_enabled", True)
    monkeypatch.setattr(get_settings(), "agent_progress_allowlist", other)
    assert await service._local_review(conv, question) is None
    assert not await LearningCoreService(db).practice_profile(str(uuid4()))


@pytest.mark.asyncio
async def test_reviewed_choice_end_to_end(api, monkeypatch):
    client, db, actor, other, admin = api
    student = actor.sub
    setup_pilot(monkeypatch, student)
    monkeypatch.setattr(get_settings(), "agent_verified_practice_enabled", True)
    kp = point()
    db.add_all([kp, StudentProfile(user_id=student, grade="grade_5"), StudentProfile(user_id=other, grade="grade_5")])
    await db.flush()
    root = "admin/learning/choices"
    body = dict(student_id=student, knowledge_point_id=str(kp.id), question="1/2 + 1/3 = ?",
                options=["2/5", "5/6"], correct_index=1, explanation="先通分成六分之三和六分之二。")
    assert (await client.post(root, json=body)).status_code == 403
    actor.role, actor.sub = "admin", admin
    students = await client.get("admin/users?role=student&is_active=true&page_size=100")
    assert students.status_code == 200
    names = {item["id"]: item["nickname"] for item in students.json()["data"]["items"]}
    assert names[student] == ""
    for bad in ({"options": ["x", " x "]}, {"correct_index": 2}, {"correct_index": True},
                {"question": " "}, {"student_id": admin}, {"knowledge_point_id": str(uuid4())}):
        assert (await client.post(root, json=body | bad)).status_code == 422
    ids = [(await client.post(root, json=body)).json()["data"]["id"] for _ in range(2)]
    task_id = ids[0]
    assert (await client.patch("admin/learning/learning-tasks/" + task_id, json={"score": 100})).status_code == 409
    actor.role, actor.sub = "student", other
    choices = "app/learning/choices"
    url = f"{choices}/{task_id}/submit"
    assert not (await client.get(choices)).json()["data"]["items"]
    assert (await client.post(url, json={"selected_index": 0})).status_code == 404
    actor.sub = student
    pending = await client.get(choices)
    assert "no-store" in pending.headers["cache-control"] and pending.json()["data"]["total"] == 2
    for secret in ("correct_index", "explanation", body["explanation"]):
        assert secret not in pending.text
    assert (await client.post(f"app/learning/learning-tasks/{task_id}/submit", json={"score": 100})).status_code == 409
    for bad in ({"selected_index": 2}, {"selected_index": 0, "score": 100}, {"selected_index": "1"}):
        assert (await client.post(url, json=bad)).status_code == 422
    svc = TutorService(db, student_id=student, is_student=True)
    conv = await svc.create_conversation(student_id=student)
    question = "我本周的数学练习错在哪？"
    _, before = await svc.send_message(conv.id, question)
    assert "未查到" in before.content
    result = (await client.post(url, json={"selected_index": 0})).json()["data"]
    assert result["correct_index"] == 1 and result["explanation"] == body["explanation"]
    assert (await client.post(url, json={"selected_index": 0})).json()["data"] == result
    assert (await client.post(url, json={"selected_index": 1})).status_code == 409
    assert (await db.get(LearningTask, task_id)).config["score"] == 0
    _, single = await svc.send_message(conv.id, question)
    assert "只看到一次" in single.content and "选了 A" in single.content and body["explanation"] in single.content
    await client.post(f"{choices}/{ids[1]}/submit", json={"selected_index": 1})
    assert (await db.get(LearningTask, ids[1])).config["score"] == 100
    db.add(LearningTask(student_id=student, knowledge_point_ids=[str(kp.id)], title="fake",
                        subject="math", status="completed", submitted_at=datetime.now(timezone.utc),
                        config={"score": 100, "score_source": "reviewed_choice_v1"}))
    await db.flush()
    stream = await client.post(f"app/tutor/conversations/{conv.id}/messages", json={"content": question})
    assert "共 2 道，答对 1 道，答错 1 道" in stream.text and "[DONE]" in stream.text
    runs = list(await db.scalars(select(AgentRun).where(AgentRun.conversation_id == conv.id)))
    assert len(runs) == 3 and all(r.tool == "my_practice" and not r.turns for r in runs)
    assert not await svc._load_history(conv.id)
    assert not await db.scalar(select(MasteryRecord).where(MasteryRecord.student_id == student))
    kp.chapter.textbook.deleted_at = datetime.now(timezone.utc)
    await db.flush()
    assert not (await client.get(choices)).json()["data"]["items"]
    _, after = await svc.send_message(conv.id, question)
    assert "未查到" in after.content


@pytest.mark.asyncio
async def test_generated_resource_is_not_reviewed(api, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from infrastructure.persistence.models import ReviewedChoice

    client, db, actor, _, admin = api
    actor.role, actor.sub = "admin", admin
    kp = point()
    db.add(kp)
    await db.flush()
    model = SimpleNamespace(chat=AsyncMock(return_value=SimpleNamespace(
        content='[{"question":"示例","options":["一","二"],"answer":"B"}]', model_name="demo")))
    monkeypatch.setattr("infrastructure.external.llm_client.get_llm_client", lambda: model)
    root = "admin/content"
    assert (await client.get(root + "/exercise-topics")).json()["data"][0]["id"] == str(kp.id)
    result = await client.post(root + "/exercises/generate", json={"knowledge_point_id": str(kp.id)})
    assert result.status_code == 200 and result.json()["data"][0]["knowledge_point_id"] == str(kp.id)
    resources = (await client.get(root + "/exercises?exercise_type=choice")).json()["data"]
    assert resources["total"] == 1 and resources["items"][0]["content_json"]["question"] == "示例"
    assert not await db.scalar(select(ReviewedChoice))


@pytest.mark.asyncio
async def test_two_devices_cannot_replace_answer():
    import asyncio
    import os
    from sqlalchemy import delete
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from infrastructure.persistence.models import User
    from interfaces.schemas.learning import ChoiceReview
    from shared.exceptions import ConflictError

    url = os.environ.get("ZQ_TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires a disposable database")
    engine = create_async_engine(url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    student, admin = str(uuid4()), str(uuid4())
    kp = point()
    book = kp.chapter.textbook
    try:
        async with sessions.begin() as db:
            db.add_all([User(id=student, role="student"), User(id=admin, role="admin"), kp])
            await db.flush()
            db.add(StudentProfile(user_id=student, grade="grade_5"))
            await db.flush()
            task = await LearningCoreService(db).assign_choice(admin, ChoiceReview(
                student_id=student, knowledge_point_id=kp.id, question="1 + 1", options=["1", "2"],
                correct_index=1, explanation="1 + 1 = 2",
            ))

        async def submit(index):
            try:
                async with sessions.begin() as db:
                    return await LearningCoreService(db).answer_choice(student, task, index)
            except ConflictError:
                return None

        results = await asyncio.wait_for(asyncio.gather(submit(0), submit(1)), 5)
        assert results.count(None) == 1
        winner = next(row for row in results if row)
        assert await submit(winner["selected_index"]) == winner
        async with sessions() as db:
            stored = await db.get(LearningTask, task)
            assert stored.config["score"] == 100 * winner["selected_index"]
            assert stored.submitted_at == winner["submitted_at"]
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(User).where(User.id.in_([student, admin])))
            if book.id:
                await db.execute(delete(Textbook).where(Textbook.id == book.id))
        await engine.dispose()
