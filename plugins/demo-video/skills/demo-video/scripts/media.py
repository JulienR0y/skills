"""Shared video helpers: the ffmpeg binary, stream probing, frame decoding, edge density and MP4 verification."""
from dataclasses import dataclass
from functools import lru_cache
import math
from pathlib import Path
import re
import subprocess
import sys

import imageio_ffmpeg
import numpy as np

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()  # set IMAGEIO_FFMPEG_EXE to use another ffmpeg
BT709_ARGS = [
    "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
    "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
]


@dataclass(frozen=True)
class VideoInfo:
    """Properties of a video file's primary video and optional audio streams."""
    codec: str
    pix_fmt: str
    width: int
    height: int
    fps: float
    duration_s: float
    audio_codec: str | None


@dataclass(frozen=True)
class ExpectedVideo:
    """Contract verified against a rendered MP4."""
    width: int
    height: int
    fps: float
    frames: int
    samples: int = 8
    min_psnr_db: float = 25.0


@dataclass(frozen=True)
class VerifyReport:
    """Result of probing an encoded MP4 and comparing decoded frames against rendered frames."""
    info: VideoInfo
    frame_count: int
    min_psnr_db: float
    median_psnr_db: float
    issues: tuple[str, ...]


def configure_utf8():
    """Force UTF-8 stdout/stderr so symbols never crash on Windows cp1252 consoles."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


@lru_cache(maxsize=64)
def _probe_stderr(video_str, mtime_ns, size):
    return subprocess.run(
        [FFMPEG, "-hide_banner", "-i", video_str],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    ).stderr


def stream_info(video):
    """ffmpeg's description of the file (its stderr for `ffmpeg -i`), invalidated when the file changes."""
    path = Path(video)
    stat = path.stat()
    return _probe_stderr(str(path), stat.st_mtime_ns, stat.st_size)


def probe_video(video):
    """Parse codec, pixel format, dimensions, frame rate, duration and optional audio codec from `ffmpeg -i`."""
    info = stream_info(video)
    video_line = next((line for line in info.splitlines() if "Video:" in line), "")
    if not video_line:
        raise ValueError(f"{video}: no video stream found")
    codec_match = re.search(r"Video:\s*(\w+)", video_line)
    size_match = re.search(r",\s*(\d{2,5})x(\d{2,5})\b", video_line) or re.search(r"(\d{2,5})x(\d{2,5})", video_line)
    if not codec_match or not size_match:
        raise ValueError(f"{video}: unreadable video stream metadata")
    pix_match = re.search(r",\s*(yuv\w+|rgb\w+|bgr\w+|gray\w*)", video_line)
    fps_match = re.search(r"([\d.]+)\s*fps", video_line)
    audio_match = re.search(r"Audio:\s*(\w+)", info)
    return VideoInfo(
        codec=codec_match.group(1),
        pix_fmt=pix_match.group(1) if pix_match else "",
        width=int(size_match.group(1)),
        height=int(size_match.group(2)),
        fps=float(fps_match.group(1)) if fps_match else 0.0,
        duration_s=duration(video),
        audio_codec=audio_match.group(1) if audio_match else None,
    )


def probe_size(video):
    """(width, height) of the video's first video stream."""
    match = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", stream_info(video))
    if not match:
        raise ValueError(f"{video}: no video stream found")
    return int(match.group(1)), int(match.group(2))


def duration(video):
    """Length in seconds."""
    match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", stream_info(video))
    if not match:
        raise ValueError(f"{video}: no duration found")
    h, m, s = match.groups()
    return int(h) * 3600 + int(m) * 60 + float(s)


def frame_count(video):
    """Exact number of video frames in `video`, counted via ffmpeg without requiring ffprobe."""
    done = subprocess.run(
        [FFMPEG, "-hide_banner", "-i", str(video), "-map", "0:v:0", "-c", "copy", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    matches = re.findall(r"frame=\s*(\d+)", done.stderr)
    if not matches:
        raise ValueError(f"{video}: could not count frames")
    return int(matches[-1])


def grab(video, t):
    """The frame at `t` seconds as an HxWx3 uint8 array."""
    w, h = probe_size(video)
    raw = subprocess.run(
        [FFMPEG, "-v", "error", "-ss", f"{max(0.0, t):.5f}", "-i", str(video), "-frames:v", "1",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
    ).stdout
    if len(raw) < w * h * 3:
        raise ValueError(f"{video}: no frame at {t:.2f} s")
    return np.frombuffer(raw[:w * h * 3], np.uint8).reshape(h, w, 3)


def laplacian_edge_density(rgb, threshold=24.0):
    """Share of pixels on a strong edge in an HxWx3 RGB array (0.0 for flat background, high for text/UI)."""
    if rgb.shape[0] < 3 or rgb.shape[1] < 3:
        return 1.0
    gray = (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]).astype(np.float32)
    lap = 2.0 * (gray[:-2, 1:-1] + gray[2:, 1:-1] + gray[1:-1, :-2] + gray[1:-1, 2:] - 4.0 * gray[1:-1, 1:-1])
    return float((np.abs(lap) > threshold).mean())


def psnr_db(expected_rgb, actual_rgb):
    """Peak signal-to-noise ratio in dB between two HxWx3 uint8 frames."""
    diff = expected_rgb.astype(np.float64) - actual_rgb.astype(np.float64)
    mse = float((diff * diff).mean())
    if mse <= 1e-9:
        return 99.9
    return round(10.0 * math.log10((255.0 * 255.0) / mse), 1)


def grab_frames(video, indices):
    """Extract exact 0-based video frames at `indices` in one ffmpeg pass as a dict of HxWx3 uint8 arrays."""
    w, h = probe_size(video)
    ordered = sorted(set(indices))
    if not ordered:
        return {}
    expr = "+".join(f"eq(n\\,{idx})" for idx in ordered)
    raw = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(video), "-vf", f"select={expr}",
         "-fps_mode", "passthrough", "-frames:v", str(len(ordered)), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
    ).stdout
    frame_bytes = w * h * 3
    found = {}
    for pos, idx in enumerate(ordered):
        chunk = raw[pos * frame_bytes:(pos + 1) * frame_bytes]
        if len(chunk) == frame_bytes:
            found[idx] = np.frombuffer(chunk, np.uint8).reshape(h, w, 3)
    return found


def sample_frame_indices(total_frames, samples):
    """Evenly spaced 0-based frame indices across `total_frames`."""
    if total_frames <= 0 or samples <= 0:
        return []
    count = min(samples, total_frames)
    return sorted({min(total_frames - 1, round((i + 0.5) * total_frames / count)) for i in range(count)})


def _sample_psnrs(video, expected, render_at):
    indices = sample_frame_indices(expected.frames, expected.samples)
    decoded = grab_frames(video, indices)
    scores = []
    for idx in indices:
        actual = decoded.get(idx)
        if actual is None:
            scores.append(0.0)
            continue
        drawn = render_at(idx)
        scores.append(psnr_db(drawn, actual) if actual.shape == drawn.shape else 0.0)
    return scores or [0.0]


def verify_mp4(video, expected, render_at):
    """Verify encoded MP4 metadata and compare sampled decoded frames against freshly rendered frames."""
    info = probe_video(video)
    counted = frame_count(video)
    scores = sorted(_sample_psnrs(video, expected, render_at))
    issues = []
    if (info.width, info.height) != (expected.width, expected.height) or info.codec != "h264":
        issues.append(f"expected {expected.width}x{expected.height} h264, got {info.width}x{info.height} {info.codec}")
    if info.pix_fmt != "yuv420p":
        issues.append(f"expected yuv420p pixel format, got {info.pix_fmt or 'unknown'}")
    if abs(counted - expected.frames) > 1:
        issues.append(f"frame count mismatch: file has {counted}, rendered {expected.frames}")
    if scores[0] < expected.min_psnr_db:
        issues.append(f"decoded frame drifted from rendered frame (min PSNR {scores[0]:.1f} dB < {expected.min_psnr_db:.1f} dB)")
    return VerifyReport(
        info=info,
        frame_count=counted,
        min_psnr_db=scores[0],
        median_psnr_db=scores[len(scores) // 2],
        issues=tuple(issues),
    )
