"""Read-only review guidance. No titles, grades or preferences leave the server."""
import re

from sqlalchemy import func, select, union_all

from application.services.student_memory import SUBJECT_NAMES, available
from config import get_settings
from infrastructure.persistence.models import LearningTask, MemorySettings, StudentMemory, Task, TaskProgress

GOALS = {
    "foundation": "用自己的话解释一个核心概念，再做一道基础题。",
    "practice": "连续做两道同类练习，比较解题步骤。",
    "review": "限时做一道代表题，再对照笔记查漏。",
}
STYLES = {
    "hint": "遇到困难时先看一个提示，自己再试一次。",
    "example": "先看一道例题，再独立练习。",
    "steps": "按读题、列步骤、检查结果的顺序来做。",
}


def review_intent(text):
    return bool(re.fullmatch(
        r"(?:根据我(?:的)?(?:学习情况|任务进度)[，,]?)?(?:我)?(?:今天|今晚)?(?:该|应该)?复习什么[？?。！!]*"
        r"|(?:请)?给我一个复习建议[？?。！!]*", re.sub(r"\s+", "", text)
    ))


def review_enabled(student_id):
    cfg = get_settings()
    return (available(student_id) and cfg.agent_progress_enabled
            and student_id in {x.strip() for x in cfg.agent_progress_allowlist.split(",")})


async def review_answer(db, student_id, subject):
    name = SUBJECT_NAMES[subject]
    # Only published tasks with the student's own progress, plus their independent tasks.
    states = union_all(
        select(LearningTask.status.label("status")).where(
            LearningTask.student_id == student_id, LearningTask.deleted_at.is_(None),
            LearningTask.subject.in_([subject, name]), LearningTask.status != "expired",
        ),
        select(TaskProgress.status.label("status")).join(Task).where(
            TaskProgress.student_id == student_id, Task.deleted_at.is_(None),
            Task.status == "published", Task.subject.in_([subject, name]),
            (Task.publish_at.is_(None) | (Task.publish_at <= func.now())),
        ),
    ).subquery()
    total, done, started = (await db.execute(select(
        func.count(), func.count().filter(states.c.status == "completed"),
        func.count().filter(states.c.status == "in_progress"),
    ).select_from(states))).one()
    if not total:
        return f"没有查到你的{name}任务记录。告诉我最近学到的章节，我可以据此给一个复习建议。"
    prefs = dict((await db.execute(
        select(StudentMemory.key, StudentMemory.value).join(MemorySettings).where(
            MemorySettings.student_id == student_id, MemorySettings.enabled.is_(True),
            StudentMemory.subject == subject, StudentMemory.expires_at > func.now(),
        )
    )).all())
    priority = ("先继续一项进行中的任务。" if started else
                "先选一项未完成的任务。" if total > done else "回顾一项已经完成的任务。")
    method = GOALS.get(prefs.get("goal"), "选一道代表题，合上笔记独立完成。")
    style = STYLES.get(prefs.get("style"), "")
    return (f"依据：你的{name}任务记录（自主学习和已发布任务）共 {total} 条，已完成 {done} 条，"
            f"进行中 {started} 条。\n\n建议：{priority}{method}{style}")
