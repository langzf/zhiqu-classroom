import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from application.services.model_config_service import ModelConfigService
from application.services.tutor_service import TutorService
from infrastructure.external.llm_client import ChatMessage, LLMClient, ModelCallError
from interfaces.schemas.model_config import ModelConfigUpdate, ResolvedModel


def config(**options):
    return ResolvedModel(
        scene_key="tutor_chat", provider_type="openai_compatible",
        model_name="my-model", api_key="test", base_url="https://example.invalid/v1",
        **options,
    )


def response(body):
    if isinstance(body, list):
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"},
            text="".join(f"data: {json.dumps(item)}\n\n" for item in body),
        )
    return httpx.Response(200, json=body)


def completed():
    return {
        "id": "resp_test", "model": "my-model", "status": "completed",
        "output": [{"type": "message", "role": "assistant",
                    "content": [{"type": "output_text", "text": "你好"}]}],
        "usage": {"input_tokens": 5, "output_tokens": 2, "total_tokens": 7},
    }


@pytest.fixture
def upstream(monkeypatch):
    requests = []
    replies = []

    def handle(request):
        requests.append((request.url.path, json.loads(request.content)))
        return replies.pop(0)

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **_: httpx.MockTransport(handle))
    return requests, replies


def test_options():
    assert config().api_protocol == "chat_completions"
    assert ModelConfigUpdate(display_name="new").model_dump(exclude_unset=True) == {"display_name": "new"}
    for bad in ({"api_protocol": "unknown"}, {"timeout_seconds": 0}, {"max_retries": -1}):
        with pytest.raises(ValidationError):
            ModelConfigUpdate(**bad)


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["chat_completions", "responses"])
@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("sync", [True, False])
async def test_protocol(upstream, protocol, stream, sync):
    requests, replies = upstream
    client = LLMClient.from_config(config(api_protocol=protocol, stream_enabled=stream))
    uses_stream = stream and (not sync or protocol == "responses")
    if protocol == "responses":
        body = [
            {"type": "response.output_text.delta", "delta": "你"},
            {"type": "response.output_text.delta", "delta": "好"},
            {"type": "response.completed", "response": completed()},
        ] if uses_stream else completed()
    elif uses_stream:
        body = [{"choices": [{"delta": {"content": "你好"}, "finish_reason": "stop"}]}]
    else:
        body = {"choices": [{"message": {"content": "你好"}, "finish_reason": "stop"}]}
    replies.append(response(body))
    args = dict(user_content="new", history=[ChatMessage("assistant", "last")],
                system_prompt="system", max_tokens=256)
    try:
        if sync:
            result = await client.chat(**args)
            assert result.content == "你好"
            if protocol == "responses":
                assert result.total_tokens == 7
        else:
            assert "".join([c.delta async for c in client.chat_stream(**args)]) == "你好"
    finally:
        await client.close()
    [(path, data)] = requests
    assert data["stream"] is uses_stream
    if protocol == "responses":
        assert path == "/v1/responses"
        assert data["store"] is False and data["instructions"] == "system"
        assert data["max_output_tokens"] == 256
        assert [m["content"] for m in data["input"]] == ["last", "new"]
    else:
        assert path == "/v1/chat/completions" and data["max_tokens"] == 256
        assert [m["content"] for m in data["messages"]] == ["system", "last", "new"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status,code,category", [
    (503, "model_not_found", "model"), (500, "convert_request_failed", "protocol"),
    (429, "insufficient_quota", "quota"), (401, "invalid_api_key", "auth"),
])
async def test_permanent_error_no_retry(upstream, status, code, category):
    requests, replies = upstream
    replies.append(httpx.Response(status, json={"error": {"code": code, "message": "secret"}}))
    client = LLMClient.from_config(config())
    try:
        with pytest.raises(ModelCallError) as error:
            await client.chat("question")
        assert error.value.category == category
        assert "secret" not in str(error.value)
        assert len(requests) == 1
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["chat_completions", "responses"])
@pytest.mark.parametrize("stream", [True, False])
async def test_memory_rechecked_before_retry(upstream, protocol, stream):
    requests, replies = upstream
    reader = AsyncMock(side_effect=["先给提示", None])
    body = completed() if protocol == "responses" else {
        "choices": [{"message": {"content": "你好"}, "finish_reason": "stop"}],
    }
    replies.extend([httpx.Response(502), response(body)])
    client = LLMClient.from_config(config(api_protocol=protocol, stream_enabled=False, max_retries=1))
    try:
        args = dict(user_content="当前问题", system_prompt="教学规则", memory_reader=reader)
        if stream:
            assert "".join([c.delta async for c in client.chat_stream(**args)]) == "你好"
        else:
            assert (await client.chat(**args)).content == "你好"
        key = "input" if protocol == "responses" else "messages"
        first, second = [payload[key] for _, payload in requests]
        assert first[-2] == {"role": "user", "content": "先给提示"}
        assert first[-1] == second[-1] == {"role": "user", "content": "当前问题"}
        assert "先给提示" not in str(requests[1])
        assert reader.await_count == 2
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["chat_completions", "responses"])
async def test_window_overflow_only_one_compact_retry(upstream, protocol):
    from agent_runtime.context_budget import TurnContext
    requests, replies = upstream
    reader = AsyncMock(return_value="本人偏好")
    budget = TurnContext({"context_window": 4096}, reader)
    history = [ChatMessage(role, f"{role}-{n}", n) for n in range(1, 10) for role in ("user", "assistant")]
    replies.extend([httpx.Response(400, json={"error": {"code": "context_length_exceeded"}}) for _ in range(2)])
    client = LLMClient.from_config(config(api_protocol=protocol, stream_enabled=False, max_retries=3))
    try:
        with pytest.raises(ModelCallError, match="缩短问题"):
            await client.chat("当前问题", system_prompt="系统", history=history, max_tokens=500, memory_reader=budget)
        assert len(requests) == 2 and reader.await_count == 1
        key = "input" if protocol == "responses" else "messages"
        first, retry = [payload[key] for _, payload in requests]
        assert "本人偏好" in str(first) and "本人偏好" not in str(retry)
        assert len(first) > len(retry)
        assert [m["content"] for m in retry[-5:]] == ["user-8", "assistant-8", "user-9", "assistant-9", "当前问题"]
        assert all(str(payload).count("当前问题") == 1 for _, payload in requests)
        assert all("系统" in str(payload) for _, payload in requests)
        with pytest.raises(ModelCallError, match="缩短问题"):
            await client.chat("太长" * 1000, memory_reader=budget)
        assert len(requests) == 2
        replies.append(httpx.Response(400, json={"error": {"code": "context_length_exceeded"}}))
        with pytest.raises(ModelCallError, match="缩短问题"):
            await client.chat("当前问题", history=history[-4:], memory_reader=TurnContext({}, AsyncMock(return_value=None)))
        assert len(requests) == 3
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_partial_stream_does_not_retry_overflow(upstream):
    from agent_runtime.context_budget import TurnContext
    requests, replies = upstream
    replies.append(response([
        {"type": "response.output_text.delta", "delta": "已经输出"},
        {"type": "response.failed", "response": {"error": {"code": "context_length_exceeded"}}},
    ]))
    client = LLMClient.from_config(config(api_protocol="responses", max_retries=2))
    try:
        with pytest.raises(ModelCallError, match="缩短问题"):
            async for _ in client.chat_stream("问题", memory_reader=TurnContext({}, AsyncMock(return_value=None))):
                pass
        assert len(requests) == 1
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_memory_failure_is_optional_and_private(monkeypatch):
    import asyncio
    from application.services import student_memory as memory

    monkeypatch.setattr(memory, "available", lambda _: True)
    traces = []
    monkeypatch.setattr(memory, "report_trace_event", lambda **event: traces.append(event))
    monkeypatch.setattr(memory, "_read", AsyncMock(side_effect=RuntimeError("private data")))
    assert await memory.recall("student-id", "math") is None
    monkeypatch.setattr(memory, "_read", lambda *_: asyncio.sleep(1))
    assert await memory.recall("student-id", "math") is None
    assert [t["meta"]["exceptionType"] for t in traces] == ["RuntimeError", "TimeoutError"]
    assert "student-id" not in str(traces) and "private data" not in str(traces)


@pytest.mark.asyncio
async def test_stream_failure_no_history(upstream, monkeypatch):
    requests, replies = upstream
    replies.append(response([{"type": "response.output_text.delta", "delta": "partial"}]))
    monkeypatch.setattr(ModelConfigService, "resolve_model", AsyncMock(return_value=config(api_protocol="responses")))
    svc = TutorService(AsyncMock(), student_id="student")
    svc.get_conversation = AsyncMock(return_value=SimpleNamespace(id="abc", scene="free_chat", status="active", context={}))
    svc._load_history = AsyncMock(return_value=[])
    events = [e async for e in svc.send_and_reply_stream("abc", "test", admin=True)]
    assert "partial" in events[0] and "error" in events[1] and "[DONE]" in events[2]
    assert len(requests) == 1
    svc.db.add_all.assert_not_called()
    svc.db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_pilot_stream_commit_failure_does_not_publish_answer(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr(ModelConfigService, "resolve_model", AsyncMock(return_value=config(api_protocol="responses")))
    db = AsyncMock()
    db.add_all = Mock()
    db.commit.side_effect = RuntimeError("database unavailable")
    svc = TutorService(db, student_id="student")
    svc.require_active = AsyncMock(return_value=SimpleNamespace(id="abc", message_count=0))
    svc._load_history = AsyncMock(return_value=[])
    svc._pilot_reply = AsyncMock(return_value="uncommitted answer")
    events = [e async for e in svc.send_and_reply_stream("abc", "question")]
    assert len(events) == 2 and "会话保存失败" in events[0] and "[DONE]" in events[1]
    assert "uncommitted answer" not in str(events)
    db.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_transient_retry_and_sanitized_trace(upstream, monkeypatch):
    requests, replies = upstream
    replies.extend([
        httpx.Response(502, text="sensitive upstream detail"),
        response({"choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}]}),
    ])
    traces = []
    monkeypatch.setattr("infrastructure.external.llm_client.report_trace_event",
                        lambda **event: traces.append(event))
    client = LLMClient.from_config(config(max_retries=1))
    try:
        assert (await client.chat("private question")).content == "OK"
    finally:
        await client.close()
    assert len(requests) == 2
    assert traces[0]["status_code"] == 502
    assert traces[1]["meta"]["attempt"] == 2
    assert "private question" not in repr(traces)
    assert "sensitive upstream detail" not in repr(traces)


@pytest.mark.asyncio
async def test_response_failed_event(upstream):
    requests, replies = upstream
    replies.append(response([{
        "type": "response.failed",
        "response": {"status": "failed", "error": {"code": "insufficient_quota", "message": "quota"}},
    }]))
    client = LLMClient.from_config(config(api_protocol="responses"))
    try:
        with pytest.raises(ModelCallError) as error:
            await client.chat("question")
        assert error.value.category == "quota"
        assert len(requests) == 1
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.parametrize("stream", [False, True])
async def test_image_format_and_no_silent_downgrade(protocol, stream, upstream):
    requests, replies = upstream
    options = dict(api_protocol=protocol, stream_enabled=stream)
    client = LLMClient.from_config(config(**options))
    images = (b"\xff\xd8\xfftest",)
    try:
        with pytest.raises(ValueError):
            await client.chat("sample", images=images)
        assert not requests
    finally:
        await client.close()
    client = LLMClient.from_config(config(**options, capabilities=["chat", "vision"]))
    if protocol == "responses":
        body = [{"type": "response.output_text.delta", "delta": "ok"},
                {"type": "response.completed", "response": completed()}] if stream else completed()
    else:
        body = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}
    replies.append(response(body))
    try:
        await client.chat("sample", images=images, system_prompt="test")
        payload = requests[0][1]
        text, image = payload["input" if protocol == "responses" else "messages"][-1]["content"]
        assert text["text"] == "sample"
        if protocol == "responses":
            assert image["type"] == "input_image"
            assert image["image_url"].startswith("data:image/jpeg;base64,")
        else:
            assert image["type"] == "image_url"
            assert image["image_url"]["url"].startswith("data:image/jpeg;base64,")
    finally:
        await client.close()
