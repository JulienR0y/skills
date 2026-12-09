"""Tests for web_record.py: virtual clock, camera framing, safety guards, and live headless recording."""
import asyncio
import json
import socket

import pytest

from web_record import (
    RecordMode,
    VideoClock,
    frame_camera,
    is_port_listening,
    record_story,
    wipe_work_paths,
)


def test_video_clock_tracks_fast_forward_and_holds():
    now = [100.0]
    clock = VideoClock(now_fn=lambda: now[0])
    now[0] = 102.0
    assert clock.now() == pytest.approx(2.0)

    clock.set_rate(0.25)  # 4x fast-forward
    now[0] = 110.0  # +8 wall seconds -> +2 video seconds
    assert clock.now() == pytest.approx(4.0)

    clock.set_rate(1.0)
    clock.hold(3.0)
    assert clock.now() == pytest.approx(7.0)
    now[0] = 111.0
    assert clock.now() == pytest.approx(8.0)


def test_frame_camera_keeps_aspect_and_bounds():
    cam = frame_camera([1100, 500, 120, 60], max_zoom=2.0, pad=20, view=(1280, 620))
    assert cam[0] >= 0 and cam[1] >= 0
    assert cam[0] + cam[2] <= 1280.1
    assert cam[1] + cam[3] <= 620.1
    assert cam[2] >= 640.0  # capped at 2.0x zoom
    assert cam[2] / cam[3] == pytest.approx(1280 / 620, rel=1e-2)


def test_wipe_work_paths_blocks_traversal_and_cleans_inside(tmp_path):
    work = tmp_path / "work"
    (work / "frames").mkdir(parents=True)
    (work / "frames" / "000001.jpg").write_bytes(b"old")
    outside = tmp_path / "keep.txt"
    outside.write_text("safe", encoding="utf-8")

    wipe_work_paths(work, [])
    assert not (work / "frames").exists()

    with pytest.raises(SystemExit):
        wipe_work_paths(work, ["../keep.txt"])
    assert outside.exists()


def test_is_port_listening_detects_bound_socket():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        assert is_port_listening(port) is True


FIXTURE_HTML = """<!doctype html>
<html><body style="margin:0;font-family:sans-serif;background:#f8fafc;height:620px;">
  <header style="padding:16px 24px;background:#0f172a;color:#fff;">
    <h1 style="margin:0;font-size:20px;">Demo Fixture</h1>
  </header>
  <main style="padding:24px;display:flex;gap:24px;">
    <section id="panel" style="width:420px;padding:16px;background:#fff;border:1px solid #cbd5e1;border-radius:8px;">
      <button id="open-btn" type="button" onclick="document.getElementById('modal').style.display='block'">Open Dialog</button>
      <p id="status">Idle</p>
    </section>
    <div id="modal" role="dialog" style="display:none;width:460px;height:220px;overflow-y:auto;padding:16px;background:#fff;border:2px solid #0f766e;">
      <p style="margin:0 0 180px 0;">Scroll down inside this dialog to upload and confirm.</p>
      <input id="file-input" type="file" />
      <button id="confirm-btn" type="button" onclick="document.getElementById('status').textContent='Uploaded: ' + (document.getElementById('file-input').files[0]?.name || 'none')">Confirm</button>
    </div>
  </main>
</body></html>
"""

FIXTURE_STORY_TEMPLATE = """TITLE = 'Demo Fixture'
SUBTITLE = 'Live self-test'
CHAPTERS = ['Open', 'Upload']
VIEW = (1280, 620)
DENSITY = 1.5
LANGUAGE = 'en'
URL = {url!r}

async def story(d):
    await d.card(['Demo Fixture', 'Self-test'], 1.2)
    await d.point()
    d.chapter(0)
    await d.say('Open the dialog to review changes.')
    await d.click(d.page.locator('#open-btn'), 'Open dialog')
    d.chapter(1)
    btn = d.page.locator('#confirm-btn')
    await d.reveal(btn)
    await d.upload(
        d.page.locator('#file-input'),
        {{'name': 'feedback.docx', 'mimeType': 'application/octet-stream', 'buffer': b'hello'}},
        point_at=btn,
        step='Attach feedback',
    )
    await d.click(btn, 'Confirm')
    d.facts['status'] = await d.page.locator('#status').inner_text()
    mark = d.mark([await d.box(d.page.locator('#panel'))], 'Updated status', place='right')
    await d.say('Status updates right away.')
    await d.read()
    d.clear(mark)
    await d.say('')
    await d.card(['Done', 'Self-test passed'], 1.0)
"""


def test_record_story_live_headless_captures_frames_reveal_and_upload(tmp_path):
    html = tmp_path / "index.html"
    html.write_text(FIXTURE_HTML, encoding="utf-8", newline="\n")
    story_path = tmp_path / "fixture_story.py"
    story_path.write_text(FIXTURE_STORY_TEMPLATE.format(url=html.as_uri()), encoding="utf-8", newline="\n")

    work = tmp_path / "work"
    summary, facts = asyncio.run(record_story(story_path, work, mode=RecordMode.QUICK))
    assert summary["page_errors"] == []
    assert summary["frames"] >= 2
    assert facts["status"] == "Uploaded: feedback.docx"

    timeline = json.loads((work / "timeline.json").read_text(encoding="utf-8"))
    assert timeline["title"] == "Demo Fixture"
    assert timeline["duration"] > 5.0
    assert any(ev["type"] == "box" and ev["label"] == "Updated status" for ev in timeline["events"])
    assert (work / "frames" / timeline["frames"][0][1]).is_file()
