"""Tests for text_timing.py: spoken normalization, reading-time pacing, caption wrapping and glyph checks."""
from PIL import ImageFont
import pytest

from text_timing import (
    estimate_reading_time,
    missing_glyphs,
    resolve_language,
    spoken_text,
    wrap_caption,
)


def test_resolve_language_accepts_codes_locales_and_names():
    assert resolve_language(None) == "en"
    assert resolve_language("en-US") == "en"
    assert resolve_language("fr-CA") == "fr"
    assert resolve_language("French") == "fr"
    with pytest.raises(ValueError):
        resolve_language("klingon")


def test_spoken_text_normalizes_english_numbers_acronyms_and_overrides():
    assert spoken_text("UAT #76 ships v0.1 at 10:30 for $12.50 (100%).", "en") == (
        "U A T number seventy six ships version zero point one at ten thirty for twelve dollars and fifty cents (one hundred percent)."
    )
    assert spoken_text("Open GitHub API on 2026-12-08.", "en", {"GitHub": "git hub"}) == (
        "Open git hub A P I on December eighth, twenty twenty six."
    )


def test_estimate_reading_time_scales_with_length():
    short = estimate_reading_time("Click Save.", "en")
    longer = estimate_reading_time("Review the generated Charter, attach your marked-up document, and start a fresh revision.", "en")
    assert 1.5 <= short < longer
    assert longer > 4.0


def test_wrap_caption_splits_cleanly_at_word_and_pause_boundaries():
    font = ImageFont.load_default(20)
    one_line = wrap_caption("Short caption", font, max_width=400)
    assert one_line == ["Short caption"]

    two_lines = wrap_caption("Confirm review, then open Request changes on the Charter.", font, max_width=360)
    assert len(two_lines) == 2
    assert all(font.getlength(line) <= 360 for line in two_lines)

    with pytest.raises(ValueError):
        wrap_caption("A very long caption that cannot possibly fit inside an impossibly narrow box.", font, max_width=60)


def test_missing_glyphs_flags_unassigned_codepoints():
    font = ImageFont.load_default(20)
    assert missing_glyphs("Hello 123", font) == []
    assert "\U000F0123" in missing_glyphs("OK \U000F0123", font)
