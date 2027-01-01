from io import BytesIO
from unittest.mock import Mock
import wave

import av
import httpx
import pytest

from agent_runtime.progress import is_progress_question
from application.services.voice_audio import transcription_wav
from application.services.voice_service import VoiceService
from config import Settings
from shared.exceptions import BusinessError, ValidationError
from shared.logging import span_id_var, trace_id_var


def recording(container="mp4", codec="aac"):
    audio = BytesIO()
    with av.open(audio, "w", format=container) as output:
        stream = output.add_stream(codec, rate=48000)
        stream.cctx.layout = "stereo"
        frame = av.AudioFrame(format="s16", layout="stereo", samples=48000)
        frame.sample_rate = 48000
        frame.planes[0].update(b"\x00\x10" * 96000)
        for packet in stream.encode(frame) + stream.encode(None):
            output.mux(packet)
    return audio.getvalue()


@pytest.mark.parametrize("container,codec", [("mp4", "aac"), ("webm", "libopus"), ("mp3", "libmp3lame")])
def test_normalizes_recordings(container, codec):
    data = transcription_wav(recording(container, codec))
    with wave.open(BytesIO(data)) as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
        assert 15500 <= wav.getnframes() <= 16500
        assert any(wav.readframes(wav.getnframes()))


def test_rejects_unreadable_recording():
    with pytest.raises(ValidationError):
        transcription_wav(b"not audio")


@pytest.mark.asyncio
@pytest.mark.parametrize("result,expected", [
    ({"text": "我的自主學習任務完成了多少\n"}, "我的自主学习任务完成了多少"),
    ({"data": {"transcript": " It's Tuesday."}}, "It's Tuesday."),
    ({"error": "not a transcript"}, None),
    ({"result": {"error": "invalid"}}, None),
    ({"text": " [BLANK_AUDIO]\n"}, ""),
    ({"text": " "}, ""),
])
async def test_whisper_language_and_result(monkeypatch, result, expected):
    def handler(request):
        assert b'filename="recording.wav"\r\nContent-Type: audio/wav\r\n\r\nRIFF' in request.content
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
        call = service.transcribe(filename="recording.webm", content_type="audio/mp4; codecs=mp4a.40.2", audio=recording())
        if expected == "":
            with pytest.raises(ValidationError, match="没听清"):
                await call
            assert report.call_args.kwargs["message"] == "voice_stt_empty_transcript"
        elif expected is None:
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
