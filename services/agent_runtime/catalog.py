"""The keyword is bound locally. Only the matching entry count reaches the model."""
import re


def catalog_query(text: str) -> str | None:
    match = re.fullmatch(
        r"(?:请|帮我)?(?:查找|查一下|搜索|查询)知识点[：: ]*([\w\u4e00-\u9fff ]{1,40})[？?。！!]*",
        text.strip(),
    )
    return (match[1].strip() or None) if match else None


def directory_answer(entries):
    if entries is None:
        return "暂时没有可用的年级信息，无法确认可查阅的教材范围。"
    if not entries:
        return "当前年级已解析的教材目录里没有匹配的知识点。"
    lines = [f"《{item['book']}》 · {item['chapter']}：{item['title']}" for item in entries]
    return "在当前年级的教材目录中找到：\n" + "\n".join(lines)
