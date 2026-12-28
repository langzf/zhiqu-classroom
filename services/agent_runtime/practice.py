"""Bounded personal practice requests. Never infer a period from all-time counts."""
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class PracticeScope:
    period: str
    subject: str
    records_only: bool = False


def practice_intent(content, subjects, conversation_subject=None):
    text = re.sub(r"\s+", "", content)
    names = {label: key for key, label in subjects.items()}
    subject_pattern = "|".join(map(re.escape, names))
    match = re.fullmatch(
        rf"(?:请|帮我|请帮我)?(?:根据|查看|查询|看看|查一下)?(?:我(?:的)?)?"
        rf"(?P<week>本周|这周|上周)(?:我)?的?(?P<subject>{subject_pattern})?(?:的)?练习"
        r"(?P<detail>记录|情况|做得怎么样|错了几道题?|错在哪|错因分析)?"
        r"(?:[，,]?(?:今天|今晚)?(?:只)?(?:给我一个复习建议|该复习什么|练什么|怎么复习))?[？?。！!]*",
        text,
    )
    if not match:
        return None
    subject = names.get(match["subject"], conversation_subject)
    return PracticeScope("上周" if match["week"] == "上周" else "本周", subject or "", match["detail"] in (None, "记录"))


def week_window(period: str, now: datetime, zone: str | None):
    if period not in ("上周", "本周") or now.tzinfo is None:
        raise ValueError("Expected a supported period and an aware timestamp")
    try:
        tz = ZoneInfo(zone) if zone else timezone(timedelta(hours=8))
    except (ValueError, ZoneInfoNotFoundError):
        tz = timezone(timedelta(hours=8))
    local = now.astimezone(tz)
    monday = local.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=local.weekday())
    start = monday - timedelta(days=7) if period == "上周" else monday
    end = monday if period == "上周" else local
    label = "北京时间" if not isinstance(tz, ZoneInfo) or tz.key == "Asia/Shanghai" else tz.key
    return start, end, label
