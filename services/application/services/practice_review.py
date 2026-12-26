"""Keep unverified submissions separate from reviewed, server-graded answers."""
import re
from datetime import datetime, timezone

from agent_runtime.practice import practice_intent, week_window
from agent_runtime.progress import ProgressAnswer
from application.services.content_service import ContentService
from application.services.learning_core_service import LearningCoreService
from application.services.student_memory import SUBJECT_NAMES
from config import get_settings


def enabled(student):
    cfg = get_settings()
    return bool(student and cfg.agent_progress_enabled and cfg.agent_practice_enabled and
                student in {v.strip() for v in cfg.agent_progress_allowlist.split(",")})


def scope_for(content, subject):
    return practice_intent(content, SUBJECT_NAMES, subject)


def _plain(value, limit):
    text = re.sub(r"[\x00-\x1f\x7f]", " ", value)[:limit].strip()
    # Keep mathematical operators readable in both Markdown and plain text clients.
    return text.translate(str.maketrans({"<": "＜", ">": "＞", "*": "∗", "[": "［", "]": "］", "`": "｀"}))


def _verified_answer(rows, period, name, tz):
    if not rows:
        return ProgressAnswer(f"{period}，未查到已核验的{name}单选题作答。"
                              "自报分数不计入，暂不能判断错因。", "no_verified_answers", 0)
    total, wrong = rows[0].total, rows[0].wrong_count
    lines = [f"{period}，{name}已核验单选题共 {total} 道，答对 {total - wrong} 道，答错 {wrong} 道。"]
    for i, row in enumerate(rows, 1):
        title = _plain(row.title, 40) or "知识点练习"
        selected, key = "ABCDEF"[row.selected_index], "ABCDEF"[row.correct_index]
        result = f"选了 {selected}，正确答案是 {key}" if selected != key else f"答对了，选项 {key}"
        lines.append(f"- E{i}：{row.submitted_at.astimezone(tz):%m-%d %H:%M}，{title}：{result}。")
    if total > len(rows):
        lines.append("仅列出 5 条，错题优先，同类按提交时间倒序。")
    if wrong:
        lines.append(f"\nE1 审核解析：{_plain(rows[0].explanation, 500)}")
        lines.append("建议先重做 E1，对照解析检查你选择答案的那一步。")
    else:
        lines.append("建议换一道同类题，试着说出选择的依据。")
    if total == 1:
        lines.append("目前只看到一次已核验作答，不能据此判断长期掌握情况。")
    return ProgressAnswer("\n".join(lines), "verified_choices", 0, tuple(str(row.id) for row in rows))


async def submission_answer(db, student, scope, *, verified=False):
    if not enabled(student) or scope.subject not in SUBJECT_NAMES:
        raise ValueError("practice scope unavailable")
    service = LearningCoreService(db)
    profile = await service.practice_profile(student)
    unavailable = "暂时无法核对你的年级与教材范围，不能统计自主练习提交记录。"
    if not profile:
        return ProgressAnswer(unavailable, "missing_profile", 0)
    start, end, zone = week_window(scope.period, datetime.now(timezone.utc), profile.time_zone)
    name = SUBJECT_NAMES[scope.subject]
    cutoff = f"{end:%m-%d %H:%M} 前" if scope.period == "上周" else "查询时"
    period = f"{scope.period}（{zone}，{start:%Y-%m-%d} 起，至{cutoff}）"
    if verified:
        if not get_settings().agent_verified_practice_enabled:
            raise ValueError("verified practice unavailable")
        if not ContentService.visible_grade_ranges(profile.grade):
            return ProgressAnswer(unavailable, "missing_grade", 0)
        verified_rows = await service.verified_practice(student, profile.grade, [scope.subject, name], start, end)
        return _verified_answer(verified_rows, period, name, start.tzinfo)
    rows = await service.practice_records(student, profile.grade, [scope.subject, name], start, end)
    if rows is None:
        return ProgressAnswer(unavailable, "missing_grade", 0)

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
