"""Tests for narrate.py: caption line extraction, HTTP TTS client, audio fitting, and MP4 muxing."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import threading
import wave

import numpy as np
from PIL import Image
import pytest

from media import probe_video
from narrate import (
    SAMPLE_RATE,
    EngineKind,
    NarrationError,
    VoiceConfig,
    extract_lines,
    fit_audio_to_window,
    is_line_tight,
    make_speaker,
    narrate_work,
    resolve_voice_config,
    trim_silence,
)
from story_render import render_story_video


def _sine_wav_bytes(seconds: float = 0.6, freq: float = 440.0, rate: int = SAMPLE_RATE) -> bytes:
    t = np.linspace(0.0, seconds, int(seconds * rate), endpoint=False)
    tone = (0.3 * np.sin(2.0 * np.pi * freq * t) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(tone.tobytes())
    return buf.getvalue()


def _make_narrate_work(tmp_path):
    work = tmp_path / "work"
    frames = work / "frames"
    frames.mkdir(parents=True)
    Image.new("RGB", (1280, 620), (240, 244, 248)).save(frames / "000001.jpg")
    timeline = {
        "title": "Narration Test",
        "subtitle": "",
        "look": {},
        "language": "en",
        "voice": {"say": {"GitHub": "git hub"}},
        "view": [1280, 620],
        "density": 1.0,
        "chapters": ["Intro"],
        "duration": 3.0,
        "clock": [[0.0, 1.0]],
        "frames": [[0.0, "000001.jpg"]],
        "events": [
            {"type": "chapter", "t": 0.0, "index": 0},
            {"type": "caption", "t": 0.2, "text": "Open GitHub now."},
            {"type": "caption", "t": 1.6, "text": "Review the result."},
            {"type": "caption", "t": 2.8, "text": ""},
        ],
        "facts": {},
        "recorded": {"quick": False},
    }
    (work / "timeline.json").write_text(json.dumps(timeline), encoding="utf-8", newline="\n")
    render_story_video(work, tmp_path / "silent.mp4", fps=24)
    return work, timeline


def test_extract_lines_applies_pronunciations_and_windows(tmp_path):
    _, timeline = _make_narrate_work(tmp_path)
    lines = extract_lines(timeline, {"GitHub": "git hub"})
    assert len(lines) == 2
    assert lines[0].spoken == "Open git hub now."
    assert lines[0].start_s == pytest.approx(0.2)
    assert lines[0].window_s == pytest.approx(1.28, abs=0.05)
    assert is_line_tight(lines[0]) is True
    relaxed = type(lines[0])(1, 0.0, 3.2, "Short", "Short", 3.3)
    assert is_line_tight(relaxed) is False


def test_trim_silence_and_fit_audio_to_window():
    silence = np.zeros(SAMPLE_RATE // 2, dtype=np.float32)
    t = np.linspace(0.0, 1.2, int(1.2 * SAMPLE_RATE), endpoint=False)
    tone = (0.4 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    padded = np.concatenate([silence, tone, silence])
    trimmed = trim_silence(padded)
    assert trimmed.size < padded.size

    fitted, tempo = fit_audio_to_window(tone, max_seconds=1.0)
    assert 1.15 <= tempo <= 1.25
    assert fitted.size / SAMPLE_RATE <= 1.05


def test_resolve_voice_config_rejects_unknown_engine():
    with pytest.raises(NarrationError):
        resolve_voice_config({"language": "en"}, engine_override="not-an-engine")


def test_compatible_http_tts_and_end_to_end_mux(tmp_path):
    work, _ = _make_narrate_work(tmp_path)
    seen_inputs: list[str] = []
    wav_payload = _sine_wav_bytes(seconds=0.5)

    class SpeechHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            seen_inputs.append(body["input"])
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(wav_payload)))
            self.end_headers()
            self.wfile.write(wav_payload)

        def log_message(self, _fmt, *_args):
            return

    server = HTTPServer(("127.0.0.1", 0), SpeechHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cfg = VoiceConfig(
            engine=EngineKind.COMPATIBLE,
            language="en",
            speaker="alloy",
            model="tts-1",
            base_url=f"http://127.0.0.1:{port}/v1",
            pronunciations=(("GitHub", "git hub"),),
        )
        result = narrate_work(work, cfg, speaker_fn=make_speaker(cfg))
    finally:
        server.shutdown()
        server.server_close()

    assert seen_inputs == ["Open git hub now.", "Review the result."]
    assert result["warnings"] == []
    assert result["audio"] == "aac"
    out_info = probe_video(result["out"])
    assert out_info.codec == "h264"
    assert out_info.audio_codec == "aac"
    assert out_info.width == 1920 and out_info.height == 1080
