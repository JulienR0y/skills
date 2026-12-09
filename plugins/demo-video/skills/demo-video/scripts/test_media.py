"""Tests for media.py: probing without ffprobe, edge density, PSNR and MP4 readback verification."""
import subprocess

import numpy as np
import pytest

from media import (
    BT709_ARGS,
    FFMPEG,
    ExpectedVideo,
    frame_count,
    grab,
    laplacian_edge_density,
    probe_video,
    psnr_db,
    verify_mp4,
)


def _encode_solid_mp4(path, color=(40, 120, 200), size=(320, 192), fps=30, frames=30):
    w, h = size
    frame = np.full((h, w, 3), color, dtype=np.uint8)
    cmd = [
        FFMPEG, "-v", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
        "-f", "lavfi", "-t", f"{frames / fps:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
        "-map", "0:v", "-map", "1:a", *BT709_ARGS,
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
        "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", str(path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for _ in range(frames):
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    assert proc.wait() == 0
    return frame


def test_probe_video_reads_metadata_and_audio(tmp_path):
    clip = tmp_path / "solid.mp4"
    _encode_solid_mp4(clip, size=(320, 192), fps=30, frames=30)
    info = probe_video(clip)
    assert info.codec == "h264"
    assert info.pix_fmt == "yuv420p"
    assert (info.width, info.height) == (320, 192)
    assert info.fps == 30.0
    assert info.audio_codec == "aac"
    assert abs(info.duration_s - 1.0) < 0.1
    assert frame_count(clip) == 30


def test_probe_video_raises_on_invalid_file(tmp_path):
    broken = tmp_path / "not-a-video.mp4"
    broken.write_bytes(b"not a video")
    with pytest.raises(ValueError):
        probe_video(broken)


def test_laplacian_edge_density_separates_flat_from_ui_edges():
    flat = np.full((60, 120, 3), 240, dtype=np.uint8)
    assert laplacian_edge_density(flat) == 0.0

    striped = flat.copy()
    striped[10:50:4, 10:110] = 20
    assert laplacian_edge_density(striped) > 0.25

    tiny = np.zeros((2, 2, 3), dtype=np.uint8)
    assert laplacian_edge_density(tiny) == 1.0


def test_psnr_db_scores_identical_high_and_inverted_low():
    a = np.full((40, 40, 3), 200, dtype=np.uint8)
    b = np.full((40, 40, 3), 20, dtype=np.uint8)
    assert psnr_db(a, a) == 99.9
    assert psnr_db(a, b) < 10.0


def test_verify_mp4_passes_matching_frames_and_catches_drift(tmp_path):
    clip = tmp_path / "verify.mp4"
    frame = _encode_solid_mp4(clip, color=(50, 140, 210), size=(320, 192), fps=30, frames=30)
    expected = ExpectedVideo(width=320, height=192, fps=30.0, frames=30, samples=4)

    ok_report = verify_mp4(clip, expected, lambda _i: frame)
    assert ok_report.issues == ()
    assert ok_report.min_psnr_db >= 38.0

    wrong_frame = np.full_like(frame, 10)
    bad_report = verify_mp4(clip, expected, lambda _i: wrong_frame)
    assert len(bad_report.issues) == 1
    assert bad_report.min_psnr_db < 15.0

    assert grab(clip, 0.2).shape == (192, 320, 3)
