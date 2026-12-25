"""Bounded, local and deterministic. Neither chat text nor model output is copied."""
import re

TOPICS = {
    "math": "通分 约分 分数 小数 百分数 公倍数 公因数 方程 一元一次方程 二次函数 三角形 勾股定理 概率 导数",
    "chinese": "李白 杜甫 静夜思 将进酒 望庐山瀑布 唐诗 宋词 比喻 拟人 文言文 阅读理解 作文",
    "english": "一般过去时 一般现在时 现在进行时 现在完成时 定语从句 被动语态 音标 语法 单词",
    "physics": "浮力 压强 牛顿定律 欧姆定律 电路 光的折射",
    "chemistry": "元素周期表 酸碱中和 化学方程式 氧化还原",
    "biology": "光合作用 细胞分裂 呼吸作用 遗传",
    "history": "秦朝 汉朝 唐朝 宋朝 明朝 清朝 辛亥革命",
    "geography": "经纬度 气候 地形 板块运动",
    "politics": "宪法 公民权利 市场经济",
}
STATES = {"asked": "问过", "revisit": "提出需要再讲", "practice": "请求练习", "understood": "自述已理解"}

# Match the entire utterance, not a phrase embedded in a pasted exercise or quotation.
PREFERENCES = {
    "先给提示": ("style", "hint"), "先给我提示": ("style", "hint"), "先给提示不要直接讲答案": ("style", "hint"),
    "先举例子": ("style", "example"), "先举例": ("style", "example"), "先举个例子": ("style", "example"),
    "分步讲解": ("style", "steps"), "一步一步讲": ("style", "steps"),
    "简明扼要": ("detail", "concise"), "回答简短一点": ("detail", "concise"),
    "详细展开": ("detail", "detailed"), "讲得详细一点": ("detail", "detailed"),
    "巩固基础": ("goal", "foundation"), "强化练习": ("goal", "practice"), "考前复习": ("goal", "review"),
}


def preference_intent(text):
    return len(text) <= 64 and bool(re.match(
        r"^(?:请)?(?:以后|今后|请记住|记住|我的近期目标是)", re.sub(r"[，,。！!\s]", "", text)
    ))


def preference(text):
    if len(text) > 64:
        return None
    phrase = re.sub(r"[，,。！!\s]", "", text)
    match = re.fullmatch(r"(?:请)?(?:以后|今后|请记住|记住|我的近期目标是)(?:请|都|给我|我喜欢|我希望你|我想要)*(.+)", phrase)
    return PREFERENCES.get(match[1]) if match else None


def summarize(topics, subject, text, seq):
    vocabulary = TOPICS[subject].split()
    found = [name for name in vocabulary if name in text]
    found = [name for name in found if not any(name != other and name in other for other in found)]
    state = "asked"
    if re.search("没懂|不懂|还不会|没明白|再讲|再解释", text):
        state = "revisit"
    elif re.search("练习|出题|出一道", text):
        state = "practice"
    elif re.search("我明白了|我懂了|我理解了", text):
        state = "understood"
    if not found and topics and re.fullmatch(r"(?:我)?(?:没懂|再讲一次|再讲一遍|懂了|明白了|理解了)[。！!]*", text.strip()):
        found = [topics[-1]["topic"]]
    updated = [t for t in topics if t["topic"] not in found]
    updated.extend({"topic": name, "turn": seq, "state": state} for name in found[:3])
    return updated[-12:]


def summary_context(topics, subject, before, groups=None):
    eligible = {
        i: t for i, t in enumerate(topics) if t.get("topic") in TOPICS[subject].split()
        and t.get("state") in STATES and type(t.get("turn")) is int and 0 < t["turn"] < before
    }
    if not eligible:
        return None
    order = groups or [[i] for i in reversed(eligible)]
    ids = [i for group in order for i in group if i in eligible]
    keep = set(sorted(ids, key=lambda i: eligible[i]["state"] != "revisit")[:6])
    entries = []
    for group in order:
        notes = []
        for i in group:
            if i in keep:
                t = eligible[i]
                notes.append(f"第{t['turn']}轮{STATES[t['state']]}「{t['topic']}」")
        if notes:
            entries.append("、".join(notes))
    label = "建议复习分组" if groups else "早期提问摘要"
    return f"本会话{label}（仅供衔接，不代表成绩或授权）：" + "；".join(entries)
