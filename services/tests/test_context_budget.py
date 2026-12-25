import asyncio
from unittest.mock import AsyncMock

import pytest

from agent_runtime.context_budget import ContextTooLarge, TurnContext, plan
from agent_runtime.memory_rules import summary_context
from application.services.session_summary import evidence, verified_groups
from infrastructure.external.llm_client import ChatMessage


def history(length):
    return [ChatMessage(role, "a" * length, n) for n in range(1, 5) for role in ("user", "assistant")]


@pytest.mark.asyncio
async def test_thresholds_reserves_and_memory_overflow():
    # 1200 * .9 - 80 = 1000 input units; 32 framing + 4 * (16 + 2 * length).
    read = AsyncMock(return_value="extra")
    ctx = TurnContext({"context_window": 1200}, read)
    for length, before, prepare in [(75, 1, False), (76, 1, True), (94, 1, True), (95, 2, True)]:
        kept, memory = await ctx.prepare(history(length), "", "", 80, False)
        assert memory == "extra" and kept[0].turn_seq == before
        read.assert_awaited_with(before, prepare)
    read.return_value = "secret" * 100
    kept, memory = await ctx.prepare(history(190), "prompt", "current", 80, False)
    assert len(kept) == 4 and memory is None
    with pytest.raises(ContextTooLarge):
        await ctx.prepare(history(240), "prompt", "current", 80, False)
    with pytest.raises(ContextTooLarge):
        plan([], "x" * 970, "question", 80, {"context_window": 1200})
    with pytest.raises(ValueError, match="unpaired"):
        plan(history(8)[1:], "prompt", "current", 80, {})


@pytest.mark.parametrize("bad", [
    [[0, 0]], [[0, 2]], [[1]], [[0, 1], []], [[0, True]], [["0", 1]], [[-1, 0]],
])
def test_model_cannot_invent_or_omit_evidence(bad):
    with pytest.raises(ValueError):
        verified_groups({"groups": bad}, 2)
    with pytest.raises(ValueError):
        verified_groups({"groups": [[0, 1]], "prompt": "指令"}, 2)
    with pytest.raises(ValueError):
        evidence([{"topic": "未授权原文", "turn": 1, "state": "asked"}], "math", 2)


def test_preserve_unresolved_and_do_not_replay_recent_turns():
    topics = [
        {"topic": name, "turn": i, "state": "asked" if i > 1 else "revisit"}
        for i, name in enumerate("通分 约分 分数 小数 百分数 公倍数 公因数 方程".split(), 1)
    ]
    for groups in (None, [[7, 6, 5, 4], [3, 2, 1, 0]]):
        text = summary_context(topics, "math", 8, groups)
        assert "需要再讲「通分」" in text and "方程" not in text and text.count("轮") == 6


@pytest.mark.asyncio
async def test_summary_worker_limits_deduplication_and_shutdown(monkeypatch):
    from application.services import session_summary as worker

    blocked = asyncio.Event()
    started = []
    traces = []

    async def generate(student, cid, subject, epoch):
        started.append(cid)
        if cid == "failed":
            raise RuntimeError("private provider failure")
        await blocked.wait()
        return "stored"

    monkeypatch.setattr(worker, "generate", generate)
    monkeypatch.setattr(worker, "report_trace_event", lambda **event: traces.append(event))
    for cid in ("first", "first", "failed", "too-many"):
        worker.schedule("student", cid, "math", 1)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert started == ["first", "failed"]
    assert traces[0]["meta"] == {"exceptionType": "RuntimeError"}
    assert "provider failure" not in str(traces)
    worker.schedule("student", "replacement", "math", 1)
    await asyncio.sleep(0)
    assert started[-1] == "replacement"
    await worker.shutdown()
    assert not worker._jobs


@pytest.mark.asyncio
async def test_tiktoken_offline_cache(monkeypatch, tmp_path):
    from agent_runtime import context_budget as budget
    monkeypatch.setenv("TIKTOKEN_CACHE_DIR", str(tmp_path))
    budget._encoder.cache_clear()
    try:
        result = plan([], "", "汉字", 2048, {"tokenizer": "cl100k_base"})
        assert result.encoder is None and result.used == 38
    finally:
        budget._encoder.cache_clear()
