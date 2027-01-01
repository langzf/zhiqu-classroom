"""Normalize browser and WeChat recordings for speech recognition."""

from io import BytesIO
import wave

import av

from shared.exceptions import ValidationError


SAMPLE_RATE = 16_000


def transcription_wav(audio: bytes) -> bytes:
    # Inspect the container itself. Older web clients label MP4 recordings as WebM.
    # Accept only local media containers, never playlists or external references.
    if len(audio) > 16 * 1024 * 1024:
        raise ValidationError("录音文件过大，请分段录音。")
    options = {
        "format_whitelist": "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,ogg,wav,mp3,aac,flac",
        "protocol_whitelist": "",
    }
    output = BytesIO()
    try:
        with av.open(BytesIO(audio), options=options) as source, wave.open(output, "wb") as wav:
            wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
            if not source.streams.audio:
                raise ValidationError("未找到音轨，请重新录音。")
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)

            def write_frames(frame: av.AudioFrame | None) -> None:
                for pcm in resampler.resample(frame):
                    if wav.tell() + pcm.samples > SAMPLE_RATE * 120:
                        raise ValidationError("录音超过两分钟，请分段录音。")
                    # FFmpeg can pad the last plane for alignment.
                    wav.writeframesraw(bytes(pcm.planes[0])[:pcm.samples * 2])

            for frame in source.decode(audio=0):
                write_frames(frame)
            write_frames(None)
            if not wav.tell():
                raise ValidationError("录音为空，请按住话筒重新录音。")
    except (av.FFmpegError, ValueError, EOFError) as exc:
        raise ValidationError("无法读取录音，请重新录音。") from exc
    return output.getvalue()
