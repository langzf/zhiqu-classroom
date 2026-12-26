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
