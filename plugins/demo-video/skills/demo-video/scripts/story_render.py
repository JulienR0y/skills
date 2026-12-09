"""Render a recorded web-story timeline into a 1920x1080 60fps MP4 and verify it numerically.

Draws the top chapter bar, the zoomed/annotated page viewport with auto-placed labels and numbered
steps, the bottom caption band, and full-frame title cards, then verifies the encoded MP4 via
exact-frame PSNR readback.

usage:
  uv run --no-project --with pillow --with numpy --with imageio-ffmpeg \\
      python story_render.py --work path/to/work --check
  uv run --no-project --with pillow --with numpy --with imageio-ffmpeg \\
      python story_render.py --work path/to/work --out path/to/demo.mp4 [--fps 60]
"""
from __future__ import annotations

import argparse
import bisect
from collections import Counter
import json
from pathlib import Path
import subprocess
import time

import numpy as np
from PIL import Image

from media import (
    BT709_ARGS,
    FFMPEG,
    ExpectedVideo,
    configure_utf8,
    laplacian_edge_density,
    verify_mp4,
)
from render import ease, lerp
from story_draw import (
    APP_H,
    H,
    PLACES,
    TOP_H,
    W,
    MarkKind,
    bottom_band,
    card_image,
    chapter_strip,
    chip_size,
    clamped_label_pos,
    draw_marks,
    fit_caption,
    label_rect,
    make_theme,
    parse_hex,
    pointer_sprite,
    story_font,
    top_band,
)
from text_timing import missing_glyphs

FADE_S = 0.18


def _events_of(events: list[dict], kind: str) -> list[dict]:
    return sorted((e for e in events if e["type"] == kind), key=lambda e: e["t"])


def _build_moves(events: list[dict], key: str, initial):
    moves = []
    for ev in events:
        origin = interpolate_moves(moves, ev["t"], initial)
        moves.append((ev["t"], ev.get("d", 0.0), origin if origin is not None else ev[key], ev[key]))
    return moves


def interpolate_moves(moves, t: float, initial):
    value = initial
    for begin, dur, origin, target in moves:
        if t < begin:
            break
        value = target if dur <= 0 or t >= begin + dur else lerp(origin, target, ease((t - begin) / dur))
    return value


class StoryTimeline:
    """Parsed `timeline.json` with fast lookups for frames, camera, captions, chapters and marks."""

    def __init__(self, work: Path):
        data = json.loads((work / "timeline.json").read_text(encoding="utf-8"))
        self.work = work
        self.view = tuple(data["view"])
        self.density = float(data["density"])
        self.duration = float(data["duration"])
        self.title = data.get("title", "")
        self.subtitle = data.get("subtitle", "")
        self.language = data.get("language", "en")
        self.trial = bool((data.get("recorded") or {}).get("quick"))
        self.theme = make_theme(data.get("look") or {}, self.language)
        self.chapters = list(data.get("chapters") or [])
        self.frames = list(data["frames"])
        self.frame_times = [f[0] for f in self.frames]
        self.facts = data.get("facts") or {}
        events = data["events"]
        for ev in events:
            if "end" in ev and ev["end"] is None:
                ev["end"] = self.duration
        self.captions = _events_of(events, "caption")
        self.chapter_marks = _events_of(events, "chapter")
        self.boxes = _events_of(events, "box")
        self.steps = _events_of(events, "step")
        self.clicks = _events_of(events, "click")
        self.cards = _events_of(events, "card")
        self.notes = _events_of(events, "note")
        self.chips = _events_of(events, "chip")
        self.caption_times = [e["t"] for e in self.captions]
        self.chapter_times = [e["t"] for e in self.chapter_marks]
        self._finalize_cards_and_steps(data.get("clock") or [], events)

    def _finalize_cards_and_steps(self, clock: list, events: list[dict]):
        for c in self.cards:
            c["opens"] = c["t"] < 0.5
            c["closes"] = c["end"] > self.duration - 0.5
            c["t"] = 0.0 if c["opens"] else c["t"]
            c["end"] = self.duration + 1.0 if c["closes"] else c["end"]
        self.camera_moves = _build_moves(_events_of(events, "camera"), "rect", [0, 0, *self.view])
        self.cursor_moves = _build_moves(_events_of(events, "cursor"), "to", None)
        pts = [*clock, [self.duration, 1.0]]
        self.fast_segments = [
            (s, e, round(1.0 / rate))
            for (s, rate), (e, _) in zip(pts, pts[1:])
            if 0 < rate < 1 and e - s > 0.5
        ]
        counts: Counter[int] = Counter()
        for step in self.steps:
            ch = bisect.bisect_right(self.chapter_times, step["t"])
            counts[ch] += 1
            step["n"] = counts[ch]

    def camera(self, t: float):
        return interpolate_moves(self.camera_moves, t, [0, 0, *self.view])

    def cursor(self, t: float):
        return interpolate_moves(self.cursor_moves, t, None)

    def frame_index(self, t: float) -> int:
        return max(0, bisect.bisect_right(self.frame_times, t) - 1)

    def caption(self, t: float) -> str:
        idx = bisect.bisect_right(self.caption_times, t) - 1
        return self.captions[idx]["text"] if idx >= 0 else ""

    def chapter(self, t: float) -> int | None:
        idx = bisect.bisect_right(self.chapter_times, t) - 1
        return self.chapter_marks[idx]["index"] if idx >= 0 else None

    def settled_time(self, event: dict) -> float:
        t = event["t"] + 0.1
        while t < event["end"] - 0.5:
            if self.camera(t) == self.camera(t + 0.4):
                return t + 0.2
            t += 0.2
        return (event["t"] + event["end"]) / 2.0

    def all_texts(self) -> str:
        parts = [self.title, self.subtitle, self.theme.fast_label, *self.chapters]
        parts.extend(e["text"] for e in self.captions)
        parts.extend(e.get("label") or "" for e in self.boxes)
        parts.extend(e["text"] for e in [*self.steps, *self.chips])
        for ev in [*self.cards, *self.notes]:
            parts.append(ev.get("title", ""))
            parts.extend(ev.get("lines") or [])
        return "".join(parts)


def shown_alpha(event: dict, t: float, fade: float = FADE_S) -> float:
    if not event["t"] <= t < event["end"]:
        return 0.0
    return round(min(1.0, (t - event["t"]) / fade + 0.05, (event["end"] - t) / fade + 0.05), 2)


def card_alpha(card_ev: dict, t: float) -> float:
    if not card_ev["t"] <= t < card_ev["end"]:
        return 0.0
    in_a = 1.0 if card_ev["opens"] else (t - card_ev["t"]) / 0.35 + 0.05
    out_a = 1.0 if card_ev["closes"] else (card_ev["end"] - t) / 0.35 + 0.05
    return round(min(1.0, in_a, out_a), 2)


def to_screen(rect, cam):
    scale = W / cam[2]
    return [(rect[0] - cam[0]) * scale, (rect[1] - cam[1]) * scale, rect[2] * scale, rect[3] * scale]


def box_bounds(rects):
    left = min(r[0] for r in rects)
    top = min(r[1] for r in rects)
    return [left, top, max(r[0] + r[2] for r in rects) - left, max(r[1] + r[3] for r in rects) - top]


def rects_overlap(a, b) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def crop_rgb(rgb: np.ndarray, rect, density: float) -> np.ndarray:
    x0 = max(0, round(rect[0] * density))
    y0 = max(0, round(rect[1] * density))
    x1 = max(x0, round((rect[0] + rect[2]) * density))
    y1 = max(y0, round((rect[1] + rect[3]) * density))
    return rgb[y0:y1, x0:x1]


def color_match_share(rgb: np.ndarray, rect, density: float, hex_color: str) -> float:
    part = crop_rgb(rgb, rect, density)
    if part.size == 0:
        return 0.0
    wanted = np.array(parse_hex(hex_color), dtype=np.int16)
    return float((np.abs(part.astype(np.int16) - wanted).max(axis=2) <= 14).mean())


def _label_fits_viewport(left, top, cw, ch, on_box, place) -> bool:
    if left < 6 or top < 6 or left + cw > W - 6 or top + ch > APP_H - 6:
        return False
    return not (place.startswith("in-") and (on_box[2] < cw + 80 or on_box[3] < ch + 24))


def _pick_label_spot(box, tl: StoryTimeline, frame_rgb: np.ndarray, cam, taken: list):
    scale = W / cam[2]
    wanted = box.get("place") or "above"
    fixed = bool(box.get("pin")) or box["kind"] == MarkKind.SPOT.value
    on_box = to_screen(box_bounds(box["rects"]), cam)
    candidates = [wanted] if fixed else [wanted, *(p for p in PLACES if p != wanted)]
    best = None
    for rank, place in enumerate(candidates):
        nudges = (0, 40, 80, 120, 160, 200, 240) if place in ("right", "left") and not fixed else (0,)
        for nudge in nudges:
            left, top, cw, ch = label_rect(on_box, box["label"], place, nudge)
            if fixed:
                left, top = clamped_label_pos(on_box, box["label"], place)
            elif not _label_fits_viewport(left, top, cw, ch, on_box, place):
                continue
            rect = [cam[0] + left / scale, cam[1] + top / scale, cw / scale, ch / scale]
            drawn = laplacian_edge_density(crop_rgb(frame_rgb, rect, tl.density))
            collide = 1.0 if any(rects_overlap(rect, other) for other in taken) else 0.0
            score = drawn + 0.004 * rank + 0.00008 * nudge + (0.03 if place.startswith("in-") else 0.0) + collide
            if best is None or score < best[0]:
                best = (score, place, nudge, rect, drawn)
        if best and best[0] < 0.02:
            break
    if best is None:
        left, top = clamped_label_pos(on_box, box["label"], wanted)
        cw, ch = chip_size(box["label"])
        rect = [cam[0] + left / scale, cam[1] + top / scale, cw / scale, ch / scale]
        best = (1.0, wanted, 0, rect, laplacian_edge_density(crop_rgb(frame_rgb, rect, tl.density)))
    return best, scale


def settle_labels(tl: StoryTimeline, load_page):
    """Auto-place each unpinned box label over the emptiest nearby region and record its edge density."""
    placed = []
    for box in tl.boxes:
        if not box.get("label"):
            continue
        t = tl.settled_time(box)
        cam = tl.camera(t)
        frame_rgb = load_page(tl.frame_index(t))
        taken = []
        for other in tl.boxes:
            if other is not box and other["t"] < box["end"] and box["t"] < other["end"]:
                taken.extend(other["rects"])
        for start, end, rect in placed:
            if start < box["end"] and box["t"] < end:
                taken.append(rect)
        best, scale = _pick_label_spot(box, tl, frame_rgb, cam, taken)
        box["place"] = best[1]
        box["nudge"] = round(best[2] / scale, 1)
        box["under"] = round(best[4], 3)
        placed.append((box["t"], box["end"], best[3]))


def plan_overlays(tl: StoryTimeline, t: float, cam):
    """Build hashable overlay primitives + cursor position at video time `t`."""
    marks = []
    active = [(box, shown_alpha(box, t)) for box in tl.boxes if box["t"] <= t < box["end"]]
    for box, alpha in active:
        if box["kind"] == MarkKind.SPOT.value:
            marks.append((MarkKind.SPOT.value, tuple(round(v) for v in to_screen(box["rects"][0], cam)), alpha))
    for box, alpha in active:
        if box["kind"] != MarkKind.SPOT.value:
            for rect in box["rects"]:
                marks.append((box["kind"], tuple(round(v) for v in to_screen(rect, cam)), alpha))
    for box, alpha in active:
        if box.get("label"):
            on_box = to_screen(box_bounds(box["rects"]), cam)
            lx, ly = clamped_label_pos(on_box, box["label"], box.get("place") or "above", box.get("nudge", 0) * W / cam[2])
            marks.append(("label", box["label"], lx, ly, alpha))
    for step in tl.steps:
        alpha = shown_alpha(step, t)
        if alpha > 0:
            x, y, w, h = to_screen(step["rect"], cam)
            marks.append(("step", step["n"], step["text"], round(x + w / 2), round(y), round(y + h), alpha))
    for click in tl.clicks:
        p = (t - click["t"]) / 0.5
        if 0 <= p < 1:
            x, y, _, _ = to_screen([*click["at"], 0, 0], cam)
            marks.append(("ripple", round(x), round(y), round(10 + 34 * p), round(1.0 - p, 2)))
    for note in tl.notes:
        alpha = shown_alpha(note, t)
        if alpha > 0:
            marks.append(("note", note["title"], tuple(note["lines"]), alpha))
    for chip in tl.chips:
        alpha = shown_alpha(chip, t)
        if alpha > 0:
            marks.append(("chip", chip["text"], alpha))
    for cm in tl.chapter_marks:
        alpha = shown_alpha({"t": cm["t"], "end": cm["t"] + 2.6}, t, 0.3)
        if alpha > 0 and cm["index"] < len(tl.chapters):
            marks.append(("chapter", cm["index"] + 1, len(tl.chapters), tl.chapters[cm["index"]], alpha))
    pointer = tl.cursor(t)
    if pointer:
        x, y, _, _ = to_screen([*pointer, 0, 0], cam)
        pointer = (round(x), round(y)) if -30 < x < W and -30 < y < APP_H else None
    return tuple(marks), pointer


class StoryPainter:
    """Composes 1920x1080 RGB frames for a `StoryTimeline`, caching identical frame keys."""

    def __init__(self, tl: StoryTimeline):
        self.tl = tl
        self._loaded_idx: int | None = None
        self._page_rgb: np.ndarray | None = None
        self._last_key = None
        self._last_rgb: np.ndarray | None = None
        self._layer_cache: dict[tuple, Image.Image] = {}
        settle_labels(tl, self.page_rgb)

    def page_rgb(self, idx: int) -> np.ndarray:
        if self._loaded_idx != idx:
            path = self.tl.work / "frames" / self.tl.frames[idx][1]
            self._page_rgb = np.asarray(Image.open(path).convert("RGB"))
            self._loaded_idx = idx
        return self._page_rgb

    def _overlay_layer(self, marks: tuple) -> Image.Image:
        if marks not in self._layer_cache:
            if len(self._layer_cache) > 4:
                self._layer_cache.pop(next(iter(self._layer_cache)))
            self._layer_cache[marks] = draw_marks(marks, self.tl.theme)
        return self._layer_cache[marks]

    def frame_rgb(self, t: float) -> np.ndarray:
        tl = self.tl
        cards = tuple((tuple(c["lines"]), card_alpha(c, t)) for c in tl.cards if c["t"] <= t < c["end"])
        if cards and cards[-1][1] >= 1.0:
            key = ("card", cards[-1][0])
        else:
            idx = tl.frame_index(t)
            cam = tuple(round(v, 1) for v in tl.camera(t))
            fast = next((spd for s, e, spd in tl.fast_segments if s <= t < e), 0)
            key = (idx, cam, tl.caption(t), tl.chapter(t), fast, cards, plan_overlays(tl, t, cam))
        if key == self._last_key and self._last_rgb is not None:
            return self._last_rgb
        self._last_key = key
        canvas = card_image(key[1], tl.theme.accent) if key[0] == "card" else self._compose_scene(key)
        self._last_rgb = canvas
        return canvas

    def _compose_scene(self, key) -> np.ndarray:
        idx, cam, caption, chapter, fast, cards, (marks, pointer) = key
        tl = self.tl
        rgb = self.page_rgb(idx)
        d = tl.density
        x0, y0 = max(0, round(cam[0] * d)), max(0, round(cam[1] * d))
        x1 = min(rgb.shape[1], max(x0 + 1, round((cam[0] + cam[2]) * d)))
        y1 = min(rgb.shape[0], max(y0 + 1, round((cam[1] + cam[3]) * d)))
        app = Image.fromarray(rgb[y0:y1, x0:x1])
        if app.size != (W, APP_H):
            app = app.resize((W, APP_H), Image.LANCZOS)
        if marks:
            layer = self._overlay_layer(marks)
            app.paste(layer, (0, 0), layer)
        if pointer:
            sprite, offset = pointer_sprite()
            app.paste(sprite, (pointer[0] - offset, pointer[1] - offset), sprite)
        canvas = np.empty((H, W, 3), dtype=np.uint8)
        canvas[:TOP_H] = top_band(tl.title, tl.subtitle, tuple(tl.chapters), chapter, fast, tl.theme)
        canvas[TOP_H:TOP_H + APP_H] = np.asarray(app)
        canvas[TOP_H + APP_H:] = bottom_band(caption)
        for lines, alpha in cards:
            fg = card_image(lines, tl.theme.accent).astype(np.float32)
            canvas = (fg * alpha + canvas.astype(np.float32) * (1.0 - alpha)).clip(0, 255).astype(np.uint8)
        return canvas


def _visible_share(rect, cam) -> float:
    inter_w = max(0.0, min(rect[0] + rect[2], cam[0] + cam[2]) - max(rect[0], cam[0]))
    inter_h = max(0.0, min(rect[1] + rect[3], cam[1] + cam[3]) - max(rect[1], cam[1]))
    return (inter_w * inter_h) / max(1e-6, rect[2] * rect[3])


def _check_boxes(tl: StoryTimeline, painter: StoryPainter) -> list[str]:
    issues = []
    for box in tl.boxes:
        t = tl.settled_time(box)
        rgb = painter.page_rgb(tl.frame_index(t))
        if min(laplacian_edge_density(crop_rgb(rgb, r, tl.density)) for r in box["rects"]) < 0.003:
            issues.append(f"{t:.1f}s mark box is empty: {box.get('label')} {box['rects'][0]}")
        if box.get("expect"):
            match = min(color_match_share(rgb, r, tl.density, box["expect"]) for r in box["rects"])
            box["match"] = round(match, 2)
            if match < 0.30:
                issues.append(f"{t:.1f}s mark color mismatch ({box['expect']} is {match:.0%}): {box.get('label')}")
        if box.get("under", 0) > 0.06 and not box.get("pin") and box["kind"] != MarkKind.SPOT.value:
            issues.append(f"{t:.1f}s label covers page content ({box['under']:.0%} edges): '{box['label']}' at {box['place']}")
        if box["end"] - box["t"] < 0.8:
            issues.append(f"{box['t']:.1f}s mark shown for only {box['end'] - box['t']:.2f}s (< 0.8s): {box.get('label')}")
        mid = (box["t"] + box["end"]) / 2.0
        for r in box["rects"]:
            if r[2] <= 0 or r[3] <= 0:
                issues.append(f"{box['t']:.1f}s mark has zero size: {box.get('label')}")
            elif _visible_share(r, tl.camera(mid)) < 0.9:
                issues.append(f"{mid:.1f}s mark clipped outside camera: {box.get('label')}")
    return issues


def check_timeline(tl: StoryTimeline) -> tuple[dict, list[str]]:
    """Run numeric pre-render checks on `tl` without looking at frames."""
    painter = StoryPainter(tl)
    issues = _check_boxes(tl, painter)
    missing = missing_glyphs(tl.all_texts(), story_font("Medium", 32))
    if missing:
        issues.append(f"font missing glyphs: {''.join(missing)}")
    if tl.chapters and not chapter_strip(tl.title, tl.subtitle, tuple(tl.chapters), 0, tl.theme.fast_label)[1]:
        issues.append("top chapter strip overflows 1920px width; shorten title or chapter names")
    two_lines = 0
    for cap in tl.captions:
        if not cap["text"]:
            continue
        try:
            lines, _ = fit_caption(cap["text"])
            if len(lines) > 1:
                two_lines += 1
        except ValueError as err:
            issues.append(str(err))
    for step in tl.steps:
        if _visible_share(step["rect"], tl.camera(step["end"] - 0.35)) < 0.9:
            issues.append(f"{step['t']:.1f}s step '{step['text']}' target outside camera")
    for click in tl.clicks:
        pt = [click["at"][0] - 1, click["at"][1] - 1, 2, 2]
        if _visible_share(pt, tl.camera(click["t"])) < 1.0:
            issues.append(f"{click['t']:.1f}s click target outside camera")
    gaps = np.diff(tl.frame_times) if len(tl.frame_times) > 1 else np.array([0.0])
    zooms = [tl.view[0] / m[3][2] for m in tl.camera_moves if m[3][2] < tl.view[0] - 1]
    summary = {
        "duration_s": tl.duration,
        "page_frames": len(tl.frames),
        "longest_static_s": round(float(gaps.max()), 1),
        "captions": sum(1 for c in tl.captions if c["text"]),
        "two_line_captions": two_lines,
        "marks": len(tl.boxes),
        "steps": len(tl.steps),
        "zooms": len(zooms),
        "max_zoom": round(max(zooms, default=1.0), 2),
        "fast_segments": [(round(s, 1), round(e, 1), f"x{spd}") for s, e, spd in tl.fast_segments],
        "chapter_starts_s": [round(m["t"], 1) for m in tl.chapter_marks],
    }
    return summary, issues


def render_story_video(work: Path, out: Path, fps: int = 60, start_s: float = 0.0, end_s: float | None = None):
    """Render `work/timeline.json` to `out`, verify metadata + PSNR, and write `work/render.json`."""
    tl = StoryTimeline(work)
    summary, pre_issues = check_timeline(tl)
    painter = StoryPainter(tl)
    first = round(start_s * fps)
    last = max(first + 1, round(min(tl.duration, tl.duration if end_s is None else end_s) * fps))
    total_frames = last - first
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        FFMPEG, "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
        "-f", "lavfi", "-t", f"{total_frames / fps:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
        "-map", "0:v", "-map", "1:a", *BT709_ARGS,
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-g", str(3 * fps),
        "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", str(out),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for idx in range(first, last):
        proc.stdin.write(painter.frame_rgb(idx / fps).tobytes())
    proc.stdin.close()
    code = proc.wait()
    if code:
        raise RuntimeError(f"ffmpeg exited with code {code}")
    expected = ExpectedVideo(width=W, height=H, fps=float(fps), frames=total_frames, samples=8, min_psnr_db=32.0)
    report = verify_mp4(out, expected, lambda local_idx: painter.frame_rgb((first + local_idx) / fps))
    if first == 0 and end_s is None:
        (work / "render.json").write_text(
            json.dumps({"out": str(out), "fps": fps, "frames": total_frames, "issues": [*pre_issues, *report.issues]}, indent=1),
            encoding="utf-8",
            newline="\n",
        )
    return summary, pre_issues, report


def _print_check_details(tl: StoryTimeline):
    for cap in tl.captions:
        if cap["text"]:
            try:
                lines, _ = fit_caption(cap["text"])
                print(f"{cap['t']:7.1f}  " + " / ".join(lines))
            except ValueError:
                print(f"{cap['t']:7.1f}  [OVERFLOW] {cap['text']}")
    for box in tl.boxes:
        if box.get("label") or box.get("expect"):
            print(f"{box['t']:7.1f}  {box['kind']:7s} {box.get('label') or '':24s} place={box.get('place'):15s} under={box.get('under', '')}")


def main():
    configure_utf8()
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--work", type=Path, required=True, help="Recording work folder containing timeline.json and frames/")
    ap.add_argument("--out", type=Path, help="Output MP4 path")
    ap.add_argument("--check", action="store_true", help="Run numeric timeline checks and exit")
    ap.add_argument("--fps", type=int, default=60, help="Output frame rate (default 60)")
    ap.add_argument("--start", type=float, default=0.0, help="Start time in seconds")
    ap.add_argument("--end", type=float, default=None, help="End time in seconds")
    args = ap.parse_args()
    work = args.work.resolve()
    if not args.check and not args.out:
        ap.error("pass --out <file.mp4> or --check")
    if args.check:
        tl = StoryTimeline(work)
        summary, issues = check_timeline(tl)
        print(json.dumps(summary, ensure_ascii=False))
        if tl.trial:
            print("NOTE: recorded with --quick; re-record without --quick for final video.")
        _print_check_details(tl)
        for issue in issues:
            print(f"WARNING: {issue}")
        return
    started = time.time()
    summary, pre_issues, report = render_story_video(work, args.out.resolve(), fps=args.fps, start_s=args.start, end_s=args.end)
    print(json.dumps(summary, ensure_ascii=False))
    print(json.dumps({
        "out": str(args.out.resolve()),
        "wall_s": round(time.time() - started, 1),
        "codec": report.info.codec,
        "pix_fmt": report.info.pix_fmt,
        "size": [report.info.width, report.info.height],
        "fps": report.info.fps,
        "frames": report.frame_count,
        "audio": report.info.audio_codec,
        "psnr_db": {"min": report.min_psnr_db, "median": report.median_psnr_db},
    }, ensure_ascii=False))
    for issue in [*pre_issues, *report.issues]:
        print(f"WARNING: {issue}")


if __name__ == "__main__":
    main()
