"""Read-only pilot. The model may select a tool, never a student or a grade."""
import asyncio
import json
import re
from dataclasses import dataclass
from typing import Awaitable, Callable, Protocol


class Model(Protocol):
    api_protocol: str

    async def tool_turn(self, items: list[dict], functions: list[dict]): ...


PROGRESS = {
    "name": "my_progress",
    "description": "Count all personal study tasks and completed tasks for the signed-in student.",
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}


def is_progress_question(content: str) -> bool:
    # Narrow opt-in: a time or subject qualifier must never get all-time counts.
    return bool(re.fullmatch(
        r"(?:请问|帮我看看|查看)?(?:我(?:的)?)?(?:自主学习任务|个人学习任务)"
        r"(?:完成了多少(?:个)?|完成情况(?:怎么样)?|进度(?:怎么样)?|完成了几个|一共完成了多少)[？?。！!]*",
        re.sub(r"\s+", "", content),
    ))


def unsupported_progress_scope(content: str) -> bool:
    text = re.sub(r"\s+", "", content)
    return (
        "任务" in text and bool(re.search(r"完成情况|进度|完成(?:了)?(?:多少|几|哪些)|多少(?:个|条)?任务", text))
        and bool(re.search(r"(?:这|本|上|下)(?:个)?(?:周|星期|月|学期|季度|年)|今天|昨天|最近|过去|近\d+天|\d+月", text))
    )


@dataclass(frozen=True)
class ProgressAnswer:
    text: str
    outcome: str
    turns: int
    evidence: tuple[str, ...] = ()

    def local_metadata(self):
        return {"local_query": True, "source_task_ids": list(self.evidence)}


async def run_read_only(model: Model, tool: dict, read: Callable[[], Awaitable[tuple[dict, str, str]]],
                        *, enabled: bool) -> ProgressAnswer:
    """One validated call, one continuation. Business data always owns the rendered facts."""
    items = [{"role": "user", "content": (
        f"Call {tool['name']} once with no arguments. After the result, reply with exactly "
        + ("completed/total in digits." if tool["name"] == "my_progress" else "the number of matches in digits.")
        + " No other text."
    )}]
    turns = 0
    reason = "unverified"
    first = None
    if enabled:
        try:
            turns = 1
            async with asyncio.timeout(26):
                candidate = await model.tool_turn(items, [tool])
            if len(candidate.calls) != 1:
                raise ValueError("expected one call")
            call = candidate.calls[0]
            if call.name != tool["name"] or json.loads(call.arguments) != {}:
                raise ValueError("unsupported arguments")
            first = candidate
        except Exception as exc:
            reason = getattr(exc, "category", type(exc).__name__)

    async with asyncio.timeout(3):
        output, expected, answer = await read()
    if first:
        try:
            outputs = {call.call_id: json.dumps(output)}
            items += first.continuation(outputs, responses=model.api_protocol == "responses")
            turns = 2
            async with asyncio.timeout(26):
                final = await model.tool_turn(items, [])
            reason = "verified" if final.text.strip() == expected else "mismatch"
        except Exception as exc:
            reason = getattr(exc, "category", type(exc).__name__)
    return ProgressAnswer(answer, reason, turns)


async def run_progress(model: Model, read_counts: Callable[[], Awaitable[tuple[int, int]]],
                       *, enabled: bool) -> ProgressAnswer:
    async def read():
        total, completed = await read_counts()
        text = f"你的自主学习任务共 {total} 条，已完成 {completed} 条。" if total else "你目前还没有自主学习任务。"
        return {"completed": completed, "total": total}, f"{completed}/{total}", text

    return await run_read_only(model, PROGRESS, read, enabled=enabled)
