"""Optional spoken narration for recorded web-story demos: local Kokoro CPU or remote HTTP TTS APIs.

Reads `work/timeline.json` and `work/render.json`, speaks each caption line, fits each clip into its
caption window, levels loudness (EBU R128), and muxes onto the silent MP4 without re-encoding video.

usage:
  uv run --no-project --with pillow --with numpy --with imageio-ffmpeg python narrate.py lines --work work/
  uv run --no-project --with pillow --with numpy --with imageio-ffmpeg python narrate.py build --work work/
  uv run --no-project --with pillow --with numpy --with imageio-ffmpeg --with sherpa-onnx \\
      python narrate.py build --work work/ --engine kokoro --speaker af_maple
"""
from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass
from enum import Enum
import importlib
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tarfile
import time
import urllib.error
import urllib.request
import wave

import numpy as np

from media import FFMPEG, configure_utf8, probe_video
from text_timing import LANGUAGES, estimate_reading_time, resolve_language, spoken_text

SAMPLE_RATE = 24000
KOKORO_ARCHIVE_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-multi-lang-v1_1.tar.bz2"
)
KOKORO_V1_1_VOICES = (
    "af_maple", "af_sol", "bf_vale",
    "zf_001", "zf_002", "zf_003", "zf_004", "zf_005", "zf_006", "zf_007", "zf_008",
    "zf_039", "zm_013",
)
OPENAI_DEFAULT_BASE = "https://api.openai.com/v1"
ELEVENLABS_DEFAULT_BASE = "https://api.elevenlabs.io/v1/text-to-speech"
DASHSCOPE_DEFAULT_BASE = "https://dashscope.aliyuncs.com"


class EngineKind(str, Enum):
    """Supported TTS engines."""
    KOKORO = "kokoro"
    OPENAI = "openai"
    COMPATIBLE = "compatible"
    ELEVENLABS = "elevenlabs"
    DASHSCOPE = "dashscope"


DEFAULT_MODELS = {
    EngineKind.OPENAI: "gpt-4o-mini-tts",
    EngineKind.COMPATIBLE: "tts-1",
    EngineKind.ELEVENLABS: "eleven_multilingual_v2",
    EngineKind.DASHSCOPE: "qwen3-tts-flash",
}
DEFAULT_SPEAKERS = {
    EngineKind.KOKORO: {"en": "af_maple", "zh": "zf_039"},
    EngineKind.OPENAI: {"en": "cedar", "zh": "marin"},
    EngineKind.COMPATIBLE: {"en": "alloy", "zh": "alloy"},
    EngineKind.DASHSCOPE: {"en": "Ethan", "zh": "Cherry"},
}
API_KEY_ENVS = {
    EngineKind.OPENAI: ("DEMO_TTS_API_KEY", "OPENAI_API_KEY"),
    EngineKind.COMPATIBLE: ("DEMO_TTS_API_KEY", "OPENAI_API_KEY"),
    EngineKind.ELEVENLABS: ("DEMO_TTS_API_KEY", "ELEVENLABS_API_KEY"),
    EngineKind.DASHSCOPE: ("DEMO_TTS_API_KEY", "DASHSCOPE_API_KEY"),
}


class NarrationError(RuntimeError):
    """Raised when a TTS engine or audio mix step cannot complete."""


@dataclass(frozen=True)
class CaptionLine:
    """One spoken caption and its allotted window in the timeline."""
    index: int
    start_s: float
    end_s: float
    text: str
    spoken: str
    estimated_s: float

    @property
    def window_s(self) -> float:
        return max(0.2, self.end_s - self.start_s)


@dataclass(frozen=True)
class VoiceConfig:
    """Normalized TTS configuration resolved from timeline VOICE and CLI overrides."""
    engine: EngineKind
    language: str
    speaker: str
    model: str | None = None
    base_url: str | None = None
    instructions: str | None = None
    pronunciations: tuple[tuple[str, str], ...] = ()


def cache_home() -> Path:
    return Path(os.environ.get("DEMO_VIDEO_HOME") or (Path.home() / ".cache" / "demo-video"))


def kokoro_dir() -> Path:
    override = os.environ.get("DEMO_KOKORO_DIR")
    return Path(override) if override else cache_home() / "models" / "kokoro-multi-lang-v1_1"


def resolve_api_key(engine: EngineKind) -> str:
    for var in API_KEY_ENVS.get(engine, ()):
        val = os.environ.get(var, "").strip()
        if val:
            return val
    return ""


def resolve_voice_config(timeline: dict, engine_override: str | None = None, speaker_override: str | None = None) -> VoiceConfig:
    """Build a `VoiceConfig` from `timeline['voice']` plus optional CLI overrides."""
    raw = dict(timeline.get("voice") or {})
    lang = resolve_language(raw.get("language") or timeline.get("language") or "en")
    chosen = (engine_override or raw.get("engine") or "").strip().lower()
    if not chosen:
        chosen = _auto_engine().value
    try:
        kind = EngineKind(chosen)
    except ValueError as err:
        valid = ", ".join(e.value for e in EngineKind)
        raise NarrationError(f"Unsupported TTS engine '{chosen}'. Valid: {valid}") from err
    defaults = DEFAULT_SPEAKERS.get(kind, {})
    speaker = speaker_override or raw.get("speaker") or defaults.get(lang) or defaults.get("en") or ""
    if kind is EngineKind.ELEVENLABS and not speaker:
        raise NarrationError("ElevenLabs requires a voice id in VOICE['speaker'] or --speaker.")
    say = dict(raw.get("say") or {})
    return VoiceConfig(
        engine=kind,
        language=lang,
        speaker=speaker,
        model=raw.get("model") or DEFAULT_MODELS.get(kind),
        base_url=raw.get("base_url"),
        instructions=raw.get("instructions"),
        pronunciations=tuple(say.items()),
    )


def _auto_engine() -> EngineKind:
    if (kokoro_dir() / "model.onnx").is_file():
        return EngineKind.KOKORO
    for kind in (EngineKind.OPENAI, EngineKind.ELEVENLABS, EngineKind.DASHSCOPE):
        if resolve_api_key(kind):
            return kind
    raise NarrationError(
        "No TTS engine ready. Set OPENAI_API_KEY / ELEVENLABS_API_KEY / DASHSCOPE_API_KEY "
        "or run `narrate.py setup --kokoro` for local CPU speech."
    )


def extract_lines(timeline: dict, pronunciations: dict[str, str] | None = None) -> list[CaptionLine]:
    """Extract non-empty captions with their window bounds and spoken normalization."""
    lang = resolve_language(timeline.get("language") or "en")
    duration_s = float(timeline["duration"])
    captions = sorted((e for e in timeline["events"] if e["type"] == "caption"), key=lambda e: e["t"])
    lines: list[CaptionLine] = []
    for i, ev in enumerate(captions):
        text = (ev.get("text") or "").strip()
        if not text:
            continue
        start_s = float(ev["t"])
        next_t = float(captions[i + 1]["t"]) if i + 1 < len(captions) else duration_s
        said = spoken_text(text, lang, pronunciations)
        est = estimate_reading_time(text, lang, pronunciations=pronunciations)
        lines.append(CaptionLine(
            index=len(lines) + 1,
            start_s=start_s,
            end_s=max(start_s + 0.2, next_t - 0.12),
            text=text,
            spoken=said,
            estimated_s=round(est, 2),
        ))
    return lines


def decode_audio_bytes(content: bytes, content_type: str = "") -> tuple[np.ndarray, int]:
    """Decode WAV, MP3, OGG or raw 24kHz s16le PCM bytes into mono float32 samples at SAMPLE_RATE."""
    if content[:4] == b"RIFF" or "wav" in content_type.lower():
        with wave.open(io.BytesIO(content), "rb") as wf:
            rate = wf.getframerate()
            channels = wf.getnchannels()
            pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
        if channels > 1:
            pcm = pcm.reshape(-1, channels).mean(axis=1)
        return _resample_if_needed(pcm, rate), SAMPLE_RATE
    if _looks_compressed(content, content_type):
        done = subprocess.run(
            [FFMPEG, "-v", "error", "-i", "pipe:0", "-f", "f32le", "-ac", "1", "-ar", str(SAMPLE_RATE), "pipe:1"],
            input=content, capture_output=True,
        )
        if done.returncode != 0:
            raise NarrationError("Could not decode TTS audio: " + done.stderr.decode("utf-8", "replace")[:200])
        return np.frombuffer(done.stdout, dtype="<f4").copy(), SAMPLE_RATE
    pcm = np.frombuffer(content[:len(content) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
    if pcm.size == 0:
        raise NarrationError(f"TTS returned empty audio payload ({content_type or 'unknown type'}).")
    return pcm, SAMPLE_RATE


def _looks_compressed(content: bytes, content_type: str) -> bool:
    ct = content_type.lower()
    mp3_magic = content[:3] == b"ID3" or content[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")
    return mp3_magic or content[:4] == b"OggS" or "mpeg" in ct or "mp3" in ct or "ogg" in ct


def _resample_if_needed(samples: np.ndarray, rate: int) -> np.ndarray:
    if rate == SAMPLE_RATE or samples.size == 0:
        return samples
    target_len = max(1, round(samples.size * SAMPLE_RATE / rate))
    src_x = np.linspace(0.0, 1.0, samples.size)
    dst_x = np.linspace(0.0, 1.0, target_len)
    return np.interp(dst_x, src_x, samples).astype(np.float32)


def trim_silence(samples: np.ndarray, threshold: float = 0.012, pad_ms: int = 35) -> np.ndarray:
    """Trim leading and trailing silence while preserving a small breathing margin."""
    active = np.flatnonzero(np.abs(samples) > threshold)
    if active.size == 0:
        return samples
    pad = int(SAMPLE_RATE * pad_ms / 1000)
    lo = max(0, int(active[0]) - pad)
    hi = min(samples.size, int(active[-1]) + pad)
    return samples[lo:hi]


def fit_audio_to_window(samples: np.ndarray, max_seconds: float, max_tempo: float = 1.25) -> tuple[np.ndarray, float]:
    """Speed up `samples` via ffmpeg atempo only when it exceeds `max_seconds`; returns (samples, tempo_used)."""
    dur = samples.size / SAMPLE_RATE
    if dur <= max_seconds or max_seconds <= 0.1:
        return samples, 1.0
    tempo = min(max_tempo, dur / max_seconds)
    raw = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
    done = subprocess.run(
        [
            FFMPEG, "-v", "error", "-f", "s16le", "-ar", str(SAMPLE_RATE), "-ac", "1", "-i", "pipe:0",
            "-filter:a", f"atempo={tempo:.4f}", "-f", "f32le", "-ar", str(SAMPLE_RATE), "-ac", "1", "pipe:1",
        ],
        input=raw, capture_output=True,
    )
    if done.returncode != 0:
        raise NarrationError("ffmpeg atempo failed: " + done.stderr.decode("utf-8", "replace")[:200])
    return np.frombuffer(done.stdout, dtype="<f4").copy(), round(tempo, 3)


def _post_json(url: str, payload: dict, headers: dict[str, str], retries: int = 3) -> tuple[bytes, str]:
    body = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "User-Agent": "demo-video/0.3", **headers}
    last_err = "unknown error"
    for attempt in range(retries):
        req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.read(), resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as err:
            snippet = err.read().decode("utf-8", "replace")[:240]
            if err.code in (408, 409, 429) or err.code >= 500:
                last_err = f"HTTP {err.code}: {snippet}"
                time.sleep(min(20.0, 1.5 * (attempt + 1)))
                continue
            raise NarrationError(f"TTS service rejected request (HTTP {err.code}): {snippet}") from err
        except OSError as err:
            last_err = str(err)
            time.sleep(1.5 * (attempt + 1))
    raise NarrationError(f"TTS request failed after {retries} attempts: {last_err}")


def _speak_openai(cfg: VoiceConfig, text: str, api_key: str) -> tuple[np.ndarray, int]:
    base = (cfg.base_url or OPENAI_DEFAULT_BASE).rstrip("/")
    body: dict = {"model": cfg.model, "voice": cfg.speaker, "input": text, "response_format": "wav"}
    if cfg.instructions:
        body["instructions"] = cfg.instructions
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    content, ctype = _post_json(f"{base}/audio/speech", body, headers)
    return decode_audio_bytes(content, ctype)


def _speak_elevenlabs(cfg: VoiceConfig, text: str, api_key: str) -> tuple[np.ndarray, int]:
    base = (cfg.base_url or ELEVENLABS_DEFAULT_BASE).rstrip("/")
    body = {"text": text, "model_id": cfg.model, "voice_settings": {"stability": 0.5, "similarity_boost": 0.75}}
    content, _ = _post_json(f"{base}/{cfg.speaker}?output_format=pcm_24000", body, {"xi-api-key": api_key})
    return decode_audio_bytes(content, "audio/pcm")


def _speak_dashscope(cfg: VoiceConfig, text: str, api_key: str) -> tuple[np.ndarray, int]:
    base = (cfg.base_url or DASHSCOPE_DEFAULT_BASE).rstrip("/")
    lang_name = LANGUAGES[cfg.language].name
    body = {"model": cfg.model, "input": {"text": text, "voice": cfg.speaker, "language_type": lang_name}}
    raw, _ = _post_json(
        f"{base}/api/v1/services/aigc/multimodal-generation/generation",
        body,
        {"Authorization": f"Bearer {api_key}"},
    )
    data = json.loads(raw.decode("utf-8"))
    audio = ((data.get("output") or {}).get("audio")) or {}
    if audio.get("data"):
        return decode_audio_bytes(base64.b64decode(audio["data"]), "audio/wav")
    if audio.get("url"):
        with urllib.request.urlopen(audio["url"], timeout=60) as resp:
            return decode_audio_bytes(resp.read(), resp.headers.get("Content-Type", ""))
    raise NarrationError(f"DashScope returned no audio: {json.dumps(data)[:240]}")


REMOTE_SPEAKERS = {
    EngineKind.OPENAI: _speak_openai,
    EngineKind.COMPATIBLE: _speak_openai,
    EngineKind.ELEVENLABS: _speak_elevenlabs,
    EngineKind.DASHSCOPE: _speak_dashscope,
}


class KokoroSpeaker:
    """Local CPU speech synthesizer backed by sherpa-onnx Kokoro."""

    def __init__(self, model_dir: Path, speaker: str):
        self.model_dir = model_dir
        if not (model_dir / "model.onnx").is_file():
            raise NarrationError(f"Kokoro model missing at {model_dir}; run `narrate.py setup --kokoro`.")
        try:
            self._sherpa = importlib.import_module("sherpa_onnx")
        except ImportError as err:
            raise NarrationError("sherpa-onnx is not installed; pass `--with sherpa-onnx` to uv run.") from err
        self.sid = self._resolve_sid(speaker)
        self._tts = self._build_tts()

    def _resolve_sid(self, speaker: str) -> int:
        if speaker.isdigit():
            return int(speaker)
        if speaker in KOKORO_V1_1_VOICES:
            return KOKORO_V1_1_VOICES.index(speaker)
        raise NarrationError(f"Unknown Kokoro voice '{speaker}'; try af_maple, af_sol, bf_vale or a numeric sid.")

    def _build_tts(self):
        lexicons = [str(self.model_dir / f) for f in ("lexicon-us-en.txt", "lexicon-zh.txt") if (self.model_dir / f).is_file()]
        rules = [str(self.model_dir / f) for f in ("date-zh.fst", "phone-zh.fst", "number-zh.fst") if (self.model_dir / f).is_file()]
        cfg = self._sherpa.OfflineTtsConfig(
            model=self._sherpa.OfflineTtsModelConfig(
                kokoro=self._sherpa.OfflineTtsKokoroModelConfig(
                    model=str(self.model_dir / "model.onnx"),
                    voices=str(self.model_dir / "voices.bin"),
                    tokens=str(self.model_dir / "tokens.txt"),
                    lexicon=",".join(lexicons),
                ),
                num_threads=max(2, min(8, os.cpu_count() or 4)),
                provider="cpu",
            ),
            rule_fsts=",".join(rules),
            max_num_sentences=1,
        )
        if not cfg.validate():
            raise NarrationError(f"Invalid Kokoro config under {self.model_dir}")
        return self._sherpa.OfflineTts(cfg)

    def unknown_english_words(self, texts: list[str]) -> list[str]:
        """Return English words missing from Kokoro's lexicon (they would be silently skipped)."""
        lex = self.model_dir / "lexicon-us-en.txt"
        if not lex.is_file():
            return []
        known = {ln.split(" ", 1)[0].lower() for ln in lex.read_text(encoding="utf-8", errors="replace").splitlines()}
        missing = set()
        for text in texts:
            for word in re.findall(r"[A-Za-z][A-Za-z'-]*", text):
                if word.lower() not in known:
                    missing.add(word.lower())
        return sorted(missing)

    def speak(self, text: str) -> tuple[np.ndarray, int]:
        gen = self._sherpa.GenerationConfig()
        gen.sid = self.sid
        gen.speed = 1.0
        gen.silence_scale = 0.2
        audio = self._tts.generate(text, gen)
        samples = np.asarray(audio.samples, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            raise NarrationError(f"Kokoro produced empty audio for: {text[:40]}")
        return _resample_if_needed(samples, int(audio.sample_rate)), SAMPLE_RATE


def make_speaker(cfg: VoiceConfig):
    """Return a callable `speak(text) -> (samples, SAMPLE_RATE)` for `cfg`."""
    if cfg.engine is EngineKind.KOKORO:
        return KokoroSpeaker(kokoro_dir(), cfg.speaker).speak
    api_key = resolve_api_key(cfg.engine)
    if cfg.engine is not EngineKind.COMPATIBLE and not api_key:
        envs = " / ".join(API_KEY_ENVS[cfg.engine])
        raise NarrationError(f"Missing API key for {cfg.engine.value}; set {envs}.")
    handler = REMOTE_SPEAKERS[cfg.engine]
    return lambda text: handler(cfg, text, api_key)


def mix_and_mux(silent_mp4: Path, out_mp4: Path, total_duration_s: float, placements: list[tuple[float, np.ndarray]]):
    """Place spoken clips on a full-length track, apply EBU R128 loudness leveling, and mux losslessly onto `silent_mp4`."""
    total_samples = max(1, int(math.ceil(total_duration_s * SAMPLE_RATE)))
    track = np.zeros(total_samples, dtype=np.float32)
    for start_s, clip in placements:
        offset = max(0, int(round(start_s * SAMPLE_RATE)))
        end = min(total_samples, offset + clip.size)
        if end > offset:
            track[offset:end] += clip[:end - offset]
    peak = float(np.max(np.abs(track))) if track.size else 0.0
    if peak > 0.98:
        track = track * (0.98 / peak)
    wav_path = out_mp4.with_suffix(".narration.wav")
    try:
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes((np.clip(track, -1.0, 1.0) * 32767.0).astype("<i2").tobytes())
        cmd = [
            FFMPEG, "-y", "-v", "error",
            "-i", str(silent_mp4), "-i", str(wav_path),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy",
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=44100",
            "-ac", "2", "-c:a", "aac", "-b:a", "128k",
            "-shortest", "-movflags", "+faststart", str(out_mp4),
        ]
        done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if done.returncode != 0:
            raise NarrationError(f"ffmpeg mux failed: {done.stderr[:300]}")
    finally:
        wav_path.unlink(missing_ok=True)


def narrate_work(work: Path, cfg: VoiceConfig, speaker_fn=None, out_path: Path | None = None) -> dict:
    """Synthesize every caption in `work`, fit into windows, mux onto silent MP4, and verify output."""
    timeline = json.loads((work / "timeline.json").read_text(encoding="utf-8"))
    render_meta = json.loads((work / "render.json").read_text(encoding="utf-8"))
    silent_mp4 = Path(render_meta["out"])
    if not silent_mp4.is_file():
        raise NarrationError(f"Silent video not found: {silent_mp4}; run story_render.py first.")
    suffix = LANGUAGES[cfg.language].narrated_suffix
    out_mp4 = out_path or silent_mp4.with_name(f"{silent_mp4.stem}-{suffix}{silent_mp4.suffix}")
    lines = extract_lines(timeline, dict(cfg.pronunciations))
    speak = speaker_fn or make_speaker(cfg)
    placements: list[tuple[float, np.ndarray]] = []
    warnings: list[str] = []
    for line in lines:
        samples, _ = speak(line.spoken)
        trimmed = trim_silence(samples)
        fitted, tempo = fit_audio_to_window(trimmed, line.window_s)
        if tempo > 1.15:
            warnings.append(f"line {line.index} at {line.start_s:.1f}s needed {tempo:.2f}x speedup; shorten caption or add pause")
        placements.append((line.start_s, fitted))
    mix_and_mux(silent_mp4, out_mp4, float(timeline["duration"]), placements)
    silent_info = probe_video(silent_mp4)
    narr_info = probe_video(out_mp4)
    if abs(narr_info.duration_s - silent_info.duration_s) > 0.35:
        warnings.append(f"duration drift: narrated {narr_info.duration_s:.2f}s vs silent {silent_info.duration_s:.2f}s")
    if narr_info.audio_codec != "aac":
        warnings.append(f"expected aac audio, got {narr_info.audio_codec}")
    return {
        "out": str(out_mp4),
        "engine": cfg.engine.value,
        "speaker": cfg.speaker,
        "lines": len(lines),
        "duration_s": narr_info.duration_s,
        "audio": narr_info.audio_codec,
        "warnings": warnings,
    }


def download_kokoro():
    """Download and extract Kokoro v1.1 (~400 MB) into the local demo-video cache."""
    dest = kokoro_dir()
    if (dest / "model.onnx").is_file():
        print(f"Kokoro already installed at {dest}")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    archive = dest.parent / "kokoro-multi-lang-v1_1.tar.bz2"
    print(f"Downloading Kokoro v1.1 to {archive} ...")
    urllib.request.urlretrieve(KOKORO_ARCHIVE_URL, archive)
    try:
        with tarfile.open(archive, "r:bz2") as tf:
            tf.extractall(dest.parent, filter="data")
    finally:
        archive.unlink(missing_ok=True)
    print(f"Installed Kokoro at {dest}")
    return dest


def is_line_tight(line: CaptionLine) -> bool:
    """True when estimated speaking time materially exceeds the caption's window (>8% over)."""
    return line.estimated_s > line.window_s * 1.08


def main():
    configure_utf8()
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_lines = sub.add_parser("lines", help="inspect spoken lines and timing windows without calling TTS")
    p_lines.add_argument("--work", type=Path, required=True)
    p_build = sub.add_parser("build", help="synthesize captions and mux narrated MP4")
    p_build.add_argument("--work", type=Path, required=True)
    p_build.add_argument("--out", type=Path, default=None)
    p_build.add_argument("--engine", default=None)
    p_build.add_argument("--speaker", default=None)
    p_setup = sub.add_parser("setup", help="download optional local TTS models")
    p_setup.add_argument("--kokoro", action="store_true", required=True)
    args = ap.parse_args()
    if args.cmd == "setup":
        download_kokoro()
        return
    work = args.work.resolve()
    timeline = json.loads((work / "timeline.json").read_text(encoding="utf-8"))
    if args.cmd == "lines":
        say = dict((timeline.get("voice") or {}).get("say") or {})
        for ln in extract_lines(timeline, say):
            flag = " [TIGHT]" if is_line_tight(ln) else ""
            print(f"{ln.index:2d}  {ln.start_s:6.1f}..{ln.end_s:6.1f}s ({ln.window_s:4.1f}s, est {ln.estimated_s:4.1f}s){flag}  {ln.spoken}")
        return
    cfg = resolve_voice_config(timeline, args.engine, args.speaker)
    result = narrate_work(work, cfg, out_path=args.out.resolve() if args.out else None)
    print(json.dumps(result, ensure_ascii=False))
    for w in result["warnings"]:
        print(f"WARNING: {w}")


if __name__ == "__main__":
    main()
