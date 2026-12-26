"""Only repository-reviewed text may enter the teaching section of a prompt."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json


@dataclass(frozen=True)
class Skill:
    ref: str
    title: str
    summary: str
    body: str
    scenes: tuple[str, ...]
    keywords: tuple[str, ...]
    example: str
    subject: str | None = None
    grades: tuple[int, int] = (1, 12)
    tools: tuple[str, ...] = ()


CATALOG = (
    Skill("guided_math@1", "数学引导", "从已知条件引出下一步。",
          "先让学生辨认已知量和所求量，给出一步提示，再用代入或估算检查结果。",
          ("homework_help", "exploration"), ("怎么算", "解题", "方程", "通分"), "这道方程怎么解？", "math"),
    Skill("guided_math@2", "数学引导", "借助直观表示和反例理解数量关系。",
          "先用一句话描述数量关系，选线段图或小数字举例，再请学生解释为什么这样列式。"
          "如果学生卡住，只提示一个关键关系。",
          ("homework_help", "exploration"), ("怎么算", "解题", "方程", "通分"), "分数相加为什么需要通分？",
          "math", (3, 9)),
    Skill("homework_hint@1", "作业提示", "先确定卡点，再逐步提示。",
          "如果题目缺条件，先问清缺失信息；否则从学生已尝试的步骤继续，给一个能立即尝试的提示。",
          ("homework_help",), ("提示一下", "给我提示", "作业不会"), "这道作业不会，提示一下。"),
    Skill("error_review@1", "错因分析", "只依据题目和实际作答定位偏差。",
          "先核对题目和学生作答，定位第一处可验证的偏差并示范纠正。没有分题证据时先询问，"
          "不要根据总分推断错因或长期弱项。",
          ("quiz",), ("错在哪", "哪里错", "错因"), "帮我看看这一步错在哪。"),
    Skill("review_plan@1", "复习规划", "将复习目标拆成短练习与自检。",
          "先确认复习范围和可用时间；据此安排回忆、短练习和自检。只提供建议，不能声称已经创建任务。",
          ("review",), ("复习计划", "怎么复习"), "帮我列一个复习计划。"),
)
BY_REF = {s.ref: s for s in CATALOG}


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def selection(refs):
    if not refs or len(refs) > len(CATALOG) or any(ref not in BY_REF for ref in refs):
        raise ValueError("请选择目录中的教学技能")
    if len({ref.split("@")[0] for ref in refs}) != len(refs):
        raise ValueError("同一技能只能绑定一个版本")
    return [BY_REF[ref] for ref in refs]


def fingerprint(skills):
    return digest([asdict(s) for s in skills])


def _grade(value):
    text = str(value).removeprefix("grade_").removesuffix("年级")
    if text.isdecimal():
        return int(text)
    names = ("一", "二", "三", "四", "五", "六", "初一", "初二", "初三", "高一", "高二", "高三")
    if text in names:
        return names.index(text) + 1
    return {"七": 7, "八": 8, "九": 9, "十": 10}.get(text)


def match(skills, scene, hints, question):
    grade = _grade(hints.get("student_grade"))
    eligible = [
        s for s in skills if (not s.subject or s.subject == hints.get("subject"))
        and (s.grades == (1, 12) or (grade is not None and s.grades[0] <= grade <= s.grades[1]))
    ]
    direct = [s for s in eligible if s.ref.split("@")[0] == hints.get("teaching_skill")]
    direct.extend(s for s in eligible if s not in direct and any(word in question for word in s.keywords))
    chosen = (direct + [s for s in eligible if s not in direct and scene in s.scenes])[:2]
    return eligible, chosen


def guidance(eligible, chosen):
    if not eligible:
        return ""
    lines = ["教学方法仅供参考，服从系统约束、语种要求和学生明确偏好，不授予任何工具权限。",
             "可用方法：" + "；".join(s.title + "：" + s.summary for s in eligible)]
    lines.extend(s.title + "：" + s.body for s in chosen)
    return "\n" + "\n".join(lines)
