---
name: demo-video
description: Make a polished, product-style demo video of real software with an agent at the controls — headless Playwright + CDP web-story recording (1080p60 with chapter bar, captions, zooms, auto-placed labels, numbered steps, numeric checks and optional TTS narration) or desktop screen capture + EDL editing (with smooth redrawn pointer, callouts, time-lapses, blurs and deglow). Use it whenever someone asks to record, film, screencast or make a demo, walkthrough, product video, teaser or GIF of an app, extension, CLI or web page — for a deck, a release note, a README or a review — even when they only say "show it working on video".
---

# Make a product demo video with an agent at the controls

A good demo is one real run of the product, filmed cleanly, checked numerically and visually, and edited tightly.
This skill gives you **two recording paths** that share the same verification and encoding foundation:

1. **Web-story mode (preferred for web apps):** drive the app headlessly in Chrome/Edge via Playwright + CDP from a
   Python story file (`web_record.py`), verify the timeline numerically (`story_render.py --check`), render a
   1920×1080 60fps MP4 with a top chapter bar, bottom caption band, auto-placed labels and numbered steps
   (`story_render.py`), and optionally add spoken narration (`narrate.py`). Zero desktop interference, repeatable
   re-shoots, works on Windows, macOS and Linux.
2. **Desktop / screen-capture mode (IDEs, VS Code extensions, native apps, multi-app flows):** film a live window
   with `record.py` while an operator agent clicks through a written brief, then cut the take into an MP4 from a JSON
   edit list (`render.py --check` + `render.py`). Recording is tested on Windows; editing works everywhere.

All scripts live in `scripts/` in this skill's folder and run via [uv](https://docs.astral.sh/uv/) (Python 3.10+,
bundled ffmpeg through `imageio-ffmpeg` — no global FFmpeg, `ffprobe`, or OpenCV install required):

```bash
# Editing, checks, frames, deglow, remote narration:
uv run --no-project --with pillow --with numpy --with imageio-ffmpeg python <skill>/scripts/<script>.py ...

# Headless web-story recording (adds playwright):
uv run --no-project --with playwright --with pillow --with numpy --with imageio-ffmpeg python <skill>/scripts/web_record.py ...

# Local Kokoro CPU narration (adds sherpa-onnx):
uv run --no-project --with pillow --with numpy --with imageio-ffmpeg --with sherpa-onnx python <skill>/scripts/narrate.py ...
```

| Script | Mode | What it does |
|---|---|---|
| `web_record.py --story s.py --work w/ [--quick]` | Web story | Drives a web app headlessly via Playwright + CDP; isolated throwaway server launch & cleanup; writes `timeline.json` + `frames/*.jpg`. `--quick` skips viewer pauses for fast selector/modal checks. |
| `story_render.py --work w/ (--check \| --out demo.mp4)` | Web story | Runs numeric pre-render checks (auto-placed labels, edge overlap, empty/color checks, glyphs, off-camera targets) and renders a verified 1920×1080 60fps BT.709 H.264 MP4 with silent AAC audio and PSNR readback. |
| `narrate.py (lines \| build \| setup --kokoro) --work w/` | Web story | Optional TTS narration via local Kokoro CPU or remote HTTP APIs (OpenAI, OpenAI-compatible, ElevenLabs, DashScope), with `atempo` fitting, EBU R128 leveling and lossless video mux. |
| `record.py --out take.mp4 [--window "<title>" \| --rect X,Y,W,H]` | Desktop | Records a window or screen area at full quality without the real pointer, plus a cursor log. Resilient to screen locks (`take-002.mp4`) and reports covering windows. |
| `mark.py <label>` / `--take take.mp4` / `--clicks take.mp4` | Desktop | Stamps timeline marks during a live take / converts marks to take times / lists clicks from the cursor log. Needs only plain `python`. |
| `render.py edl.json [out.mp4] [--check] [--only N]` | Desktop | Checks an edit list numerically (`--check`), renders 2× supersampled overlays to BT.709 H.264 MP4 with silent AAC audio, and verifies sampled PSNR readback. |
| `frames.py <video> --sheet sheet.png --every 5` | Both | Contact sheets with timestamps and full-size stills (`frames.py <video> 12.5 40 --out still`). |
| `deglow.py scan / fit / check` | Desktop | Removes the coloured edge glow an agent app draws while acting. |

## What makes a demo worth watching

- **Real, not staged.** Film real UI behavior, never static mockups. For local dev builds where no backend is live,
  use a throwaway server + `page.route()` fixtures in `guard(d)` and state clearly in the delivery notes that the API
  was mocked locally.
- **A task a real user does.** Take the flow from a real ticket, feature, or user journey.
- **A first-time user's view.** Fresh profile/data, clean workspace, no personal data or secrets anywhere on screen.
- **Short and chaptered.** Aim for 45–95 seconds in 2–5 numbered chapters. One idea per caption (6–18 English words;
  keep captions single-line where possible).
- **Waiting, shown honestly.** Fast-forward long waits (`d.fast(speed)` / `d.until(..., speed=4)` or EDL `counter`)
  instead of cutting silently.
- **Verified in numbers AND by eye.** Never claim a video is ready while `--check` or post-render PSNR verification
  reports warnings, and inspect extracted key-moment stills or a contact sheet before handing off.

## Choose the path first

Before starting, confirm these with the user (if the prompt already specifies them, follow it and state your choices):

1. **Web app or desktop app?**
   - **Web app (local dev server or URL):** use **Web-story mode** (`references/web-story.md`).
   - **Desktop app / IDE / VS Code extension / mixed windows:** use **Desktop mode** below.
2. **Silent captions or spoken narration?**
   - Default is **silent + crisp on-screen captions** (fastest, zero API keys, works in muted chat/decks).
   - If the user asks for narration, confirm **language**, **engine** (local Kokoro CPU vs remote API), and **voice**,
     and note that remote APIs receive the caption text. Never write API keys into story files.
3. **Isolation & output location:**
   - Never record against live production data or stop an already-running service. Use a free `PORT` and isolated
     throwaway data directory (`wipe` inside `work/`).
   - Keep final MP4s and stills in a durable project or task notes folder (not OS temp).

---

## Path A: Web-story workflow (preferred for web apps)

Full API and engine reference: `references/web-story.md`. Starter template: `story_template.py`.

1. **Write the story** (`story.py`): set `TITLE`, `SUBTITLE`, `CHAPTERS`, `VIEW = (1280, 620)`, `DENSITY = 2.0` (or
   `2.5`), free `PORT`, `LANGUAGE`, `LOOK`, and `launch()` / `guard()` / `story(d)`.
   - Put `page.route()` API fixtures or initial-state assertions in `guard(d)`.
   - Call `await d.reveal(locator)` before clicking inside scrollable modals/drawers.
   - Use `await d.upload(file_input, {'name': ..., 'mimeType': ..., 'buffer': ...}, point_at=btn)` for file uploads
     without OS dialogs.
2. **Run a fast `--quick` trial first:**
   ```bash
   uv run --no-project --with playwright --with pillow --with numpy --with imageio-ffmpeg \
       python <skill>/scripts/web_record.py --story story.py --work ./work --quick
   ```
   Fix any selector, modal-scroll (`elementFromPoint`), or page error before doing a full take.
3. **Record the real take** (same command without `--quick`). Confirm `"page_errors": []`.
4. **Run numeric `--check`:**
   ```bash
   uv run --no-project --with pillow --with numpy --with imageio-ffmpeg \
       python <skill>/scripts/story_render.py --work ./work --check
   ```
   Fix every `WARNING:` (empty box, color mismatch, label covering >6% busy UI edges, mark <0.8s, caption overflow,
   missing font glyphs, or off-camera click). For stubborn dense headers, switch `place='right', pin=True` on an
   open side. Re-record if timing or UI state changed.
5. **Render & verify the 1080p60 MP4:**
   ```bash
   uv run --no-project --with pillow --with numpy --with imageio-ffmpeg \
       python <skill>/scripts/story_render.py --work ./work --out ./demo.mp4
   ```
   Confirm `issues: []` and high PSNR (typically 40+ dB).
6. **Optional narration** (only if requested): run `narrate.py lines --work ./work` to verify pronunciation and check
   for `[TIGHT]` windows, then `narrate.py build --work ./work` to produce `demo-narrated.mp4`.
7. **Visual spot-check & clean up:** extract 3–4 key stills with `frames.py demo.mp4 <t1> <t2> <t3> --out steps/still`
   and view them directly to confirm layout, legibility, and zero leftover sensitive data. Remove temporary `work/`
   frames once signed off, and verify no throwaway server port is still listening.

---

## Path B: Desktop / screen-capture workflow

Use this for native desktop apps, VS Code extensions, terminals, or multi-window journeys.

### Roles

- **Director (you)** keeps the plan and edit in context.
- **Operator**: a subagent on a smaller, faster model following `references/operator-brief.md` (or play the operator
  yourself when subagents are unavailable).
- **Screen control:** Claude Code uses computer use (desktop) or Playwright/Chrome (web); GitHub Copilot uses
  computer use / Playwright MCP. Always read edit-list coordinates from a `frames.py` still in take pixels, never from
  scaled tool screenshots.

### 1. Plan & stage

- Write a short storyboard (chapter, screen state, action, callout, duration) and agree on test data and forbidden
  clicks.
- Maximise full-screen apps (Win+Up); snap compact apps to half-screen (Win+Left/Right). Close extra windows with the
  same title. Turn on Do Not Disturb and disable screen lock. Complete sign-ins and first-run tours off camera.
- Ask the user to keep hands off mouse/keyboard until the take finishes.

### 2. Record

1. Start the recorder in the background:
   `uv run --no-project --with pillow --with numpy --with imageio-ffmpeg python <skill>/scripts/record.py --out <project>/takes/t1.mp4 --window "<title>" --pad 40`.
   Wait for `recording WxH at X,Y` (or `t1.mp4.start.txt`). Drop `--pad` for maximised windows. Watch for
   `COVERED by '<title>'` lines.
2. Run the operator brief; stamp beats with `python <skill>/scripts/mark.py <label>`.
3. Create `t1.mp4.stop` once finished.

### 3. Log, edit & check

1. `python <skill>/scripts/mark.py --take takes/t1.mp4` and `mark.py --clicks takes/t1.mp4`.
2. Build contact sheets with `frames.py takes/t1.mp4 --sheet sheet.png --every 5`. Fit a `deglow.py` model if an
   agent app drew edge glow (`references/pitfalls.md`).
3. Write `edl.json` (`references/edit-list.md`). Keep callouts up >= `max(2.5, 1 + words/5)` seconds, time-lapses
   <= 2s per wait with a `counter`, and blur any sensitive data (`blur`, `blur_track`, `blur_find`).
4. Run numeric pre-render checks:
   ```bash
   uv run --no-project --with pillow --with numpy --with imageio-ffmpeg \
       python <skill>/scripts/render.py edl.json --check
   ```
   Fix warnings, test single shots with `--only N`, then render the full MP4 (automatically runs BT.709 encoding,
   silent AAC track, and PSNR readback verification).
5. Review a 1-second contact sheet (`frames.py out.mp4 --sheet review.png --every 1 --width 400`) and inspect key
   stills before delivering.

## Deliver

- **MP4:** H.264, `yuv420p`, BT.709, `+faststart`, AAC audio (silent track or narration) — plays cleanly in
  PowerPoint, Keynote, Teams, browsers and GitHub.
- **2–4 key stills** extracted from the final MP4 with `frames.py` (inspected visually).
- **Short delivery notes:** specs (resolution, fps, duration, size, PSNR, check warnings), chapters with timestamps,
  what ran live vs mocked, and any speed-ups, cuts, or blurs.
- **GIF** only for short loops <= 15 seconds (`references/pitfalls.md`).

## Ground rules

- Never record real customer data, production secrets, or personal credentials. Blur anything that slips in and
  re-check every frame.
- Never stop a process you did not start; pick a free port if one is listening.
- Never fake a state or hide a failed check. Re-shoot or fix the story until `--check` and verification pass cleanly.

## References

- `references/web-story.md`: full `WebDirector`, `story_render.py`, and `narrate.py` guide.
- `story_template.py`: copy-and-fill starter story for web apps.
- `references/edit-list.md`: JSON edit-list format for `render.py`.
- `references/operator-brief.md`: subagent brief template for live desktop takes.
- `references/pitfalls.md`: real-shoot pitfalls and their fixes.

