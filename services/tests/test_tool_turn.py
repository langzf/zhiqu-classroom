import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from agent_runtime.progress import is_progress_question, run_progress
from application.services.tool_probe import probe_model
from infrastructure.external.tool_turn import ToolCall, ToolTurn
from interfaces.schemas.model_config import ResolvedModel
from shared.logging import span_id_var, trace_id_var


def config(protocol, stream):
    return ResolvedModel(scene_key="admin_test", provider_type="openai_compatible",
                         model_name="test", api_key="unused", base_url="https://test.invalid/v1",
                         api_protocol=protocol, stream_enabled=stream)


def sse(events):
    return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                          text="".join(f"data: {json.dumps(e)}\n\n" for e in events))


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("case", ["single", "parallel", "error"])
async def test_probe_matrix(monkeypatch, protocol, stream, case):
    requests = []
    count = 2 if case == "parallel" else 1

    def handler(request):
        assert request.headers["x-trace-id"] == "trace-synthetic"
        assert request.headers["x-parent-span-id"] == "span-synthetic"
        body = json.loads(request.content)
        requests.append(body)
        calls = [{"name": "lookup_demo", "arguments": json.dumps({"item": k})} for k in "AB"[:count]]
        first = len(requests) == 1
        if not first:
            results = body.get("input", body.get("messages"))[-count:]
            assert [r.get("call_id", r.get("tool_call_id")) for r in results] == list("AB"[:count])
            text = " ".join(json.loads(r.get("output", r.get("content")))[
                "error_code" if case == "error" else "code"] for r in results)
            assert "tools" not in body
        if protocol == "responses":
            assert body["store"] is False
            if first:
                output = [{"type": "reasoning", "id": "rs", "summary": [], "encrypted_content": "opaque"}]
                output.extend(dict(type="function_call", call_id=k, id="fc_" + k, **f)
                              for k, f in zip("AB", calls))
            else:
                assert body["input"][1]["encrypted_content"] == "opaque"
                output = [{"type": "message", "role": "assistant",
                           "content": [{"type": "output_text", "text": text}]}]
            result = {"id": "resp", "model": "test", "status": "completed", "output": output}
            return sse([{"type": "response.completed", "response": result}]) if stream else httpx.Response(200, json=result)

        if not first:
            assert len(body["messages"][1]["tool_calls"]) == count
        finish = "tool_calls" if first else "stop"
        if stream:
            chunks = []
            if first:
                for idx in reversed(range(count)):
                    f = calls[idx]
                    chunks.extend([{"tool_calls": [{"index": idx, "id": "AB"[idx], "type": "function",
                                                    "function": {"name": f["name"], "arguments": "{"}}]},
                                   {"tool_calls": [{"index": idx, "function": {"arguments": f["arguments"][1:]}}]}])
            else:
                chunks.append({"content": text})
            return sse([{"choices": [{"index": 0, "delta": delta, "finish_reason": None}]} for delta in chunks]
                       + [{"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]}])
        msg = {"role": "assistant", "content": None if first else text}
        if first:
            msg["tool_calls"] = [dict(type="function", id=k, function=f) for k, f in zip("AB", calls)]
        return httpx.Response(200, json={"choices": [{"message": msg, "finish_reason": finish}]})

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **k: httpx.MockTransport(handler))
    trace = trace_id_var.set("trace-synthetic")
    span = span_id_var.set("span-synthetic")
    try:
        result = await probe_model(config(protocol, stream), case)
    finally:
        span_id_var.reset(span)
        trace_id_var.reset(trace)
    assert result["passed"], result
    assert len(requests) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["duplicate", "broken", "truncated", "text", "other_tool"])
async def test_fail_closed(monkeypatch, bad):
    call = dict(type="function_call", call_id="x", id="fc",
                name="other" if bad == "other_tool" else "lookup_demo",
                arguments="{" if bad == "broken" else '{"item":"A"}')
    output = [call, call] if bad == "duplicate" else [call]
    if bad == "text":
        output = [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "OK"}]}]
    events = [{"type": "response.completed", "response": {"status": "completed", "output": output}}]
    if bad == "truncated":
        events = [{"type": "response.output_text.delta", "delta": "partial"}]
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **k: httpx.MockTransport(lambda _: sse(events)))
    result = await probe_model(config("responses", True), "single")
    assert not result["passed"]
    assert result["category"] in {"protocol", "interrupted"}


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled,arguments,turns", [(False, "{}", 0), (True, "{}", 2),
                                                     (True, '{"student_id":"someone"}', 1)])
async def test_pilot_never_uses_untrusted_counts(enabled, arguments, turns):
    read = AsyncMock(return_value=(3, 2))
    model = SimpleNamespace(api_protocol="responses", tool_turn=AsyncMock(side_effect=[
        ToolTurn("", [ToolCall("x", "my_progress", arguments)], []),
        ToolTurn("forged 999", [], []),
    ]))
    result = await run_progress(model, read, enabled=enabled)
    assert result.turns == turns
    assert "3 条，已完成 2 条" in result.text
    read.assert_awaited_once_with()
    assert model.tool_turn.await_count == turns
    assert is_progress_question("我的自主学习任务完成了多少？")
    assert not is_progress_question("我本周的数学任务进度怎么样？")
