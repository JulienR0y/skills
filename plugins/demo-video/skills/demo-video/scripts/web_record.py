"""Record a web-app demo headlessly via Playwright and Chrome DevTools Protocol (CDP).

Drives a real browser from a Python story file, captures frames on a virtual video clock, and writes
`timeline.json` + `frames/*.jpg` for `story_render.py` (and optionally `narrate.py`).

usage:
  uv run --no-project --with playwright --with pillow --with numpy --with imageio-ffmpeg \\
      python web_record.py --story path/to/story.py --work path/to/work [--quick]
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
from enum import Enum
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

from playwright.async_api import async_playwright

from media import configure_utf8
from text_timing import LANGUAGES, estimate_reading_time, resolve_language

WINDOWS = sys.platform == "win32"
VIEW_ASPECT = 1920 / 930  # 64:31 inner viewport between top chapter band (48px) and bottom caption band (102px)


class RecordMode(Enum):
    """Recording mode: FULL waits in real time; QUICK skips viewer pauses via virtual clock."""
    FULL = "full"
    QUICK = "quick"

SCROLL_PAGE_JS = """([top, ms]) => new Promise(done => {
  const from = scrollY, t0 = performance.now();
  const tick = now => {
    const p = Math.min(1, (now - t0) / ms);
    scrollTo(0, from + (top - from) * (p * p * (3 - 2 * p)));
    p < 1 ? requestAnimationFrame(tick) : done();
  };
  requestAnimationFrame(tick);
})"""

SCROLL_ELEMENT_JS = """(el, [top, ms]) => new Promise(done => {
  const from = el.scrollTop, to = top < 0 ? el.scrollHeight - el.clientHeight : top, t0 = performance.now();
  const tick = now => {
    const p = Math.min(1, (now - t0) / ms);
    el.scrollTop = from + (to - from) * (p * p * (3 - 2 * p));
    p < 1 ? requestAnimationFrame(tick) : done();
  };
  requestAnimationFrame(tick);
})"""

REVEAL_JS = """(el, [bottom, ms]) => new Promise(done => {
  let box = el.parentElement;
  for (; box && box !== document.body && box !== document.documentElement; box = box.parentElement) {
    const flow = getComputedStyle(box).overflowY;
    if ((flow === 'auto' || flow === 'scroll') && box.scrollHeight > box.clientHeight + 1) break;
  }
  if (!box || box === document.body || box === document.documentElement) return done(false);
  const frame = box.getBoundingClientRect(), r = el.getBoundingClientRect();
  const low = Math.min(frame.bottom, bottom) - 6, from = box.scrollTop;
  const to = Math.max(0, r.top < frame.top ? from - (frame.top - r.top) : r.bottom > low ? from + (r.bottom - low) : from);
  if (Math.abs(to - from) <= 1) return done(false);
  const t0 = performance.now();
  const tick = now => {
    const p = Math.min(1, (now - t0) / ms);
    box.scrollTop = from + (to - from) * (p * p * (3 - 2 * p));
    p < 1 ? requestAnimationFrame(tick) : done(true);
  };
  requestAnimationFrame(tick);
})"""

LINE_BOXES_JS = "els => els.flatMap(el => [...el.getClientRects()].map(r => [r.x, r.y, r.width, r.height]))"
WORD_BOXES_JS = """(el, phrase) => {
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const at = node.data.indexOf(phrase);
    if (at < 0) continue;
    const range = document.createRange();
    range.setStart(node, at);
    range.setEnd(node, at + phrase.length);
    const box = el.getBoundingClientRect(), found = range.getBoundingClientRect();
    if (found.top < box.top || found.bottom > box.bottom) {
      el.scrollTop += found.top - box.top - (box.height - found.height) / 2;
    }
    return [...range.getClientRects()].map(r => [r.x, r.y, r.width, r.height]);
  }
  return [];
}"""
REACHABLE_JS = """el => {
  const r = el.getBoundingClientRect();
  const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
  return Boolean(hit) && (hit === el || el.contains(hit) || hit.contains(el));
}"""


def rect_union(rects):
    """Smallest [x, y, w, h] rectangle containing all `rects`."""
    left = min(r[0] for r in rects)
    top = min(r[1] for r in rects)
    right = max(r[0] + r[2] for r in rects)
    bottom = max(r[1] + r[3] for r in rects)
    return [left, top, right - left, bottom - top]


def rect_clip(rect, bounds):
    """Intersection of `rect` with `bounds`, as [x, y, w, h]."""
    left = max(rect[0], bounds[0])
    top = max(rect[1], bounds[1])
    right = min(rect[0] + rect[2], bounds[0] + bounds[2])
    bottom = min(rect[1] + rect[3], bounds[1] + bounds[3])
    return [left, top, right - left, bottom - top]


def frame_camera(rect, max_zoom, pad, view):
    """Camera [x, y, w, h] framing `rect` with `pad` px, keeping `view` aspect and capped at `max_zoom`."""
    x, y, w, h = rect[0] - pad, rect[1] - pad, rect[2] + 2 * pad, rect[3] + 2 * pad
    aspect = view[0] / view[1]
    width = min(view[0], max(w, h * aspect, view[0] / max_zoom))
    height = width / aspect
    left = min(max(x + w / 2 - width / 2, 0), view[0] - width)
    top = min(max(y + h / 2 - height / 2, 0), view[1] - height)
    return [round(left, 1), round(top, 1), round(width, 1), round(height, 1)]


class VideoClock:
    """Maps wall time to finished-video time, supporting fast-forward rates and synthetic holds."""

    def __init__(self, now_fn=time.time):
        self._now = now_fn
        self.points = [[self._now(), 0.0, 1.0]]

    def _segment(self, wall):
        for point in reversed(self.points):
            if wall >= point[0]:
                return point
        return self.points[0]

    def at(self, wall):
        start, video, rate = self._segment(wall)
        return video + max(0.0, wall - start) * rate

    def rate_at(self, wall):
        return self._segment(wall)[2]

    def now(self):
        return self.at(self._now())

    def set_rate(self, rate):
        wall = self._now()
        self.points.append([wall, self.at(wall), rate])

    def hold(self, seconds):
        wall = self._now()
        self.points.append([wall, self.at(wall) + seconds, self.points[-1][2]])


class FrameRecorder:
    """Captures CDP screencast JPEG frames and timeline events onto `VideoClock`."""

    def __init__(self, cdp, frames_dir: Path, meta: dict):
        self.cdp = cdp
        self.frames_dir = frames_dir
        self.meta = meta
        self.clock = VideoClock()
        self.frames: list[list] = []
        self.events: list[dict] = []
        self.last_kept = -1.0
        self.lags: list[float] = []
        self.count = 0
        self.frames_dir.mkdir(parents=True, exist_ok=True)

    async def start(self):
        self.clock = VideoClock()
        self.cdp.on("Page.screencastFrame", self._on_frame)
        await self.cdp.send("Page.startScreencast", {
            "format": "jpeg", "quality": 92, "everyNthFrame": 1, "maxWidth": 4096, "maxHeight": 4096,
        })
        await self.snap()

    async def stop(self):
        await self.snap()
        await self.cdp.send("Page.stopScreencast")

    def _on_frame(self, params):
        asyncio.ensure_future(self.cdp.send("Page.screencastFrameAck", {"sessionId": params["sessionId"]}))
        now = time.time()
        shown = params.get("metadata", {}).get("timestamp") or 0
        self.lags.append(now - shown)
        wall = shown if abs(now - shown) < 2 else now
        self._store_frame(wall, params["data"])

    def _store_frame(self, wall, data_b64):
        rate = self.clock.rate_at(wall)
        video_t = self.clock.at(wall)
        if rate == 0 or video_t - self.last_kept < (0.016 if rate >= 1 else 0.033):
            return
        self._write_jpeg(video_t, wall, data_b64)

    def _write_jpeg(self, video_t, wall, data_b64):
        self.last_kept = max(self.last_kept, video_t)
        self.count += 1
        name = f"{self.count:06d}.jpg"
        (self.frames_dir / name).write_bytes(base64.b64decode(data_b64))
        self.frames.append([round(video_t, 4), name, wall])

    async def snap(self):
        """Capture an immediate frame even when the browser has not painted a new screencast frame."""
        shot = await self.cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": 92})
        wall = time.time()
        self._write_jpeg(self.clock.at(wall), wall, shot["data"])

    def add(self, event_type: str, t: float | None = None, **fields):
        event = {"type": event_type, "t": round(self.clock.now() if t is None else t, 4), **fields}
        self.events.append(event)
        return event

    def build_timeline(self, facts: dict | None = None) -> dict:
        ordered_frames = sorted((frame[:2] for frame in self.frames), key=lambda f: f[0])
        return {
            **self.meta,
            "duration": round(self.clock.now(), 3),
            "facts": facts or {},
            "clock": [[round(video, 4), rate] for _, video, rate in self.clock.points],
            "frames": ordered_frames,
            "events": self.events,
        }


def _rect_inside_view(rect, view):
    vw, vh = view
    has_size = rect[2] > 1 and rect[3] > 1
    in_x = 0 <= rect[0] and rect[0] + rect[2] <= vw
    in_y = 0 <= rect[1] and rect[1] + rect[3] <= vh
    return has_size and in_x and in_y


async def visible_lines(locator, view):
    """Visible client line rects for `locator` inside `view`."""
    boxes = await locator.evaluate_all(LINE_BOXES_JS)
    return [b for b in boxes if _rect_inside_view(b, view)]


async def word_boxes(locator, phrase: str):
    """Client rects for `phrase` inside `locator`, scrolling an inner scroller if needed."""
    return await locator.evaluate(WORD_BOXES_JS, phrase)


async def scroll_element(locator, top: float, ms: int = 600):
    """Smoothly scroll inside a scrollable element (`top < 0` scrolls to its bottom)."""
    await locator.evaluate(SCROLL_ELEMENT_JS, [top, ms])


def _make_pause(page, recorder: FrameRecorder, mode: RecordMode):
    async def hold(seconds: float):
        recorder.clock.hold(seconds)

    async def wait(seconds: float):
        await page.wait_for_timeout(seconds * 1000)

    handlers = {RecordMode.QUICK: hold, RecordMode.FULL: wait}
    return handlers[mode]


class WebDirector:
    """High-level Playwright director API used inside story files."""

    union = staticmethod(rect_union)
    clip = staticmethod(rect_clip)

    def __init__(self, page, recorder: FrameRecorder, work: Path, view: tuple[int, int], mode: RecordMode = RecordMode.FULL, timing_fn=estimate_reading_time):
        self.page = page
        self.rec = recorder
        self.work = work
        self.view = tuple(view)
        self.quick = mode is RecordMode.QUICK
        self._timing_fn = timing_fn
        self._pause_impl = _make_pause(page, recorder, mode)
        self.pointer = [round(view[0] * 0.72), round(view[1] * 0.53)]
        self.camera = [0, 0, *view]
        self.read_until = 0.0
        self.facts: dict = {}
        self.tight: list[str] = []
        self.language = "en"
        self.reading_rate = LANGUAGES["en"].reading_rate
        self.pronunciations: dict[str, str] = {}

    async def wait(self, seconds: float):
        """Wait in real time for the app (always executes, even in --quick mode)."""
        await self.page.wait_for_timeout(seconds * 1000)

    async def pause(self, seconds: float):
        """Viewer pause: waits in full mode, advances the virtual video clock in --quick mode."""
        if seconds > 0:
            await self._pause_impl(seconds)

    async def read(self):
        """Hold until the current caption has stayed up long enough to read or narrate."""
        await self.pause(self.read_until - self.rec.clock.now())

    async def say(self, text: str):
        """Wait for the previous caption, then show `text` (or clear captions when `text` is empty)."""
        await self.read()
        self.rec.add("caption", text=text)
        now = self.rec.clock.now()
        if not text:
            self.read_until = now
            return
        print(f"{now:7.1f}  {text}", flush=True)
        secs = self._timing_fn(text, self.language, self.reading_rate, self.pronunciations)
        self.read_until = now + secs

    def chapter(self, index: int):
        """Switch the active chapter pill (0-based) and reset step numbering for this chapter."""
        self.rec.add("chapter", index=index)

    async def card(self, lines: list[str], seconds: float):
        """Show a full-frame title/closing card while freezing the video clock underneath."""
        await self.rec.snap()
        now = self.rec.clock.now()
        self.rec.add("card", lines=list(lines), end=round(now + seconds, 4))
        self.rec.clock.hold(seconds)

    @contextlib.asynccontextmanager
    async def fast(self, speed: float):
        """Play everything inside this block `speed`x faster and show the fast-forward badge."""
        self.rec.clock.set_rate(1.0 / speed)
        try:
            yield
        finally:
            self.rec.clock.set_rate(1.0)
            await self.rec.snap()

    async def until(self, done, speed: float = 4.0, limit: float = 60.0, every: float = 0.3, settle: float = 0.4, what: str = "condition"):
        """Poll async predicate `done()` while speeding up the wait by `speed`x."""
        found = None
        async with self.fast(speed):
            for _ in range(max(1, int(limit / every))):
                found = await done()
                if found:
                    break
                await self.wait(every)
            else:
                raise RuntimeError(f"Timed out after {limit}s waiting for: {what}")
        if settle > 0:
            await self.wait(settle)
            await self.rec.snap()
        return found

    async def box(self, target):
        """Return [x, y, width, height] in CSS pixels for a Playwright locator or existing rect."""
        if isinstance(target, (list, tuple)):
            return list(target)
        found = await target.bounding_box()
        if not found:
            raise RuntimeError(f"Target is hidden or has no bounding box: {target}")
        return [found["x"], found["y"], found["width"], found["height"]]

    async def zoom(self, *targets, most: float = 1.8, pad: float = 26, d: float = 0.7):
        """Smoothly move the camera onto the union of `targets`, or reset to full page when empty."""
        wanted = rect_union([await self.box(t) for t in targets]) if targets else [0, 0, *self.view]
        self.camera = frame_camera(wanted, most, pad, self.view)
        if rect_clip(wanted, self.camera)[2:] != wanted[2:]:
            self.tight.append(f"{self.rec.clock.now():.1f}s target {[round(v) for v in wanted]} exceeds camera {[round(v) for v in self.camera]}")
        self.rec.add("camera", rect=self.camera, d=d)
        await self.pause(d)

    def mark(self, rects, label: str | None = None, kind: str = "outline", place: str = "above", pin: bool = False, expect: str | None = None):  # smell-ok: matches public director API
        """Highlight `rects` until `clear()`. Labels auto-avoid busy page text unless `pin=True`."""
        edge = [9, 9, self.view[0] - 18, self.view[1] - 18]
        valid = []
        for rect in rects:
            clipped = [round(v, 1) for v in rect_clip(rect, edge)]
            if clipped[2] > 2 and clipped[3] > 2:
                valid.append(clipped)
        if not valid:
            return None
        return self.rec.add("box", rects=valid, label=label, kind=kind, place=place, pin=pin, expect=expect, end=None)

    def clear(self, *events):
        """End one or more active marks or notes at the current video timestamp."""
        now = round(self.rec.clock.now(), 4)
        for event in events:
            if event:
                event["end"] = now

    async def flash(self, locator, seconds: float = 2.2, most: float = 1.7, pad: float = 60, expect: str | None = None, timeout: float = 20.0):  # smell-ok: public flash signature
        """Freeze a transient UI element (such as a toast), zoom in with an outline, then zoom back."""
        await locator.wait_for(state="visible", timeout=timeout * 1000)
        await self.wait(0.35)
        await self.rec.snap()
        rect = await self.box(locator)
        now, back = self.rec.clock.now(), self.camera
        self.rec.add("camera", rect=frame_camera(rect, most, pad, self.view), d=0.45)
        self.rec.add("box", t=round(now + 0.35, 4), rects=[[round(v, 1) for v in rect]], label=None,
                     kind="outline", place="above", pin=False, expect=expect, end=round(now + seconds - 0.45, 4))
        self.rec.add("camera", t=round(now + seconds - 0.45, 4), rect=back, d=0.45)
        self.rec.clock.hold(seconds)

    async def point(self, target=None):
        """Glide the pointer smoothly to `target` (or show it at its current position when `target` is None)."""
        if target is None:
            self.rec.add("cursor", to=list(self.pointer), d=0)
            return None
        rect = await self.box(target)
        to = [rect[0] + rect[2] / 2, rect[1] + rect[3] / 2]
        dur = min(0.9, max(0.35, math.dist(self.pointer, to) / 900.0))
        self.rec.add("cursor", to=[round(to[0], 1), round(to[1], 1)], d=dur)
        await self.pause(dur)
        await self.page.mouse.move(*to)
        self.pointer = to
        return rect

    async def click(self, target, step: str | None = None, after: float = 0.4):
        """Verify reachability via elementFromPoint, show an optional numbered step, glide and click."""
        rect = await self.box(target)
        if not isinstance(target, (list, tuple)) and not await target.evaluate(REACHABLE_JS):
            raise RuntimeError(
                f"Element is covered or outside the viewport (call await d.reveal(target) first): {target}"
            )
        callout = self.rec.add("step", text=step, rect=[round(v, 1) for v in rect], end=None) if step else None
        if callout:
            await self.pause(0.4)
        await self.point(rect)
        await self.wait(0.2)
        self.rec.add("click", at=[round(v, 1) for v in self.pointer])
        await self.page.mouse.click(*self.pointer)
        await self.wait(after)
        if callout:
            callout["end"] = round(self.rec.clock.now() + 0.45, 4)

    async def choose(self, locator, label: str, step: str | None = None):
        """Move to a native <select>, show the click ripple, and choose `label` without OS popup artifacts."""
        rect = await self.box(locator)
        callout = self.rec.add("step", text=step, rect=[round(v, 1) for v in rect], end=None) if step else None
        if callout:
            await self.pause(0.4)
        await self.point(rect)
        await self.wait(0.2)
        self.rec.add("click", at=[round(v, 1) for v in self.pointer])
        await locator.select_option(label=label)
        await self.wait(0.5)
        if callout:
            callout["end"] = round(self.rec.clock.now() + 0.45, 4)

    async def upload(self, file_input, files, point_at=None, step: str | None = None):
        """Attach file paths or in-memory {'name','mimeType','buffer'} payloads without an OS file picker."""
        callout = None
        if point_at is not None:
            rect = await self.box(point_at)
            if step:
                callout = self.rec.add("step", text=step, rect=[round(v, 1) for v in rect], end=None)
                await self.pause(0.4)
            await self.point(rect)
            self.rec.add("click", at=[round(v, 1) for v in self.pointer])
        await file_input.set_input_files(files)
        await self.wait(0.35)
        if callout:
            callout["end"] = round(self.rec.clock.now() + 0.45, 4)

    async def type(self, locator, text: str, delay: int = 75):
        """Type text sequentially like a human (instant in --quick mode)."""
        await locator.press_sequentially(text, delay=0 if self.quick else delay)
        await self.wait(0.3)

    async def reveal(self, locator, ms: int = 350):
        """Scroll the nearest scrollable modal/list container (and page only if needed) so `locator` is clickable."""
        if await locator.evaluate(REVEAL_JS, [self.view[1], 60 if self.quick else ms]):
            await self.wait(0.2)
        rect = await self.box(locator)
        below = rect[1] + rect[3] - (self.view[1] - 6)
        if below > 0:
            top = await self.page.evaluate("scrollY") + below
            await self.page.evaluate(SCROLL_PAGE_JS, [top, 60 if self.quick else ms])
            await self.wait(0.2)


def is_port_listening(port: int) -> bool:
    """True if anything is already accepting connections on 127.0.0.1:`port`."""
    with contextlib.suppress(OSError):
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    return False


def _probe_http(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2.0) as resp:
            return resp.status < 500
    except urllib.error.HTTPError as err:
        return err.code < 500
    except OSError:
        return False


async def wait_until_ready(url: str, timeout: float, server):
    """Poll `url` until it answers with <500 status or `server` exits prematurely."""
    for _ in range(max(1, int(timeout / 0.5))):
        if server and server.poll() is not None:
            raise SystemExit("Throwaway app exited before becoming ready; inspect work/server.log")
        if await asyncio.to_thread(_probe_http, url):
            return
        await asyncio.sleep(0.5)
    raise SystemExit(f"App did not answer at {url} within {timeout}s; inspect work/server.log")


def stop_server_tree(server):
    """Terminate the throwaway app and every child process it spawned."""
    if not server or server.poll() is not None:
        return
    if WINDOWS:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(server.pid)], capture_output=True)
        with contextlib.suppress(subprocess.TimeoutExpired):
            server.wait(timeout=15)
        return
    with contextlib.suppress(ProcessLookupError):
        os.killpg(server.pid, signal.SIGTERM)
    try:
        server.wait(timeout=15)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(server.pid, signal.SIGKILL)


def system_browsers() -> list[str]:
    """Candidate Chromium/Chrome/Edge executables already installed on this machine."""
    found: list[str] = []
    if WINDOWS:
        roots = [os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")]
        rel = (
            "Google/Chrome/Application/chrome.exe",
            "Microsoft/Edge/Application/msedge.exe",
            "Chromium/Application/chrome.exe",
        )
        for root in roots:
            if not root:
                continue
            for tail in rel:
                found.append(str(Path(root) / tail))
    elif sys.platform == "darwin":
        found = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    else:
        found = [shutil.which(cmd) or "" for cmd in ("chromium", "chromium-browser", "google-chrome", "microsoft-edge")]
    return [p for p in found if p and Path(p).is_file()]


async def launch_browser(playwright, density: float):
    """Launch DEMO_BROWSER if set, else Playwright's Chromium, else an installed Chrome/Edge."""
    override = os.environ.get("DEMO_BROWSER")
    choices = [override] if override else [None, *system_browsers()]
    args = ["--no-sandbox", "--disable-dev-shm-usage", "--hide-scrollbars", f"--force-device-scale-factor={density}"]
    errors = []
    for exe in choices:
        try:
            browser = await playwright.chromium.launch(executable_path=exe, headless=True, args=args)
            return browser, exe or "playwright-chromium"
        except Exception as err:  # smell-ok: probe browser candidates until one launches
            errors.append(f"{exe or 'playwright-chromium'}: {str(err).splitlines()[0][:160]}")
    raise SystemExit("No usable Chromium/Chrome/Edge browser found:\n" + "\n".join(errors))


def load_story_module(path: Path):
    """Import a story file as a Python module and validate its required exports."""
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location("demo_story", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"Cannot load story file: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["demo_story"] = module
    spec.loader.exec_module(module)
    missing = [name for name in ("TITLE", "CHAPTERS", "story") if not hasattr(module, name)]
    if missing or not (hasattr(module, "launch") or hasattr(module, "URL")):
        raise SystemExit(f"Story file is missing: {', '.join(missing) or 'launch() or URL'}")
    return module


def wipe_work_paths(work: Path, names: list[str]):
    """Remove previous frames and declared scratch paths strictly inside `work`."""
    resolved_work = work.resolve()
    for name in ["frames", *names]:
        target = (resolved_work / name).resolve()
        if resolved_work not in target.parents:
            raise SystemExit(f"Refusing to wipe path outside work folder: {name}")
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink(missing_ok=True)


def _start_throwaway_server(plan: dict, work: Path, port: int):
    if not plan.get("command"):
        return None
    if is_port_listening(port):
        raise SystemExit(
            f"Port {port} is already listening. Choose a free PORT in your story instead of stopping another service."
        )
    env = {**os.environ, **{k: str(v) for k, v in (plan.get("env") or {}).items()}}
    flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} if WINDOWS else {"start_new_session": True}
    with open(work / "server.log", "w", encoding="utf-8", errors="replace") as log:
        return subprocess.Popen(
            [str(part) for part in plan["command"]],
            cwd=plan.get("cwd"),
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            **flags,
        )


def _validate_geometry(view: tuple[int, int], density: float):
    if abs(view[0] / view[1] - VIEW_ASPECT) > 0.004:
        raise SystemExit(f"VIEW must have 64:31 aspect (e.g. 1280x620, 1600x775, 1920x930), got {view[0]}x{view[1]}")
    if (view[0] + 40) * density > 4096:
        raise SystemExit(f"(VIEW width + 40) * DENSITY must stay <= 4096, got {view[0]} * {density}")


async def _compensate_scrollbar(page, view: tuple[int, int]) -> int:
    wide = await page.evaluate("document.documentElement.getBoundingClientRect().width")
    gutter = round(view[0] - wide)
    if 0 < gutter <= 40:
        await page.set_viewport_size({"width": view[0] + gutter, "height": view[1]})
        wide = await page.evaluate("document.documentElement.getBoundingClientRect().width")
        if abs(wide - view[0]) > 0.5:
            raise SystemExit(f"Page width is {wide}, expected {view[0]}; adjust VIEW or make the page responsive")
        return gutter
    return 0


def _build_timeline_meta(story, story_file: Path, used_browser: str, gutter: int, mode: RecordMode) -> dict:
    view = tuple(getattr(story, "VIEW", (1280, 620)))
    density = float(getattr(story, "DENSITY", 2.0))
    lang = resolve_language(getattr(story, "LANGUAGE", None) or getattr(story, "LOCALE", "en-US"))
    return {
        "title": story.TITLE,
        "subtitle": getattr(story, "SUBTITLE", ""),
        "look": getattr(story, "LOOK", {}),
        "voice": {**(getattr(story, "VOICE", {}) or {}), "language": lang},
        "language": lang,
        "view": list(view),
        "density": density,
        "chapters": list(story.CHAPTERS),
        "recorded": {
            "story": str(story_file),
            "quick": mode is RecordMode.QUICK,
            "browser": used_browser,
            "gutter": gutter,
            "at": time.strftime("%Y-%m-%d %H:%M"),
        },
    }


def _configure_director(story, director: WebDirector, lang: str):
    director.language = lang
    director.pronunciations = dict((getattr(story, "VOICE", {}) or {}).get("say") or {})
    director.reading_rate = float(getattr(story, "READING", LANGUAGES[lang].reading_rate))


async def _run_browser_session(story, story_file: Path, work: Path, url: str, mode: RecordMode):
    view = tuple(getattr(story, "VIEW", (1280, 620)))
    density = float(getattr(story, "DENSITY", 2.0))
    lang = resolve_language(getattr(story, "LANGUAGE", None) or getattr(story, "LOCALE", "en-US"))
    locale = getattr(story, "LOCALE", LANGUAGES[lang].locale)
    page_errors: list[str] = []
    async with async_playwright() as pw:
        browser, used = await launch_browser(pw, density)
        try:
            context = await browser.new_context(
                viewport={"width": view[0], "height": view[1]},
                device_scale_factor=density,
                locale=locale,
                accept_downloads=True,
            )
            page = await context.new_page()
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            await page.goto(url, wait_until="load")
            with contextlib.suppress(Exception):
                await page.wait_for_load_state("networkidle", timeout=6000)
            gutter = await _compensate_scrollbar(page, view)
            meta = _build_timeline_meta(story, story_file, used, gutter, mode)
            rec = FrameRecorder(await context.new_cdp_session(page), work / "frames", meta)
            director = WebDirector(page, rec, work, view, mode=mode)
            _configure_director(story, director, lang)
            if hasattr(story, "guard"):
                await story.guard(director)
            await rec.start()
            started = time.time()
            try:
                await story.story(director)
            finally:
                await rec.stop()
                timeline = rec.build_timeline(director.facts)
                (work / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
        finally:
            await browser.close()
    lags = sorted(rec.lags) or [0.0]
    summary = {
        "wall_s": round(time.time() - started, 1),
        "duration_s": timeline["duration"],
        "frames": len(rec.frames),
        "events": len(rec.events),
        "browser": used,
        "frame_lag_s": {"median": round(lags[len(lags) // 2], 3), "max": round(lags[-1], 3)},
        "page_errors": page_errors,
        "tight_camera": director.tight,
    }
    return summary, director.facts


async def record_story(story_file: Path, work: Path, mode: RecordMode = RecordMode.FULL):
    """Load `story_file`, start its isolated server if any, record frames + timeline, and clean up."""
    story = load_story_module(story_file)
    view = tuple(getattr(story, "VIEW", (1280, 620)))
    density = float(getattr(story, "DENSITY", 2.0))
    port = int(getattr(story, "PORT", 8791))
    _validate_geometry(view, density)
    plan = story.launch(work, port) if hasattr(story, "launch") else {"url": story.URL}
    url = plan["url"]
    work.mkdir(parents=True, exist_ok=True)
    wipe_work_paths(work, plan.get("wipe") or [])
    server = _start_throwaway_server(plan, work, port)
    try:
        if url.startswith(("http://", "https://")):
            await wait_until_ready(plan.get("ready") or url, float(plan.get("timeout", 60)), server)
        return await _run_browser_session(story, story_file, work, url, mode)
    finally:
        stop_server_tree(server)


def main():
    configure_utf8()
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--story", type=Path, required=True, help="Python story file")
    ap.add_argument("--work", type=Path, required=True, help="Working directory for frames, timeline.json and server.log")
    ap.add_argument("--quick", action="store_true", help="Fast trial mode: skip viewer pauses via virtual clock")
    args = ap.parse_args()
    mode = RecordMode.QUICK if args.quick else RecordMode.FULL
    summary, facts = asyncio.run(record_story(args.story.resolve(), args.work.resolve(), mode))
    print(json.dumps(summary, ensure_ascii=False))
    if facts:
        print(json.dumps({"facts": facts}, ensure_ascii=False))
    for note in summary["tight_camera"]:
        print(f"WARNING: camera tight: {note}")


if __name__ == "__main__":
    main()
