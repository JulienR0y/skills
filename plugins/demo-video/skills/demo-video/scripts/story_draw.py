"""Drawing primitives for web-story videos: 2x supersampled overlays, chapter bar, caption band and cards."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from render import cursor_sprite
from text_timing import LANGUAGES, wrap_caption

W, H = 1920, 1080
TOP_H, BOTTOM_H = 48, 102
APP_H = H - TOP_H - BOTTOM_H  # 930 -> 1920:930 == 64:31
SUPERSAMPLE = 2

INK = (23, 26, 33)
MUTED = (108, 116, 131)
LINE = (215, 219, 226)
BAND = (238, 241, 246)
WHITE = (255, 255, 255)


class MarkKind(str, Enum):
    """Supported highlight styles for web-story marks."""
    SPOT = "spot"
    OUTLINE = "outline"
    MARK = "mark"


PLACES = (
    "above", "above-center", "above-right", "below", "below-center", "below-right",
    "right", "left", "in-top-right", "in-right", "in-bottom-right",
)

FONT_CANDIDATES = {
    "Bold": [
        "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/msyhbd.ttc",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    ],
    "Medium": [
        "C:/Windows/Fonts/seguisb.ttf", "C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/msyh.ttc",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
    ],
    "Regular": [
        "C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/msyh.ttc",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ],
}


@dataclass(frozen=True)
class Theme:
    """Accent, highlight and fast-forward label colours for a rendered story."""
    accent: tuple[int, int, int]
    soft: tuple[int, int, int]
    note: tuple[int, int, int]
    fast_label: str


def parse_hex(color: str) -> tuple[int, int, int]:
    """Convert '#rrggbb' to an (R, G, B) tuple."""
    raw = color.lstrip("#")
    return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))


def make_theme(look: dict, language: str) -> Theme:
    accent = parse_hex(look.get("accent", "#2f6fed"))
    soft = tuple(round(v + (255 - v) * 0.85) for v in accent)
    note = parse_hex(look.get("note", "#ee5c18"))
    default_fast = LANGUAGES.get(language, LANGUAGES["en"]).fast_label
    return Theme(accent=accent, soft=soft, note=note, fast_label=look.get("fast") or default_fast)


@lru_cache(maxsize=None)
def _font_path(weight: str) -> str | None:
    override = os.environ.get(f"DEMO_FONT_{weight.upper()}")
    if override and Path(override).is_file():
        return override
    for candidate in FONT_CANDIDATES[weight]:
        if Path(candidate).is_file():
            return candidate
    return None


@lru_cache(maxsize=None)
def story_font(weight: str, size: int):
    path = _font_path(weight)
    return ImageFont.truetype(path, size) if path else ImageFont.load_default(size)


def text_width(text: str, weight: str, size: int) -> int:
    return int(story_font(weight, size).getlength(text)) + 1


def fit_caption(text: str, max_width: int = 1240) -> tuple[list[str], int]:
    """Pick the largest font size (33..27px) where `text` wraps into at most 2 lines."""
    for size in (33, 31, 29, 27):
        try:
            return wrap_caption(text, story_font("Medium", size), max_width), size
        except ValueError:
            continue
    raise ValueError(f"Caption is too long to fit in two lines: {text}")


def chip_size(text: str) -> tuple[int, int]:
    return text_width(text, "Bold", 24) + 26, 40


PLACE_COMPUTE = {
    "right": lambda x, y, w, h, cw, ch, n: (x + w + 18 + n, y + h / 2 - ch / 2),
    "left": lambda x, y, w, h, cw, ch, n: (x - cw - 18 - n, y + h / 2 - ch / 2),
    "in-top-right": lambda x, y, w, h, cw, ch, _n: (x + w - cw - 12, y + 12),
    "in-right": lambda x, y, w, h, cw, ch, _n: (x + w - cw - 12, y + h / 2 - ch / 2),
    "in-bottom-right": lambda x, y, w, h, cw, ch, _n: (x + w - cw - 12, y + h - ch - 12),
    "above": lambda x, y, w, h, cw, ch, _n: (x - 7, y - ch - 14),
    "above-center": lambda x, y, w, h, cw, ch, _n: (x + w / 2 - cw / 2, y - ch - 14),
    "above-right": lambda x, y, w, h, cw, ch, _n: (x + w - cw + 7, y - ch - 14),
    "below": lambda x, y, w, h, cw, ch, _n: (x - 7, y + h + 14),
    "below-center": lambda x, y, w, h, cw, ch, _n: (x + w / 2 - cw / 2, y + h + 14),
    "below-right": lambda x, y, w, h, cw, ch, _n: (x + w - cw + 7, y + h + 14),
}


def label_rect(box, text: str, place: str, nudge: float = 0.0):
    """Return (left, top, width, height) in screen pixels for a mark label."""
    x, y, w, h = box
    cw, ch = chip_size(text)
    fn = PLACE_COMPUTE.get(place, PLACE_COMPUTE["above"])
    left, top = fn(x, y, w, h, cw, ch, nudge)
    return left, top, cw, ch


def clamped_label_pos(box, text: str, place: str, nudge: float = 0.0) -> tuple[int, int]:
    left, top, cw, ch = label_rect(box, text, place, nudge)
    return round(min(max(left, 6), W - cw - 6)), round(min(max(top, 6), APP_H - ch - 6))


class Pen:
    """2x supersampled RGBA/RGB drawing canvas that downsamples cleanly on `.picture()`."""

    def __init__(self, size: tuple[int, int], fill):
        mode = "RGBA" if len(fill) == 4 else "RGB"
        self.image = Image.new(mode, (size[0] * SUPERSAMPLE, size[1] * SUPERSAMPLE), fill)
        self.draw = ImageDraw.Draw(self.image)

    def box(self, rect, radius=0, fill=None, outline=None, width=0):
        x0, y0, x1, y1 = rect
        s = SUPERSAMPLE
        self.draw.rounded_rectangle(
            [x0 * s, y0 * s, max(x0, x1) * s, max(y0, y1) * s],
            radius * s, fill=fill, outline=outline, width=width * s,
        )

    def ring(self, x, y, r, fill=None, outline=None, width=0):
        s = SUPERSAMPLE
        self.draw.ellipse(
            [(x - r) * s, (y - r) * s, (x + r) * s, (y + r) * s],
            fill=fill, outline=outline, width=width * s,
        )

    def shape(self, points, fill):
        s = SUPERSAMPLE
        self.draw.polygon([(x * s, y * s) for x, y in points], fill=fill)

    def text(self, pos, text, weight, size, fill, anchor="lm"):
        s = SUPERSAMPLE
        self.draw.text((pos[0] * s, pos[1] * s), text, font=story_font(weight, size * s), fill=fill, anchor=anchor)

    def picture(self) -> Image.Image:
        return self.image.reduce(SUPERSAMPLE)


def _draw_spot(pen: Pen, item, theme: Theme, alpha: float):
    x, y, w, h = item[1]
    pen.box((0, 0, W, APP_H), fill=(12, 16, 24, round(122 * alpha)))
    pen.box((x - 8, y - 8, x + w + 8, y + h + 8), 14, fill=(0, 0, 0, 0))
    pen.box((x - 8, y - 8, x + w + 8, y + h + 8), 14, outline=(*theme.note, round(255 * alpha)), width=4)


def _draw_outline(pen: Pen, item, theme: Theme, alpha: float):
    x, y, w, h = item[1]
    pen.box((x - 12, y - 12, x + w + 12, y + h + 12), 16, outline=(*theme.note, round(64 * alpha)), width=5)
    pen.box((x - 7, y - 7, x + w + 7, y + h + 7), 11, outline=(*theme.note, round(255 * alpha)), width=4)


def _draw_mark(pen: Pen, item, theme: Theme, alpha: float):
    x, y, w, h = item[1]
    pen.box((x - 5, y - 4, x + w + 5, y + h + 4), 7, outline=(*theme.note, round(255 * alpha)), width=3)


def _draw_label(pen: Pen, item, theme: Theme, alpha: float):
    _, text, x, y, _ = item
    cw, ch = chip_size(text)
    pen.box((x, y, x + cw, y + ch), 9, fill=(*theme.note, round(255 * alpha)))
    pen.text((x + 13, y + ch / 2 - 1), text, "Bold", 24, (*WHITE, round(255 * alpha)))


def _draw_step(pen: Pen, item, theme: Theme, alpha: float):
    _, number, text, cx, top, bottom, _ = item
    width, height = text_width(text, "Bold", 24) + 68, 44
    x = round(min(max(cx - width / 2, 6), W - width - 6))
    above = top - height - 22 >= 6
    y = top - height - 22 if above else min(bottom + 22, APP_H - height - 6)
    tip = min(max(cx, x + 26), x + width - 26)
    ink = (*INK, round(255 * alpha))
    tri = [(tip - 10, y + height - 2), (tip + 10, y + height - 2), (tip, y + height + 11)] if above else [
        (tip - 10, y + 2), (tip + 10, y + 2), (tip, y - 11),
    ]
    pen.shape(tri, ink)
    pen.box((x, y, x + width, y + height), height / 2, fill=ink)
    pen.ring(x + 22, y + 22, 16, fill=(*theme.note, round(255 * alpha)))
    pen.text((x + 22, y + 21), str(number), "Bold", 21, (*WHITE, round(255 * alpha)), "mm")
    pen.text((x + 48, y + 21), text, "Bold", 24, (*WHITE, round(255 * alpha)))


def _draw_ripple(pen: Pen, item, theme: Theme, alpha: float):
    _, x, y, radius, _ = item
    pen.ring(x, y, radius, outline=(*theme.note, round(235 * alpha)), width=5)


def _draw_note(pen: Pen, item, theme: Theme, alpha: float):
    _, title, lines, _ = item
    widths = [text_width(title, "Bold", 26), *(text_width(ln, "Regular", 25) for ln in lines)]
    width = max(widths) + 76
    height = 62 + 40 * len(lines) + 22
    x, y = (W - width) // 2, 112
    pen.box((x + 2, y + 8, x + width + 2, y + height + 8), 20, fill=(16, 24, 40, round(52 * alpha)))
    pen.box((x, y, x + width, y + height), 20, fill=(*WHITE, round(255 * alpha)))
    pen.box((x, y, x + width, y + height), 20, outline=(*theme.note, round(255 * alpha)), width=3)
    pen.text((x + 38, y + 40), title, "Bold", 26, (*theme.note, round(255 * alpha)))
    for row, line in enumerate(lines):
        pen.text((x + 38, y + 84 + 40 * row), line, "Regular", 25, (*INK, round(255 * alpha)))


def _draw_chip(pen: Pen, item, theme: Theme, alpha: float):
    _, text, _ = item
    width = text_width(text, "Medium", 24) + 56
    x, y = W - width - 28, APP_H - 46 - 26
    pen.box((x, y, x + width, y + 46), 23, fill=(*INK, round(255 * alpha)))
    pen.text((x + 28, y + 22), text, "Medium", 24, (*WHITE, round(255 * alpha)))


def _draw_chapter_pill(pen: Pen, item, theme: Theme, alpha: float):
    _, number, total, title, _ = item
    width = text_width(title, "Bold", 30) + text_width(f"{number} / {total}", "Medium", 20) + 118
    x, y = 28, APP_H - 60 - 26
    pen.box((x, y, x + width, y + 60), 30, fill=(*INK, round(255 * alpha)))
    pen.ring(x + 30, y + 30, 21, fill=(*theme.note, round(255 * alpha)))
    pen.text((x + 30, y + 29), str(number), "Bold", 26, (*WHITE, round(255 * alpha)), "mm")
    pen.text((x + 64, y + 29), title, "Bold", 30, (*WHITE, round(255 * alpha)))
    pen.text((x + width - 26, y + 30), f"{number} / {total}", "Medium", 20, (190, 196, 208, round(255 * alpha)), "rm")


MARK_PAINTERS = {
    MarkKind.SPOT.value: _draw_spot,
    MarkKind.OUTLINE.value: _draw_outline,
    MarkKind.MARK.value: _draw_mark,
    "label": _draw_label,
    "step": _draw_step,
    "ripple": _draw_ripple,
    "note": _draw_note,
    "chip": _draw_chip,
    "chapter": _draw_chapter_pill,
}


def draw_marks(marks: tuple, theme: Theme) -> Image.Image:
    pen = Pen((W, APP_H), (0, 0, 0, 0))
    for item in marks:
        MARK_PAINTERS[item[0]](pen, item, theme, item[-1])
    return pen.picture()


def pointer_sprite() -> tuple[Image.Image, int]:
    """Reuse render.py's crisp arrow cursor sprite sized for 1080p web-story overlays."""
    return cursor_sprite(34), 2


def chapter_strip(title: str, subtitle: str, chapters: tuple[str, ...], current: int | None, fast_label: str):
    left = (
        30 + text_width(title, "Bold", 22) + 14
        + (text_width(subtitle, "Regular", 18) if subtitle else 0)
        + 26 + text_width(f"{fast_label} x16", "Bold", 19) + 58 + 30
    )
    names = [f"{i + 1}  {name}" for i, name in enumerate(chapters)]
    total_w = sum(text_width(n, "Medium", 19) + 28 for n in names) + 6 * max(0, len(names) - 1)
    if total_w > W - 26 - left:
        names = [name if i == current else str(i + 1) for i, name in enumerate(names)]
    widths = [text_width(n, "Medium", 19) + 28 for n in names]
    fits = W - 26 - sum(widths) - 6 * max(0, len(widths) - 1) >= left
    return list(zip(names, widths)), fits


@lru_cache(maxsize=64)
def top_band(title: str, subtitle: str, chapters: tuple[str, ...], current: int | None, fast: int, theme: Theme) -> np.ndarray:
    pen = Pen((W, TOP_H), BAND)
    pen.text((30, TOP_H / 2 - 1), title, "Bold", 22, INK)
    x = 30 + text_width(title, "Bold", 22) + 14
    if subtitle:
        pen.text((x, TOP_H / 2), subtitle, "Regular", 18, MUTED)
        x += text_width(subtitle, "Regular", 18)
    if fast:
        x += 26
        label = f"{theme.fast_label} x{fast}"
        pen.box((x, 9, x + text_width(label, "Bold", 19) + 58, TOP_H - 9), 15, fill=theme.note)
        for off in (0, 12):
            pen.shape([(x + 15 + off, 17), (x + 15 + off, TOP_H - 17), (x + 26 + off, TOP_H / 2)], WHITE)
        pen.text((x + 45, TOP_H / 2 - 1), label, "Bold", 19, WHITE)
    strip, _ = chapter_strip(title, subtitle, chapters, current, theme.fast_label)
    cx = W - 26 - sum(w for _, w in strip) - 6 * max(0, len(strip) - 1)
    for i, (name, width) in enumerate(strip):
        here = current == i
        done = current is not None and i < current
        if here or done:
            pen.box((cx, 9, cx + width, TOP_H - 9), 15, fill=theme.accent if here else theme.soft)
        pen.text((cx + 14, TOP_H / 2 - 1), name, "Medium", 19, WHITE if here else theme.accent if done else MUTED)
        cx += width + 6
    pen.box((0, TOP_H - 1, W, TOP_H), fill=LINE)
    return np.asarray(pen.picture())


@lru_cache(maxsize=64)
def bottom_band(text: str) -> np.ndarray:
    pen = Pen((W, BOTTOM_H), WHITE)
    pen.box((0, 0, W, 1), fill=LINE)
    if text:
        lines, size = fit_caption(text)
        step = size + 11
        first_y = BOTTOM_H / 2 - step * (len(lines) - 1) / 2
        for row, line in enumerate(lines):
            pen.text((W / 2, first_y + row * step), line, "Medium", size, INK, "mm")
    return np.asarray(pen.picture())


@lru_cache(maxsize=16)
def card_image(lines: tuple[str, ...], accent: tuple[int, int, int]) -> np.ndarray:
    pen = Pen((W, H), WHITE)
    title, rest = lines[0], lines[1:]
    top = 540 - (150 + 76 * len(rest)) / 2
    pen.box((W / 2 - 38, top, W / 2 + 38, top + 8), 4, fill=accent)
    size = next((sz for sz in (70, 62, 54, 46, 40) if text_width(title, "Bold", sz) <= W - 320), 40)
    pen.text((W / 2, top + 92), title, "Bold", size, INK, "mm")
    for row, line in enumerate(rest):
        is_footer = row == len(rest) - 1 and len(rest) > 1
        pen.text((W / 2, top + 200 + row * 76), line, "Regular", 26 if is_footer else 38, MUTED if is_footer else (74, 82, 97), "mm")
    return np.asarray(pen.picture())
