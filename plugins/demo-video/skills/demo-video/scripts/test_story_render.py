"""Tests for story_render.py and story_draw.py: auto-placed labels, numeric --check, and 1080p MP4 rendering."""
import json

from PIL import Image, ImageDraw
import pytest

from media import probe_video
from story_render import StoryTimeline, check_timeline, render_story_video


def _make_sample_work(tmp_path, extra_events=None):
    work = tmp_path / "work"
    frames = work / "frames"
    frames.mkdir(parents=True)
    img = Image.new("RGB", (1280, 620), (248, 250, 252))
    draw = ImageDraw.Draw(img)
    # Draw a crisp teal card on the left and busy striped text block immediately above it
    draw.rectangle([140, 220, 460, 360], fill=(15, 118, 110), outline=(15, 23, 42), width=3)
    for y in range(150, 212, 4):
        draw.line([(120, y), (500, y)], fill=(15, 23, 42), width=2)
    img.save(frames / "000001.jpg", quality=94)

    events = [
        {"type": "card", "t": 0.0, "end": 0.4, "lines": ["Sample App", "Feature walkthrough"]},
        {"type": "chapter", "t": 0.4, "index": 0},
        {"type": "caption", "t": 0.4, "text": "Highlight the target card without covering busy text."},
        {"type": "cursor", "t": 0.4, "d": 0.0, "to": [300, 290]},
        {"type": "step", "t": 0.5, "end": 1.4, "text": "Open panel", "rect": [140, 220, 320, 140]},
        {"type": "click", "t": 0.8, "at": [300, 290]},
        {"type": "box", "t": 0.5, "end": 1.8, "rects": [[140, 220, 320, 140]], "label": "Target card",
         "kind": "outline", "place": "above", "pin": False, "expect": "#0f766e"},
        {"type": "caption", "t": 1.8, "text": ""},
        {"type": "card", "t": 1.8, "end": 2.2, "lines": ["Done", "Verified"]},
    ]
    if extra_events:
        events.extend(extra_events)
    timeline = {
        "title": "Sample App",
        "subtitle": "Walkthrough",
        "look": {"accent": "#0f766e", "note": "#ee5c18", "fast": "Fast forward"},
        "language": "en",
        "view": [1280, 620],
        "density": 1.0,
        "chapters": ["Review", "Finish"],
        "duration": 2.2,
        "clock": [[0.0, 1.0]],
        "frames": [[0.0, "000001.jpg"]],
        "events": events,
        "facts": {},
        "recorded": {"quick": False},
    }
    (work / "timeline.json").write_text(json.dumps(timeline), encoding="utf-8", newline="\n")
    return work


def test_check_timeline_moves_label_away_from_busy_region(tmp_path):
    work = _make_sample_work(tmp_path)
    tl = StoryTimeline(work)
    summary, issues = check_timeline(tl)
    assert issues == []
    assert summary["marks"] == 1
    assert summary["steps"] == 1
    # Requested "above" was covered in dense lines; auto-placement should move it to a clean side
    assert tl.boxes[0]["place"] != "above"
    assert tl.boxes[0]["under"] < 0.02
    assert tl.boxes[0]["match"] >= 0.8


def test_check_timeline_flags_empty_box_short_mark_and_color_mismatch(tmp_path):
    bad_events = [
        {"type": "box", "t": 0.6, "end": 1.0, "rects": [[900, 420, 120, 80]], "label": "Empty area",
         "kind": "outline", "place": "above", "pin": False, "expect": "#ff0000"},
    ]
    work = _make_sample_work(tmp_path, extra_events=bad_events)
    _, issues = check_timeline(StoryTimeline(work))
    assert any("mark box is empty" in msg for msg in issues)
    assert any("color mismatch" in msg for msg in issues)
    assert any("< 0.8s" in msg for msg in issues)


def test_render_story_video_produces_verified_1080p_mp4(tmp_path):
    work = _make_sample_work(tmp_path)
    out = tmp_path / "demo.mp4"
    summary, pre_issues, report = render_story_video(work, out, fps=30)
    assert pre_issues == []
    assert report.issues == ()
    assert (report.info.width, report.info.height) == (1920, 1080)
    assert report.info.codec == "h264"
    assert report.info.pix_fmt == "yuv420p"
    assert report.info.audio_codec == "aac"
    assert report.min_psnr_db >= 35.0
    assert summary["captions"] == 1
    assert probe_video(out).width == 1920
    render_meta = json.loads((work / "render.json").read_text(encoding="utf-8"))
    assert render_meta["out"] == str(out)
    assert render_meta["issues"] == []
