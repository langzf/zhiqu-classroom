"""Record-only pilot. A submission is not a verified attempt or an assessed grade."""
import re
from datetime import datetime, timezone

from agent_runtime.practice import practice_intent, week_window
from agent_runtime.progress import ProgressAnswer
from application.services.learning_core_service import LearningCoreService
from application.services.student_memory import SUBJECT_NAMES
from config import get_settings


def enabled(student):
    cfg = get_settings()
    return bool(student and cfg.agent_progress_enabled and cfg.agent_practice_enabled and
                student in {v.strip() for v in cfg.agent_progress_allowlist.split(",")})


def scope_for(content, subject):
    return practice_intent(content, SUBJECT_NAMES, subject)


async def submission_answer(db, student, scope):
    if not enabled(student) or scope.subject not in SUBJECT_NAMES:
        raise ValueError("practice scope unavailable")
    service = LearningCoreService(db)
    profile = await service.practice_profile(student)
    unavailable = "暂时无法核对你的年级与教材范围，不能统计自主练习提交记录。"
    if not profile:
        return ProgressAnswer(unavailable, "missing_profile", 0)
    start, end, zone = week_window(scope.period, datetime.now(timezone.utc), profile.time_zone)
    name = SUBJECT_NAMES[scope.subject]
    rows = await service.practice_records(student, profile.grade, [scope.subject, name], start, end)
    if rows is None:
        return ProgressAnswer(unavailable, "missing_grade", 0)

    cutoff = f"{end:%m-%d %H:%M} 前" if scope.period == "上周" else "查询时"
    period = f"{scope.period}（{zone}，{start:%Y-%m-%d} 起，至{cutoff}）"
    if not rows:
        return ProgressAnswer(f"{period}，没有查到可核对的{name}自主练习提交记录。"
                              "这不代表没有练习。可以发一道题和你的解题步骤，我来帮你核对。",
                              "no_submissions", 0)
    total = rows[0].total
    lines = [f"{period}，当前年级可见教材中有 {total} 条{name}自主练习提交记录。"]
    for index, row in enumerate(rows, 1):
        title = re.sub(r"[^\w\u4e00-\u9fff +（）()·-]", "", row.title)[:40].strip() or "知识点练习"
        when = row.submitted_at.astimezone(start.tzinfo)
        lines.append(f"- E{index}：{when:%m-%d %H:%M}，{title}")
    if total > len(rows):
        lines.append(f"仅列最近 {len(rows)} 条。")
    lines.append("提交次数不是答对次数。没有核验过的分题结果，不能据此判断错因或薄弱点。")
    if total == 1:
        lines.append("目前只看到一次提交，先试做一道同类题确认一下。")
    else:
        lines.append("建议先独立重做最近提交的一道题，再把题目和思路发来一起核对。")
    return ProgressAnswer("\n".join(lines), "submission_records", 0, tuple(str(row.id) for row in rows))
