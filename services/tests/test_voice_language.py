from unittest.mock import Mock

import httpx
import pytest

from agent_runtime.progress import is_progress_question
from application.services.voice_service import VoiceService
from config import Settings
from shared.exceptions import BusinessError
from shared.logging import span_id_var, trace_id_var


@pytest.mark.asyncio
@pytest.mark.parametrize("result,expected", [
    ({"text": "我的自主學習任務完成了多少\n"}, "我的自主学习任务完成了多少"),
    ({"data": {"transcript": " It's Tuesday."}}, "It's Tuesday."),
    ({"error": "not a transcript"}, None),
    ({"result": {"error": "invalid"}}, None),
])
async def test_whisper_language_and_result(monkeypatch, result, expected):
    def handler(request):
        assert b'name="language"\r\n\r\nauto' in request.content
        assert request.headers["x-trace-id"] == "voice-test"
        assert request.headers["x-parent-span-id"] == "voice-span"
        return httpx.Response(200, json=result)

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(transport=httpx.MockTransport(handler)))
    report = Mock()
    monkeypatch.setattr("application.services.voice_service.report_trace_event", report)
    service = VoiceService(None, Settings(stt_service_url="https://stt.invalid"))
    trace, span = trace_id_var.set("voice-test"), span_id_var.set("voice-span")
    try:
        call = service.transcribe(filename="test.mp3", content_type="audio/mpeg", audio=b"sample")
        if expected is None:
            with pytest.raises(BusinessError) as exc:
                await call
            assert exc.value.status_code == 502
            assert report.call_args.kwargs["message"] == "voice_stt_invalid_response"
            assert "voice_stt_request_success" not in str(report.call_args_list)
        else:
            text = await call
            assert text == expected
            if "任务" in expected:
                assert is_progress_question(text)
    finally:
        trace_id_var.reset(trace)
        span_id_var.reset(span)
